import unittest
from unittest.mock import Mock,patch
from types import SimpleNamespace
import numpy as np
from app.subtitle_erase.acceleration import Inference,candidates


class AccelerationTests(unittest.TestCase):
    def test_os_selection_and_explicit_cpu(self):
        all=['CoreMLExecutionProvider','DmlExecutionProvider','CUDAExecutionProvider','CPUExecutionProvider']
        self.assertEqual(candidates(all,system='darwin'),['CoreMLExecutionProvider','CPUExecutionProvider'])
        self.assertEqual(candidates(all,system='win32')[0],'DmlExecutionProvider')
        self.assertEqual(candidates(all,'cpu','win32'),['CPUExecutionProvider'])
        self.assertEqual(candidates(all,system='unknown'),['CPUExecutionProvider'])
        with self.assertRaises(ValueError):candidates(all,'invalid')

    def test_directml_options_and_failed_run_cpu_recovery(self):
        gpu=Mock();gpu.get_providers.return_value=['DmlExecutionProvider'];gpu.run.side_effect=RuntimeError('device lost')
        cpu=Mock();cpu.get_providers.return_value=['CPUExecutionProvider'];cpu.run.return_value=[np.zeros((1,3,2,2))]
        ort=Mock();ort.get_available_providers.return_value=['DmlExecutionProvider','CPUExecutionProvider'];ort.SessionOptions=SimpleNamespace;ort.InferenceSession.side_effect=[gpu,cpu];ort.ExecutionMode.ORT_SEQUENTIAL='sequential'
        with patch('app.subtitle_erase.acceleration.sys.platform','win32'):
            model=Inference('fixture','auto',ort=ort);result=model.run(None,{})
        options=ort.InferenceSession.call_args_list[0].kwargs['sess_options']
        self.assertFalse(options.enable_mem_pattern);self.assertEqual(options.execution_mode,'sequential')
        self.assertEqual(model.provider,'CPUExecutionProvider');self.assertIn('device lost',model.diagnostics()['fallback_reason'])
        self.assertEqual(result[0].shape,(1,3,2,2));self.assertEqual(cpu.run.call_count,1)

    def test_init_failure_does_not_stop_cpu_processing(self):
        cpu=Mock();cpu.get_providers.return_value=['CPUExecutionProvider']
        ort=Mock();ort.get_available_providers.return_value=['CoreMLExecutionProvider','CPUExecutionProvider'];ort.SessionOptions=SimpleNamespace;ort.InferenceSession.side_effect=[RuntimeError('unsupported node'),cpu]
        with patch('app.subtitle_erase.acceleration.sys.platform','darwin'):model=Inference('fixture',ort=ort)
        self.assertEqual(model.provider,'CPUExecutionProvider');self.assertIn('unsupported node',model.fallback_reason)

    def test_auto_does_not_choose_slower_accelerator(self):
        gpu=Mock();gpu.get_providers.return_value=['CoreMLExecutionProvider'];gpu.run.return_value=[np.zeros((1,1))]
        cpu=Mock();cpu.get_providers.return_value=['CPUExecutionProvider'];cpu.run.return_value=[np.zeros((1,1))]
        ort=Mock();ort.get_available_providers.return_value=['CoreMLExecutionProvider','CPUExecutionProvider'];ort.SessionOptions=SimpleNamespace;ort.InferenceSession.side_effect=[gpu,cpu]
        with patch('app.subtitle_erase.acceleration.sys.platform','darwin'):
            model=Inference('fixture',ort=ort)
        with patch('app.subtitle_erase.acceleration.time.monotonic',side_effect=[0,2,3,4,5,7,8]):model.run(None,{})
        self.assertEqual(model.provider,'CPUExecutionProvider');self.assertIn('自动测速',model.speed_note)
        self.assertEqual(gpu.run.call_count,2)

    def test_auto_rejects_numerically_wrong_acceleration(self):
        gpu=Mock();gpu.get_providers.return_value=['CoreMLExecutionProvider'];gpu.run.return_value=[np.full((1,1),50)]
        cpu=Mock();cpu.get_providers.return_value=['CPUExecutionProvider'];cpu.run.return_value=[np.zeros((1,1))]
        ort=Mock();ort.get_available_providers.return_value=['CoreMLExecutionProvider','CPUExecutionProvider'];ort.SessionOptions=SimpleNamespace;ort.InferenceSession.side_effect=[gpu,cpu]
        with patch('app.subtitle_erase.acceleration.sys.platform','darwin'):model=Inference('fixture',ort=ort)
        result=model.run(None,{})
        self.assertEqual(model.provider,'CPUExecutionProvider');self.assertEqual(result[0][0,0],0)
        self.assertIn('差异超过',model.fallback_reason)
