from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import birthday_automation as automation
import browser_engine as be
from proxy_relay import ProxyConfig


class BrowserEngineTests(unittest.TestCase):
    def test_find_gpm_chromium_core_picks_highest_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "GPMLogin"
            for ver in (124, 142, 137):
                exe = root / "gpm_browser" / f"gpm_browser_chromium_core_{ver}" / "chrome.exe"
                exe.parent.mkdir(parents=True)
                exe.write_text("", encoding="utf-8")

            with patch.object(be, "_gpm_install_roots", return_value=[root]):
                found = be.find_gpm_chromium_core()

            self.assertEqual(found, root / "gpm_browser" / "gpm_browser_chromium_core_142" / "chrome.exe")

    def test_proxy_formatters_for_gpm_and_shardx(self):
        p_http = ProxyConfig("http", "160.250.166.33", 10739)
        self.assertEqual(be.format_gpm_raw_proxy(p_http), "160.250.166.33:10739")
        self.assertEqual(be.format_shardx_proxy(p_http), "http://160.250.166.33:10739")

        p_auth = ProxyConfig("socks5", "1.2.3.4", 1080, "u@1", "p#2")
        self.assertEqual(be.format_gpm_raw_proxy(p_auth), "socks5://1.2.3.4:1080:u@1:p#2")
        self.assertEqual(be.format_shardx_proxy(p_auth), "socks5://u%401:p%232@1.2.3.4:1080")

    def test_launch_gpm_api_creates_starts_and_closes_profile(self):
        probe_resp = Mock(status_code=200)
        create_resp = Mock()
        create_resp.json.return_value = {"success": True, "data": {"id": "gpm-abc"}}
        start_resp = Mock()
        start_resp.json.return_value = {
            "success": True,
            "data": {"remote_debugging_address": "127.0.0.1:54321"},
        }
        close_resp = Mock(status_code=200)

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(be.requests, "get", side_effect=[probe_resp, start_resp, close_resp]) as get, \
                patch.object(be.requests, "post", return_value=create_resp) as post, \
                patch.object(be.time, "sleep"):
            sess = be.launch_managed_browser(
                be.ENGINE_GPM_API,
                profile_dir=Path(tmp),
                email="user@outlook.com",
                proxy=ProxyConfig("http", "160.250.166.33", 10739),
                gpm_api_url="http://127.0.0.1:19995",
            )
            self.assertEqual(sess.cdp_url, "http://127.0.0.1:54321")
            self.assertEqual(sess.external_profile_id, "gpm-abc")
            self.assertEqual(post.call_args.kwargs["json"]["raw_proxy"], "160.250.166.33:10739")
            sess.close()
            self.assertTrue(get.call_args_list[-1].args[0].endswith("/api/v3/profiles/close/gpm-abc"))

    def test_launch_shardbrowser_creates_profile_launches_with_cdp_and_stops(self):
        fake_profile = Mock(id="sb-win-1", config={"timezone": "Europe/Warsaw", "navigator": {"language": "pl-PL"}})
        fake_session = Mock(
            cdp_url="ws://127.0.0.1:51111/devtools/browser/xyz",
            user_data_dir=Path("udd"),
            process=Mock(),
        )
        fake_sdk = Mock()
        fake_sdk.create_profile.return_value = fake_profile
        fake_sdk.launch.return_value = fake_session

        with tempfile.TemporaryDirectory() as tmp, \
                patch("shardx.ShardX", return_value=fake_sdk):
            sess = be.launch_managed_browser(
                be.ENGINE_SHARDBROWSER,
                profile_dir=Path(tmp),
                email="user@outlook.com",
                proxy=ProxyConfig("http", "160.250.166.33", 10739),
            )
            self.assertEqual(sess.cdp_url, "ws://127.0.0.1:51111/devtools/browser/xyz")
            self.assertEqual(sess.external_profile_id, "sb-win-1")
            fake_profile.set_noise.assert_called_once_with("canvas", "audio", "webgl", "fonts")
            self.assertEqual(fake_profile.config["timezone"], "auto")
            self.assertEqual(fake_profile.config["navigator"]["language"], "auto")
            self.assertEqual(fake_profile.config["geolocation"], {"mode": "auto"})
            self.assertEqual(fake_sdk.launch.call_args.kwargs["proxy"], "http://160.250.166.33:10739")
            self.assertTrue(fake_sdk.launch.call_args.kwargs["cdp"])
            sess.close()
            fake_session.stop.assert_called_once()

    def test_connect_profile_supports_direct_cdp_url(self):
        playwright = Mock()
        browser = automation.connect_profile(
            playwright, Path("unused"), timeout=5, cdp_url="ws://127.0.0.1:51111/devtools/browser/xyz"
        )
        self.assertIs(browser, playwright.chromium.connect_over_cdp.return_value)
        self.assertEqual(
            playwright.chromium.connect_over_cdp.call_args.args[0],
            "ws://127.0.0.1:51111/devtools/browser/xyz",
        )


if __name__ == "__main__":
    unittest.main()
