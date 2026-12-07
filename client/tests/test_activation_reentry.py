import unittest
from unittest.mock import Mock,patch
from app import main
from app.license import gate

class ActivationReentryTests(unittest.TestCase):
    def test_expired_prompt_opens_activation_and_success_allows_main_window(self):
        order=Mock()
        with patch.object(gate,'check_on_startup',return_value=gate.LicenseState(gate.LOCKED_OUT,'expired')),patch.object(main.messagebox,'showerror') as notice,patch.object(main,'run_activation_flow',return_value=True) as activation:
            order.attach_mock(notice,'notice');order.attach_mock(activation,'activation')
            self.assertTrue(main.ensure_licensed())
            self.assertEqual([c[0] for c in order.mock_calls],['notice','activation'])
            activation.assert_called_once_with(reason='授权已到期')

    def test_expired_cancel_does_not_allow_main_window(self):
        with patch.object(gate,'check_on_startup',return_value=gate.LicenseState(gate.LOCKED_OUT,'expired')),patch.object(main.messagebox,'showerror'),patch.object(main,'run_activation_flow',return_value=False):
            self.assertFalse(main.ensure_licensed())

    def test_revoked_also_requires_successful_new_activation(self):
        with patch.object(gate,'check_on_startup',return_value=gate.LicenseState(gate.LOCKED_OUT,'revoked')),patch.object(main.messagebox,'showerror'),patch.object(main,'run_activation_flow',return_value=True) as activation:
            self.assertTrue(main.ensure_licensed());activation.assert_called_once_with(reason='授权已被吊销')

    def test_valid_license_skips_activation(self):
        with patch.object(gate,'check_on_startup',return_value=gate.LicenseState(gate.OK)),patch.object(main,'run_activation_flow') as activation:
            self.assertTrue(main.ensure_licensed());activation.assert_not_called()
