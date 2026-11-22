import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from profile_manager import ProfileStore, STATUSES, chrome_command, parse_emails, profile_is_active


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ProfileStore(self.root)

    def test_normalize_and_deduplicate(self):
        self.assertEqual(parse_emails(" A@Outlook.com\n\na@outlook.com\nb@gmail.com "),
                         ["a@outlook.com", "b@gmail.com"])
        self.assertEqual(self.store.import_text("a@outlook.com"), 1)
        self.assertEqual(self.store.import_text("A@outlook.com"), 0)

    def test_reject_credentials_without_partial_save(self):
        self.store.import_text("old@outlook.com")
        before = self.store.path.read_bytes()
        for text in ("new@outlook.com\nb@outlook.com|secret", "b@outlook.com:secret",
                     "b@outlook.com secret", "Name <b@outlook.com>", "", "not-email"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.store.import_text(text)
            self.assertEqual(before, self.store.path.read_bytes())

    def test_round_trip_and_separate_profiles(self):
        self.store.import_text("a@outlook.com\nb@outlook.com")
        first, second = self.store.records
        self.store.set_status(first["id"], STATUSES[1])
        restored = ProfileStore(self.root)
        self.assertEqual(restored.records[0]["status"], STATUSES[1])
        self.assertNotEqual(restored.profile_path(first["id"]), restored.profile_path(second["id"]))
        self.assertEqual(set(restored.records[0]), {"id", "email", "status"})

    def test_failed_save_keeps_previous_data(self):
        self.store.import_text("a@outlook.com")
        before = self.store.path.read_bytes()
        with patch("profile_manager.os.replace", side_effect=OSError("disk failure")):
            with self.assertRaises(OSError):
                self.store.import_text("b@outlook.com")
        self.assertEqual(len(self.store.records), 1)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_delete_account_removes_only_its_record_and_profile(self):
        self.store.import_text("first@example.com\nsecond@example.com")
        first, second = self.store.records
        first_profile = self.store.profile_path(first["id"])
        second_profile = self.store.profile_path(second["id"])
        first_profile.mkdir(parents=True)
        second_profile.mkdir(parents=True)
        (first_profile / "profile-data").write_text("first", encoding="utf-8")
        (second_profile / "profile-data").write_text("second", encoding="utf-8")

        self.store.delete_account(first["id"])

        self.assertEqual([record["email"] for record in self.store.records], ["second@example.com"])
        self.assertFalse(first_profile.exists())
        self.assertEqual((second_profile / "profile-data").read_text(encoding="utf-8"), "second")
        self.assertEqual([record["email"] for record in ProfileStore(self.root).records],
                         ["second@example.com"])

    def test_delete_missing_account_does_not_remove_unrelated_profile(self):
        self.store.import_text("second@example.com")
        record = self.store.records[0]
        profile = self.store.profile_path(record["id"])
        profile.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.store.delete_account("../escape")
        self.assertTrue(profile.is_dir())

    def test_delete_account_rolls_profile_back_if_account_save_fails(self):
        self.store.import_text("first@example.com")
        record = self.store.records[0]
        profile = self.store.profile_path(record["id"])
        profile.mkdir(parents=True)
        with patch("profile_manager.os.replace", side_effect=OSError("disk failure")):
            with self.assertRaises(OSError):
                self.store.delete_account(record["id"])
        self.assertTrue(profile.is_dir())
        self.assertEqual(len(self.store.records), 1)

    def test_delete_account_refuses_live_chrome_profile_marker(self):
        self.store.import_text("active@example.com")
        record = self.store.records[0]
        profile = self.store.profile_path(record["id"])
        profile.mkdir(parents=True)
        (profile / "DevToolsActivePort").write_text("9222\n/devtools/browser/id\n", encoding="utf-8")
        with patch("profile_manager.profile_is_active", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "Chrome"):
                self.store.delete_account(record["id"])
        self.assertTrue(profile.is_dir())
        self.assertEqual(len(self.store.records), 1)

    @unittest.skipUnless(os.name == "nt", "Windows process detection")
    def test_stale_devtools_file_is_not_treated_as_running_chrome(self):
        profile = self.root / "profile"
        profile.mkdir()
        (profile / "DevToolsActivePort").write_text("9222\n/devtools/browser/old\n")
        with patch("profile_manager.subprocess.run") as run:
            run.return_value.stdout = "[]"
            self.assertFalse(profile_is_active(profile))

    @unittest.skipUnless(os.name == "nt", "Windows process detection")
    def test_running_chrome_without_devtools_file_blocks_deletion(self):
        profile = self.root / "profile with spaces"
        command = f'"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --user-data-dir="{profile.resolve()}"'
        with patch("profile_manager.subprocess.run") as run:
            run.return_value.stdout = json.dumps([command])
            self.assertTrue(profile_is_active(profile))
            self.assertFalse(profile_is_active(self.root / "other-profile"))

    @unittest.skipUnless(os.name == "nt", "Windows process detection")
    def test_running_chrome_with_whole_argument_quoted_blocks_deletion(self):
        profile = self.root / "profile with spaces"
        command = f'chrome.exe "--user-data-dir={profile.resolve()}" --no-first-run'
        with patch("profile_manager.subprocess.run") as run:
            run.return_value.stdout = json.dumps([command])
            self.assertTrue(profile_is_active(profile))

    def test_delete_does_not_follow_profile_symlink_to_another_profile(self):
        self.store.import_text("first@example.com\nsecond@example.com")
        first, second = self.store.records
        link = self.store.profile_path(first["id"])
        other = self.store.profile_path(second["id"])
        other.mkdir(parents=True)
        try:
            link.symlink_to(other, target_is_directory=True)
        except OSError:
            self.skipTest("Creating a directory symlink requires privileges on this system")
        with self.assertRaises(ValueError):
            self.store.delete_account(first["id"])
        self.assertTrue(other.is_dir())
        self.assertEqual(len(self.store.records), 2)

    def test_corrupt_data_and_profile_traversal_rejected(self):
        for data in ("{", "{}", json.dumps([{"id": "../escape", "email": "a@b.com", "status": STATUSES[0]}])):
            self.store.path.write_text(data, encoding="utf-8")
            with self.assertRaises(ValueError):
                ProfileStore(self.root)
            self.assertEqual(self.store.path.read_text(encoding="utf-8"), data)
        with self.assertRaises(ValueError):
            self.store.profile_path("../escape")

    def test_chrome_arguments_keep_spaces_as_one_argument(self):
        command = chrome_command(Path("C:/Program Files/Google/Chrome/chrome.exe"), self.root / "profile one")
        self.assertEqual(command[1], f"--user-data-dir={(self.root / 'profile one').resolve()}")
        self.assertIn("--no-first-run", command)
        self.assertEqual(command[-1], "https://www.tiktok.com/signup/phone-or-email/email")

    def test_automation_enables_local_debugging_without_changing_profile(self):
        command = chrome_command("chrome.exe", self.root, automation=True)
        self.assertIn("--remote-debugging-port=0", command)
        self.assertIn("--remote-debugging-address=127.0.0.1", command)
        self.assertEqual(command[1], f"--user-data-dir={self.root.resolve()}")
        self.assertNotIn("https://www.tiktok.com/signup/phone-or-email/email", command)
        self.assertNotIn("--remote-debugging-port=0", chrome_command("chrome.exe", self.root))


if __name__ == "__main__":
    unittest.main()