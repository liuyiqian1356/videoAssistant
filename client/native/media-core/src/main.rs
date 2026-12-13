//! Local process-tree supervisor and deterministic fingerprint matching. No shell.
use command_group::CommandGroup;
use serde::Deserialize;
use serde_json::{json, Value};
use std::{fs, io::{self, Read}, path::PathBuf, process::{Command, Stdio}, thread, time::{Duration, Instant}};

#[derive(Deserialize)]
struct Job { version:u32, command:Vec<String>, cwd:Option<PathBuf>, cancel:PathBuf, result:PathBuf, timeout_ms:Option<u64>, parent:u32 }
#[cfg(unix)]
struct Owner(u32);
#[cfg(unix)]
impl Owner {
    fn new(pid:u32)->Result<Self,String>{Ok(Self(pid))}
    fn alive(&self)->bool{unsafe{libc::getppid() as u32==self.0}}
}
#[cfg(windows)]
struct Owner(winapi::um::winnt::HANDLE);
#[cfg(windows)]
impl Owner {
    fn new(pid:u32)->Result<Self,String>{unsafe{
        let h=winapi::um::processthreadsapi::OpenProcess(winapi::um::winnt::SYNCHRONIZE,0,pid);
        if h.is_null(){Err(format!("owner process: {}",io::Error::last_os_error()))}else{Ok(Self(h))}
    }}
    fn alive(&self)->bool{unsafe{winapi::um::synchapi::WaitForSingleObject(self.0,0)==winapi::shared::winerror::WAIT_TIMEOUT}}
}
#[cfg(windows)]
impl Drop for Owner{fn drop(&mut self){unsafe{winapi::um::handleapi::CloseHandle(self.0);}}}
fn supervise(job:Job)->Result<i32,String> {
    if job.version!=1 || job.command.is_empty(){return Err("unsupported job version or empty command".into())}
    let started=Instant::now();let owner=Owner::new(job.parent)?;
    let mut cmd=Command::new(&job.command[0]);cmd.args(&job.command[1..]).stdin(Stdio::inherit()).stdout(Stdio::inherit()).stderr(Stdio::inherit());
    if let Some(cwd)=job.cwd{cmd.current_dir(cwd);}
    let mut group=cmd.group();
    #[cfg(windows)] group.kill_on_drop(true);
    #[cfg(windows)] group.creation_flags(0x08000000); // CREATE_NO_WINDOW; crate adds CREATE_SUSPENDED, assigns job, resumes.
    let born=std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_err(|e|e.to_string())?.as_secs_f64();
    let mut child=group.spawn().map_err(|e|format!("spawn: {e}"))?;
    if let Err(e)=fs::write(job.result.with_extension("started"),json!({"pid":child.id(),"born":born}).to_string()) {let _=child.kill();let _=child.wait();return Err(e.to_string())}
    let outcome=(|| -> Result<(i32,&str),String> {
        loop {
            if job.cancel.exists() || !owner.alive() { return Ok((130,"cancelled")); }
            if job.timeout_ms.is_some_and(|ms|started.elapsed().as_millis()>=ms as u128){return Ok((124,"timeout"));}
            if let Some(status)=child.inner().try_wait().map_err(|e|format!("wait: {e}"))? {return Ok((status.code().unwrap_or(1),"exited"));}
            thread::sleep(Duration::from_millis(40));
        }
    })();
    // Even a successfully exited root can leave grandchildren running.
    let _=child.kill();let _=child.wait();
    let (code,reason)=outcome?;
    if reason!="exited" {eprintln!("media-core: {reason}");}
    let report=json!({"version":1,"code":code,"reason":reason,"elapsed_ms":started.elapsed().as_millis()});
    let pending=job.result.with_extension("pending");fs::write(&pending,report.to_string()).map_err(|e|e.to_string())?;
    fs::rename(pending,job.result).map_err(|e|e.to_string())?;Ok(code)
}
#[derive(Deserialize)]
struct Fingerprint { duration:f64, hashes:Vec<String> }
fn hashes(values:&[String])->Result<Vec<u64>,String> {values.iter().map(|s|s.parse::<u64>().map_err(|_|"invalid u64 hash".into())).collect()}
fn pairs(value:&Value)->Result<Value,String>{
    let items:Vec<Fingerprint>=serde_json::from_value(value["items"].clone()).map_err(|e|e.to_string())?;
    let distance=value["distance"].as_f64().ok_or("missing distance")?;
    let ratio=value["ratio"].as_f64().ok_or("missing ratio")?;
    if !distance.is_finite() || !(0.0..=64.0).contains(&distance) || !(0.0..=1.0).contains(&ratio){return Err("invalid thresholds".into())}
    let mut parsed=Vec::new();let mut count=None;
    for item in &items {
        if !item.duration.is_finite() || item.duration<=0.0 || item.hashes.is_empty(){return Err("invalid fingerprint".into())}
        if count.is_some_and(|n|n!=item.hashes.len()){return Err("inconsistent hash counts".into())} count=Some(item.hashes.len());parsed.push(hashes(&item.hashes)?);
    }
    let mut result=Vec::new();
    for i in 0..items.len(){for j in i+1..items.len(){
        let ratio_value=(items[i].duration-items[j].duration).abs()/items[i].duration.max(items[j].duration);
        if ratio_value>ratio {continue}
        let distances:Vec<u32>=parsed[i].iter().zip(&parsed[j]).map(|(a,b)|(a^b).count_ones()).collect();
        // Python compare rounds to two decimals before applying its threshold.
        let mean=distances.iter().sum::<u32>() as f64 / distances.len() as f64;
        let rounded=(mean*100.0).round_ties_even()/100.0;
        if rounded<=distance+0.011 {result.push(json!({"i":i,"j":j}));}
    }} Ok(json!(result))
}
fn overlap(value:&Value)->Result<Value,String>{
    let a=hashes(&serde_json::from_value::<Vec<String>>(value["a"].clone()).map_err(|e|e.to_string())?)?;
    let b=hashes(&serde_json::from_value::<Vec<String>>(value["b"].clone()).map_err(|e|e.to_string())?)?;
    let min=value["min"].as_u64().ok_or("missing min")? as usize;
    let max=value["max"].as_u64().ok_or("missing max")? as usize;
    if min==0 || max>10000 || a.len()>10000 || b.len()>10000{return Err("invalid overlap bounds".into())}
    let mut best:Option<(usize,f64,usize)>=None;
    for start in 0..a.len(){let available=(a.len()-start).min(max);if available<min{continue}
        for rate in 4..26 {
            let mut sum=0u32;let mut close=0usize;let mut largest=0u32;
            for offset in 0..available {
                let index=(offset as f64*(rate as f64/10.0)).round_ties_even() as usize;
                if index>=b.len(){break}
                let d=(a[start+offset]^b[index]).count_ones();sum+=d;close+=usize::from(d<=8);largest=largest.max(d);
                let length=offset+1;if length<min || (index+1) as f64/4.0<1.5{continue}
                let mean=sum as f64/length as f64;
                if mean<=5.5 && close as f64/length as f64>=0.9 && largest<=12 {
                    let candidate=(length,mean,start);
                    if best.is_none_or(|old|length>old.0 || (length==old.0 && (mean<old.1 || (mean==old.1 && start>old.2)))){best=Some(candidate)}
                }
            }
        }
    } Ok(match best{Some((length,mean,start))=>json!({"length":length,"mean":mean,"start":start}),None=>Value::Null})
}
fn main(){
    let args:Vec<String>=std::env::args().collect();
    if args.get(1).is_some_and(|s|s=="--run") {
        let result=(||{let data=fs::read(args.get(2).ok_or("missing job")?).map_err(|e|e.to_string())?;let job=serde_json::from_slice(&data).map_err(|e|e.to_string())?;supervise(job)})();
        match result{Ok(code)=>std::process::exit(code),Err(e)=>{eprintln!("media-core: {e}");std::process::exit(125)}}
    }
    let result=(||{let mut text=String::new();io::stdin().take(64*1024*1024).read_to_string(&mut text).map_err(|e|e.to_string())?;let v:Value=serde_json::from_str(&text).map_err(|e|e.to_string())?;
        if v["version"]!=1{return Err("unsupported protocol".into())} match v["op"].as_str(){Some("pairs")=>pairs(&v),Some("overlap")=>overlap(&v),Some("ping")=>Ok(json!({"version":1,"engine":"rust"})),_=>Err("unknown operation".into())}})();
    match result {Ok(value)=>println!("{}",json!({"version":1,"ok":true,"value":value})),Err(e)=>{println!("{}",json!({"version":1,"ok":false,"error":e}));std::process::exit(2)}}
}
