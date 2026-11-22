from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import birthday_automation as automation


class BirthdayTests(unittest.TestCase):
    def test_waits_random_two_to_five_seconds_between_form_actions(self):
        page = Mock()
        with patch.object(automation.random, "randint", return_value=4) as randint:
            delay_seconds = automation.wait_between_form_actions(page)

        self.assertEqual(delay_seconds, 4)
        randint.assert_called_once_with(2, 5)
        page.wait_for_timeout.assert_called_once_with(4000)

    def test_random_birthday_includes_both_ends_of_each_range(self):
        for values, expected in (((1, 1, 1990), date(1990, 1, 1)),
                                 ((3, 20, 2005), date(2005, 3, 20))):
            with self.subTest(values=values):
                with patch.object(automation.random, "randint", side_effect=values) as randint:
                    self.assertEqual(automation.random_birthday(), expected)
                self.assertEqual(randint.call_args_list,
                                 [((1, 3),), ((1, 20),), ((1990, 2005),)])

    def test_selects_month_day_year_in_order_and_checks_selection(self):
        page = Mock()
        boxes = page.locator.return_value
        month, day, year = Mock(), Mock(), Mock()
        boxes.nth.side_effect = [month, day, year]
        events = []
        for label, box in (("month", month), ("day", day), ("year", year)):
            box.click.side_effect = lambda label=label, **kw: events.append(label)
            box.get_attribute.return_value = "false"
        month.get_by_role.return_value.nth.return_value.get_attribute.return_value = "true"
        day.get_by_role.return_value.get_attribute.return_value = "true"
        year.get_by_role.return_value.get_attribute.return_value = "true"
        birthday = date(2005, 3, 20)
        with patch.object(automation, "wait_between_form_actions") as wait:
            self.assertEqual(automation.select_birthday(page, birthday), birthday)
        self.assertEqual(events, ["month", "day", "year"])
        self.assertEqual(wait.call_count, 3)
        month.get_by_role.return_value.nth.assert_called_once_with(2)
        day.get_by_role.assert_called_once_with("option", name="20", exact=True, include_hidden=True)
        year.get_by_role.assert_called_once_with("option", name="2005", exact=True, include_hidden=True)

    def test_missing_debug_endpoint_times_out_with_actionable_message(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "Đóng.*Chrome"):
                automation.connect_profile(Mock(), Path(folder), timeout=0)

    def test_connects_to_exact_browser_from_profile_debug_file(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "DevToolsActivePort").write_text("45678\n/devtools/browser/test-id\n")
            playwright = Mock()
            result = automation.connect_profile(playwright, Path(folder), timeout=1)
            self.assertIs(result, playwright.chromium.connect_over_cdp.return_value)
            self.assertEqual(playwright.chromium.connect_over_cdp.call_args.args,
                             ("ws://127.0.0.1:45678/devtools/browser/test-id",))

    def test_reports_waiting_for_chrome_before_connecting(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "DevToolsActivePort").write_text("45678\n/devtools/browser/test-id\n")
            progress = Mock()
            automation.connect_profile(Mock(), Path(folder), on_progress=progress)
            progress.assert_called_once_with("Đang chờ Chrome khởi động và bật kết nối tự động...")

    def test_slow_chrome_handshake_gets_remaining_connection_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "DevToolsActivePort").write_text("45678\n/devtools/browser/test-id\n")
            playwright = Mock()
            with patch.object(automation.time, 'monotonic', side_effect=[100, 101, 101]):
                automation.connect_profile(playwright, Path(folder), timeout=30)
            self.assertEqual(playwright.chromium.connect_over_cdp.call_args.kwargs['timeout'], 29000)

    def test_uses_existing_signup_tab_without_creating_or_navigating_tab(self):
        page = Mock(url=automation.SIGNUP_URL)
        browser = Mock(contexts=[Mock(pages=[page])])
        self.assertIs(automation.signup_page(browser), page)
        browser.contexts[0].new_page.assert_not_called()

    def test_reuses_initial_tab_waits_two_seconds_then_navigates_to_signup_url(self):
        page = Mock(url="chrome://newtab/")
        browser = Mock(contexts=[Mock(pages=[page])])
        events = Mock()
        events.attach_mock(page.bring_to_front, "front")
        events.attach_mock(page.wait_for_timeout, "wait")
        events.attach_mock(page.goto, "goto")

        result = automation.signup_page(browser)

        self.assertIs(result, page)
        browser.contexts[0].new_page.assert_not_called()
        self.assertEqual([c[0] for c in events.mock_calls], ["front", "wait", "goto"])
        page.wait_for_timeout.assert_called_once_with(2000)
        page.goto.assert_called_once_with(automation.SIGNUP_URL, wait_until="domcontentloaded", timeout=45000)

    def test_manual_mode_fills_selected_email_without_password_or_sending_code(self):
        page = Mock()
        with patch('playwright.sync_api.sync_playwright'), \
                patch.object(automation, 'connect_profile'), \
                patch.object(automation, 'signup_page', return_value=page), \
                patch.object(automation, 'select_birthday'), \
                patch.object(automation, 'send_code_and_check_countdown') as send:
            automation.fill_profile_birthday(Path('profile'), 'manual@example.com')
        page.locator.assert_called_once_with('input[name="email"]')
        page.locator.return_value.fill.assert_called_once_with('manual@example.com', timeout=30000)
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()