from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import mumu_automation as mumu


class MuMuAutomationTests(unittest.TestCase):
    def test_random_device_spec_produces_valid_identifiers(self):
        spec = mumu.random_device_spec()
        self.assertEqual(len(spec["imei"]), 15)
        self.assertTrue(spec["imei"].isdigit())
        self.assertEqual(len(spec["android_id"]), 16)
        self.assertRegex(spec["android_id"], r"^[0-9a-f]{16}$")
        self.assertRegex(spec["mac_address"], r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")

    def test_create_android12_portrait_vm_sets_portrait_and_random_props(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        calls = []

        def fake_mumu(*args, timeout=120):
            calls.append(args)
            if args[:3] == ("create", "-ver", "12"):
                return {"3": {"errcode": 0, "errmsg": ""}}
            return {"errcode": 0}

        with patch.object(ctrl, "_mumu", side_effect=fake_mumu):
            vm_idx, spec = ctrl.create_android12_portrait_vm()

        self.assertEqual(vm_idx, "3")
        self.assertEqual(calls[0], ("create", "-ver", "12"))
        setting_call = calls[1]
        self.assertIn("resolution_width.custom", setting_call)
        self.assertIn("720", setting_call)
        self.assertIn("resolution_height.custom", setting_call)
        self.assertIn("1280", setting_call)
        self.assertIn(spec["brand"], setting_call)
        sim_keys = [c[4] for c in calls[2:]]
        self.assertEqual(sim_keys, ["android_id", "mac_address", "imei"])

    def test_install_xapk_filters_conflicting_density_and_language_splits(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            xapk = tmp_path / "TikTok_37.5.22_APKPure.xapk"
            with zipfile.ZipFile(xapk, "w") as zf:
                zf.writestr("manifest.json", '{"package_name": "com.ss.android.ugc.trill"}')
                zf.writestr("com.ss.android.ugc.trill.apk", b"base")
                zf.writestr("config.arm64_v8a.apk", b"arm64")
                zf.writestr("config.xhdpi.apk", b"xhdpi")
                zf.writestr("config.xxhdpi.apk", b"xxhdpi")
                zf.writestr("config.en.apk", b"en")
                zf.writestr("config.de.apk", b"de")

            adb_calls = []

            def fake_adb(serial, *args, timeout=120):
                adb_calls.append((serial, args))
                if args[0] == "install-multiple":
                    return Mock(returncode=0, stdout="Success\n", stderr="")
                return Mock(returncode=0, stdout="package:com.ss.android.ugc.trill\n", stderr="")

            with patch.object(ctrl, "_adb", side_effect=fake_adb):
                pkg = ctrl.install_xapk("127.0.0.1:16384", xapk, tmp_path / "cache")

            self.assertEqual(pkg, "com.ss.android.ugc.trill")
            install_args = adb_calls[0][1]
            installed_names = {Path(p).name for p in install_args[3:]}
            self.assertEqual(
                installed_names,
                {"com.ss.android.ugc.trill.apk", "config.arm64_v8a.apk", "config.xhdpi.apk", "config.en.apk"},
            )

    def test_shutdown_and_delete_vm_waits_for_stop_before_delete(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        responses = [
            {"errcode": 0},  # shutdown
            {"is_process_started": True},  # info 1
            {"is_process_started": False},  # info 2
            {"errcode": 0},  # delete
        ]
        seen = []

        def fake_mumu(*args, timeout=120):
            seen.append(args[:4])
            return responses.pop(0)

        with patch.object(ctrl, "_mumu", side_effect=fake_mumu), patch.object(mumu.time, "sleep"):
            ctrl.shutdown_and_delete_vm("2")

        self.assertEqual(seen[0], ("control", "-v", "2", "shutdown"))
        self.assertEqual(seen[-1], ("delete", "-v", "2"))

    def test_configure_proxy_uses_tunproxy_vpn_when_apk_exists(self):
        from proxy_relay import ProxyConfig

        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        with tempfile.TemporaryDirectory() as tmp:
            vpn_apk = Path(tmp) / "TunProxy.apk"
            vpn_apk.write_bytes(b"apk")

            def fake_adb(serial, *args, timeout=120):
                if args[0] == "install":
                    return Mock(returncode=0, stdout="Success\n", stderr="")
                if args[:3] == ("shell", "ip", "route"):
                    return Mock(returncode=0, stdout="default dev tun0 table tun0\n", stderr="")
                if args[:2] == ("shell", "curl"):
                    return Mock(returncode=0, stdout="42.112.254.90\n", stderr="")
                return Mock(returncode=0, stdout="", stderr="")

            fake_device = Mock()
            fake_device.return_value.wait.return_value = True
            with patch.object(ctrl, "_adb", side_effect=fake_adb), \
                    patch("uiautomator2.connect", return_value=fake_device), \
                    patch.object(mumu.time, "sleep"):
                relay = ctrl.configure_proxy(
                    "127.0.0.1:16384",
                    ProxyConfig("http", "160.250.166.33", 10739),
                    vpn_apk_path=vpn_apk,
                )

            self.assertIsNone(relay)
            fake_device.return_value.set_text.assert_called_once_with("160.250.166.33:10739")
            fake_device.return_value.click.assert_called_once()
            fake_device.return_value.click_exists.assert_called_once()

    def test_list_vms_parses_multiple_vms_sorted_by_numeric_index(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        payload = {
            "10": {"index": "10", "name": "Device-10", "android_version": "12.0", "is_android_started": False},
            "2": {
                "index": "2",
                "name": "Device-2",
                "android_version": "12.0",
                "is_android_started": True,
                "adb_host_ip": "127.0.0.1",
                "adb_port": 16448,
            },
            "1": {"index": "1", "name": "Android Device-1", "android_version": "12.0", "is_android_started": False},
        }
        with patch.object(ctrl, "_mumu", return_value=payload):
            vms = ctrl.list_vms()

        self.assertEqual([vm.index for vm in vms], ["1", "2", "10"])
        self.assertEqual(vms[0].name, "Android Device-1")
        self.assertIsNone(vms[0].serial)
        self.assertTrue(vms[1].is_started)
        self.assertEqual(vms[1].serial, "127.0.0.1:16448")

    def test_ensure_vm_running_reuses_already_started_vm_without_modifying_proxy(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        mumu_calls = []
        adb_calls = []

        def fake_mumu(*args, timeout=120):
            mumu_calls.append(args)
            if args == ("info", "-v", "1"):
                return {
                    "index": "1",
                    "name": "Android Device-1",
                    "android_version": "12.0",
                    "is_android_started": True,
                    "adb_host_ip": "127.0.0.1",
                    "adb_port": 16416,
                }
            return {"errcode": 0}

        def fake_adb(serial, *args, timeout=120):
            adb_calls.append((serial, args))
            return Mock(returncode=0, stdout="connected\n", stderr="")

        with patch.object(ctrl, "_mumu", side_effect=fake_mumu), patch.object(ctrl, "_adb", side_effect=fake_adb):
            serial, name = ctrl.ensure_vm_running("1")

        self.assertEqual(serial, "127.0.0.1:16416")
        self.assertEqual(name, "Android Device-1")
        self.assertIn(("control", "-v", "1", "show_window"), mumu_calls)
        self.assertNotIn(("control", "-v", "1", "launch"), mumu_calls)
        self.assertFalse(any("http_proxy" in " ".join(a) for _, a in adb_calls))
        self.assertFalse(any("timezone" in " ".join(a) for _, a in adb_calls))

    def test_ensure_vm_running_launches_stopped_vm_without_modifying_proxy_or_timezone(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        info_states = [
            {"index": "1", "name": "Android Device-1", "is_android_started": False},
            {"index": "1", "name": "Android Device-1", "is_android_started": False},
            {
                "index": "1",
                "name": "Android Device-1",
                "is_android_started": True,
                "adb_host_ip": "127.0.0.1",
                "adb_port": 16416,
            },
        ]
        mumu_calls = []
        adb_calls = []

        def fake_mumu(*args, timeout=120):
            mumu_calls.append(args)
            if args[:2] == ("info", "-v"):
                return info_states.pop(0)
            return {"errcode": 0}

        def fake_adb(serial, *args, timeout=120):
            adb_calls.append((serial, args))
            if args[:2] == ("shell", "getprop"):
                return Mock(returncode=0, stdout="1\n", stderr="")
            return Mock(returncode=0, stdout="connected\n", stderr="")

        with patch.object(ctrl, "_mumu", side_effect=fake_mumu), \
                patch.object(ctrl, "_adb", side_effect=fake_adb), \
                patch.object(mumu.time, "sleep"):
            serial, name = ctrl.ensure_vm_running("1")

        self.assertEqual(serial, "127.0.0.1:16416")
        self.assertEqual(name, "Android Device-1")
        self.assertIn(("control", "-v", "1", "launch"), mumu_calls)
        self.assertFalse(any("http_proxy" in " ".join(a) for _, a in adb_calls))
        self.assertFalse(any("timezone" in " ".join(a) for _, a in adb_calls))

    def test_detect_chrome_package_prefers_google_chrome_and_falls_back_to_chromium(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        with patch.object(
            ctrl,
            "_adb",
            return_value=Mock(returncode=0, stdout="package:com.android.chromium\npackage:com.android.settings\n", stderr=""),
        ):
            self.assertEqual(ctrl.detect_chrome_package("127.0.0.1:16416"), "com.android.chromium")

        with patch.object(
            ctrl,
            "_adb",
            return_value=Mock(
                returncode=0,
                stdout="package:com.android.chromium\npackage:com.android.chrome\n",
                stderr="",
            ),
        ):
            self.assertEqual(ctrl.detect_chrome_package("127.0.0.1:16416"), "com.android.chrome")

    def test_open_chrome_url_starts_view_intent_for_tiktok_signup(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        adb_calls = []

        def fake_adb(serial, *args, timeout=120):
            adb_calls.append((serial, args))
            if args == ("shell", "pm", "list", "packages"):
                return Mock(returncode=0, stdout="package:com.android.chromium\n", stderr="")
            if args[:3] == ("shell", "am", "start"):
                return Mock(
                    returncode=0,
                    stdout="Starting: Intent { act=android.intent.action.VIEW dat=https://www.tiktok.com/signup pkg=com.android.chromium }\n",
                    stderr="",
                )
            if args[:3] == ("shell", "dumpsys", "window"):
                return Mock(
                    returncode=0,
                    stdout="  mCurrentFocus=Window{1a u0 com.android.chromium/org.chromium.chrome.browser.ChromeTabbedActivity}\n",
                    stderr="",
                )
            return Mock(returncode=0, stdout="", stderr="")

        with patch.object(ctrl, "_adb", side_effect=fake_adb), patch.object(mumu.time, "sleep"):
            pkg = ctrl.open_chrome_url("127.0.0.1:16416", mumu.TIKTOK_SIGNUP_URL)

        self.assertEqual(pkg, "com.android.chromium")
        am_starts = [args for _, args in adb_calls if args[:3] == ("shell", "am", "start")]
        self.assertEqual(
            am_starts,
            [("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", "https://www.tiktok.com/signup", "-p", "com.android.chromium")],
        )

    def test_open_chrome_url_dismisses_first_run_and_reopens_url(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        dumpsys_outputs = [
            "  mCurrentFocus=Window{1 u0 com.android.chromium/org.chromium.chrome.browser.firstrun.FirstRunActivity}\n",
            "  mCurrentFocus=Window{2 u0 com.android.chromium/org.chromium.chrome.browser.ChromeTabbedActivity}\n",
        ]
        fre_xml = (
            "<hierarchy><node resource-id='com.android.chromium:id/terms_accept' "
            "text='Accept &amp; continue' bounds='[100,1400][800,1500]' /></hierarchy>"
        )
        taps = []
        am_starts = []

        def fake_adb(serial, *args, timeout=120):
            if args == ("shell", "pm", "list", "packages"):
                return Mock(returncode=0, stdout="package:com.android.chromium\n", stderr="")
            if args[:3] == ("shell", "am", "start"):
                am_starts.append(args)
                return Mock(returncode=0, stdout="Starting: Intent {}\n", stderr="")
            if args[:3] == ("shell", "dumpsys", "window"):
                return Mock(returncode=0, stdout=dumpsys_outputs.pop(0), stderr="")
            if args[:2] == ("shell", "cat"):
                return Mock(returncode=0, stdout=fre_xml, stderr="")
            if args[:3] == ("shell", "input", "tap"):
                taps.append(args[3:])
                return Mock(returncode=0, stdout="", stderr="")
            return Mock(returncode=0, stdout="", stderr="")

        with patch.object(ctrl, "_adb", side_effect=fake_adb), patch.object(mumu.time, "sleep"):
            pkg = ctrl.open_chrome_url("127.0.0.1:16416")

        self.assertEqual(pkg, "com.android.chromium")
        self.assertEqual(taps, [("450", "1450")])
        self.assertEqual(len(am_starts), 2)

    def test_open_mumu_chrome_signup_uses_first_existing_vm_and_never_deletes_vm(self):
        ctrl = Mock(spec=mumu.MuMuController)
        ctrl.list_vms.return_value = [
            mumu.MuMuVMInfo(index="1", name="Android Device-1", android_version="12.0", is_started=False),
            mumu.MuMuVMInfo(index="2", name="Android Device-2", android_version="12.0", is_started=False),
        ]
        ctrl.ensure_vm_running.return_value = ("127.0.0.1:16416", "Android Device-1")
        ctrl.open_chrome_url.return_value = "com.android.chromium"

        session = mumu.open_mumu_chrome_signup(controller=ctrl)

        self.assertEqual(session.vm_index, "1")
        self.assertEqual(session.vm_name, "Android Device-1")
        self.assertEqual(session.serial, "127.0.0.1:16416")
        self.assertEqual(session.chrome_package, "com.android.chromium")
        self.assertEqual(session.url, "https://www.tiktok.com/signup")
        ctrl.ensure_vm_running.assert_called_once()
        ctrl.open_chrome_url.assert_called_once_with(
            "127.0.0.1:16416", url="https://www.tiktok.com/signup", incognito=True, on_progress=None
        )
        ctrl.shutdown_and_delete_vm.assert_not_called()
        ctrl.configure_proxy.assert_not_called()

    def test_open_all_mumu_chrome_signup_opens_every_existing_vm(self):
        ctrl = Mock(spec=mumu.MuMuController)
        ctrl.list_vms.return_value = [
            mumu.MuMuVMInfo(index="1", name="Device-1"),
            mumu.MuMuVMInfo(index="2", name="Device-2"),
        ]
        ctrl.ensure_vm_running.side_effect = [
            ("127.0.0.1:16416", "Device-1"),
            ("127.0.0.1:16448", "Device-2"),
        ]
        ctrl.open_chrome_url.return_value = "com.android.chromium"

        sessions = mumu.open_all_mumu_chrome_signup(controller=ctrl)

        self.assertEqual([s.vm_index for s in sessions], ["1", "2"])
        self.assertEqual([s.serial for s in sessions], ["127.0.0.1:16416", "127.0.0.1:16448"])
        ctrl.configure_proxy.assert_not_called()
        ctrl.shutdown_and_delete_vm.assert_not_called()

    def test_parse_chrome_phone_email_and_password_pages(self):
        phone_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/phone-or-email' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Phone' bounds='[116,248][430,326]' />"
            "<node class='android.widget.TextView' text='Email' bounds='[470,248][784,326]' />"
            "<node class='android.widget.EditText' text='' bounds='[228,408][836,496]' />"
            "<node class='android.widget.Button' text='Send code' bounds='[64,676][836,768]' />"
            "</hierarchy>"
        )
        p_state = mumu._parse_chrome_email_page(phone_xml)
        self.assertTrue(p_state.is_phone_or_email_page)
        self.assertTrue(p_state.is_phone_tab)
        self.assertFalse(p_state.is_email_tab)
        self.assertEqual(p_state.email_tab_bounds, (470, 248, 784, 326))

        email_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/phone-or-email/email' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Phone' bounds='[116,248][430,326]' />"
            "<node class='android.widget.TextView' text='Email' bounds='[470,248][784,326]' />"
            "<node class='android.widget.EditText' text='' bounds='[64,408][836,496]' />"
            "<node class='android.widget.CheckBox' resource-id='email-consent' checked='false' bounds='[64,604][112,652]'>"
            "<node class='android.view.View' bounds='[64,604][96,636]' />"
            "</node>"
            "<node class='android.widget.Button' text='Next' enabled='true' bounds='[64,732][836,824]' />"
            "</hierarchy>"
        )
        e_state = mumu._parse_chrome_email_page(email_xml)
        self.assertTrue(e_state.is_phone_or_email_page)
        self.assertTrue(e_state.is_email_tab)
        self.assertFalse(e_state.is_phone_tab)
        self.assertEqual(e_state.email_input_bounds, (64, 408, 836, 496))
        self.assertEqual(e_state.consent_checkbox_bounds, (64, 604, 112, 652))
        self.assertEqual(e_state.consent_circle_bounds, (64, 604, 96, 636))
        self.assertFalse(e_state.consent_checked)
        self.assertEqual(e_state.next_button_bounds, (64, 732, 836, 824))

        pw_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/email/create-password' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Sign up' bounds='[32,160][868,248]' />"
            "<node class='android.widget.TextView' text='Create password' bounds='[64,296][836,344]' />"
            "<node class='android.widget.EditText' password='true' text='' bounds='[64,360][836,448]' />"
            "<node class='android.widget.Button' text='Sign up' enabled='true' bounds='[64,648][836,740]' />"
            "</hierarchy>"
        )
        pw_state = mumu._parse_chrome_password_page(pw_xml)
        self.assertTrue(pw_state.is_password_page)
        self.assertEqual(pw_state.password_input_bounds, (64, 360, 836, 448))
        self.assertEqual(pw_state.submit_button_bounds, (64, 648, 836, 740))
        self.assertTrue(pw_state.submit_button_enabled)

    def test_red_pixel_detection_distinguishes_white_and_red_circle(self):
        import io
        from PIL import Image

        white_im = Image.new("RGB", (120, 120), (255, 255, 255))
        white_buf = io.BytesIO()
        white_im.save(white_buf, format="PNG")
        self.assertFalse(mumu._is_rect_red_in_png(white_buf.getvalue(), (20, 20, 60, 60)))

        red_im = Image.new("RGB", (120, 120), (255, 255, 255))
        for x in range(25, 55):
            for y in range(25, 55):
                red_im.putpixel((x, y), (254, 44, 85))
        red_buf = io.BytesIO()
        red_im.save(red_buf, format="PNG")
        self.assertTrue(mumu._is_rect_red_in_png(red_buf.getvalue(), (20, 20, 60, 60)))

    def test_complete_chrome_email_page_switches_tab_waits_clicks_circle_and_next(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        phone_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/phone-or-email' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Phone' bounds='[116,248][430,326]' />"
            "<node class='android.widget.TextView' text='Email' bounds='[470,248][784,326]' />"
            "<node class='android.widget.Button' text='Send code' bounds='[64,676][836,768]' />"
            "</hierarchy>"
        )
        email_empty_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/phone-or-email/email' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Email' bounds='[470,248][784,326]' />"
            "<node class='android.widget.EditText' text='' bounds='[64,408][836,496]' />"
            "<node class='android.widget.CheckBox' resource-id='email-consent' checked='false' bounds='[64,604][112,652]'>"
            "<node class='android.view.View' bounds='[64,604][96,636]' />"
            "</node>"
            "<node class='android.widget.Button' text='Next' enabled='true' bounds='[64,732][836,824]' />"
            "</hierarchy>"
        )
        email_typed_xml = email_empty_xml.replace("text=''", "text='demo@outlook.com'")
        email_checked_xml = email_typed_xml.replace("checked='false'", "checked='true'")
        password_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/email/create-password' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Create password' bounds='[64,296][836,344]' />"
            "<node class='android.widget.EditText' password='true' text='' bounds='[64,360][836,448]' />"
            "</hierarchy>"
        )
        dumps = [phone_xml, email_empty_xml, email_typed_xml, email_typed_xml, email_checked_xml, password_xml]
        taps = []
        typed = []
        delays = []

        def fake_delay(a=2.0, b=5.0):
            delays.append((a, b))
            return 3.0

        with patch.object(ctrl, "dump_ui_xml", side_effect=dumps), \
                patch.object(ctrl, "_tap_rect", side_effect=lambda s, r: taps.append(r)), \
                patch.object(ctrl, "_input_text_adb", side_effect=lambda s, t: typed.append(t)), \
                patch.object(mumu, "_random_human_delay", side_effect=fake_delay), \
                patch.object(mumu.time, "sleep"):
            ok = ctrl.complete_chrome_email_page("127.0.0.1:16416", "demo@outlook.com")

        self.assertTrue(ok)
        self.assertEqual(typed, ["demo@outlook.com"])
        self.assertEqual(delays, [(2.0, 5.0), (2.0, 5.0)])
        self.assertEqual(
            taps,
            [
                (470, 248, 784, 326),  # Center of Email tab
                (64, 408, 836, 496),   # Email EditText
                (64, 604, 96, 636),    # White circular consent button
                (64, 732, 836, 824),   # Next button
            ],
        )

    def test_complete_chrome_email_page_rechecks_white_circle_when_next_does_nothing(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        email_unchecked = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/phone-or-email/email' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Email' bounds='[470,248][784,326]' />"
            "<node class='android.widget.EditText' text='demo@outlook.com' bounds='[64,408][836,496]' />"
            "<node class='android.widget.CheckBox' resource-id='email-consent' checked='false' bounds='[64,604][112,652]'>"
            "<node class='android.view.View' bounds='[64,604][96,636]' />"
            "</node>"
            "<node class='android.widget.Button' text='Next' enabled='true' bounds='[64,732][836,824]' />"
            "</hierarchy>"
        )
        email_checked = email_unchecked.replace("checked='false'", "checked='true'")
        password_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/email/create-password' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Create password' bounds='[64,296][836,344]' />"
            "<node class='android.widget.EditText' password='true' text='' bounds='[64,360][836,448]' />"
            "</hierarchy>"
        )
        # 1: wait loop finds email tab (already has email), 2: before circle click, 3: before Next click,
        # 4: after first Next (still on email & circle STILL WHITE!), 5: fresh check before second Next,
        # 6: after second Next -> password screen!
        dumps = [email_unchecked, email_unchecked, email_unchecked, email_unchecked, email_checked, password_xml]
        taps = []
        red_checks = [(False, 0.0), (True, 0.44)]

        with patch.object(ctrl, "dump_ui_xml", side_effect=dumps), \
                patch.object(ctrl, "_tap_rect", side_effect=lambda s, r: taps.append(r)), \
                patch.object(ctrl, "is_consent_circle_red", side_effect=red_checks), \
                patch.object(mumu, "_random_human_delay", return_value=2.5), \
                patch.object(mumu.time, "sleep"):
            ok = ctrl.complete_chrome_email_page("127.0.0.1:16416", "demo@outlook.com")

        self.assertTrue(ok)
        # Circle tapped twice (initial + retry after seeing it was still white), Next tapped twice.
        self.assertEqual(taps.count((64, 604, 96, 636)), 2)
        self.assertEqual(taps.count((64, 732, 836, 824)), 2)

    def test_complete_chrome_password_page_appends_at123_and_never_logs_secret(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        pw_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/email/create-password' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Create password' bounds='[64,296][836,344]' />"
            "<node class='android.widget.EditText' password='true' text='' bounds='[64,360][836,448]' />"
            "<node class='android.widget.Button' text='Sign up' enabled='true' bounds='[64,648][836,740]' />"
            "</hierarchy>"
        )
        taps = []
        typed = []
        logs = []

        with patch.object(ctrl, "dump_ui_xml", return_value=pw_xml), \
                patch.object(ctrl, "_tap_rect", side_effect=lambda s, r: taps.append(r)), \
                patch.object(ctrl, "_input_text_adb", side_effect=lambda s, t: typed.append(t)), \
                patch.object(mumu, "_random_human_delay", return_value=3.0), \
                patch.object(mumu.time, "sleep"):
            filled, submitted = ctrl.complete_chrome_password_page(
                "127.0.0.1:16416",
                "SecretBasePass",
                on_progress=logs.append,
            )

        self.assertTrue(filled)
        self.assertTrue(submitted)
        self.assertEqual(typed, ["SecretBasePass@123"])
        self.assertEqual(taps, [(64, 360, 836, 448), (64, 648, 836, 740)])
        self.assertFalse(any("SecretBasePass" in line for line in logs))

    def test_open_mumu_chrome_signup_runs_email_and_password_after_birthday(self):
        from datetime import date

        ctrl = Mock(spec=mumu.MuMuController)
        ctrl.ensure_vm_running.return_value = ("127.0.0.1:16416", "Android Device-1")
        ctrl.open_chrome_url.return_value = "com.android.chromium"
        ctrl.complete_chrome_birthday_page.return_value = date(1995, 5, 15)
        ctrl.complete_chrome_email_page.return_value = True
        ctrl.complete_chrome_password_page.return_value = (True, True)

        session = mumu.open_mumu_chrome_signup(
            "1",
            email="first@outlook.com",
            password="OrigPass",
            controller=ctrl,
        )

        self.assertEqual(session.email, "first@outlook.com")
        self.assertTrue(session.email_submitted)
        self.assertTrue(session.password_filled)
        self.assertTrue(session.password_submitted)
        ctrl.complete_chrome_birthday_page.assert_called_once()
        ctrl.complete_chrome_email_page.assert_called_once_with(
            "127.0.0.1:16416", "first@outlook.com", timeout=45.0, on_progress=None
        )
        ctrl.complete_chrome_password_page.assert_called_once_with(
            "127.0.0.1:16416", "OrigPass", submit=True, timeout=35.0, on_progress=None
        )

    def test_numbered_reg_row_extracts_exact_email_password_and_clean_line(self):
        from profile_manager import _parse_registration_line

        row = "1. OstenbergWilbourn30@outlook.com|bmhuah4717|M.C529_TOKEN|9e5f94bc"
        acc = _parse_registration_line(row, 1)
        self.assertEqual(acc.exact_email, "OstenbergWilbourn30@outlook.com")
        self.assertEqual(acc.email, "ostenbergwilbourn30@outlook.com")
        self.assertEqual(acc.password, "bmhuah4717")
        self.assertEqual(acc.clean_line, "OstenbergWilbourn30@outlook.com|bmhuah4717|M.C529_TOKEN|9e5f94bc")

    def test_select_fresh_otp_enforces_plus_minus_ten_minutes_and_extracts_5_or_6_digits(self):
        from datetime import datetime

        now = datetime(2026, 11, 23, 1, 45, 35)
        old_card = "noreply@account.tiktok.com\n19:56 - 20/11/2026\n620192 là mã xác minh của bạn\nCode: 620192"
        eleven_min_ago = "noreply@account.tiktok.com\n01:34 - 23/11/2026\n111111 là mã xác minh của bạn\nCode: 111111"
        ten_min_ago = "noreply@account.tiktok.com\n01:35 - 23/11/2026\n54321 là mã xác minh của bạn\nCode: 54321"
        two_min_ago = "noreply@account.tiktok.com\n01:43 - 23/11/2026\nVerification code: 98765"
        plus_ten_min = "noreply@account.tiktok.com\n01:55 - 23/11/2026\nCode: 045678"

        # Cards outside +/- 10 minutes -> rejected (None)
        self.assertIsNone(mumu._select_fresh_otp_from_mail_cards([old_card, eleven_min_ago], reference_now=now))

        # -10 minutes matches with 5-digit code
        m1 = mumu._select_fresh_otp_from_mail_cards([old_card, ten_min_ago], reference_now=now)
        self.assertIsNotNone(m1)
        self.assertEqual(m1.code, "54321")

        # -2 minutes matches with 5-digit code (like real 02:34 vs 02:36 run)
        m2 = mumu._select_fresh_otp_from_mail_cards([two_min_ago], reference_now=now)
        self.assertIsNotNone(m2)
        self.assertEqual(m2.code, "98765")

        # +10 minutes matches with 6-digit code preserving leading zero
        m3 = mumu._select_fresh_otp_from_mail_cards([plus_ten_min], reference_now=now)
        self.assertIsNotNone(m3)
        self.assertEqual(m3.code, "045678")

        # Midnight rollover: PC at 00:05:15, email at 23:55 previous day -> within -10 min!
        midnight_now = datetime(2026, 11, 23, 0, 5, 15)
        prev_day_mail = "noreply@account.tiktok.com\n23:55 - 22/11/2026\nCode: 778899"
        m4 = mumu._select_fresh_otp_from_mail_cards([prev_day_mail], reference_now=midnight_now)
        self.assertIsNotNone(m4)
        self.assertEqual(m4.code, "778899")

    def test_parse_otp_page_finds_six_box_input_and_red_button_scan_in_png(self):
        import io
        from PIL import Image

        otp_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/email/digit-code' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Enter 6-digit code' bounds='[64,296][836,344]' />"
            "<node class='android.view.View' clickable='true' bounds='[64,410][836,506]'>"
            "<node class='android.widget.EditText' bounds='[0,0][0,0]' />"
            "<node class='android.widget.TextView' text='' bounds='[64,410][176,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[196,410][308,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[328,410][440,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[460,410][572,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[592,410][704,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[724,410][836,506]' />"
            "</node>"
            "</hierarchy>"
        )
        state = mumu._parse_chrome_otp_page(otp_xml)
        self.assertTrue(state.is_otp_page)
        self.assertEqual(state.code_input_bounds, (64, 410, 176, 506))

        # Verify red button scanner finds a wide TikTok-red button below y=380
        im = Image.new("RGB", (900, 1600), (255, 255, 255))
        for x in range(64, 836):
            for y in range(650, 740):
                im.putpixel((x, y), (254, 44, 85))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        rect = mumu._find_red_button_rect_in_png(buf.getvalue(), min_y=380)
        self.assertIsNotNone(rect)
        self.assertGreaterEqual(rect[0], 60)
        self.assertLessEqual(rect[2], 840)
        self.assertGreaterEqual(rect[1], 645)
        self.assertLessEqual(rect[3], 748)

    def test_read_otp_from_socialautopro_tab_and_submit_on_tiktok_otp_page(self):
        from datetime import datetime

        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        social_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='socialautopro.com/tools/hotmail-oauth' bounds='[168,54][692,154]' />"
            "<node class='android.widget.Button' text='Server V2' bounds='[452,582][814,646]' />"
            "<node class='android.widget.EditText' text='' bounds='[78,728][822,908]' />"
            "<node class='android.widget.Button' text='Đọc Email (1)' bounds='[78,940][822,1018]' />"
            "<node class='android.widget.TextView' text='OstenbergWilbourn30@outlook.com' bounds='[102,1142][558,1176]' />"
            "</hierarchy>"
        )
        now = datetime.now()
        fresh_card = (
            f"noreply@account.tiktok.com\n{now:%H:%M - %d/%m/%Y}\n"
            "620192 là mã xác minh của bạn\nCode: 620192"
        )
        taps = []
        chunked_typed = []
        sleeps = []

        with patch.object(ctrl, "open_chrome_url", return_value="com.android.chromium") as open_url, \
                patch.object(ctrl, "dump_ui_xml", return_value=social_xml), \
                patch.object(ctrl, "_tap_rect", side_effect=lambda s, r: taps.append(r)), \
                patch.object(ctrl, "_input_text_adb_chunked", side_effect=lambda s, t: chunked_typed.append(t)), \
                patch.object(ctrl, "_read_socialautopro_mail_cards_dom", return_value=[fresh_card]), \
                patch.object(ctrl, "_close_socialautopro_tabs_and_focus_tiktok", return_value=True) as close_tab, \
                patch.object(mumu, "_random_human_delay", return_value=3.0) as rnd, \
                patch.object(mumu.time, "sleep", side_effect=lambda s: sleeps.append(s)):
            code = ctrl.read_otp_from_socialautopro_tab(
                "127.0.0.1:16416",
                "1. OstenbergWilbourn30@outlook.com|bmhuah4717|TOKEN|CLIENT",
                chrome_package="com.android.chromium",
                mail_wait_seconds=30.0,
            )

        self.assertEqual(code, "620192")
        open_url.assert_called_once()
        self.assertEqual(open_url.call_args.args[1], mumu.SOCIALAUTOPRO_MAIL_URL)
        self.assertEqual(chunked_typed, ["OstenbergWilbourn30@outlook.com|bmhuah4717|TOKEN|CLIENT"])
        self.assertIn(30.0, sleeps)
        self.assertEqual(rnd.call_count, 4)  # before V2, before input, before read, before close tab
        close_tab.assert_called_once_with("127.0.0.1:16416")
        self.assertEqual(taps[0], (452, 582, 814, 646))  # Server V2
        self.assertEqual(taps[1], (78, 728, 822, 908))   # Textarea
        self.assertEqual(taps[2], (78, 940, 822, 1018))  # Đọc Email

        # Now verify complete_chrome_otp_page waits 2-5s, types code, waits 2-5s, clicks red button
        otp_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/email/digit-code' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Enter 6-digit code' bounds='[64,296][836,344]' />"
            "<node class='android.view.View' clickable='true' bounds='[64,410][836,506]'>"
            "<node class='android.widget.EditText' bounds='[0,0][0,0]' />"
            "<node class='android.widget.TextView' text='' bounds='[64,410][176,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[196,410][308,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[328,410][440,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[460,410][572,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[592,410][704,506]' />"
            "<node class='android.widget.TextView' text='' bounds='[724,410][836,506]' />"
            "</node>"
            "<node class='android.widget.Button' text='Next' bounds='[64,650][836,740]' />"
            "</hierarchy>"
        )
        otp_taps = []
        otp_typed = []
        with patch.object(ctrl, "dump_ui_xml", return_value=otp_xml), \
                patch.object(ctrl, "_tap_rect", side_effect=lambda s, r: otp_taps.append(r)), \
                patch.object(ctrl, "_input_text_adb", side_effect=lambda s, t: otp_typed.append(t)), \
                patch.object(ctrl, "_find_otp_red_button_rect", return_value=(64, 650, 836, 740)), \
                patch.object(mumu, "_random_human_delay", return_value=2.5) as otp_rnd, \
                patch.object(mumu.time, "sleep"):
            ok = ctrl.complete_chrome_otp_page("127.0.0.1:16416", "620192")

        self.assertTrue(ok)
        self.assertEqual(otp_typed, ["620192"])
        self.assertEqual(otp_rnd.call_count, 2)  # wait 2-5s before enter code, wait 2-5s before click red button
        self.assertEqual(otp_taps, [(64, 410, 176, 506), (64, 650, 836, 740)])

    def test_open_mumu_chrome_signup_chains_otp_step_when_registration_line_is_provided(self):
        from datetime import date

        ctrl = Mock(spec=mumu.MuMuController)
        ctrl.ensure_vm_running.return_value = ("127.0.0.1:16416", "Android Device-1")
        ctrl.detect_vm_proxy_label.return_value = "Proxy tĩnh (IP: 42.112.1.2) (MuMu #1)"
        ctrl.open_chrome_url.return_value = "com.android.chromium"
        ctrl.complete_chrome_birthday_page.return_value = date(1996, 8, 26)
        ctrl.complete_chrome_email_page.return_value = True
        ctrl.complete_chrome_password_page.return_value = (True, True)
        ctrl.complete_chrome_otp_via_socialautopro.return_value = ("620192", True)
        ctrl.complete_chrome_username_page.return_value = ("zusernameabCD1234", True)

        session = mumu.open_mumu_chrome_signup(
            "1",
            registration_line="1. OstenbergWilbourn30@outlook.com|bmhuah4717|TOKEN|CLIENT",
            controller=ctrl,
        )

        self.assertEqual(session.email, "OstenbergWilbourn30@outlook.com")
        self.assertEqual(session.otp_code, "620192")
        self.assertTrue(session.otp_submitted)
        self.assertEqual(session.username, "zusernameabCD1234")
        self.assertTrue(session.username_submitted)
        self.assertEqual(session.proxy, "Proxy tĩnh (IP: 42.112.1.2) (MuMu #1)")
        ctrl.complete_chrome_email_page.assert_called_once_with(
            "127.0.0.1:16416", "OstenbergWilbourn30@outlook.com", timeout=45.0, on_progress=None
        )
        ctrl.complete_chrome_password_page.assert_called_once_with(
            "127.0.0.1:16416", "bmhuah4717", submit=True, timeout=35.0, on_progress=None
        )
        ctrl.complete_chrome_otp_via_socialautopro.assert_called_once_with(
            "127.0.0.1:16416",
            "OstenbergWilbourn30@outlook.com|bmhuah4717|TOKEN|CLIENT",
            chrome_package="com.android.chromium",
            email="OstenbergWilbourn30@outlook.com",
            mail_wait_seconds=30.0,
            on_progress=None,
        )
        ctrl.complete_chrome_username_page.assert_called_once_with(
            "127.0.0.1:16416",
            username=None,
            timeout=45.0,
            on_progress=None,
        )

    def test_generate_mumu_username_uses_lowercase_letters_and_digits_only(self):
        samples = [mumu.generate_mumu_username() for _ in range(80)]
        for uname in samples:
            self.assertRegex(uname, r"^zusername[a-z0-9]{8}$")
        joined_suffixes = "".join(u[len("zusername") :] for u in samples)
        self.assertFalse(any(ch.isupper() for ch in joined_suffixes))
        self.assertTrue(any(ch.islower() for ch in joined_suffixes))
        self.assertTrue(any(ch.isdigit() for ch in joined_suffixes))

    def test_complete_chrome_username_page_waits_enters_username_and_clicks_signup(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        username_empty_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/signup/create-username' bounds='[168,54][692,154]' />"
            "<node class='android.widget.TextView' text='Skip' bounds='[24,180][100,230]' />"
            "<node class='android.widget.TextView' text='Sign up' bounds='[300,160][600,248]' />"
            "<node class='android.widget.TextView' text='Create username' bounds='[64,296][836,344]' />"
            "<node class='android.widget.EditText' text='' bounds='[64,420][836,508]' />"
            "<node class='android.widget.Button' text='Sign up' enabled='false' bounds='[64,590][836,682]' />"
            "</hierarchy>"
        )
        username_filled_xml = username_empty_xml.replace("text=''", "text='zusernameabCD1234'").replace(
            "enabled='false'", "enabled='true'"
        )
        done_xml = (
            "<hierarchy>"
            "<node class='android.widget.EditText' resource-id='com.android.chromium:id/url_bar' "
            "text='www.tiktok.com/foryou' bounds='[168,54][692,154]' />"
            "</hierarchy>"
        )
        dumps = [username_empty_xml, username_empty_xml, username_filled_xml, username_filled_xml, done_xml]
        taps = []
        typed = []
        delays = []

        with patch.object(ctrl, "dump_ui_xml", side_effect=dumps), \
                patch.object(ctrl, "_tap_rect", side_effect=lambda s, r: taps.append(r)), \
                patch.object(ctrl, "_input_text_adb", side_effect=lambda s, t: typed.append(t)), \
                patch.object(mumu, "generate_mumu_username", return_value="zusernameabCD1234"), \
                patch.object(mumu, "_random_human_delay", side_effect=lambda a=2.0, b=5.0: (delays.append((a, b)) or 3.0)), \
                patch.object(mumu.time, "sleep"):
            uname, submitted = ctrl.complete_chrome_username_page("127.0.0.1:16416")

        self.assertEqual(uname, "zusernameabCD1234")
        self.assertTrue(submitted)
        self.assertEqual(typed, ["zusernameabCD1234"])
        self.assertEqual(delays, [(2.0, 5.0), (2.0, 5.0)])
        self.assertEqual(taps, [(64, 420, 836, 508), (64, 590, 836, 682)])

    def test_open_mumu_chrome_signup_updates_excel_at_every_step_and_logs_all_fields_on_success_and_failure(self):
        from datetime import date
        import openpyxl
        from excel_tracker import AccountTracker, LIVE_NEW, STATUS_REG_FAILED

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            tracker = AccountTracker(data_dir)
            log_path = data_dir / "run.log"

            # 1) Full success path: Excel + run.log contain all columns/fields
            ctrl = Mock(spec=mumu.MuMuController)
            ctrl.ensure_vm_running.return_value = ("127.0.0.1:16416", "Android Device-1")
            ctrl.detect_vm_proxy_label.return_value = "1.2.3.4:8080 | IP: 42.112.1.9 (MuMu #1)"
            ctrl.open_chrome_url.return_value = "com.android.chromium"
            ctrl.complete_chrome_birthday_page.return_value = date(1995, 7, 14)
            ctrl.complete_chrome_email_page.return_value = True
            ctrl.complete_chrome_password_page.return_value = (True, True)
            ctrl.complete_chrome_otp_via_socialautopro.return_value = ("620192", True)
            ctrl.complete_chrome_username_page.return_value = ("zusernameabCD1234", True)

            raw_row = "1. OstenbergWilbourn30@outlook.com|bmhuah4717|TOKEN_OK|CLIENT_ID"
            session = mumu.open_mumu_chrome_signup(
                "1",
                email="OstenbergWilbourn30@outlook.com",
                password="bmhuah4717",
                registration_line="OstenbergWilbourn30@outlook.com|bmhuah4717|TOKEN_OK|CLIENT_ID",
                raw_reg_line=raw_row,
                tracker=tracker,
                log_path=log_path,
                controller=ctrl,
            )
            self.assertEqual(session.username, "zusernameabCD1234")
            self.assertTrue(session.username_submitted)

            wb = openpyxl.load_workbook(tracker.excel_path)
            ws = wb.active
            headers = [c.value for c in ws[1]]
            row2 = [c.value for c in ws[2]]
            row_map = dict(zip(headers, row2))
            self.assertEqual(row_map["Email"], "ostenbergwilbourn30@outlook.com")
            self.assertEqual(row_map["Mật khẩu TikTok"], "bmhuah4717@123")
            self.assertEqual(row_map["Username"], "@zusernameabCD1234")
            self.assertEqual(row_map["Link kênh"], "https://www.tiktok.com/@zusernameabCD1234")
            self.assertEqual(row_map["Ngày sinh"], "14/07/1995")
            self.assertEqual(row_map["Proxy"], "1.2.3.4:8080 | IP: 42.112.1.9 (MuMu #1)")
            self.assertEqual(row_map["Profile ID"], "MuMu #1 (Android Device-1)")
            self.assertEqual(row_map["Kết quả đăng ký"], "Thành công")
            self.assertEqual(row_map["Trạng thái sống/chết"], LIVE_NEW)
            self.assertEqual(row_map["Dòng reg.txt (đầy đủ)"], raw_row)
            self.assertIn("Hoàn tất đăng ký", row_map["Giai đoạn / Log cuối"])

            # 2) Failure mid-way at OTP step: Excel + run.log record exact failing step & collected fields
            ctrl_fail = Mock(spec=mumu.MuMuController)
            ctrl_fail.ensure_vm_running.return_value = ("127.0.0.1:16416", "Android Device-1")
            ctrl_fail.detect_vm_proxy_label.return_value = "Proxy tĩnh IP 9.9.9.9 (MuMu #1)"
            ctrl_fail.open_chrome_url.return_value = "com.android.chromium"
            ctrl_fail.complete_chrome_birthday_page.return_value = date(1998, 3, 21)
            ctrl_fail.complete_chrome_email_page.return_value = True
            ctrl_fail.complete_chrome_password_page.return_value = (True, True)

            def fail_in_otp(*args, **kwargs):
                if kwargs.get("on_stage"):
                    kwargs["on_stage"](mumu.S_READ_MAIL, "Đang đọc mail")
                raise mumu.MuMuError("Không tìm thấy thư khớp ± 1 phút")

            ctrl_fail.complete_chrome_otp_via_socialautopro.side_effect = fail_in_otp

            with self.assertRaises(mumu.MuMuError):
                mumu.open_mumu_chrome_signup(
                    "1",
                    email="FailUser@outlook.com",
                    password="FailPass1",
                    registration_line="FailUser@outlook.com|FailPass1|TOKEN|CLIENT",
                    raw_reg_line="2. FailUser@outlook.com|FailPass1|TOKEN|CLIENT",
                    tracker=tracker,
                    log_path=log_path,
                    controller=ctrl_fail,
                )

            rec_fail = tracker.get("failuser@outlook.com")
            self.assertIsNotNone(rec_fail)
            self.assertEqual(rec_fail["tiktok_password"], "FailPass1@123")
            self.assertEqual(rec_fail["birthday"], "21/03/1998")
            self.assertEqual(rec_fail["proxy"], "Proxy tĩnh IP 9.9.9.9 (MuMu #1)")
            self.assertEqual(rec_fail["reg_result"], "Thất bại")
            self.assertEqual(rec_fail["live_status"], STATUS_REG_FAILED)
            self.assertIn("Không lấy được mã OTP", rec_fail["stage"])
            self.assertIn("read_mail", rec_fail["note"])

            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("[THÀNH CÔNG]", log_text)
            self.assertIn("bmhuah4717@123", log_text)
            self.assertIn("@zusernameabCD1234", log_text)
            self.assertIn("[THẤT BẠI] Lỗi tại bước=read_mail", log_text)
            self.assertIn("FailPass1@123", log_text)
            self.assertIn("Proxy tĩnh IP 9.9.9.9 (MuMu #1)", log_text)

    def test_processed_row_is_deleted_from_reg_txt_immediately_after_each_run(self):
        from datetime import date

        with tempfile.TemporaryDirectory() as tmp:
            reg_path = Path(tmp) / "reg.txt"
            row1 = "1. FirstUser@outlook.com|PassOne1|TOK1|CID1"
            row2 = "2. SecondUser@outlook.com|PassTwo2|TOK2|CID2"
            row3 = "3. ThirdUser@outlook.com|PassThree3|TOK3|CID3"
            reg_path.write_text(f"{row1}\n{row2}\n{row3}\n", encoding="utf-8")

            # Run 1 succeeds -> row1 deleted immediately, row2 & row3 remain
            ctrl_ok = Mock(spec=mumu.MuMuController)
            ctrl_ok.ensure_vm_running.return_value = ("127.0.0.1:16416", "Device-1")
            ctrl_ok.detect_vm_proxy_label.return_value = "Proxy #1"
            ctrl_ok.open_chrome_url.return_value = "com.android.chromium"
            ctrl_ok.complete_chrome_birthday_page.return_value = date(1994, 4, 10)
            ctrl_ok.complete_chrome_email_page.return_value = True
            ctrl_ok.complete_chrome_password_page.return_value = (True, True)
            ctrl_ok.complete_chrome_otp_via_socialautopro.return_value = ("123456", True)
            ctrl_ok.complete_chrome_username_page.return_value = ("zusernameAb12Cd34", True)

            reg_updates = []
            mumu.open_mumu_chrome_signup(
                "1",
                email="FirstUser@outlook.com",
                password="PassOne1",
                registration_line="FirstUser@outlook.com|PassOne1|TOK1|CID1",
                raw_reg_line=row1,
                reg_file_path=reg_path,
                on_reg_updated=lambda: reg_updates.append("updated"),
                controller=ctrl_ok,
            )
            self.assertEqual(reg_path.read_text(encoding="utf-8").splitlines(), [row2, row3])
            self.assertEqual(len(reg_updates), 1)

            # Run 2 fails mid-way -> row2 ALSO deleted immediately, ONLY row3 remains
            ctrl_fail = Mock(spec=mumu.MuMuController)
            ctrl_fail.ensure_vm_running.return_value = ("127.0.0.1:16416", "Device-1")
            ctrl_fail.detect_vm_proxy_label.return_value = "Proxy #1"
            ctrl_fail.open_chrome_url.return_value = "com.android.chromium"
            ctrl_fail.complete_chrome_birthday_page.return_value = date(1995, 5, 11)
            ctrl_fail.complete_chrome_email_page.side_effect = mumu.MuMuError("Email lỗi")

            with self.assertRaises(mumu.MuMuError):
                mumu.open_mumu_chrome_signup(
                    "1",
                    email="SecondUser@outlook.com",
                    password="PassTwo2",
                    registration_line="SecondUser@outlook.com|PassTwo2|TOK2|CID2",
                    raw_reg_line=row2,
                    reg_file_path=reg_path,
                    on_reg_updated=lambda: reg_updates.append("updated"),
                    controller=ctrl_fail,
                )
            self.assertEqual(reg_path.read_text(encoding="utf-8").splitlines(), [row3])
            self.assertEqual(len(reg_updates), 2)

    def test_open_chrome_incognito_url_launches_incognito_and_navigates_to_tiktok(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        adb_calls = []
        incognito_bar_xml = (
            "<hierarchy>"
            "<node resource-id='com.android.chromium:id/location_bar_incognito_badge' content-desc='Incognito mode' bounds='[104,80][168,128]' />"
            "<node resource-id='com.android.chromium:id/url_bar' text='Search or type web address' bounds='[232,54][692,154]' />"
            "</hierarchy>"
        )
        navigated_xml = (
            "<hierarchy>"
            "<node resource-id='com.android.chromium:id/location_bar_incognito_badge' content-desc='Incognito mode' bounds='[104,80][168,128]' />"
            "<node resource-id='com.android.chromium:id/url_bar' text='www.tiktok.com/signup' bounds='[232,54][692,154]' />"
            "</hierarchy>"
        )
        dumps = [incognito_bar_xml, incognito_bar_xml, incognito_bar_xml, navigated_xml]
        typed = []
        events = []

        def fake_adb(serial, *args, timeout=120):
            adb_calls.append(args)
            if args == ("shell", "pm", "list", "packages"):
                return Mock(returncode=0, stdout="package:com.android.chromium\n", stderr="")
            return Mock(returncode=0, stdout="Starting: Intent {}\n", stderr="")

        def fake_sleep(sec):
            events.append(("sleep", sec))

        def fake_type(s, t):
            typed.append(t)
            events.append(("type", t))

        with patch.object(ctrl, "_adb", side_effect=fake_adb), \
                patch.object(ctrl, "dismiss_chrome_first_run_if_needed", return_value=False), \
                patch.object(ctrl, "dump_ui_xml", side_effect=dumps), \
                patch.object(ctrl, "_input_text_adb", side_effect=fake_type), \
                patch.object(mumu.time, "sleep", side_effect=fake_sleep):
            pkg = ctrl.open_chrome_url("127.0.0.1:16384", mumu.TIKTOK_SIGNUP_URL, incognito=True)

        self.assertEqual(pkg, "com.android.chromium")
        self.assertEqual(typed, [mumu.TIKTOK_SIGNUP_URL])
        self.assertIn(("sleep", 10.0), events)
        self.assertLess(events.index(("sleep", 10.0)), events.index(("type", mumu.TIKTOK_SIGNUP_URL)))
        self.assertTrue(
            any(
                args[:4] == ("shell", "am", "start", "-n")
                and "IncognitoTabLauncher" in args[4]
                for args in adb_calls
            )
        )
        self.assertIn(("shell", "input", "keyevent", "66"), adb_calls)

    def test_cleanup_chrome_and_shutdown_vm_stops_all_apps_clears_chrome_and_shuts_down_without_deleting(self):
        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        adb_calls = []
        mumu_calls = []

        def fake_adb(serial, *args, timeout=120):
            adb_calls.append(args)
            if args == ("shell", "pm", "list", "packages", "-3"):
                return Mock(returncode=0, stdout="package:com.android.chromium\npackage:com.example.otherapp\n", stderr="")
            return Mock(returncode=0, stdout="Success\n", stderr="")

        info_responses = [
            {"is_process_started": True},
            {"is_process_started": False},
        ]

        def fake_mumu(*args, timeout=120):
            mumu_calls.append(args)
            if args[:2] == ("info", "-v"):
                return info_responses.pop(0)
            return {"errcode": 0}

        with patch.object(ctrl, "_adb", side_effect=fake_adb), \
                patch.object(ctrl, "_mumu", side_effect=fake_mumu), \
                patch.object(mumu.time, "sleep"):
            ctrl.cleanup_chrome_and_shutdown_vm("0", "127.0.0.1:16384", "com.android.chromium")

        self.assertIn(("shell", "am", "kill-all"), adb_calls)
        self.assertIn(("shell", "am", "force-stop", "com.android.chromium"), adb_calls)
        self.assertIn(("shell", "am", "force-stop", "com.example.otherapp"), adb_calls)
        self.assertIn(("shell", "pm", "clear", "com.android.chromium"), adb_calls)
        # Never clear data of non-Chrome apps, and never delete the VM!
        self.assertNotIn(("shell", "pm", "clear", "com.example.otherapp"), adb_calls)
        self.assertIn(("control", "-v", "0", "shutdown"), mumu_calls)
        self.assertFalse(any(args[0] == "delete" for args in mumu_calls))

    def test_open_mumu_chrome_signup_calls_cleanup_and_shutdown_after_final_signup(self):
        from datetime import date

        ctrl = Mock(spec=mumu.MuMuController)
        ctrl.ensure_vm_running.return_value = ("127.0.0.1:16384", "Android Device")
        ctrl.detect_vm_proxy_label.return_value = "Proxy #0"
        ctrl.open_chrome_url.return_value = "com.android.chromium"
        ctrl.complete_chrome_birthday_page.return_value = date(1996, 8, 26)
        ctrl.complete_chrome_email_page.return_value = True
        ctrl.complete_chrome_password_page.return_value = (True, True)
        ctrl.complete_chrome_otp_via_socialautopro.return_value = ("620192", True)
        ctrl.complete_chrome_username_page.return_value = ("zusernameabCD1234", True)

        session = mumu.open_mumu_chrome_signup(
            "0",
            registration_line="1. User@outlook.com|Pass123|TOK|CID",
            controller=ctrl,
        )

        self.assertTrue(session.incognito)
        self.assertTrue(session.vm_shut_down)
        ctrl.open_chrome_url.assert_called_once_with(
            "127.0.0.1:16384", url=mumu.TIKTOK_SIGNUP_URL, incognito=True, on_progress=None
        )
        ctrl.cleanup_chrome_and_shutdown_vm.assert_called_once_with(
            "0", "127.0.0.1:16384", "com.android.chromium", on_progress=None
        )
        ctrl.shutdown_and_delete_vm.assert_not_called()

    def test_random_mumu_birthday_bounds_and_scroll_order_month_day_year_with_2_to_5s_waits(self):
        from datetime import date

        samples = [mumu.random_mumu_birthday() for _ in range(200)]
        for d in samples:
            self.assertGreaterEqual(d.day, 1)
            self.assertLessEqual(d.day, 28)
            self.assertGreaterEqual(d.month, 1)
            self.assertLessEqual(d.month, 12)
            self.assertGreaterEqual(d.year, 1990)
            self.assertLessEqual(d.year, 2005)
        self.assertTrue(any(d.year >= 2001 for d in samples))

        # Verify Month swipe uses slow zero-fling drag (>= 480ms) so it never ping-pongs
        month_wheel = mumu.BirthdayWheelColumn(
            kind="month",
            bounds=(40, 600, 300, 1100),
            center_y=850,
            item_height=90,
            current_value=1,
            ascending=True,
            visible_items={1: (40, 805, 300, 895), 2: (40, 895, 300, 985), 3: (40, 985, 300, 1075)},
        )
        # Target far (August = 8, remaining = 7 < 14) -> controlled slow drag (>= 480ms), NOT a 210ms fling!
        _, _, _, _, dur_far, _ = mumu._compute_wheel_swipe(month_wheel, 8)
        self.assertGreaterEqual(dur_far, 480)
        # Target already visible (March = 3) -> direct slow drag from target_cy (1030) up toward center_y (850)
        _, y1_vis, _, y2_vis, dur_vis, _ = mumu._compute_wheel_swipe(month_wheel, 3)
        self.assertGreaterEqual(dur_vis, 520)
        self.assertGreater(y1_vis, y2_vis)

        ctrl = mumu.MuMuController(manager_path=Path("MuMuManager.exe"), adb_path=Path("adb.exe"))
        ready_state = mumu.BirthdayPageState(
            is_birthday_page=True,
            year_wheel=month_wheel,
            month_wheel=month_wheel,
            day_wheel=month_wheel,
            next_button_bounds=(64, 700, 836, 790),
        )
        done_state = mumu.BirthdayPageState(is_birthday_page=False)
        events = []

        def fake_scroll(serial, field, target_value, **kwargs):
            events.append(("scroll", field, target_value))
            return target_value

        def fake_delay(min_s=2.0, max_s=5.0):
            events.append(("wait", min_s, max_s))
            return 3.0

        with patch.object(ctrl, "dump_ui_xml", return_value="<hierarchy/>"), \
                patch.object(mumu, "_parse_chrome_birthday_page", side_effect=[ready_state, ready_state, done_state]), \
                patch.object(ctrl, "scroll_chrome_birthday_wheel", side_effect=fake_scroll), \
                patch.object(ctrl, "_tap_rect", side_effect=lambda s, r: events.append(("tap_next", r))), \
                patch.object(mumu, "_random_human_delay", side_effect=fake_delay), \
                patch.object(mumu.time, "sleep"):
            chosen = ctrl.complete_chrome_birthday_page("127.0.0.1:16384", birthday=date(2003, 9, 17))

        self.assertEqual(chosen, date(2003, 9, 17))
        self.assertEqual(
            events,
            [
                ("scroll", "month", 9),
                ("wait", 2.0, 5.0),
                ("scroll", "day", 17),
                ("wait", 2.0, 5.0),
                ("scroll", "year", 2003),
                ("tap_next", (64, 700, 836, 790)),
            ],
        )

    def test_failed_txt_deduplicates_identical_and_renumbered_rows(self):
        from datetime import date
        from profile_manager import append_unique_line_atomic

        with tempfile.TemporaryDirectory() as tmp:
            failed_path = Path(tmp) / "failed.txt"
            row_a1 = "1. SameUser@outlook.com|PassA|TOK_A|CID_A"
            row_a2 = "2. SameUser@outlook.com|PassA|TOK_A|CID_A"
            row_a_plain = "SameUser@outlook.com|PassA|TOK_A|CID_A"
            row_b = "3. OtherUser@outlook.com|PassB|TOK_B|CID_B"

            self.assertTrue(append_unique_line_atomic(failed_path, row_a1))
            self.assertFalse(append_unique_line_atomic(failed_path, row_a1))
            self.assertFalse(append_unique_line_atomic(failed_path, row_a2))
            self.assertFalse(append_unique_line_atomic(failed_path, row_a_plain))
            self.assertTrue(append_unique_line_atomic(failed_path, row_b))
            self.assertEqual(failed_path.read_text(encoding="utf-8").splitlines(), [row_a1, row_b])

            # Also verify repeated failures in open_mumu_chrome_signup never duplicate failed.txt
            ctrl_fail = Mock(spec=mumu.MuMuController)
            ctrl_fail.ensure_vm_running.return_value = ("127.0.0.1:16384", "Device-0")
            ctrl_fail.detect_vm_proxy_label.return_value = "Proxy #0"
            ctrl_fail.open_chrome_url.return_value = "com.android.chromium"
            ctrl_fail.complete_chrome_birthday_page.return_value = date(1997, 6, 12)
            ctrl_fail.complete_chrome_email_page.side_effect = mumu.MuMuError("Email bị lỗi")

            for _ in range(3):
                with self.assertRaises(mumu.MuMuError):
                    mumu.open_mumu_chrome_signup(
                        "0",
                        email="SameUser@outlook.com",
                        password="PassA",
                        registration_line=row_a_plain,
                        raw_reg_line=row_a1,
                        failed_log_path=failed_path,
                        controller=ctrl_fail,
                    )

            self.assertEqual(failed_path.read_text(encoding="utf-8").splitlines(), [row_a1, row_b])

    def test_option1_batch_clones_template_rotates_proxies_and_deletes_only_temp_vms(self):
        from datetime import date
        from excel_tracker import AccountTracker
        from proxy_relay import parse_proxy_line

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reg_path = tmp_path / "reg.txt"
            failed_path = tmp_path / "failed.txt"
            registered_path = tmp_path / "registered.txt"
            log_path = tmp_path / "run.log"
            tracker = AccountTracker(tmp_path / "data")

            rows = [
                ("Acc1@outlook.com", "pw1", "Acc1@outlook.com|pw1|TOK1|CID1", "Acc1@outlook.com|pw1|TOK1|CID1"),
                ("Acc2@outlook.com", "pw2", "Acc2@outlook.com|pw2|TOK2|CID2", "Acc2@outlook.com|pw2|TOK2|CID2"),
                ("Acc3@outlook.com", "pw3", "Acc3@outlook.com|pw3|TOK3|CID3", "Acc3@outlook.com|pw3|TOK3|CID3"),
            ]
            reg_path.write_text("\n".join(r[3] for r in rows) + "\n", encoding="utf-8")

            p1 = parse_proxy_line("183.81.64.126:43437:u1:p1")
            p2 = parse_proxy_line("113.186.153.153:14552:u2:p2")

            class _FakeRelay:
                def __init__(self, initial):
                    self.port = 19999
                    self.upstreams = []
                    self.closed = False
                    self.current = initial

                def start(self):
                    return self

                def set_upstream(self, proxy):
                    self.current = proxy
                    self.upstreams.append(proxy.host)

                def close(self):
                    self.closed = True

            relay_holder = {}

            def _make_relay(initial):
                r = _FakeRelay(initial)
                relay_holder["relay"] = r
                return r

            ctrl = Mock(spec=mumu.MuMuController)
            clone_counter = {"n": 0}
            active_clones: set[str] = set()
            deleted_vms: list[str] = []

            def _get_vm_info(idx):
                if idx == "0":
                    return mumu.MuMuVMInfo(index="0", name="Template-0", android_version="12.0")
                if idx in active_clones:
                    return mumu.MuMuVMInfo(index=idx, name=f"Clone-{idx}", android_version="12.0")
                return None

            def _clone_template(tpl_idx, randomize_device=True, on_progress=None):
                self.assertEqual(tpl_idx, "0")
                clone_counter["n"] += 1
                new_idx = str(clone_counter["n"])
                active_clones.add(new_idx)
                return new_idx, {"brand": "Xiaomi", "model": "Redmi Note 12", "imei": "864219000000001"}

            def _delete_vm(idx, on_progress=None):
                deleted_vms.append(idx)
                active_clones.discard(idx)

            ctrl.get_vm_info.side_effect = _get_vm_info
            ctrl.clone_template_vm.side_effect = _clone_template
            ctrl.ensure_vm_running.side_effect = lambda idx, **kw: (f"127.0.0.1:{16400 + int(idx)}", f"Clone-{idx}")
            ctrl.attach_local_relay_proxy.side_effect = lambda serial, port, proxy, **kw: proxy.host
            ctrl.open_chrome_url.return_value = "com.android.chromium"
            ctrl.complete_chrome_birthday_page.return_value = date(1998, 5, 14)
            ctrl.complete_chrome_email_page.return_value = True
            ctrl.complete_chrome_password_page.return_value = (True, True)

            otp_calls = {"n": 0}

            def _otp_flow(*args, **kwargs):
                otp_calls["n"] += 1
                if otp_calls["n"] == 2:
                    raise mumu.MuMuError("TikTok yêu cầu giải CAPTCHA sau khi bấm Sign up.")
                return f"12345{otp_calls['n']}", True

            ctrl.complete_chrome_otp_via_socialautopro.side_effect = _otp_flow
            ctrl.complete_chrome_username_page.side_effect = lambda *a, **k: (f"zusernameAb12Cd3{otp_calls['n']}", True)
            ctrl.close_all_apps_and_clear_chrome.return_value = None
            ctrl.shutdown_and_delete_vm.side_effect = _delete_vm

            report = mumu.run_mumu_chrome_option1_batch(
                accounts=rows,
                proxies=[p1, p2],
                template_index="0",
                pause_between_accounts=0.0,
                fail_on_captcha=True,
                reg_file_path=reg_path,
                registered_log_path=registered_path,
                failed_log_path=failed_path,
                tracker=tracker,
                log_path=log_path,
                controller=ctrl,
                relay_factory=_make_relay,
            )

            self.assertEqual(report.total, 3)
            self.assertEqual(report.succeeded, 2)
            self.assertEqual(report.failed, 1)
            self.assertAlmostEqual(report.success_rate, 66.666, places=2)
            self.assertAlmostEqual(report.failure_rate, 33.333, places=2)

            # Template #0 is NEVER deleted; every temp clone (#1, #2, #3) IS deleted even on failure!
            self.assertNotIn("0", deleted_vms)
            self.assertEqual(deleted_vms, ["1", "2", "3"])
            # Proxies rotated round-robin: P1, P2, P1
            self.assertEqual(relay_holder["relay"].upstreams, [p1.host, p2.host, p1.host])
            self.assertTrue(relay_holder["relay"].closed)
            # reg.txt fully consumed; only Acc2 in failed.txt; Acc1 & Acc3 in registered.txt
            self.assertEqual(reg_path.read_text(encoding="utf-8").strip(), "")
            self.assertEqual(failed_path.read_text(encoding="utf-8").splitlines(), [rows[1][3]])
            self.assertEqual(len(registered_path.read_text(encoding="utf-8").splitlines()), 2)
            self.assertIn("CAPTCHA", report.results[1].error)


if __name__ == "__main__":
    unittest.main()
