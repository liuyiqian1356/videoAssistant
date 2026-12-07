import tkinter as tk
import time
import unittest
from unittest.mock import patch
from app.ui.activation_dialog import ActivationView,fit_activation_window

class ActivationViewTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.geometry('590x620');self.root.withdraw()
        with patch('app.ui.activation_dialog.hwid.get_machine_id',return_value='a'*32):
            self.view=ActivationView(self.root,reason='授权已到期')
        self.root.update_idletasks()
    def tearDown(self):
        if not self.view.closed:self.view.close()
    def wait_result(self):
        deadline=time.monotonic()+2
        while time.monotonic()<deadline and not self.view.closed and self.view.busy:
            self.root.update();time.sleep(.01)
    def test_empty_input_and_copy_feedback(self):
        with patch('app.ui.activation_dialog.gate.activate') as activate:
            self.view.activate();activate.assert_not_called()
        self.assertIn('请输入',self.view.status.get())
        self.view.copy_machine();self.assertEqual(self.root.clipboard_get(),'a'*32)
        self.assertIn('已复制',self.view.status.get())
    def test_failure_restores_button_and_input(self):
        self.view.card.set('test-card')
        with patch('app.ui.activation_dialog.gate.activate',return_value=(False,'卡密无效，请检查后重试')) as activate:
            self.view.activate();self.view.activate();self.wait_result()
            activate.assert_called_once_with('test-card')
        self.assertFalse(self.view.busy)
        self.assertEqual(str(self.view.card_entry.cget('state')),'normal')
        self.assertIn('无效',self.view.status.get())
    def test_success_closes_and_reports_activation(self):
        completed=[];self.view.on_success=lambda:completed.append(True)
        self.view.card.set('test-card')
        with patch('app.ui.activation_dialog.gate.activate',return_value=(True,'成功')):
            self.view.activate();self.wait_result()
        self.assertTrue(self.view.closed);self.assertEqual(completed,[True])

    def test_expired_footer_and_button_are_fully_visible(self):
        fit_activation_window(self.root);self.root.deiconify();self.root.update()
        self.assertEqual(self.view.title_label.cget('text'),'重新激活')
        self.assertGreaterEqual(self.view.footer.winfo_height(),self.view.footer.winfo_reqheight())
        self.assertLessEqual(self.view.footer.winfo_y()+self.view.footer.winfo_height(),self.view.winfo_height())
        self.assertGreaterEqual(self.view.activate_button.winfo_height(),self.view.activate_button.winfo_reqheight())

    def test_first_activation_uses_first_use_title_and_complete_footer(self):
        self.view.destroy()
        with patch('app.ui.activation_dialog.hwid.get_machine_id',return_value='a'*32):
            self.view=ActivationView(self.root)
        fit_activation_window(self.root);self.root.deiconify();self.root.update()
        self.assertEqual(self.view.title_label.cget('text'),'激活视频助手')
        self.assertGreaterEqual(self.view.footer.winfo_height(),self.view.footer.winfo_reqheight())
        self.assertLessEqual(self.view.footer.winfo_y()+self.view.footer.winfo_height(),self.view.winfo_height())
