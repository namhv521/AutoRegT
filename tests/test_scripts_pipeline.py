from datetime import date
import importlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from excel_tracker import AccountTracker
import mumu_automation as mumu
from proxy_relay import parse_proxy_line
from scripts.pipeline import ACTION_MODULES, MAIN_ACTION_MODULES, run_batch_pipeline


class ScriptsPipelineTests(unittest.TestCase):
    def test_all_ten_action_files_exist_in_scripts_folder(self):
        scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
        self.assertEqual(len(ACTION_MODULES), 10)
        for mod_name in ACTION_MODULES:
            self.assertTrue((scripts_dir / f"{mod_name}.py").is_file(), f"Missing scripts/{mod_name}.py")

    def test_batch_pipeline_executes_01_to_10_with_random_2_to_5s_pause_after_each_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reg_path = tmp_path / "reg.txt"
            failed_path = tmp_path / "failed.txt"
            registered_path = tmp_path / "registered.txt"
            log_path = tmp_path / "run.log"
            tracker = AccountTracker(tmp_path / "data")

            row1 = "UserOne@outlook.com|pw1|TOK1|CID1"
            row2 = "UserTwo@outlook.com|pw2|TOK2|CID2"
            reg_path.write_text(f"{row1}\n{row2}\n", encoding="utf-8")

            p1 = parse_proxy_line("183.81.64.126:43437:u1:p1")
            p2 = parse_proxy_line("113.186.153.153:14552:u2:p2")

            class _FakeRelay:
                def __init__(self, initial):
                    self.port = 18888
                    self.upstreams = []
                    self.closed = False

                def start(self):
                    return self

                def set_upstream(self, proxy):
                    self.upstreams.append(proxy.host)

                def close(self):
                    self.closed = True

            relay_box = {}

            def _make_relay(initial):
                r = _FakeRelay(initial)
                relay_box["r"] = r
                return r

            ctrl = Mock(spec=mumu.MuMuController)
            deleted = []
            otp_xml = (
                '<hierarchy>'
                '<node text="Enter 6-digit code" class="android.widget.TextView" bounds="[50,180][650,240]" />'
                '<node class="android.widget.EditText" bounds="[64,410][176,506]" />'
                '</hierarchy>'
            )

            ctrl.get_vm_info.side_effect = lambda idx: mumu.MuMuVMInfo(index=idx, name=f"VM-{idx}") if idx == "0" else None
            ctrl.clone_template_vm.side_effect = [
                ("1", {"brand": "Xiaomi", "model": "Redmi Note 12", "imei": "864219000000001"}),
                ("2", {"brand": "Samsung", "model": "Galaxy S22", "imei": "864219000000002"}),
            ]
            ctrl.ensure_vm_running.side_effect = lambda idx, **kw: (f"127.0.0.1:{16400 + int(idx)}", f"Clone-{idx}")
            ctrl.attach_local_relay_proxy.side_effect = lambda serial, port, proxy, **kw: proxy.host
            ctrl.open_chrome_incognito_url.return_value = "com.android.chromium"
            ctrl.complete_chrome_birthday_page.return_value = date(1999, 7, 15)
            ctrl.complete_chrome_email_page.return_value = True
            ctrl.complete_chrome_password_page.return_value = (True, True)
            ctrl.dump_ui_xml.return_value = otp_xml
            ctrl.complete_chrome_otp_page.return_value = True
            ctrl.complete_chrome_username_page.side_effect = [("zusernameAb12Cd34", True), ("zusernameEf56Gh78", True)]
            ctrl.close_all_apps_and_clear_chrome.return_value = None
            ctrl.shutdown_and_delete_vm.side_effect = lambda idx, **kw: deleted.append(idx)

            recorded_sleeps: list[float] = []
            step07 = importlib.import_module("scripts.07_doc_ma_otp")

            with patch.object(
                step07,
                "read_otp_from_socialautopro_headless",
                side_effect=["111222", "333444"],
            ) as mock_headless:
                report = run_batch_pipeline(
                    accounts=[
                        ("UserOne@outlook.com", "pw1", row1, row1),
                        ("UserTwo@outlook.com", "pw2", row2, row2),
                    ],
                    proxies=[p1, p2],
                    template_index="0",
                    action_delay_range=(2.0, 5.0),
                    pause_between_accounts=0.0,
                    reg_file_path=reg_path,
                    registered_log_path=registered_path,
                    failed_log_path=failed_path,
                    tracker=tracker,
                    log_path=log_path,
                    controller=ctrl,
                    relay_factory=_make_relay,
                    sleep_fn=recorded_sleeps.append,
                )

            self.assertEqual(mock_headless.call_count, 2)
            ctrl.read_otp_from_socialautopro_tab.assert_not_called()

            self.assertEqual(report.total, 2)
            self.assertEqual(report.succeeded, 2)
            self.assertEqual(report.failed, 0)
            # 9 main action files per account -> 9 random 2–5s pauses per account = 18 total pauses!
            self.assertEqual(len(recorded_sleeps), len(MAIN_ACTION_MODULES) * 2)
            for d in recorded_sleeps:
                self.assertGreaterEqual(d, 2.0)
                self.assertLessEqual(d, 5.0)
            # Only temp clones (#1, #2) deleted; Template #0 never deleted.
            self.assertEqual(deleted, ["1", "2"])
            self.assertNotIn("0", deleted)
            self.assertEqual(relay_box["r"].upstreams, [p1.host, p2.host])
            self.assertTrue(relay_box["r"].closed)
            self.assertEqual(reg_path.read_text(encoding="utf-8").strip(), "")
            self.assertEqual(len(registered_path.read_text(encoding="utf-8").splitlines()), 2)

    def test_step01_randomizes_screen_dpi_cpu_ram_and_gpu_on_cloned_vm_only(self):
        import importlib
        from scripts.context import ActionContext

        step01 = importlib.import_module("scripts.01_clone_va_mo_mumu")
        ctrl = Mock(spec=mumu.MuMuController)
        ctrl.clone_template_vm.return_value = ("3", {"brand": "OPPO", "model": "Reno8 T", "imei": "864219000000009"})
        ctrl.ensure_vm_running.return_value = ("127.0.0.1:16480", "Clone-3")
        ctrl._mumu.return_value = {"errcode": 0}

        ctx = ActionContext(controller=ctrl, template_index="0", email="test@outlook.com")
        step01.run(ctx)

        self.assertEqual(ctx.vm_index, "3")
        self.assertIn("resolution_width", ctx.device_spec)
        self.assertIn("resolution_dpi", ctx.device_spec)
        self.assertIn("cpu", ctx.device_spec)
        self.assertIn("ram_gb", ctx.device_spec)
        self.assertIn("gpu_model", ctx.device_spec)

        # Verify MuMuManager setting was applied ONLY to clone #3 (never Template #0)
        ctrl._mumu.assert_called_once()
        args = ctrl._mumu.call_args.args
        self.assertEqual(args[:3], ("setting", "-v", "3"))
        self.assertIn("resolution_width.custom", args)
        self.assertIn("resolution_height.custom", args)
        self.assertIn("resolution_dpi.custom", args)
        self.assertIn("performance_cpu.custom", args)
        self.assertIn("performance_mem.custom", args)
        self.assertIn("gpu_model.custom", args)

    def test_step07_reports_visible_tiktok_screen_text_on_otp_timeout(self):
        import importlib
        from scripts.context import ActionContext

        step07 = importlib.import_module("scripts.07_doc_ma_otp")
        ctrl = Mock(spec=mumu.MuMuController)
        ctrl.dump_ui_xml.return_value = (
            "<hierarchy>"
            '<node resource-id="com.android.chromium:id/url_bar" text="www.tiktok.com/signup/create-password" />'
            '<node text="Create password" />'
            '<node text="Drag the slider to fit the puzzle" />'
            "</hierarchy>"
        )

        logs: list[str] = []
        ctx = ActionContext(
            controller=ctrl,
            serial="127.0.0.1:16416",
            email="a@outlook.com",
            registration_line="a@outlook.com|pw|tok|cid",
            password_submitted=True,
            otp_screen_timeout=0.05,
            fail_on_captcha=True,
            on_progress=logs.append,
        )
        with self.assertRaises(mumu.MuMuError) as err_ctx:
            step07.run(ctx)
        self.assertIn("Drag the slider to fit the puzzle", str(err_ctx.exception))

        # Also test generic unrecognized screen on timeout:
        ctrl.dump_ui_xml.return_value = (
            "<hierarchy>"
            '<node resource-id="com.android.chromium:id/url_bar" text="www.tiktok.com/signup/create-password" />'
            '<node text="Create password" />'
            '<node text="Unusual activity detected on this network" />'
            "</hierarchy>"
        )
        logs.clear()
        with self.assertRaises(mumu.MuMuError) as err_timeout:
            step07.run(ctx)
        self.assertIn("Unusual activity detected on this network", str(err_timeout.exception))
        self.assertIn("www.tiktok.com/signup/create-password", str(err_timeout.exception))
        self.assertTrue(any("Unusual activity detected on this network" in line for line in logs))

    def test_batch_pipeline_imports_one_by_one_and_preserves_untouched_reg_rows_on_stop_or_missing_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reg_path = tmp_path / "reg.txt"
            failed_path = tmp_path / "failed.txt"
            registered_path = tmp_path / "registered.txt"
            tracker = AccountTracker(tmp_path / "data")

            r1 = "First@outlook.com|pw1|TOK1|CID1"
            r2 = "Second@outlook.com|pw2|TOK2|CID2"
            r3 = "Third@outlook.com|pw3|TOK3|CID3"
            reg_path.write_text(f"{r1}\n{r2}\n{r3}\n", encoding="utf-8")

            p1 = parse_proxy_line("183.81.64.126:43437:u1:p1")

            class _FakeRelay:
                def __init__(self, initial):
                    self.port = 18888
                def start(self):
                    return self
                def set_upstream(self, proxy):
                    pass
                def close(self):
                    pass

            # Template #0 exists for acc #1, then disappears before acc #2 -> must abort cleanly!
            template_state = {"exists": True}
            ctrl = Mock(spec=mumu.MuMuController)
            ctrl.get_vm_info.side_effect = (
                lambda idx: mumu.MuMuVMInfo(index="0", name="Template") if (idx == "0" and template_state["exists"]) else None
            )
            ctrl.clone_template_vm.return_value = ("1", {"brand": "Xiaomi", "model": "Redmi Note 12", "imei": "864219000000001"})
            ctrl.ensure_vm_running.return_value = ("127.0.0.1:16416", "Clone-1")
            ctrl.attach_local_relay_proxy.side_effect = mumu.MuMuError("Proxy lỗi")
            ctrl.shutdown_and_delete_vm.side_effect = lambda idx, **kw: template_state.__setitem__("exists", False)

            started_emails: list[str] = []
            with self.assertRaises(mumu.MuMuError) as err_ctx:
                run_batch_pipeline(
                    accounts=[
                        ("First@outlook.com", "pw1", r1, r1),
                        ("Second@outlook.com", "pw2", r2, r2),
                        ("Third@outlook.com", "pw3", r3, r3),
                    ],
                    proxies=[p1],
                    template_index="0",
                    action_delay_range=(0.0, 0.0),
                    pause_between_accounts=0.0,
                    reg_file_path=reg_path,
                    registered_log_path=registered_path,
                    failed_log_path=failed_path,
                    tracker=tracker,
                    on_account_start=started_emails.append,
                    controller=ctrl,
                    relay_factory=_FakeRelay,
                    sleep_fn=lambda _s: None,
                )

            self.assertIn("Template VM", str(err_ctx.exception))
            # Only First was ever started/imported; Second & Third stayed untouched in reg.txt and NOT in failed.txt!
            self.assertEqual(started_emails, ["First@outlook.com"])
            self.assertEqual(reg_path.read_text(encoding="utf-8").splitlines(), [r2, r3])
            self.assertEqual(failed_path.read_text(encoding="utf-8").splitlines(), [r1])

    def test_username_step_error_after_otp_marks_success_with_blank_username_in_excel(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reg_path = tmp_path / "reg.txt"
            failed_path = tmp_path / "failed.txt"
            registered_path = tmp_path / "registered.txt"
            log_path = tmp_path / "run.log"
            tracker = AccountTracker(tmp_path / "data")

            row_err = "UserNoName@outlook.com|pw1|TOK1|CID1"
            row_ok = "UserWithName@outlook.com|pw2|TOK2|CID2"
            reg_path.write_text(f"{row_err}\n{row_ok}\n", encoding="utf-8")
            p1 = parse_proxy_line("183.81.64.126:43437:u1:p1")

            class _FakeRelay:
                def __init__(self, initial):
                    self.port = 18888
                def start(self):
                    return self
                def set_upstream(self, proxy):
                    pass
                def close(self):
                    pass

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
            ctrl.attach_local_relay_proxy.return_value = "183.81.64.126"
            ctrl.open_chrome_incognito_url.return_value = "com.android.chromium"
            ctrl.complete_chrome_birthday_page.return_value = date(1999, 5, 10)
            ctrl.complete_chrome_email_page.return_value = True
            ctrl.complete_chrome_password_page.return_value = (True, True)
            ctrl.dump_ui_xml.return_value = otp_xml
            ctrl.complete_chrome_otp_page.return_value = True
            ctrl.complete_chrome_username_page.side_effect = [
                mumu.MuMuError("TikTok báo phiên đăng ký đã hết hạn (Login expired)."),
                ("zusernameab12cd34", True),
            ]
            ctrl.close_all_apps_and_clear_chrome.return_value = None
            ctrl.shutdown_and_delete_vm.return_value = None

            step07 = importlib.import_module("scripts.07_doc_ma_otp")
            with patch.object(step07, "read_otp_from_socialautopro_headless", side_effect=["123456", "654321"]):
                report = run_batch_pipeline(
                    accounts=[
                        ("UserNoName@outlook.com", "pw1", row_err, row_err),
                        ("UserWithName@outlook.com", "pw2", row_ok, row_ok),
                    ],
                    proxies=[p1],
                    template_index="0",
                    action_delay_range=(0.0, 0.0),
                    pause_between_accounts=0.0,
                    reg_file_path=reg_path,
                    registered_log_path=registered_path,
                    failed_log_path=failed_path,
                    tracker=tracker,
                    log_path=log_path,
                    controller=ctrl,
                    relay_factory=_FakeRelay,
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(report.total, 2)
            self.assertEqual(report.succeeded, 2)
            self.assertEqual(report.failed, 0)
            self.assertFalse(failed_path.exists())

            rec_err = tracker.get("UserNoName@outlook.com")
            self.assertEqual(rec_err["reg_result"], "Thành công")
            self.assertEqual(rec_err["username"], "")

            rec_ok = tracker.get("UserWithName@outlook.com")
            self.assertEqual(rec_ok["reg_result"], "Thành công")
            self.assertEqual(rec_ok["username"], "@zusernameab12cd34")


if __name__ == "__main__":
    unittest.main()
