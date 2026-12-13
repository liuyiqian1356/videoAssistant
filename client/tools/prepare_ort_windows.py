"""Normalize the overlapping ONNX distributions after the final pip install."""
from __future__ import annotations
import argparse
import importlib.metadata as metadata
import json
from pathlib import Path
import subprocess
import sys

VERSION='1.24.4'
DISTRIBUTIONS=('onnxruntime','onnxruntime-gpu','onnxruntime-directml')


def plan(installed):
    return [] if installed=={'onnxruntime-directml':VERSION} else [
        [sys.executable,'-m','pip','uninstall','-y',*DISTRIBUTIONS],
        [sys.executable,'-m','pip','install','--no-deps','--force-reinstall','onnxruntime-directml=='+VERSION]]


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check-only',action='store_true');args=parser.parse_args(argv)
    if sys.platform!='win32':print('ORT Windows normalization: not applicable on this system');return 0
    installed={}
    for name in DISTRIBUTIONS:
        try:installed[name]=metadata.version(name)
        except metadata.PackageNotFoundError:pass
    commands=plan(installed)
    if args.check_only and commands:raise RuntimeError('ONNX发行版冲突或版本不一致：'+json.dumps(installed))
    for command in commands:
        print('Preparing a single Windows ONNX runtime:',command[4] if len(command)>4 else '',flush=True)
        subprocess.run(command,check=True)
    # Fresh interpreter: never verify against a module loaded before pip replaced it.
    code='''import json, pathlib, importlib.metadata as m
import numpy as np
import onnxruntime as ort
import faster_whisper, ctranslate2
from rapidocr import RapidOCR
from faster_whisper.vad import SileroVADModel
assets=pathlib.Path(faster_whisper.__file__).parent/'assets'
vad=sorted(assets.glob('silero_vad*.onnx'))
if not vad:raise RuntimeError('Whisper VAD model missing')
session=ort.InferenceSession(str(vad[0]),providers=['CPUExecutionProvider'])
shape={v.name:v.shape for v in session.get_inputs()}
feeds={}
for name,dims in shape.items():
 if name=='input':feeds[name]=np.zeros((1,576),dtype=np.float32)
 elif name=='state':feeds[name]=np.zeros((2,1,128),dtype=np.float32)
 elif name in ('h','c'):feeds[name]=np.zeros((1,1,128),dtype=np.float32)
 elif name=='sr':feeds[name]=np.array(16000,dtype=np.int64)
 else:raise RuntimeError('Unknown Silero VAD input: '+name)
result=session.run(None,feeds)
if not result or any(not np.isfinite(v).all() for v in result):raise RuntimeError('VAD smoke inference invalid')
providers=ort.get_available_providers()
if 'DmlExecutionProvider' not in providers:raise RuntimeError('DirectML provider is missing')
conflicts=[]
for name in ('onnxruntime','onnxruntime-gpu'):
 try:m.version(name);conflicts.append(name)
 except m.PackageNotFoundError:pass
if conflicts:raise RuntimeError('Overlapping ONNX distributions: '+str(conflicts))
report=dict(distribution='onnxruntime-directml',version=m.version('onnxruntime-directml'),providers=providers,vadInputs=shape,cpuInference='passed',hardwareInference='not_assumed_from_provider_list')
pathlib.Path('build').mkdir(exist_ok=True)
pathlib.Path('build/onnx-runtime-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))
'''
    subprocess.run([sys.executable,'-X','utf8','-c',code],check=True)
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except (OSError,RuntimeError,subprocess.SubprocessError) as error:
        print(f'Windows ONNX runtime preparation failed: {type(error).__name__}: {error}',file=sys.stderr)
        raise SystemExit(1)
