"""Explicit backend identity. OS support never implies a proprietary engine is loaded."""
import platform
import struct
import sys

STRATEGIES={'fixed':'固定参数','adaptive':'自适应分段（试用）'}


def describe(strategy='fixed',*,system=None,machine=None):
    if strategy=='r50':raise ValueError('当前版本未集成R50原生后端，不能仅因运行在Windows就启用它')
    if strategy not in STRATEGIES:raise ValueError('未知去重策略：'+str(strategy))
    system=system or sys.platform
    return dict(engine='ffmpeg',engineLabel='FFmpeg统一处理',strategy=strategy,strategyLabel=STRATEGIES[strategy],
                system=system,systemLabel={'win32':'Windows','darwin':'macOS','linux':'Linux'}.get(system,system),
                machine=machine or platform.machine(),processBits=struct.calcsize('P')*8,
                nativeR50=False,nativeR50Status='not_integrated')


def hardware_candidates(system=None):
    system=system or sys.platform
    if system=='darwin':return ('h264_videotoolbox',)
    if system=='win32':return ('h264_nvenc','h264_qsv','h264_amf')
    if system.startswith('linux'):return ('h264_nvenc','h264_qsv')
    return ()
