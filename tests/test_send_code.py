import unittest
from unittest.mock import Mock, patch

import birthday_automation as automation


class SendCodeTests(unittest.TestCase):
    def run_countdown(self, texts, timeout=10):
        page = Mock()
        button = page.locator.return_value
        button.inner_text.side_effect = texts
        progress = Mock()
        with patch.object(automation.time, 'monotonic', side_effect=range(100)):
            result = automation.send_code_and_check_countdown(page, progress, timeout=timeout)
        return page, button, progress, result

    def test_clicks_exact_button_once_and_observes_decrease_to_one(self):
        page, button, progress, result = self.run_countdown(
            ['Send code', 'Resend code (60s)', 'Resend code (60s)', 'Resend code (59s)', 'Resend code (1s)'])
        page.locator.assert_called_once_with('button[data-e2e="send-code-button"]')
        button.click.assert_called_once()
        self.assertEqual(result, (60, 59, 1))
        self.assertTrue(any('59s' in call.args[0] for call in progress.call_args_list))

    def test_countdown_can_be_observed_after_sixty_has_already_passed(self):
        self.assertEqual(self.run_countdown(['59s', '58s', '1s'])[3], (59, 58, 1))

    def test_static_one_is_not_proof_of_countdown(self):
        with self.assertRaises(automation.SendCodeError):
            self.run_countdown(['1s'] * 20, timeout=4)

    def test_no_countdown_reports_failure_without_clicking_again(self):
        with self.assertRaises(automation.SendCodeError):
            self.run_countdown(['Send code'] * 20, timeout=4)

    def test_increasing_timer_is_not_accepted(self):
        with self.assertRaises(automation.SendCodeError):
            self.run_countdown(['59s', '60s', '1s'])