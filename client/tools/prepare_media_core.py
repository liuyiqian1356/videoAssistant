"""Build, test and stage the locked Rust worker for the host platform."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

CLIENT=Path(__file__).resolve().parents[1]

def main():
    local=CLIENT.parent/'.local-tools';env=dict(os.environ)
    cargo=shutil.which('cargo')
    if not cargo and (local/'cargo/bin/cargo').is_file():
        cargo=str(local/'cargo/bin/cargo');env.update(RUSTUP_HOME=str(local/'rustup'),CARGO_HOME=str(local/'cargo'))
    if not cargo:raise RuntimeError('Rust build toolchain is required: install Rust via https://rust-lang.org/install')
    if sys.platform=='win32':env['RUSTFLAGS']=(env.get('RUSTFLAGS','')+' -C target-feature=+crt-static').strip()
    crate=CLIENT/'native/media-core';env['CARGO_TARGET_DIR']=str(crate/'target');manifest=str(crate/'Cargo.toml')
    for verb in ('test','build'):
        subprocess.run([cargo,verb,'--release','--locked','--manifest-path',manifest],env=env,check=True)
    name='videoassistant-media-core'+('.exe' if sys.platform=='win32' else '')
    output=CLIENT/'vendor/media-core';output.mkdir(parents=True,exist_ok=True)
    shutil.copy2(crate/'target/release'/name,output/name)
    check=subprocess.run([str(output/name)],input=json.dumps(dict(version=1,op='ping')),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=10,check=True)
    if json.loads(check.stdout).get('value',{}).get('engine')!='rust':raise RuntimeError('Rust worker protocol verification failed')
    for name in ('LICENSE-MIT','LICENSE-APACHE'):
        shutil.copyfile(CLIENT/'native/vendor/command-group'/name,output/name)
    licenses=output/'licenses';licenses.mkdir(exist_ok=True)
    details=subprocess.run([cargo,'-vV'],env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',check=True).stdout
    host=next(line.split(':',1)[1].strip() for line in details.splitlines() if line.startswith('host:'))
    meta=subprocess.run([cargo,'metadata','--filter-platform',host,'--locked','--format-version','1','--manifest-path',manifest],env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',check=True)
    notices=[]
    metadata=json.loads(meta.stdout);used={node['id'] for node in metadata['resolve']['nodes']}
    for package in metadata['packages']:
        if package['id'] not in used:continue
        if package['name']=='videoassistant-media-core':continue
        source=Path(package['manifest_path']).parent;name=package['name']+'-'+package['version'];folder=licenses/name;folder.mkdir(exist_ok=True)
        found=[]
        for file in source.iterdir():
            if file.is_file() and (file.name.upper().startswith('LICENSE') or file.name.upper().startswith('COPYING')):
                shutil.copyfile(file,folder/file.name);found.append(file.name)
        if not found:raise RuntimeError('Dependency license missing: '+name)
        notices.append(dict(name=package['name'],version=package['version'],license=package['license'],repository=package.get('repository'),files=found))
    (licenses/'dependencies.json').write_text(json.dumps(notices,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Rust media core built and protocol verified:',output)

if __name__=='__main__':main()
