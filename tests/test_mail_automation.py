import unittest
from unittest.mock import Mock, patch

from playwright.sync_api import TimeoutError

import mail_automation as mail


class MailTests(unittest.TestCase):
    def test_extracts_code_preserving_leading_zero_and_ignoring_footer(self):
        self.assertEqual(mail.extract_verification_code(
            "TikTok: your verification code is 012345. Address: 987654"), "012345")

    def test_accepts_repeated_code_in_subject_and_body(self):
        self.assertEqual(mail.extract_verification_code("012345 TikTok\n012345"), "012345")

    def test_rejects_missing_ambiguous_or_longer_numbers(self):
        for text in ("no code", "1234567", "123456 and 654321"):
            with self.subTest(text=text), self.assertRaises(mail.MailVerificationError):
                mail.extract_verification_code(text)

    def test_submits_complete_plain_text_row_and_waits_thirty_seconds(self):
        page = Mock()
        row = " User@Example.com |Pass|token|client|extra "
        result = page.locator.return_value.first
        modal = page.locator.return_value.filter.return_value
        modal.inner_text.return_value = "TikTok verification code: 012345"
        modal.locator.return_value.count.return_value = 0
        with patch.object(mail, "wait_between_form_actions") as pause:
            self.assertEqual(mail.read_mail_code(page, row), "012345")
        page.get_by_role.return_value.fill.assert_called_once_with(row, timeout=30000)
        page.wait_for_timeout.assert_called_once_with(30000)
        self.assertEqual(pause.call_count, 2)
        self.assertEqual(result.locator.return_value.first.click.call_count, 2)

    def test_reads_html_email_from_iframe(self):
        page = Mock()
        modal = page.locator.return_value.filter.return_value
        modal.inner_text.return_value = "TikTok verification"
        modal.locator.return_value.count.return_value = 1
        modal.locator.return_value.content_frame.locator.return_value.inner_text.return_value = "Code: 012345"
        self.assertEqual(mail.read_mail_code(page, "a@example.com|pass|token|client"), "012345")

    def test_smart_reader_pauses_before_and_after_selecting_server_v2(self):
        page = Mock()
        result = page.locator.return_value.first
        items = result.locator.return_value
        items.filter.return_value.count.return_value = 1
        with patch.object(mail, "wait_between_form_actions") as pause, \
                patch.object(mail, "_extract_modal_content", return_value="TikTok code: 012345"):
            self.assertEqual(
                mail.read_mail_code_smart(page, "user@example.com|pass|token", max_attempts=1, wait_ms=0),
                "012345",
            )
        self.assertEqual(pause.call_count, 2)

    def test_smart_reader_ignores_non_tiktok_emails_and_retries(self):
        page = Mock()
        result = page.locator.return_value.first
        items = result.locator.return_value
        items.count.return_value = 1
        items.first.is_visible.return_value = True
        items.filter.return_value.count.side_effect = [0, 1]
        with patch.object(mail, "wait_between_form_actions"), \
                patch.object(mail, "_extract_modal_content", return_value="TikTok code: 654321"):
            code = mail.read_mail_code_smart(page, "user@example.com|pass|token", max_attempts=2, wait_ms=0)
        self.assertEqual(code, "654321")
        items.first.click.assert_not_called()
        items.filter.return_value.first.click.assert_called_once()

    def test_closes_only_mail_tab_before_filling_code_and_clicking_next(self):
        signup = Mock()
        tab = signup.context.new_page.return_value
        tab.is_closed.return_value = False
        events = Mock()
        events.attach_mock(tab.close, "close")
        events.attach_mock(signup.bring_to_front, "return_to_signup")
        events.attach_mock(signup.get_by_placeholder.return_value.fill, "fill")
        events.attach_mock(signup.get_by_role.return_value.click, "next")
        with patch.object(mail, "read_mail_code", return_value="012345"), \
                patch.object(mail, "wait_between_form_actions") as wait:
            mail.complete_email_verification(signup, "whole row")
        self.assertEqual([call[0] for call in events.mock_calls],
                         ["close", "return_to_signup", "fill", "next"])
        signup.get_by_placeholder.return_value.fill.assert_called_once_with("012345", timeout=30000)
        self.assertEqual(wait.call_count, 3)
        self.assertEqual(wait.call_args_list[0].args, (signup, 5, 10))
        self.assertEqual(wait.call_args_list[1].args, (signup, 5, 10))
        signup.close.assert_not_called()

    def test_read_failure_closes_temporary_tab_and_never_submits(self):
        signup = Mock()
        tab = signup.context.new_page.return_value
        tab.is_closed.return_value = False
        with patch.object(mail, "read_mail_code", side_effect=TimeoutError("private-row")):
            with self.assertRaises(mail.MailVerificationError) as caught:
                mail.complete_email_verification(signup, "private-row")
        self.assertNotIn("private-row", str(caught.exception))
        tab.close.assert_called_once()
        signup.bring_to_front.assert_called_once()
        signup.get_by_placeholder.assert_not_called()
        signup.get_by_role.assert_not_called()

    def test_vietnamese_code_placeholder_and_next_button_patterns_match(self):
        for text in ("Enter 6-digit code", "Nhập mã gồm 6 chữ số", "Nhập mã 6 số"):
            self.assertRegex(text, mail.CODE_PLACEHOLDER_PATTERN)
        for label in ("Next", "Tiếp", "Tiếp theo", "Continue"):
            self.assertRegex(label, mail.NEXT_BUTTON_PATTERN)

    def test_code_input_falls_back_to_css_when_placeholder_not_found(self):
        signup = Mock()
        signup.get_by_placeholder.return_value.count.return_value = 0
        fallback_loc = Mock()
        fallback_loc.count.return_value = 1
        fallback_loc.first.is_visible.return_value = True
        signup.locator.return_value = fallback_loc
        found = mail._locate_code_input(signup)
        self.assertIs(found, fallback_loc.first)