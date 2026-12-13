"""Choose only installed ONNX backends; preserve a checked CPU fallback."""
import sys
import time


def candidates(available, device='auto', system=None):
    if device not in ('auto','cpu'):raise ValueError('字幕计算设备应为自动或CPU')
    system=system or sys.platform
    priority={'win32':['DmlExecutionProvider','CUDAExecutionProvider'],
              'darwin':['CoreMLExecutionProvider']}.get(system,[])
    return ([p for p in priority if p in available] if device=='auto' else [])+['CPUExecutionProvider']


class Inference:
    def __init__(self,path,device='auto',log=lambda _:None,ort=None):
        if ort is None:import onnxruntime as ort
        self.ort=ort;self.path=str(path);self.log=log;self.fallback_reason='';self.samples=0;self.total_seconds=0
        self.provider='CPUExecutionProvider';self.session=None;self.speed_checked=False;self.automatic=(device=='auto');self.speed_note=''
        for provider in candidates(ort.get_available_providers(),device):
            try:
                log('准备字幕修复后端：'+provider+'；首次初始化可能较久')
                session=self._create(provider)
                actual=session.get_providers()
                if provider!='CPUExecutionProvider' and provider not in actual:
                    raise RuntimeError('运行时未加载请求的计算后端')
                self.session=session;self.provider=provider;break
            except Exception as error:
                if provider=='CPUExecutionProvider':raise
                self.fallback_reason=f'{provider} 初始化未完成：{type(error).__name__}：{error}'
                log(self.fallback_reason+'；尝试兼容后端')
        log('字幕修复推理后端：'+self.provider+'；不支持的算子可由CPU执行')

    def _create(self,provider):
        options=self.ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1;options.log_severity_level=3
        if provider=='DmlExecutionProvider':
            options.enable_mem_pattern=False;options.execution_mode=self.ort.ExecutionMode.ORT_SEQUENTIAL
        providers=[provider] if provider=='CPUExecutionProvider' else [provider,'CPUExecutionProvider']
        return self.ort.InferenceSession(self.path,sess_options=options,providers=providers)

    def run(self,outputs,inputs):
        import numpy as np
        began=time.monotonic()
        try:
            result=self.session.run(outputs,inputs)
            if not result or any(not np.isfinite(v).all() for v in result):raise RuntimeError('修复推理返回无效像素')
            if self.automatic and self.provider!='CPUExecutionProvider' and not self.speed_checked:
                self.speed_checked=True
                self.log('正在进行首次字幕加速结果对照与测速；后续帧复用选定后端')
                first_gpu=time.monotonic()-began
                cpu=self._create('CPUExecutionProvider');at=time.monotonic();baseline=cpu.run(outputs,inputs);cpu_seconds=time.monotonic()-at
                if len(result)!=len(baseline) or any(a.shape!=b.shape for a,b in zip(result,baseline)):
                    raise RuntimeError('加速推理输出形状与CPU不符')
                if any(not np.isfinite(v).all() for v in baseline):raise RuntimeError('CPU对照推理返回无效像素')
                if any(float(np.max(np.abs(a-b)))>2 for a,b in zip(result,baseline)):
                    self.fallback_reason='加速结果与CPU差异超过2像素强度，采用CPU结果'
                    self.log(self.fallback_reason);self.session=cpu;self.provider='CPUExecutionProvider';return baseline
                gpu_seconds=first_gpu
                if gpu_seconds>cpu_seconds*1.1:
                    at=time.monotonic();warm=self.session.run(outputs,inputs);gpu_seconds=time.monotonic()-at
                    if any(not np.isfinite(v).all() for v in warm):raise RuntimeError('加速热身推理返回无效像素')
                self.speed_note=f'自动测速：加速推理 {gpu_seconds:.3f}秒，CPU {cpu_seconds:.3f}秒'
                if gpu_seconds>cpu_seconds*1.1:
                    self.log(self.speed_note+'；本机CPU更快，后续采用CPU')
                    self.session=cpu;self.provider='CPUExecutionProvider';return baseline
                self.log(self.speed_note+'；继续采用加速后端')
            return result
        except Exception as error:
            if self.provider=='CPUExecutionProvider':raise
            self.fallback_reason=f'{self.provider} 推理未完成：{type(error).__name__}：{error}'
            self.log(self.fallback_reason+'；本次任务后续改用CPU')
            self.session=self._create('CPUExecutionProvider');self.provider='CPUExecutionProvider'
            result=self.session.run(outputs,inputs)
            if not result or any(not np.isfinite(v).all() for v in result):raise RuntimeError('CPU修复推理返回无效像素')
            return result
        finally:self.samples+=1;self.total_seconds+=time.monotonic()-began

    def diagnostics(self):
        return dict(provider=self.provider,fallback_reason=self.fallback_reason,inferences=self.samples,
                    mean_inference_seconds=round(self.total_seconds/max(1,self.samples),4),speed_note=self.speed_note)
