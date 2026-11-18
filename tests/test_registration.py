from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import birthday_automation as automation
import profile_manager
from app import App


class RegistrationTests(unittest.TestCase):
    def test_delete_selected_requires_confirmation_and_refreshes_email_list(self):
        app = App.__new__(App)
        app.root = Mock()
        record = {"id": "a" * 32, "email": "selected@example.com", "status": "Chưa xử lý"}
        app.tree = Mock()
        app.tree.selection.return_value = (record["id"],)
        app.store = Mock()
        app.store.records = [record]
        app.store.profile_path.return_value = Path("profile")
        app.notice = Mock()
        with patch("app.messagebox.askyesno", return_value=True) as confirm, \
                patch("app.profile_is_active", return_value=False), \
                patch.object(app, "refresh") as refresh:
            app.delete_selected()
        confirm.assert_called_once()
        app.store.delete_account.assert_called_once_with(record["id"])
        refresh.assert_called_once()

    def test_delete_selected_refuses_profile_still_used_by_chrome(self):
        app = App.__new__(App)
        app.root = Mock()
        record = {"id": "a" * 32, "email": "selected@example.com", "status": "Chưa xử lý"}
        app.tree = Mock()
        app.tree.selection.return_value = (record["id"],)
        app.store = Mock()
        app.store.records = [record]
        app.store.profile_path.return_value = Path("profile")
        app.notice = Mock()
        with patch("app.messagebox.askyesno", return_value=True), \
                patch("app.profile_is_active", return_value=True), \
                patch("app.messagebox.showerror") as showerror:
            app.delete_selected()
        app.store.delete_account.assert_not_called()
        showerror.assert_called_once()

    def test_manual_worker_passes_selected_email_and_progress_to_automation(self):
        app = App.__new__(App)
        import queue
        app.birthday_results = queue.Queue()
        with patch('app.fill_profile_birthday', return_value=date(1995, 2, 10)) as fill:
            app.fill_birthday(Path('profile'), 'selected@example.com')
        self.assertEqual(fill.call_args.args, (Path('profile'), 'selected@example.com', None))
        self.assertTrue(callable(fill.call_args.kwargs['on_progress']))

    def test_cancel_delete_does_not_touch_profile(self):
        app = App.__new__(App)
        app.root = Mock()
        app.store = Mock()
        with patch.object(app, 'selected', return_value={'id': 'a' * 32, 'email': 'a@example.com'}), \
                patch('app.messagebox.askyesno', return_value=False):
            app.delete_selected()
        app.store.delete_account.assert_not_called()

    def test_open_chrome_replaces_stale_endpoint_and_starts_worker(self):
        with tempfile.TemporaryDirectory() as folder, patch('app.BASE', Path(folder)):
            app = App.__new__(App)
            app.root = Mock()
            app.store = profile_manager.ProfileStore(Path(folder) / 'data')
            app.store.import_text('selected@example.com')
            record = app.store.records[0]
            profile = app.store.profile_path(record['id'])
            profile.mkdir(parents=True)
            (profile / 'DevToolsActivePort').write_text('12345\n/devtools/browser/stale\n')
            app.open_button = Mock()
            app.delete_button = Mock()
            app.notice = Mock()
            with patch.object(app, 'selected', return_value=record), \
                    patch('app.find_chrome', return_value=Path('chrome.exe')), \
                    patch('app.profile_is_active', return_value=False), \
                    patch('app.subprocess.Popen') as launch, patch('app.threading.Thread') as thread:
                app.open_profile()
            self.assertFalse((profile / 'DevToolsActivePort').exists())
            launch.assert_called_once()
            self.assertIn('--remote-debugging-port=0', launch.call_args.args[0])
            self.assertEqual(thread.call_args.kwargs['args'],
                             (profile, record['email'], None, None))
            thread.return_value.start.assert_called_once()
            self.assertTrue(app.automation_running)

    def test_failure_result_restores_buttons_and_displays_error_on_ui_thread(self):
        import queue
        app = App.__new__(App)
        app.root = Mock()
        app.birthday_results = queue.Queue()
        app.birthday_results.put(('Không kết nối được Chrome.', True))
        app.notice = Mock()
        app.open_button = Mock()
        app.delete_button = Mock()
        app.automation_running = True
        with patch('app.messagebox.showerror') as showerror:
            app.poll_birthday_results()
        showerror.assert_called_once()
        app.open_button.configure.assert_called_once_with(state='normal')
        app.delete_button.configure.assert_called_once_with(state='normal')
        self.assertFalse(app.automation_running)

    def test_save_registration_file_writes_valid_rows_to_reg_txt(self):
        app = App.__new__(App)
        app.root = Mock()
        app.registration_input = Mock()
        app.registration_input.get.return_value = "first@example.com|Secret9|token|client\nsecond@example.com|Other9|more"
        app.registration_status = Mock()
        with tempfile.TemporaryDirectory() as folder, \
                patch("app.BASE", Path(folder)), \
                patch("app.messagebox.showerror") as showerror:
            path = Path(folder) / "reg.txt"
            path.write_text("old@example.com|OldSecret", encoding="utf-8")

            app.save_registration_file()

            self.assertEqual(path.read_text(encoding="utf-8"), app.registration_input.get.return_value + "\n")
            app.registration_status.set.assert_called_once_with("Đã lưu 2 dòng tài khoản vào reg.txt.")
            app.root.after.assert_called_once()
            showerror.assert_not_called()

    def test_invalid_registration_input_preserves_existing_reg_file(self):
        app = App.__new__(App)
        app.root = Mock()
        app.registration_input = Mock()
        app.registration_input.get.return_value = "bad@example.com|"
        app.registration_status = Mock()
        with tempfile.TemporaryDirectory() as folder, \
                patch("app.BASE", Path(folder)), \
                patch("app.messagebox.showerror") as showerror:
            path = Path(folder) / "reg.txt"
            path.write_text("old@example.com|OldSecret", encoding="utf-8")

            app.save_registration_file()

            self.assertEqual(path.read_text(encoding="utf-8"), "old@example.com|OldSecret")
            self.assertNotIn("Secret", str(showerror.call_args))
            self.assertIn("email|mật khẩu|...", showerror.call_args.args[1])
            app.registration_status.set.assert_not_called()

    def test_invalid_later_registration_row_does_not_overwrite_file(self):
        app = App.__new__(App)
        app.root = Mock()
        app.registration_input = Mock()
        app.registration_input.get.return_value = "first@example.com|Valid9\nbad|PrivateSecret"
        app.registration_status = Mock()
        with tempfile.TemporaryDirectory() as folder, \
                patch("app.BASE", Path(folder)), \
                patch("app.messagebox.showerror") as showerror:
            path = Path(folder) / "reg.txt"
            path.write_text("old@example.com|OldSecret", encoding="utf-8")

            app.save_registration_file()

            self.assertEqual(path.read_text(encoding="utf-8"), "old@example.com|OldSecret")
            self.assertNotIn("PrivateSecret", str(showerror.call_args))
            self.assertIn("Dòng 2", showerror.call_args.args[1])

    def test_load_registration_file_populates_dedicated_editor(self):
        app = App.__new__(App)
        app.root = Mock()
        app.registration_input = Mock()
        app.registration_status = Mock()
        with tempfile.TemporaryDirectory() as folder, patch("app.BASE", Path(folder)):
            row = "first@example.com|Secret9|token|client\n"
            (Path(folder) / "reg.txt").write_text(row, encoding="utf-8")

            app.load_registration_file()

            app.registration_input.delete.assert_called_once_with("1.0", "end")
            app.registration_input.insert.assert_called_once_with("1.0", row)
            app.registration_status.set.assert_called_once()

    def test_first_nonempty_line_only_ignores_extra_fields_and_preserves_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "reg.txt"
            content = "\ufeff\n First@Example.com |AbcCase9|ignored-token|other@example.com\nsecond@example.com|other\n"
            path.write_text(content, encoding="utf-8")
            account = profile_manager.read_first_registration(path)
            self.assertEqual(account.email, "first@example.com")
            self.assertEqual(account.password, "AbcCase9")
            self.assertEqual(account.raw_line, content.splitlines()[1])
            self.assertNotIn("AbcCase9", repr(account))
            self.assertNotIn("ignored-token", repr(account))
            self.assertEqual(path.read_text(encoding="utf-8"), content)

    def test_invalid_first_line_is_not_skipped_and_error_does_not_echo_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "reg.txt"
            for line in ("", "bad|private-secret|private-token", "a@example.com|", "a@example.com"):
                with self.subTest(line=line):
                    path.write_text(line + ("\nb@example.com|valid" if line else ""), encoding="utf-8")
                    with self.assertRaises(ValueError) as error:
                        profile_manager.read_first_registration(path)
                    self.assertNotIn("private-secret", str(error.exception))
                    self.assertNotIn("private-token", str(error.exception))
                    if line == "":
                        self.assertIn("chưa có dòng tài khoản", str(error.exception))
                    elif line in ("a@example.com|", "a@example.com"):
                        self.assertIn("email|mật khẩu|...", str(error.exception))

    def test_registration_text_validates_every_nonblank_row(self):
        text = "first@example.com|Secret9|token\n\nsecond@example.com|Other9|more"
        self.assertEqual(profile_manager.validate_registration_text(text), 2)
        with self.assertRaisesRegex(ValueError, "Dòng 3"):
            profile_manager.validate_registration_text("first@example.com|Secret9\n\nbad|PrivateSecret")

    def test_registration_uses_only_email_and_password_from_plain_text_row(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "reg.txt"
            row = " User@Example.com |OriginalPass|refresh-token|client-id|other-data "
            path.write_text(row + "\n", encoding="utf-8")

            account = profile_manager.read_first_registration(path)

            self.assertEqual(account.email, "user@example.com")
            self.assertEqual(account.password, "OriginalPass")
            self.assertEqual(account.raw_line, row)
            self.assertNotIn("refresh-token", account.password)

    def test_scrolls_and_fills_email_and_appends_password_suffix(self):
        page = Mock()
        automation.fill_registration_fields(page, "first@example.com", "AbcCase9")
        email, password = [call.args[0] for call in page.locator.call_args_list]
        self.assertEqual(email, 'input[name="email"]')
        self.assertEqual(password, 'input[type="password"]')
        self.assertEqual([call.args[0] for call in page.locator.return_value.fill.call_args_list],
                         ["first@example.com", "AbcCase9@123"])
        self.assertEqual(page.locator.return_value.scroll_into_view_if_needed.call_count, 2)

    def test_profile_fills_credentials_after_birthday(self):
        page = Mock()
        birthday = date(1995, 2, 10)
        with patch('playwright.sync_api.sync_playwright'), \
                patch.object(automation, 'connect_profile'), \
                patch.object(automation, 'signup_page', return_value=page), \
                patch.object(automation, 'select_birthday', return_value=birthday) as select, \
                patch.object(automation, 'fill_registration_fields') as fill, \
                patch.object(automation, 'send_code_and_check_countdown') as send:
            events = Mock()
            events.attach_mock(select, 'birthday')
            events.attach_mock(fill, 'fields')
            events.attach_mock(send, 'send')
            self.assertEqual(automation.fill_profile_birthday(Path('profile'), "a@example.com", "Secret9"), birthday)
            self.assertEqual([call[0] for call in events.mock_calls], ['birthday', 'fields', 'send'])
            fill.assert_called_once_with(page, "a@example.com", "Secret9")

    def test_worker_error_never_displays_password_or_playwright_call_log(self):
        app = App.__new__(App)
        import queue
        app.birthday_results = queue.Queue()
        with patch('app.fill_profile_birthday', side_effect=RuntimeError('fill("PrivatePassword@123")')):
            app.fill_birthday(Path('profile'), "a@example.com", "PrivatePassword")
        messages = []
        while not app.birthday_results.empty():
            messages.append(app.birthday_results.get_nowait())
        message = str(messages)
        self.assertNotIn("PrivatePassword", message)
        self.assertIn("a@example.com", message)

    def test_verification_is_appended_after_existing_send_code_logic(self):
        row = "a@example.com|Secret9|token|client"
        with patch('playwright.sync_api.sync_playwright'), \
                patch.object(automation, 'connect_profile'), \
                patch.object(automation, 'signup_page') as page, \
                patch.object(automation, 'select_birthday'), \
                patch.object(automation, 'fill_registration_fields') as fill, \
                patch.object(automation, 'send_code_and_check_countdown') as send, \
                patch('mail_automation.complete_email_verification') as verify:
            events = Mock()
            for name, method in (("fields", fill), ("send", send), ("verify", verify)):
                events.attach_mock(method, name)
            automation.fill_profile_birthday(Path('profile'), "a@example.com", "Secret9",
                                             registration_line=row)
            self.assertEqual([call[0] for call in events.mock_calls], ['fields', 'send', 'verify'])
            verify.assert_called_once_with(page.return_value, row, None)