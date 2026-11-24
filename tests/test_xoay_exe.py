from datetime import date
import importlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from excel_tracker import AccountTracker
import mumu_automation as mumu
from proxy_relay import parse_proxy_line
from scripts.pipeline import run_batch_pipeline
from xoay_exe_controller import (
    DEFAULT_XOAY_NETWORK,
    DEFAULT_XOAY_TTL_SECONDS,
    XoayExeError,
    XoayProxyResult,
    extract_first_proxy_from_text,
    parse_xoay_status_message,
)


class XoayExeTests(unittest.TestCase):
    def test_parse_xoay_status_message_detects_expired_cooldown_and_normal(self):
        self.assertEqual(parse_xoay_status_message("ChKJaioltISuNKhuYtvIZZ=>không tồn tại hoặc hết hạn 15"), ("expired", 0))
        self.assertEqual(parse_xoay_status_message("Vui lòng đợi 18 giây trước khi đổi IP"), ("cooldown", 18))
        self.assertEqual(parse_xoay_status_message("Hiện tại 48 tỉnh thành 15/5/2026"), ("ok", 0))
        self.assertEqual(parse_xoay_status_message(""), ("ok", 0))

    def test_extract_first_proxy_from_text_handles_http_and_auth(self):
        p1 = extract_first_proxy_from_text("\n  127.0.0.1:10001 \n127.0.0.1:10002\n")
        self.assertIsNotNone(p1)
        self.assertEqual((p1.host, p1.port), ("127.0.0.1", 10001))

        p2 = extract_first_proxy_from_text("không hợp lệ\n160.250.166.26:10636\n")
        self.assertIsNotNone(p2)
        self.assertEqual((p2.host, p2.port), ("160.250.166.26", 10636))

        self.assertIsNone(extract_first_proxy_from_text("text bất kỳ không có proxy"))

    def test_batch_pipeline_xoay_exe_rotates_fpt_600s_after_each_account_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reg_path = tmp_path / "reg.txt"
            failed_path = tmp_path / "failed.txt"
            registered_path = tmp_path / "registered.txt"
            tracker = AccountTracker(tmp_path / "data")

            r1 = "AccOne@outlook.com|pw1|TOK1|CID1"
            r2 = "AccTwo@outlook.com|pw2|TOK2|CID2"
            reg_path.write_text(f"{r1}\n{r2}\n", encoding="utf-8")

            events: list[str] = []

            class _FakeRelay:
                def __init__(self, initial):
                    self.port = 18888
                    self.upstreams = []
                    self.closed = False
                def start(self):
                    return self
                def set_upstream(self, proxy):
                    self.upstreams.append(f"{proxy.host}:{proxy.port}")
                def close(self):
                    self.closed = True

            xoay_ctrl = Mock()
            xoay_calls = []

            def _rotate(key, *, network="FPT", province_index=0, ttl_seconds=600, on_progress=None):
                xoay_calls.append((key, network, province_index, ttl_seconds))
                idx = len(xoay_calls)
                events.append(f"xoay_rotate_{idx}")
                return XoayProxyResult(
                    proxy=parse_proxy_line(f"127.0.0.1:{10000 + idx}"),
                    real_ip=f"14.188.1.{idx}",
                    network=network,
                    ttl_seconds=ttl_seconds,
                )

            xoay_ctrl.rotate_proxy.side_effect = _rotate

            otp_xml = (
                '<hierarchy>'
                '<node text="Enter 6-digit code" class="android.widget.TextView" bounds="[50,180][650,240]" />'
                '<node class="android.widget.EditText" bounds="[64,410][176,506]" />'
                '</hierarchy>'
            )
            ctrl = Mock(spec=mumu.MuMuController)
            ctrl.get_vm_info.side_effect = lambda idx: mumu.MuMuVMInfo(index="0", name="Template") if idx == "0" else None
            ctrl.clone_template_vm.side_effect = [
                ("1", {"brand": "Xiaomi", "model": "Redmi Note 12", "imei": "864219000000001"}),
                ("2", {"brand": "OPPO", "model": "Reno8 T", "imei": "864219000000002"}),
            ]
            ctrl.ensure_vm_running.side_effect = lambda idx, **kw: (f"127.0.0.1:{16400 + int(idx)}", f"Clone-{idx}")
            ctrl.attach_local_relay_proxy.side_effect = lambda serial, port, proxy, **kw: f"14.188.1.{proxy.port - 10000}"
            ctrl.open_chrome_incognito_url.return_value = "com.android.chromium"
            ctrl.complete_chrome_birthday_page.return_value = date(1998, 6, 15)
            ctrl.complete_chrome_email_page.return_value = True
            ctrl.complete_chrome_password_page.return_value = (True, True)
            ctrl.dump_ui_xml.return_value = otp_xml
            ctrl.complete_chrome_otp_page.return_value = True
            ctrl.complete_chrome_username_page.side_effect = [("zusernameab12cd34", True), ("zusernameef56gh78", True)]
            ctrl.close_all_apps_and_clear_chrome.return_value = None
            ctrl.shutdown_and_delete_vm.side_effect = lambda idx, **kw: events.append(f"vm_deleted_{idx}")

            step07 = importlib.import_module("scripts.07_doc_ma_otp")
            with patch.object(step07, "read_otp_from_socialautopro_headless", side_effect=["111222", "333444"]):
                report = run_batch_pipeline(
                    accounts=[
                        ("AccOne@outlook.com", "pw1", r1, r1),
                        ("AccTwo@outlook.com", "pw2", r2, r2),
                    ],
                    proxy_mode="xoay_exe",
                    xoay_key="MY_LIVE_KEY",
                    xoay_network=DEFAULT_XOAY_NETWORK,
                    xoay_ttl_seconds=DEFAULT_XOAY_TTL_SECONDS,
                    xoay_controller=xoay_ctrl,
                    template_index="0",
                    action_delay_range=(0.0, 0.0),
                    pause_between_accounts=0.0,
                    reg_file_path=reg_path,
                    registered_log_path=registered_path,
                    failed_log_path=failed_path,
                    tracker=tracker,
                    controller=ctrl,
                    relay_factory=_FakeRelay,
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(report.total, 2)
            self.assertEqual(report.succeeded, 2)
            # Đúng thứ tự: xoay proxy 1 -> xóa VM 1 -> xoay proxy 2 -> xóa VM 2
            self.assertEqual(events, ["xoay_rotate_1", "vm_deleted_1", "xoay_rotate_2", "vm_deleted_2"])
            self.assertEqual(
                xoay_calls,
                [
                    ("MY_LIVE_KEY", "FPT", 0, 600),
                    ("MY_LIVE_KEY", "FPT", 0, 600),
                ],
            )
            self.assertIn("Xoay.exe (FPT)", tracker.get("AccOne@outlook.com")["proxy"])
            self.assertIn("14.188.1.1", tracker.get("AccOne@outlook.com")["proxy"])
            self.assertIn("14.188.1.2", tracker.get("AccTwo@outlook.com")["proxy"])

    def test_expired_xoay_key_aborts_batch_and_preserves_reg_txt(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reg_path = tmp_path / "reg.txt"
            failed_path = tmp_path / "failed.txt"
            r1 = "AccOne@outlook.com|pw1|TOK1|CID1"
            r2 = "AccTwo@outlook.com|pw2|TOK2|CID2"
            reg_path.write_text(f"{r1}\n{r2}\n", encoding="utf-8")

            xoay_ctrl = Mock()
            xoay_ctrl.rotate_proxy.side_effect = XoayExeError("Key ProxyXoay báo lỗi: không tồn tại hoặc hết hạn")

            ctrl = Mock(spec=mumu.MuMuController)
            ctrl.get_vm_info.side_effect = lambda idx: mumu.MuMuVMInfo(index="0", name="Template") if idx == "0" else None
            ctrl.clone_template_vm.return_value = ("1", {"brand": "Xiaomi", "model": "Redmi Note 12", "imei": "864219000000001"})
            ctrl.ensure_vm_running.return_value = ("127.0.0.1:16416", "Clone-1")

            class _FakeRelay:
                def __init__(self, initial):
                    self.port = 18888
                def start(self):
                    return self
                def close(self):
                    pass

            with self.assertRaises(mumu.MuMuError) as err_ctx:
                run_batch_pipeline(
                    accounts=[
                        ("AccOne@outlook.com", "pw1", r1, r1),
                        ("AccTwo@outlook.com", "pw2", r2, r2),
                    ],
                    proxy_mode="xoay_exe",
                    xoay_key="EXPIRED_KEY",
                    xoay_controller=xoay_ctrl,
                    template_index="0",
                    action_delay_range=(0.0, 0.0),
                    reg_file_path=reg_path,
                    failed_log_path=failed_path,
                    controller=ctrl,
                    relay_factory=_FakeRelay,
                    sleep_fn=lambda _s: None,
                )

            self.assertIn("hết hạn", str(err_ctx.exception))
            # Cả 2 dòng vẫn còn nguyên trong reg.txt và KHÔNG bị đẩy sang failed.txt!
            self.assertEqual(reg_path.read_text(encoding="utf-8").splitlines(), [r1, r2])
            self.assertFalse(failed_path.exists())
            # Máy ảo tạm #1 vẫn được dọn dẹp sạch!
            ctrl.shutdown_and_delete_vm.assert_called_once()


if __name__ == "__main__":
    unittest.main()
