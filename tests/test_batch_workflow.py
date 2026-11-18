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

    def test_complete_username_clicks_skip_and_extracts_username(self):
        page = Mock(url="https://www.tiktok.com/signup/create-username")
        state = {"skipped": False}

        def fake_skip(_p):
            state["skipped"] = True
            return True

        with patch.object(automation, "wait_if_verification_modal", return_value=False), \
                patch.object(automation, "dismiss_cookie_banner"), \
                patch.object(automation, "has_authenticated_session", side_effect=lambda _p: state["skipped"]), \
                patch.object(automation, "_try_click_skip_username", side_effect=fake_skip), \
                patch.object(automation, "extract_logged_in_username", return_value="@auto_tt_99"):
            username, ok = automation.complete_username_and_verify(page, "user@example.com", timeout=5)

        self.assertTrue(ok)
        self.assertEqual(username, "@auto_tt_99")

    def test_complete_username_falls_back_to_generated_username_when_no_skip(self):
        page = Mock(url="https://www.tiktok.com/signup/create-username")
        state = {"signed_up": False}

        def fake_fill(_p, _email):
            state["signed_up"] = True
            return "@gen_user_12345"

        with patch.object(automation, "wait_if_verification_modal", return_value=False), \
                patch.object(automation, "dismiss_cookie_banner"), \
                patch.object(automation, "has_authenticated_session", side_effect=lambda _p: state["signed_up"]), \
                patch.object(automation, "_try_click_skip_username", return_value=False), \
                patch.object(automation, "_try_fill_username_and_signup", side_effect=fake_fill), \
                patch.object(automation, "extract_logged_in_username", return_value=""):
            username, ok = automation.complete_username_and_verify(page, "user@example.com", timeout=5)

        self.assertTrue(ok)
        self.assertEqual(username, "@gen_user_12345")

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
            self.assertEqual(app.tracker.get("acc2@example.com")["live_status"], STATUS_REG_FAILED)
            self.assertTrue(app.tracker.excel_path.is_file())


if __name__ == "__main__":
    unittest.main()
