"""Optional source / required packaged Rust worker. Binary media stays binary."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

NAME='videoassistant-media-core'+('.exe' if os.name=='nt' else '')

def executable():
    override=os.environ.get('VIDEOASSISTANT_MEDIA_CORE')
    if override=='off':
        if getattr(sys,'frozen',False):raise RuntimeError('发布包不能禁用 Rust 媒体核心')
        return None
    roots=[Path(getattr(sys,'_MEIPASS',Path(__file__).parent.parent))/'media-core'/NAME,
           Path(__file__).parent.parent/'native/media-core/target/release'/NAME]
    if override:roots.insert(0,Path(override))
    found=next((p.resolve() for p in roots if p.is_file()),None)
    if not found and (override or getattr(sys,'frozen',False)):raise RuntimeError('Rust 媒体核心缺失，请重新安装完整程序')
    return str(found) if found else None


def call(op,**data):
    binary=executable()
    if binary is None:return None
    from .process_utils import _external_popen_raw,hidden_process_options
    request=json.dumps(dict(version=1,op=op,**data),ensure_ascii=False).encode('utf-8')
    process=_external_popen_raw([binary],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,**hidden_process_options())
    try:out,err=process.communicate(request,timeout=60)
    except BaseException:
        process.kill();process.wait();raise
    if process.returncode:raise RuntimeError('Rust 指纹计算失败：'+out.decode('utf-8','replace')[-2000:]+err.decode('utf-8','replace')[-500:])
    result=json.loads(out)
    if result.get('version')!=1 or not result.get('ok'):raise RuntimeError('Rust 媒体协议不兼容')
    return result['value']


class ManagedPopen:
    """Popen-compatible supervisor, preserving actual child pipes and caller logs."""
    def __init__(self,command,**options):
        from .process_utils import _external_popen_raw
        binary=executable()
        if binary is None:raise RuntimeError('Rust worker missing')
        if not isinstance(command,(list,tuple)) or not command:raise ValueError('媒体命令必须是参数列表')
        if options.get('shell') or options.get('executable') or options.get('preexec_fn') or options.get('pass_fds'):
            raise ValueError('Rust 媒体任务不支持 shell 或自定义启动钩子')
        self.args=command;self._folder=tempfile.TemporaryDirectory(prefix='media-core-');self._path=Path(self._folder.name)
        self._closed=False;self.report=None
        job=dict(version=1,command=[os.fsdecode(v) for v in command],cwd=str(Path(options.pop('cwd')).resolve()) if options.get('cwd') is not None else None,
                 cancel=str(self._path/'cancel'),result=str(self._path/'result.json'),parent=os.getpid(),timeout_ms=None)
        timeout=options.pop('media_timeout',None)
        if timeout is not None:
            if timeout<=0:raise ValueError('媒体超时必须大于零')
            job['timeout_ms']=max(1,round(timeout*1000))
        request=self._path/'job.json';request.write_text(json.dumps(job,ensure_ascii=False),encoding='utf-8')
        try:self._process=_external_popen_raw([binary,'--run',str(request)],**options)
        except BaseException:self._folder.cleanup();raise
    def __getattr__(self,name):return getattr(object.__getattribute__(self,'_process'),name)
    @property
    def returncode(self):return self._process.returncode
    def _finish(self):
        if self._closed:return
        try:
            path=self._path/'result.json'
            if path.exists():self.report=json.loads(path.read_text(encoding='utf-8'))
            else:self._kill_owned_group()
        finally:self._closed=True;self._folder.cleanup()
    def _kill_owned_group(self):
        if os.name!='posix':return
        marker=self._path/'result.started'
        if not marker.exists():return
        import psutil,signal
        record=json.loads(marker.read_text(encoding='utf-8'));pgid=record['pid']
        for member in psutil.process_iter(['pid','create_time']):
            try:
                if member.info['create_time']>=record['born']-1 and os.getpgid(member.pid)==pgid:
                    os.killpg(pgid,signal.SIGKILL);break
            except (psutil.Error,ProcessLookupError,PermissionError):pass
    def poll(self):
        code=self._process.poll()
        if code is not None:self._finish()
        return code
    def wait(self,timeout=None):
        code=self._process.wait(timeout);self._finish();return code
    def communicate(self,*args,**kwargs):
        result=self._process.communicate(*args,**kwargs);self._finish();return result
    def terminate(self):
        if self._process.poll() is None:(self._path/'cancel').touch()
    def kill(self):
        if self._process.poll() is None:
            self._kill_owned_group();self._process.kill()
    def __enter__(self):return self
    def __exit__(self,*args):
        if self.poll() is None:self.terminate()
        try:self.wait(timeout=5)
        finally:
            for stream in (self.stdin,self.stdout,self.stderr):
                if stream:stream.close()
    def __del__(self):
        process=self.__dict__.get('_process')
        if process is not None:
            try:
                if process.poll() is None:self.terminate();self.wait(timeout=5)
                else:self._finish()
            except Exception:pass


def popen(command,**options):
    from .process_utils import _external_popen_raw
    if executable() is None:return _external_popen_raw(command,**options)
    return ManagedPopen(command,**options)


def run(command, *, input=None, capture_output=False, timeout=None, check=False, **options):
    """subprocess.run contract, including binary output and tree-wide timeout."""
    if capture_output:
        if 'stdout' in options or 'stderr' in options:raise ValueError('capture_output cannot be combined with stdout/stderr')
        options.update(stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if input is not None:
        if 'stdin' in options:raise ValueError('input cannot be combined with stdin')
        options['stdin']=subprocess.PIPE
    if options.get('text') or options.get('universal_newlines'):
        options.setdefault('encoding','utf-8');options.setdefault('errors','replace')
    if timeout is not None and executable() is not None:options['media_timeout']=timeout
    with popen(command,**options) as process:
        try:stdout,stderr=process.communicate(input,timeout=timeout)
        except BaseException:
            process.kill();process.wait();raise
        result=subprocess.CompletedProcess(command,process.returncode,stdout,stderr)
        if process.returncode==124 and getattr(process,'report',None) and process.report.get('reason')=='timeout':
            raise subprocess.TimeoutExpired(command,timeout,output=stdout,stderr=stderr)
        if check:result.check_returncode()
        return result
