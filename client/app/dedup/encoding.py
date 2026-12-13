from ..process_utils import managed_run
"""Probe actual hardware sessions, serialize them, validate, then fall back to x264."""
from pathlib import Path
import subprocess
import shutil
import sys
import threading

from ..media_tools import executable
from ..process_utils import hidden_process_options

_SLOT = threading.Lock()
_CACHE = {}
_DISABLED = {}
LABELS = {'h264_videotoolbox':'Apple VideoToolbox', 'h264_nvenc':'NVIDIA NVENC',
          'h264_qsv':'Intel Quick Sync','h264_amf':'AMD AMF'}


def hardware_args(codec, rate, preset):
    # VideoToolbox undershoots requested CBR on some Apple devices. Give it
    # headroom, then validate against the user's original target in encode().
    if codec=='h264_videotoolbox': rate=round(rate*1.6)
    common=['-c:v',codec,'-b:v',str(rate),'-minrate',str(rate),'-maxrate',str(rate),
            '-bufsize',str(rate*2),'-pix_fmt','yuv420p']
    if codec=='h264_videotoolbox':
        return common+['-constant_bit_rate','1','-allow_sw','0','-realtime','0']
    if codec=='h264_nvenc':
        return common+['-preset',{'fast':'p2','medium':'p4','slow':'p6'}[preset],'-rc','cbr']
    if codec=='h264_qsv':
        return common+['-preset',preset,'-look_ahead','0']
    if codec=='h264_amf':
        return common+['-quality',{'fast':'speed','medium':'balanced','slow':'quality'}[preset],
                       '-rc','cbr','-filler_data','1']
    raise ValueError('未知硬件编码器')


def identity(ffmpeg):
    path=Path(shutil.which(str(ffmpeg)) or ffmpeg)
    return str(path.resolve()),path.stat().st_mtime_ns if path.exists() else 0


def select(ffmpeg, size, rate, preset, log):
    from .backend import hardware_candidates
    choices=hardware_candidates()
    binary=identity(ffmpeg)
    for codec in choices:
        key=(binary,codec,tuple(size),rate,preset)
        if (binary,codec) in _DISABLED:
            log(f'{LABELS[codec]} 本次运行已停用：{_DISABLED[binary,codec]}')
            continue
        if key not in _CACHE:
            log(f'正在试编码：{LABELS[codec]}，{size[0]}×{size[1]}')
            try:
                command=[ffmpeg,'-v','error','-nostdin','-f','lavfi','-i',
                    f'color=c=gray:s={size[0]}x{size[1]}:r=30','-frames:v','4',
                    *hardware_args(codec,rate,preset),'-f','null','-']
                result=managed_run(command,capture_output=True,text=True,encoding='utf-8',errors='replace',
                                      timeout=10,**hidden_process_options())
                _CACHE[key]=(result.returncode==0,(result.stderr or '').strip()[-1500:])
            except (OSError,subprocess.SubprocessError) as error:
                _CACHE[key]=(False,str(error))
        available,reason=_CACHE[key]
        if available:
            return codec
        log(f'{LABELS[codec]} 不可用：{reason or "设备初始化失败"}')
    return None


def rewrite(command,codec,preset):
    # These are x264-only/rate-control output options in our existing commands.
    remove={'-c:v','-preset','-b:v','-minrate','-maxrate','-bufsize','-x264-params','-pix_fmt'}
    rate=int(command[command.index('-b:v')+1])
    args=[];index=0
    while index<len(command)-1:
        if command[index] in remove:
            index+=2
        else:
            args.append(command[index]);index+=1
    return [*args,*hardware_args(codec,rate,preset),command[-1]]


def check_rate(metadata):
    rate=metadata.get('bit_rate',0)
    if rate<4_000_000:
        raise RuntimeError(f'输出视频码率 {rate/1e6:.2f} Mbps，未达到至少4 Mbps的要求')


def encode(command, run, validate, *, mode='auto', preset='medium', size=(1280,720),
           should_stop=lambda:False, log=lambda _:None):
    """run/validate must be replayable; only verified output can be published."""
    from .processor import ProcessingCancelled
    if mode not in ('auto','cpu'):
        raise ValueError('编码设备必须为自动或CPU')
    if should_stop():raise ProcessingCancelled()
    codec=None
    if mode=='auto':
        waiting=False
        while not _SLOT.acquire(timeout=.2):
            if should_stop():raise ProcessingCancelled()
            if not waiting:
                log('等待硬件编码槽位（一次仅运行一个硬件编码任务）');waiting=True
        try:
            rate=int(command[command.index('-b:v')+1])
            codec=select(command[0],size,rate,preset,log)
            if should_stop():raise ProcessingCancelled()
            if codec:
                phase='encode'
                try:
                    log(f'编码器：{LABELS[codec]}；目标 {rate/1e6:.2f} Mbps')
                    if codec=='h264_videotoolbox':
                        log(f'VideoToolbox 码率补偿：向设备请求 {rate*1.6/1e6:.2f} Mbps，成片码率下限 4 Mbps')
                    run(rewrite(command,codec,preset))
                    phase='validate'
                    metadata=validate();check_rate(metadata)
                    log(f'硬件编码已完成并校验：{LABELS[codec]}，实测 {metadata["bit_rate"]/1e6:.2f} Mbps')
                    return metadata
                except ProcessingCancelled:
                    raise
                except Exception as error:
                    # Once a real output misses bitrate/quality checks, the short probe
                    # is not representative; don't repeat the same doomed hardware run
                    # for every episode or deliverable during this app session.
                    _DISABLED[identity(command[0]),codec]=str(error)[-1500:]
                    log(f'{LABELS[codec]} 编码或校验失败，自动回退CPU：{error}')
        finally:
            _SLOT.release()
    if should_stop():raise ProcessingCancelled()
    log('编码器：CPU H.264（libx264）')
    run(command)
    metadata=validate();check_rate(metadata)
    return metadata
