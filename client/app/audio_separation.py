"""Offline MDX ONNX stem separation with overlap-add and sample-exact residuals.

Weights are user supplied; no target application, activation, or private runtime
is loaded. Public model contract: TRvlvr/application_data mdx_model_data.
"""
from __future__ import annotations
from .process_utils import managed_run
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from contextlib import ExitStack, contextmanager
import numpy as np
from .dedup.processor import ProcessingCancelled
from .media_tools import executable
from .process_utils import hidden_process_options
from .subtitle_workbench import atomic_text, _run

MODEL_NAME='UVR-MDX-NET-Inst_HQ_3.onnx'
MODEL_SHA256='317554b07fe1ea5279a77f2b1520a41ea4b93432560c4ffd08792c30fddf9adc'
MODEL_URL='https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/'+MODEL_NAME
MODEL_PAGE='https://github.com/TRvlvr/model_repo/releases/tag/all_public_uvr_models'
CONTRACT_URL='https://raw.githubusercontent.com/TRvlvr/application_data/main/mdx_model_data/model_data_new.json'
SAMPLE_RATE=44100
N_FFT=6144
HOP=1024
DIM_F=3072
DIM_T=256
COMPENSATE=1.022
VERSION='mdx-numpy-1'
_LOCK=threading.Lock()


@contextmanager
def _mapped(*args,**kwargs):
    array=np.memmap(*args,**kwargs)
    try:yield array
    finally:
        if not array._mmap.closed:array._mmap.close()


def digest(path,stop=lambda:False):
    value=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block:=stream.read(1024*1024):
            if stop():raise ProcessingCancelled()
            value.update(block)
    return value.hexdigest()


def model_info(path,stop=lambda:False):
    path=Path(path).expanduser().resolve()
    if not path.is_file():raise FileNotFoundError(f'人声分离模型缺失，请选择 {MODEL_NAME}；官方模型页面：{MODEL_PAGE}')
    actual=digest(path,stop)
    if actual!=MODEL_SHA256:
        raise ValueError(f'模型摘要不匹配：当前仅支持 {MODEL_NAME} 的公开MDX契约。期望 {MODEL_SHA256}，实际 {actual}。不能对未知ONNX猜测参数。')
    return dict(name=MODEL_NAME,path=str(path),sha256=actual,sampleRate=SAMPLE_RATE,nFFT=N_FFT,hop=HOP,dimF=DIM_F,dimT=DIM_T,
                primaryStem='Instrumental',compensate=COMPENSATE,source=MODEL_PAGE,contract=CONTRACT_URL)


def _session(path):
    import onnxruntime as ort
    options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1;options.log_severity_level=3
    session=ort.InferenceSession(str(path),sess_options=options,providers=['CPUExecutionProvider'])
    inputs=session.get_inputs();outputs=session.get_outputs()
    expected=[4,DIM_F,DIM_T]
    if len(inputs)!=1 or len(outputs)!=1 or inputs[0].type!='tensor(float)' or outputs[0].type!='tensor(float)' or inputs[0].shape[1:]!=expected or outputs[0].shape[1:]!=expected:
        raise ValueError('模型输入/输出必须为 float32 [batch,4,3072,256]，当前模型契约不兼容')
    return session,inputs[0].name


def _stft(wave):
    window=np.hanning(N_FFT+1)[:-1].astype(np.float32)
    padded=np.pad(wave,((0,0),(N_FFT//2,N_FFT//2)),mode='reflect')
    frames=np.lib.stride_tricks.sliding_window_view(padded,N_FFT,axis=-1)[:,::HOP,:]
    complex_spec=np.fft.rfft(frames*window,axis=-1).transpose(0,2,1)
    return np.stack((complex_spec[0].real,complex_spec[0].imag,complex_spec[1].real,complex_spec[1].imag),axis=0)[:,:DIM_F,:].astype(np.float32)[None]


def _istft(spec):
    if spec.shape!=(1,4,DIM_F,DIM_T) or not np.isfinite(spec).all():raise ValueError('分离模型返回无效频谱形状或非有限值')
    padded=np.pad(spec[0],((0,0),(0,N_FFT//2+1-DIM_F),(0,0)))
    complex_spec=np.stack((padded[0]+1j*padded[1],padded[2]+1j*padded[3]))
    frames=np.fft.irfft(complex_spec.transpose(0,2,1),n=N_FFT,axis=-1)
    window=np.hanning(N_FFT+1)[:-1]
    size=HOP*(DIM_T-1)+N_FFT
    result=np.zeros((2,size),np.float64);normalizer=np.zeros(size,np.float64)
    for i in range(DIM_T):
        start=i*HOP;result[:,start:start+N_FFT]+=frames[:,i]*window;normalizer[start:start+N_FFT]+=window*window
    good=normalizer>1e-12;result[:,good]/=normalizer[good]
    return result[:,N_FFT//2:-N_FFT//2].astype(np.float32)


def audio_info(path):
    result=managed_run([executable('ffprobe'),'-v','error','-select_streams','a:0','-show_entries','stream=sample_rate,channels,duration:format=duration','-of','json',str(path)],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30,**hidden_process_options())
    if result.returncode:raise ValueError('音频读取失败：'+result.stderr[-2000:])
    data=json.loads(result.stdout);streams=data.get('streams',[])
    if not streams:raise ValueError('所选文件没有音轨，无法分离人声')
    row=streams[0];duration=0.0
    for value in (row.get('duration'),data.get('format',{}).get('duration')):
        try:duration=float(value)
        except (ValueError,TypeError):continue
        if math.isfinite(duration) and duration>0:break
    if not math.isfinite(duration) or duration<=0:raise ValueError('音频时长无效')
    return dict(duration=duration,sampleRate=int(row['sample_rate']),channels=int(row['channels']))


def _record(path,data):atomic_text(path,json.dumps(data,ensure_ascii=False,indent=2))


def _cached(folder,identity,stop):
    try:
        data=json.loads((folder/'分离记录.json').read_text(encoding='utf-8'))
        if data.get('identity')!=identity:return None
        for item in data['files'].values():
            if item.get('name') not in ('人声.wav','伴奏.wav'):return None
            path=folder/item['name']
            if not path.is_file() or digest(path,stop)!=item['sha256']:return None
        if set(data['files'])!={'vocals','instrumental'}:return None
        return dict(folder=folder,vocals=folder/data['files']['vocals']['name'],instrumental=folder/data['files']['instrumental']['name'],report=folder/'分离记录.json',reused=True)
    except (OSError,KeyError,ValueError):return None


def separate(source,output_dir,model_path,*,stop=lambda:False,log=lambda _:None,progress=lambda _:None,denoise=True):
    """Export two real ONNX stems as float WAVs; memory stays bounded for long media."""
    while not _LOCK.acquire(timeout=.2):
        if stop():raise ProcessingCancelled()
    try:return _separate(Path(source).resolve(),Path(output_dir).resolve(),Path(model_path).resolve(),stop,log,progress,denoise)
    finally:_LOCK.release()


def _separate(source,output_dir,model_path,stop,log,progress,denoise):
    if stop():raise ProcessingCancelled()
    model=model_info(model_path,stop);input_info=audio_info(source);source_hash=digest(source,stop)
    identity=dict(sourceSHA256=source_hash,modelSHA256=model['sha256'],algorithm=VERSION,denoise=bool(denoise))
    key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:12]
    safe=''.join('_' if c in '\\/:*?"<>|' else c for c in source.stem)
    prefix=safe+'-人声分离-'+key;output_dir.mkdir(parents=True,exist_ok=True)
    for folder in [output_dir/prefix,*sorted(output_dir.glob(prefix+'-*'))]:
        if folder.is_dir():
            cached=_cached(folder,identity,stop)
            if cached:log('人声与伴奏已校验，复用已完成分离');progress(100);return cached
    needed=round(input_info['duration']*SAMPLE_RATE*40)+256*1024*1024
    if shutil.disk_usage(output_dir).free<needed:raise OSError(f'人声分离磁盘空间不足，预计需要至少 {needed/1024**3:.2f} GB 临时及输出空间')
    log(f'人声分离模型：{MODEL_NAME}，ONNX CPU；开始解码为44.1kHz双声道')
    session,name=_session(model_path)
    with tempfile.TemporaryDirectory(prefix='.stem-',dir=output_dir) as temporary:
        work=Path(temporary);raw=work/'mix.f32'
        _run([executable('ffmpeg'),'-v','error','-nostdin','-y','-i',str(source),'-map','0:a:0','-vn','-ar',str(SAMPLE_RATE),'-ac','2','-f','f32le','-progress','pipe:1',str(raw)],work,stop,lambda text:log(text.replace('字幕重烧','音频解码')),input_info['duration'])
        size=raw.stat().st_size
        if not size or size%8:raise ValueError('解码得到不完整的双声道浮点音频')
        with ExitStack() as stack:
            count=size//8;mix=stack.enter_context(_mapped(raw,dtype=np.float32,mode='r',shape=(count,2)))
            for offset in range(0,count,441000):
                if stop():raise ProcessingCancelled()
                if not np.isfinite(mix[offset:offset+441000]).all():raise ValueError('输入音频包含非有限值')
            chunk=HOP*(DIM_T-1);trim=N_FFT//2;gen=chunk-2*trim
            pad=gen+trim-(count%gen);length=trim+count+pad;step=int(chunk*.75)
            summed=stack.enter_context(_mapped(work/'sum.f32',dtype=np.float32,mode='w+',shape=(length,2)));summed[:]=0
            weights=stack.enter_context(_mapped(work/'weights.f32',dtype=np.float32,mode='w+',shape=(length,)));weights[:]=0
            calls=0;total=(length+step-1)//step
            try:
                for i,start in enumerate(range(0,length,step)):
                    if stop():raise ProcessingCancelled()
                    actual=min(chunk,length-start);wave=np.zeros((2,chunk),np.float32)
                    source_start=max(0,start-trim);source_end=min(count,start+chunk-trim)
                    if source_end>source_start:
                        local=source_start+trim-start;wave[:,local:local+source_end-source_start]=mix[source_start:source_end].T
                    spectrum=_stft(wave);spectrum[:,:,:3,:]=0
                    prediction=session.run(None,{name:spectrum})[0];calls+=1
                    if denoise:
                        if stop():raise ProcessingCancelled()
                        negative=session.run(None,{name:-spectrum})[0];calls+=1
                        prediction=(prediction-negative)*.5
                    restored=_istft(prediction)[:,:actual].T
                    window=np.hanning(actual).astype(np.float32)
                    summed[start:start+actual]+=restored*window[:,None];weights[start:start+actual]+=window
                    percent=round((i+1)/total*90);progress(percent);log(f'人声分离：已处理模型块 {i+1}/{total}，{percent}%')
                inst_raw=work/'instrumental.f32';vocal_raw=work/'vocals.f32'
                inst=stack.enter_context(_mapped(inst_raw,dtype=np.float32,mode='w+',shape=(count,2)));voc=stack.enter_context(_mapped(vocal_raw,dtype=np.float32,mode='w+',shape=(count,2)))
                max_error=0.;peak=0.
                try:
                    for offset in range(0,count,441000):
                        if stop():raise ProcessingCancelled()
                        end=min(count,offset+441000);weight=np.asarray(weights[trim+offset:trim+end])
                        if np.any(weight<=1e-8):raise ValueError('分离重叠窗口未完整覆盖音频，拒绝输出')
                        inst[offset:end]=summed[trim+offset:trim+end]/weight[:,None]*COMPENSATE
                        voc[offset:end]=mix[offset:end]-inst[offset:end]
                        if not np.isfinite(inst[offset:end]).all() or not np.isfinite(voc[offset:end]).all():raise ValueError('模型输出包含无效采样')
                        error=np.max(np.abs(inst[offset:end]+voc[offset:end]-mix[offset:end]));max_error=max(max_error,float(error))
                        peak=max(peak,float(np.max(np.abs(inst[offset:end]))),float(np.max(np.abs(voc[offset:end]))))
                    inst.flush();voc.flush()
                    if max_error>2e-6:raise ValueError(f'分轨重构误差过大：{max_error}')
                finally:inst._mmap.close();voc._mmap.close()
                files={}
                for kind,raw_file,label in [('vocals',vocal_raw,'人声.wav'),('instrumental',inst_raw,'伴奏.wav')]:
                    target=work/label
                    _run([executable('ffmpeg'),'-v','error','-nostdin','-y','-f','f32le','-ar',str(SAMPLE_RATE),'-ac','2','-i',str(raw_file),'-c:a','pcm_f32le','-rf64','auto','-progress','pipe:1',str(target)],work,stop,lambda _:None,input_info['duration'])
                    actual=audio_info(target)
                    if actual['channels']!=2 or actual['sampleRate']!=SAMPLE_RATE or abs(actual['duration']-count/SAMPLE_RATE)>2/SAMPLE_RATE:
                        raise ValueError(f'{label}音轨长度或采样率不匹配')
                    files[kind]=dict(name=label,sha256=digest(target,stop),samples=count)
                if digest(source,stop)!=source_hash:raise ValueError('源文件在分离过程中变化，未发布分轨')
                report=dict(identity=identity,model={k:v for k,v in model.items() if k!='path'},engine='ONNX Runtime CPU',modelCalls=calls,files=files,sampleRate=SAMPLE_RATE,channels=2,samples=count,
                            reconstructionMaxError=max_error,peak=peak,source=str(source),duration=count/SAMPLE_RATE)
                destination=output_dir/prefix
                for suffix in range(2,10000):
                    if not destination.exists():break
                    destination=output_dir/(prefix+f'-{suffix}')
                else:raise ValueError('分离输出目录数量超过上限')
                staged=work/'publish';staged.mkdir()
                for item in files.values():os.replace(work/item['name'],staged/item['name'])
                _record(staged/'分离记录.json',report)
                if stop():raise ProcessingCancelled()
                os.replace(staged,destination)
                if peak>1:log('分离音轨峰值超过1，已使用浮点WAV保留幅值，未裁切采样')
                log(f'人声分离已交付：{destination}；重构误差 {max_error:.3g}');progress(100)
                return dict(folder=destination,vocals=destination/'人声.wav',instrumental=destination/'伴奏.wav',report=destination/'分离记录.json',reused=False)
            finally:
                mix._mmap.close();summed._mmap.close();weights._mmap.close()
