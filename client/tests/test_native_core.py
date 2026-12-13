"""Real Rust worker parity, binary pipes, deadlines and process-tree ownership."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import psutil
from app import native_core as core
from app.video_merge import _match_tail_reference


@unittest.skipUnless(core.executable(),'build the Rust media core first')
class NativeCoreTests(unittest.TestCase):
    def test_protocol_rejects_malformed_hash_and_version(self):
        self.assertEqual(core.call('ping')['engine'],'rust')
        with self.assertRaisesRegex(RuntimeError,'invalid u64'):core.call('overlap',a=['-1'],b=['0'],min=1,max=4)
        p=subprocess.run([core.executable()],input=b'{"version":9,"op":"ping"}',capture_output=True)
        self.assertNotEqual(p.returncode,0)
        self.assertIn('unsupported protocol',p.stdout.decode())
    def test_pairs_preserve_reference_threshold_and_integer_precision(self):
        from app.dedup.scanner import Fingerprint,compare
        rng=random.Random(41)
        for samples in (1,5,8,40):
            items=[Fingerprint(str(i),100+rng.random()*8,tuple(rng.getrandbits(64) for _ in range(samples))) for i in range(40)]
            # Similar and exact fingerprints, including u64::MAX (never pass JSON floats).
            items.extend([Fingerprint('exact',items[0].duration,items[0].hashes),Fingerprint('near',items[1].duration,tuple(h^7 for h in items[1].hashes)),Fingerprint('max',103,(2**64-1,)*samples)])
            for distance in (0,3,8,31.125,32.005,64):
                result=core.call('pairs',items=[dict(duration=v.duration,hashes=[str(h) for h in v.hashes]) for v in items],distance=distance,ratio=.05)
                actual={(r['i'],r['j']) for r in result if compare(items[r['i']],items[r['j']])['mean_phash_distance']<=distance}
                expected={(i,j) for i,a in enumerate(items) for j,b in enumerate(items) if j>i and abs(a.duration-b.duration)/max(a.duration,b.duration)<=.05 and compare(a,b)['mean_phash_distance']<=distance}
                self.assertEqual(actual,expected)
    def test_overlap_speed_ties_noise_and_no_match_preserve_exact_trim(self):
        rng=random.Random(72)
        for iteration in range(220):
            base=[rng.getrandbits(64) for _ in range(32)]
            if iteration%5==0:base=[0]*32
            rate=rng.randrange(4,26)/10
            a=[rng.getrandbits(64) for _ in range(rng.randrange(0,12))]+[base[min(31,round(i*rate))]^(rng.getrandbits(64) if iteration%7==0 else rng.randrange(8)) for i in range(rng.randrange(0,32))]
            maximum=rng.randrange(6,33);window=8
            expected=_match_tail_reference(a,base,6,maximum,window)
            match=core.call('overlap',a=[str(h) for h in a],b=[str(h) for h in base],min=6,max=maximum)
            actual=round(window-match['start']/4,3) if match is not None else 0.0
            self.assertEqual(actual,expected,(iteration,rate))
    def test_binary_pipes_unicode_errors_and_timeout(self):
        data=bytes(range(256))*16384
        with core.ManagedPopen([sys.executable,'-c','import sys;sys.stdout.buffer.write(sys.stdin.buffer.read());sys.stderr.buffer.write("中文错误".encode());sys.exit(7)'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
            out,err=p.communicate(data,timeout=10)
            self.assertEqual(out,data);self.assertEqual(err.decode(),'中文错误');self.assertEqual(p.returncode,7)
            self.assertEqual(p.report['code'],7)
        with core.ManagedPopen([sys.executable,'-c','import time;time.sleep(60)'],media_timeout=.2,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
            _,err=p.communicate(timeout=4);self.assertEqual(p.report['reason'],'timeout');self.assertEqual(p.returncode,124)
            self.assertIn(b'timeout',err)
    def wait_file(self,path):
        deadline=time.monotonic()+6
        while time.monotonic()<deadline:
            if path.exists():return
            time.sleep(.02)
        self.fail('child did not start')
    def dead(self,pid):
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            try:
                if not psutil.Process(pid).is_running() or psutil.Process(pid).status()==psutil.STATUS_ZOMBIE:return
            except psutil.NoSuchProcess:return
            time.sleep(.03)
        self.fail(f'process tree leaked PID {pid}')
    def script(self,root):
        path=root/'子任务.py'
        path.write_text('import subprocess,sys,time,os\nfrom pathlib import Path\np=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"])\nPath(sys.argv[1]).write_text(str(p.pid))\ntime.sleep(60)\n',encoding='utf-8')
        return path
    def test_cancel_and_force_killed_supervisor_reap_grandchildren(self):
        for force in (False,True):
            with tempfile.TemporaryDirectory() as d:
                root=Path(d);pidfile=root/'child.pid';script=self.script(root)
                with core.ManagedPopen([sys.executable,str(script),str(pidfile)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as p:
                    self.wait_file(pidfile);pid=int(pidfile.read_text())
                    if force:p._process.kill()
                    else:p.terminate()
                    p.wait(timeout=5);self.dead(pid)
                    if not force:self.assertEqual(p.report['reason'],'cancelled')
    def test_owner_crash_and_successful_parent_exit_leave_no_descendants(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);pidfile=root/'child.pid';script=self.script(root)
            owner=root/'owner.py';owner.write_text('import sys,time\nsys.path.insert(0,sys.argv[1])\nfrom app.native_core import ManagedPopen\np=ManagedPopen([sys.executable,sys.argv[2],sys.argv[3]])\ntime.sleep(60)\n',encoding='utf-8')
            p=subprocess.Popen([sys.executable,str(owner),str(Path(__file__).resolve().parents[1]),str(script),str(pidfile)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:self.wait_file(pidfile);pid=int(pidfile.read_text());p.kill();p.wait(timeout=5);self.dead(pid)
            finally:
                if p.poll() is None:p.kill();p.wait()
            pidfile.unlink()
            command=[sys.executable,'-c','import subprocess,sys; from pathlib import Path; p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"]);Path(sys.argv[1]).write_text(str(p.pid))',str(pidfile)]
            with core.ManagedPopen(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as p:p.wait(timeout=5)
            self.dead(int(pidfile.read_text()))

    def test_managed_run_preserves_contract_timeout_and_missing_program(self):
        result=core.run([sys.executable,'-X','utf8','-c','print("中文")'],capture_output=True,text=True,check=True)
        self.assertEqual(result.stdout.strip(),'中文')
        with self.assertRaises(subprocess.TimeoutExpired):core.run([sys.executable,'-c','import time;time.sleep(60)'],timeout=.1,capture_output=True)
        with self.assertRaises(subprocess.CalledProcessError) as error:core.run(['nonexistent-media-program-9384'],capture_output=True,check=True)
        self.assertIn(b'spawn',error.exception.stderr)
