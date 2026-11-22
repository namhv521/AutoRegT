from datetime import date
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import Mock, patch

import birthday_automation as automation
from birthday_automation import RegistrationOutcome, SignupCompletionError
from excel_tracker import AccountTracker, LIVE_NEW, STATUS_REG_FAILED
import mail_automation as mail
import profile_manager
from app import App


class BatchWorkflowTests(unittest.TestCase):
    def test_remove_first_registration_line_advances_queue_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / "reg.txt"
            reg.write_text("\nfirst@example.com|p1|tok1\nsecond@example.com|p2|tok2\n", encoding="utf-8")
            self.assertEqual(profile_manager.count_registration_rows(reg), 2)

            remaining = profile_manager.remove_first_registration_line(reg, "first@example.com|p1|tok1")
            self.assertEqual(remaining, 1)
            self.assertEqual(profile_manager.read_first_registration(reg).email, "second@example.com")

            remaining = profile_manager.remove_first_registration_line(reg)
            self.assertEqual(remaining, 0)
            self.assertEqual(profile_manager.count_registration_rows(reg), 0)

    def test_send_code_fast_returns_immediately_on_second_decreasing_tick(self):
        page = Mock()
        button = page.locator.return_value
        button.inner_text.side_effect = ["Send code", "Resend code (60s)", "Resend code (59s)"]
        with patch.object(automation, "wait_if_verification_modal", return_value=False), \
                patch.object(automation, "detect_blocking_form_error", return_value=None):
            ticks = automation.send_code_fast(page, timeout=10)
        self.assertEqual(ticks, (60, 59))

    def test_send_code_fast_waits_then_retries_once_before_checking_countdown(self):
        page = Mock()
        button = page.locator.return_value
        button.inner_text.side_effect = ["Send code", "Resend code (60s)", "Resend code (59s)"]
        events = Mock()
        events.attach_mock(button.click, "click")
        events.attach_mock(page.wait_for_timeout, "wait")
        events.attach_mock(button.inner_text, "timer")

        with patch.object(automation, "wait_if_verification_modal", return_value=False), \
                patch.object(automation, "detect_blocking_form_error", return_value=None), \
                patch.object(automation.random, "randint", return_value=3):
            ticks = automation.send_code_fast(page, timeout=10)

        self.assertEqual(ticks, (60, 59))
        self.assertEqual(button.click.call_count, 2)
        self.assertEqual(
            [call[0] for call in events.mock_calls[:7]],
            ["click", "wait", "timer", "click", "wait", "timer", "wait"],
        )
        self.assertEqual(events.mock_calls[1].args, (2000,))
        self.assertEqual(events.mock_calls[4].args, (3000,))

    def test_send_code_fast_waits_for_slow_countdown_when_button_is_disabled(self):
        """If TikTok disables the button while sending (slow proxy), keep polling for countdown instead of timing out."""
        page = Mock()
        button = page.locator.return_value
        # Enabled before first click, then disabled while loading & counting down.
        button.is_enabled.side_effect = [True, False, False, False, False]
        button.inner_text.side_effect = ["Send code", "Send code", "Resend code (60s)", "Resend code (59s)"]

        with patch.object(automation, "wait_if_verification_modal", return_value=False), \
                patch.object(automation, "detect_blocking_form_error", return_value=None):
            ticks = automation.send_code_fast(page, timeout=10)

        self.assertEqual(ticks, (60, 59))
        self.assertEqual(button.click.call_count, 1)

    def test_generates_username_prefix_with_eight_alphanumeric_characters(self):
        for _ in range(20):
            username = automation.generate_candidate_username("user@example.com")
            self.assertRegex(username, r"^zusername[a-z0-9]{8}$")

    def test_detect_blocking_form_error_recognizes_login_expired(self):
        page = Mock()
        page.evaluate.return_value = "Login expired"
        msg = automation.detect_blocking_form_error(page)
        self.assertIsNotNone(msg)
        self.assertIn("Login expired", msg)

    def test_browse_feed_waits_then_scrolls_random_number_of_times(self):
        page = Mock()
        progress = Mock()

        with patch.object(automation.random, "randint", side_effect=[3, 700, 10, 800, 18, 900, 14]):
            scroll_count = automation.browse_tiktok_feed(page, on_progress=progress)

        self.assertEqual(scroll_count, 3)
        self.assertEqual(page.wait_for_timeout.call_args_list[0].args, (15000,))
        self.assertEqual(page.mouse.wheel.call_count, 3)
        self.assertEqual([call.args for call in page.wait_for_timeout.call_args_list[1:]], [(10000,), (18000,), (14000,)])
        self.assertTrue(any("lướt 3 video" in call.args[0] for call in progress.call_args_list))

    def test_complete_username_fills_generated_username_and_extracts_username(self):
        page = Mock(url="https://www.tiktok.com/signup/create-username")
        progress = Mock()

        with patch.object(automation, "wait_if_verification_modal", return_value=False), \
                patch.object(automation, "dismiss_cookie_banner"), \
                patch.object(automation, "has_authenticated_session", side_effect=[False, True]), \
                patch.object(automation, "_try_fill_username_and_signup", return_value="@zusernameAb12Cd34") as signup, \
                patch.object(automation, "browse_tiktok_feed") as browse, \
                patch.object(automation, "extract_logged_in_username", return_value="@auto_tt_99"):
            username, ok = automation.complete_username_and_verify(page, "user@example.com", on_progress=progress, timeout=5)

        self.assertTrue(ok)
        self.assertEqual(username, "@auto_tt_99")
        signup.assert_called_once()
        self.assertIs(signup.call_args.args[0], page)
        self.assertTrue(callable(signup.call_args.kwargs["on_progress"]))
        browse.assert_called_once()
        self.assertIs(browse.call_args.args[0], page)
        self.assertTrue(callable(browse.call_args.kwargs["on_progress"]))

    def test_complete_username_does_not_skip_create_username_even_when_session_cookie_exists(self):
        page = Mock(url="https://www.tiktok.com/signup/create-username")
        progress = Mock()

        with patch.object(automation, "wait_if_verification_modal", return_value=False), \
                patch.object(automation, "dismiss_cookie_banner"), \
                patch.object(automation, "has_authenticated_session", return_value=True), \
                patch.object(automation, "_try_fill_username_and_signup", return_value="@zusernameabcdef12") as signup, \
                patch.object(automation, "browse_tiktok_feed") as browse, \
                patch.object(automation, "extract_logged_in_username", return_value=""):
            username, ok = automation.complete_username_and_verify(page, "user@example.com", on_progress=progress, timeout=5)

        self.assertTrue(ok)
        self.assertEqual(username, "@zusernameabcdef12")
        signup.assert_called_once()
        browse.assert_called_once()

    def test_complete_username_waits_for_username_box_while_still_on_email_signup_url(self):
        """Even if sessionid cookie is set right after Next on /signup/phone-or-email/email, wait for the username input."""
        page = Mock(url="https://www.tiktok.com/signup/phone-or-email/email")
        progress = Mock()

        with patch.object(automation, "wait_if_verification_modal", return_value=False), \
                patch.object(automation, "dismiss_cookie_banner"), \
                patch.object(automation, "detect_blocking_form_error", return_value=None), \
                patch.object(automation, "has_authenticated_session", return_value=True), \
                patch.object(automation, "_is_on_create_username_page", side_effect=[False, True, False]), \
                patch.object(automation, "_try_fill_username_and_signup", side_effect=[None, "@zusername1234abcd"]) as signup, \
                patch.object(automation, "browse_tiktok_feed") as browse, \
                patch.object(automation, "extract_logged_in_username", return_value="@zusername1234abcd"):
            username, ok = automation.complete_username_and_verify(page, "user@example.com", on_progress=progress, timeout=5)

        self.assertTrue(ok)
        self.assertEqual(username, "@zusername1234abcd")
        self.assertEqual(signup.call_count, 2)
        browse.assert_called_once()

    def test_smart_mail_reader_retries_and_prefers_tiktok_message(self):
        mail_page = Mock()
        result_box = mail_page.locator.return_value.first
        items = result_box.locator.return_value
        tiktok_filtered = items.filter.return_value
        tiktok_filtered.count.return_value = 1

        # Attempt 1 fails with no clear code, Attempt 2 returns valid 6-digit code
        with patch.object(
            mail,
            "_extract_modal_content",
            side_effect=["Welcome to Outlook", "Your TikTok verification code is 654321"],
        ):
            code = mail.read_mail_code_smart(mail_page, "u@example.com|pass|tok", max_attempts=2, wait_ms=10)
        self.assertEqual(code, "654321")
        self.assertEqual(tiktok_filtered.first.click.call_count, 2)

    def test_mail_verification_failure_moves_exact_row_to_root_error_log_and_deletes_profile(self):
        with tempfile.TemporaryDirectory() as folder, patch("app.BASE", Path(folder)):
            base = Path(folder)
            row = "failed@example.com|Pass1|tok1"
            (base / "reg.txt").write_text(row + "\n", encoding="utf-8")
            app = App.__new__(App)
            app.store = profile_manager.ProfileStore(base / "data")
            app.tracker = AccountTracker(app.store.root)
            app.ui_events = queue.Queue()
            app.stop_batch_requested = False

            process = Mock()
            process.poll.return_value = None
            with patch("app.profile_is_active", return_value=False), \
                    patch("profile_manager.profile_is_active", return_value=False), \
                    patch("app.subprocess.Popen", return_value=process), \
                    patch("app.close_profile_chrome"), \
                    patch("app.run_complete_registration", side_effect=mail.MailVerificationError("OTP timeout")):
                app._batch_worker("chrome.exe", batch=False, close_after=False, delay_sec=0, captcha_wait=30)

            self.assertEqual((base / "error.txt").read_text("utf-8"), row + "\n")
            self.assertEqual(profile_manager.count_registration_rows(base / "reg.txt"), 0)
            self.assertEqual(app.store.records, [])

    def test_batch_worker_switches_accounts_profiles_proxies_closes_chrome_and_logs_excel(self):
        with tempfile.TemporaryDirectory() as folder, patch("app.BASE", Path(folder)):
            base = Path(folder)
            (base / "reg.txt").write_text(
                "acc1@example.com|Pass1|tok1\nacc2@example.com|Pass2|tok2\n",
                encoding="utf-8",
            )
            (base / "proxies.txt").write_text(
                "10.0.0.1:8001\n10.0.0.2:8002\n",
                encoding="utf-8",
            )

            app = App.__new__(App)
            app.store = profile_manager.ProfileStore(base / "data")
            app.tracker = AccountTracker(app.store.root)
            app.ui_events = queue.Queue()
            app.stop_batch_requested = False

            launched_cmds = []
            closed_profiles = []

            def fake_popen(cmd):
                launched_cmds.append(cmd)
                proc = Mock()
                proc.poll.return_value = None
                return proc

            with patch("app.profile_is_active", return_value=False), \
                    patch("app.subprocess.Popen", side_effect=fake_popen), \
                    patch("app.close_profile_chrome", side_effect=lambda prof, process=None: closed_profiles.append(prof)), \
                    patch(
                        "app.run_complete_registration",
                        side_effect=[
                            RegistrationOutcome(birthday=date(1999, 1, 15), username="@acc1_tt", logged_in=True, note="OK"),
                            SignupCompletionError("TikTok giới hạn số lần thử"),
                        ],
                    ):
                app._batch_worker("chrome.exe", batch=True, close_after=True, delay_sec=0, captcha_wait=30)

            # Drain UI events through poll handler mocks
            app.notice = Mock()
            app.tree = Mock()
            app.tree.selection.return_value = ()
            app.tree.get_children.return_value = ()
            app.tree.exists.return_value = False
            app.registration_input = Mock()
            app.registration_status = Mock()
            app.proxy_input = Mock()
            app.proxy_status = Mock()
            app.open_button = Mock()
            app.delete_button = Mock()
            app.proxy_input = Mock()
            app.proxy_status = Mock()
            app.open_button = Mock()
            app.delete_button = Mock()
            app.root = Mock()
            app.poll_ui_events()

            # Verify 2 distinct Chrome profiles & 2 distinct proxies used
            self.assertEqual(len(launched_cmds), 2)
            self.assertNotEqual(launched_cmds[0][1], launched_cmds[1][1])
            self.assertIn("--proxy-server=http://10.0.0.1:8001", launched_cmds[0])
            self.assertIn("--proxy-server=http://10.0.0.2:8002", launched_cmds[1])
            self.assertEqual(len(closed_profiles), 2)

            # Verify reg.txt was emptied and logs/Excel updated
            self.assertEqual(profile_manager.count_registration_rows(base / "reg.txt"), 0)
            self.assertIn("acc1@example.com|Pass1@123|@acc1_tt", (app.store.root / "registered.txt").read_text("utf-8"))
            self.assertIn("acc2@example.com|Pass2|tok2", (app.store.root / "failed.txt").read_text("utf-8"))

            self.assertEqual(app.tracker.get("acc1@example.com")["live_status"], LIVE_NEW)
            self.assertEqual(app.tracker.get("acc1@example.com")["proxy"], "http://10.0.0.1:8001")
            self.assertEqual(app.tracker.get("acc2@example.com")["live_status"], STATUS_REG_FAILED)
            self.assertTrue(app.tracker.excel_path.is_file())

    def _run_with_stages(self, base, reg_row, stages, final_error):
        """Run one account whose fake registration reports ``stages`` then raises ``final_error``."""
        (base / "reg.txt").write_text(reg_row + "\n", encoding="utf-8")
        app = App.__new__(App)
        app.store = profile_manager.ProfileStore(base / "data")
        app.tracker = AccountTracker(app.store.root)
        app.ui_events = queue.Queue()
        app.stop_batch_requested = False
        seen_before_send_code = {}

        def fake_registration(**kwargs):
            for key in stages:
                if key == "send_code":
                    # The reg.txt row must already be in Excel when Send code is pressed.
                    seen_before_send_code.update(app.tracker.get("acc@example.com") or {})
                kwargs["on_stage"](key)
            raise final_error

        process = Mock()
        process.poll.return_value = None
        with patch("app.profile_is_active", return_value=False), \
                patch("profile_manager.profile_is_active", return_value=False), \
                patch("app.subprocess.Popen", return_value=process), \
                patch("app.close_profile_chrome"), \
                patch("app.run_complete_registration", side_effect=fake_registration):
            app._batch_worker("chrome.exe", batch=False, close_after=False, delay_sec=0, captcha_wait=30)
        return app, seen_before_send_code

    def test_reg_row_is_in_excel_before_send_code_and_send_code_failure_is_reusable(self):
        with tempfile.TemporaryDirectory() as folder, patch("app.BASE", Path(folder)):
            base = Path(folder)
            row = "acc@example.com|Pass1|tok1|cid"
            app, before = self._run_with_stages(
                base, row, ["birthday", "credentials", "credentials_done", "send_code"],
                automation.SendCodeError("Nút Send code chưa sẵn sàng"),
            )
            self.assertEqual(before["reg_line"], row)
            self.assertEqual(before["tiktok_password"], "Pass1@123")
            self.assertIn("Đã nhập email + mật khẩu", before["stage"])

            app.notice = Mock()
            app.tree = Mock()
            app.tree.selection.return_value = ()
            app.tree.get_children.return_value = ()
            app.tree.exists.return_value = False
            app.registration_input = Mock()
            app.registration_status = Mock()
            app.proxy_input = Mock()
            app.proxy_status = Mock()
            app.open_button = Mock()
            app.delete_button = Mock()
            app.root = Mock()
            app.poll_ui_events()

            rec = app.tracker.get("acc@example.com")
            self.assertEqual(rec["reg_line"], row)
            self.assertIn("Không bấm được nút Send code", rec["stage"])
            self.assertEqual(rec["reusable"], "Có - dùng lại được")
            self.assertEqual(rec["reg_result"], "Thất bại")
            self.assertEqual(rec["note"], "Nút Send code chưa sẵn sàng")

    def test_otp_typed_but_next_not_clicked_is_reported_and_keeps_profile(self):
        with tempfile.TemporaryDirectory() as folder, patch("app.BASE", Path(folder)):
            base = Path(folder)
            row = "acc@example.com|Pass1|tok1|cid"
            app, _ = self._run_with_stages(
                base, row,
                ["birthday", "credentials", "credentials_done", "send_code", "send_code_clicked",
                 "read_mail", "enter_code", "click_next"],
                mail.MailVerificationError("Không hoàn tất bước bấm Next."),
            )
            app.notice = Mock()
            app.tree = Mock()
            app.tree.selection.return_value = ()
            app.tree.get_children.return_value = ()
            app.tree.exists.return_value = False
            app.registration_input = Mock()
            app.registration_status = Mock()
            app.proxy_input = Mock()
            app.proxy_status = Mock()
            app.open_button = Mock()
            app.delete_button = Mock()
            app.root = Mock()
            app.poll_ui_events()

            rec = app.tracker.get("acc@example.com")
            self.assertIn("chưa bấm được nút Next", rec["stage"])
            self.assertEqual((base / "data" / "failed.txt").read_text("utf-8"), row + "\n")
            self.assertFalse((base / "error.txt").exists())

    def test_otp_mail_failure_keeps_excel_row_with_reason(self):
        with tempfile.TemporaryDirectory() as folder, patch("app.BASE", Path(folder)):
            base = Path(folder)
            row = "acc@example.com|Pass1|tok1|cid"
            app, _ = self._run_with_stages(
                base, row,
                ["birthday", "credentials", "credentials_done", "send_code", "send_code_clicked", "read_mail"],
                mail.MailVerificationError("OTP timeout"),
            )
            rec = app.tracker.get("acc@example.com")
            self.assertIn("Không lấy được mã OTP từ mail", rec["stage"])
            self.assertEqual(rec["reusable"], "Không - bỏ email này")
            self.assertEqual(rec["reg_line"], row)


if __name__ == "__main__":
    unittest.main()
