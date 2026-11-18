import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import openpyxl
import requests

from excel_tracker import (
    AccountTracker,
    LIVE_NEW,
    LIVE_STABLE,
    SHEET_NAME,
    STATUS_DEAD,
    STATUS_UNKNOWN,
    check_tiktok_live_status,
)


class ExcelTrackerTests(unittest.TestCase):
    def test_upsert_creates_formatted_excel_and_updates_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = AccountTracker(Path(tmp))
            rec, ok = tracker.upsert(
                "User1@Example.com",
                tiktok_password="Pass@123",
                username="tiktok_user1",
                birthday="10/02/1998",
                proxy="http://1.2.3.4:8080",
                profile_id="a" * 32,
                reg_result="Thành công",
                live_status=LIVE_NEW,
                checked_at="2026-11-18 12:00:00",
                note="Tạo mới",
            )
            self.assertTrue(ok)
            self.assertEqual(rec["username"], "@tiktok_user1")
            self.assertTrue(tracker.excel_path.is_file())

            # Update live status to dead for same email -> still 1 data row in Excel
            tracker.upsert("user1@example.com", live_status=STATUS_DEAD, note="Đã khóa")

            wb = openpyxl.load_workbook(tracker.excel_path)
            ws = wb[SHEET_NAME]
            self.assertEqual(ws.max_row, 2)
            self.assertEqual(ws.cell(row=2, column=2).value, "user1@example.com")
            self.assertEqual(ws.cell(row=2, column=4).value, "@tiktok_user1")
            self.assertEqual(ws.cell(row=2, column=5).value, "https://www.tiktok.com/@tiktok_user1")
            self.assertEqual(ws.cell(row=2, column=10).value, STATUS_DEAD)

            # Reload from disk
            reloaded = AccountTracker(Path(tmp))
            self.assertEqual(reloaded.get("user1@example.com")["live_status"], STATUS_DEAD)

    def test_locked_excel_still_persists_json_without_crashing(self):
        import os as _os

        real_replace = _os.replace
        with tempfile.TemporaryDirectory() as tmp:
            tracker = AccountTracker(Path(tmp))

            def replace_except_excel(src, dst):
                if Path(dst) == tracker.excel_path:
                    raise PermissionError("Excel open")
                return real_replace(src, dst)

            with patch("excel_tracker.os.replace", side_effect=replace_except_excel):
                _, excel_ok = tracker.upsert("lock@example.com", live_status=LIVE_NEW)
            self.assertFalse(excel_ok)
            self.assertEqual(AccountTracker(Path(tmp)).get("lock@example.com")["live_status"], LIVE_NEW)

    def test_check_tiktok_live_status_detects_live_and_dead_profiles(self):
        live_payload = {
            "__DEFAULT_SCOPE__": {
                "webapp.user-detail": {
                    "statusCode": 0,
                    "userInfo": {
                        "user": {"uniqueId": "cooluser"},
                        "stats": {"followerCount": 42},
                    },
                }
            }
        }
        live_html = f'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{json.dumps(live_payload)}</script>'
        with patch("excel_tracker.requests.get", return_value=Mock(status_code=200, text=live_html)):
            status, detail = check_tiktok_live_status("@cooluser")
        self.assertEqual(status, LIVE_STABLE)
        self.assertIn("42", detail)

        dead_payload = {"__DEFAULT_SCOPE__": {"webapp.user-detail": {"statusCode": 10221}}}
        dead_html = f'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{json.dumps(dead_payload)}</script>'
        with patch("excel_tracker.requests.get", return_value=Mock(status_code=200, text=dead_html)):
            status, _ = check_tiktok_live_status("banned_user")
        self.assertEqual(status, STATUS_DEAD)

        with patch("excel_tracker.requests.get", side_effect=requests.Timeout("slow")):
            status, _ = check_tiktok_live_status("any_user")
        self.assertEqual(status, STATUS_UNKNOWN)


if __name__ == "__main__":
    unittest.main()
