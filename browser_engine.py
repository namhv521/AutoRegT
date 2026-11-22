"""Anti-detect browser launchers: ShardBrowser (shardx) and GPMLogin (API & Chromium Core).

Replaces regular system Chrome so every registration and channel reopen runs in an
isolated anti-detect Chromium engine (ShardBrowser or GPMLogin).
"""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import quote

import requests

from profile_manager import (
    chrome_command,
    close_profile_chrome,
    disable_chrome_password_bubble,
    profile_is_active,
)
from proxy_relay import LocalProxyRelay, PROXY_BYPASS_DEFAULT, ProxyConfig


ENGINE_MUMU_CHROME = "mumu_chrome"
ENGINE_MUMU_ANDROID12 = "mumu_android12"
ENGINE_SHARDBROWSER = "shardbrowser"
ENGINE_GPM_API = "gpm_api"
ENGINE_GPM_CORE = "gpm_core"

DEFAULT_GPM_API_URL = "http://127.0.0.1:19995"

ENGINE_CHOICES = (
    (ENGINE_MUMU_CHROME, "MuMuPlayer có sẵn + Chrome (giữ nguyên proxy tĩnh gắn sẵn)"),
    (ENGINE_MUMU_ANDROID12, "MuMuPlayer Android 12 (TikTok Asia APK — tự tạo & xóa)"),
    (ENGINE_SHARDBROWSER, "ShardBrowser (Chromium 158 Anti-detect — tự động)"),
    (ENGINE_GPM_API, "GPMLogin API (mở profile qua app GPMLogin đang chạy)"),
    (ENGINE_GPM_CORE, "GPMLogin Browser Core (mở trực tiếp chrome core GPM)"),
)
ENGINE_LABEL_TO_KEY = {label: key for key, label in ENGINE_CHOICES}
ENGINE_KEY_TO_LABEL = {key: label for key, label in ENGINE_CHOICES}


class BrowserEngineError(RuntimeError):
    """Safe user-facing error from ShardBrowser or GPMLogin."""


def _gpm_install_roots() -> list[Path]:
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = [
        local_app / "Programs" / "GPMLogin",
        local_app / "GPMLogin",
        Path(r"C:\Program Files\GPMLogin"),
        Path(r"C:\Program Files (x86)\GPMLogin"),
        Path(r"C:\GPMLogin"),
        Path(r"D:\GPMLogin"),
    ]
    return [p for p in candidates if p.is_dir()]


def find_gpm_chromium_core() -> Path | None:
    """Locate the newest installed GPMLogin Chromium core executable (chrome.exe)."""
    found: list[tuple[int, Path]] = []
    for root in _gpm_install_roots():
        browser_dir = root / "gpm_browser"
        if not browser_dir.is_dir():
            continue
        for child in browser_dir.iterdir():
            if not child.is_dir():
                continue
            match = re.match(r"gpm_browser_chromium_core_(\d+)", child.name, re.IGNORECASE)
            exe = child / "chrome.exe"
            if match and exe.is_file():
                found.append((int(match.group(1)), exe))
    if not found:
        return None
    found.sort(key=lambda item: item[0], reverse=True)
    return found[0][1]


def find_gpm_executable() -> Path | None:
    for root in _gpm_install_roots():
        exe = root / "GPMLogin.exe"
        if exe.is_file():
            return exe
    return None


def format_gpm_raw_proxy(proxy: ProxyConfig | None) -> str:
    """Format ProxyConfig into GPMLogin v3 ``raw_proxy`` syntax."""
    if proxy is None:
        return ""
    if proxy.scheme == "socks5":
        if proxy.username is not None:
            return f"socks5://{proxy.host}:{proxy.port}:{proxy.username}:{proxy.password or ''}"
        return f"socks5://{proxy.host}:{proxy.port}"
    if proxy.username is not None:
        return f"{proxy.host}:{proxy.port}:{proxy.username}:{proxy.password or ''}"
    return f"{proxy.host}:{proxy.port}"


def format_shardx_proxy(proxy: ProxyConfig | None) -> str | None:
    """Format ProxyConfig into a URL accepted by ``shardx.parse_proxy``."""
    if proxy is None:
        return None
    if proxy.username is not None:
        user = quote(proxy.username, safe="")
        pwd = quote(proxy.password or "", safe="")
        return f"{proxy.scheme}://{user}:{pwd}@{proxy.host}:{proxy.port}"
    return f"{proxy.scheme}://{proxy.host}:{proxy.port}"


@dataclass
class ManagedBrowserSession:
    """Uniform handle for a running ShardBrowser or GPMLogin browser session."""

    engine: str
    profile_dir: Path
    cdp_url: str | None = None
    external_profile_id: str = ""
    process: subprocess.Popen | None = None
    relay: LocalProxyRelay | None = None
    _shard_session: object | None = None
    _gpm_api_url: str = DEFAULT_GPM_API_URL

    def close(self) -> None:
        try:
            if self.engine == ENGINE_SHARDBROWSER and self._shard_session is not None:
                self._shard_session.stop()
            elif self.engine == ENGINE_GPM_API and self.external_profile_id:
                try:
                    requests.get(
                        f"{self._gpm_api_url.rstrip('/')}/api/v3/profiles/close/{self.external_profile_id}",
                        timeout=10,
                    )
                except requests.RequestException:
                    pass
            elif self.engine == ENGINE_GPM_CORE:
                close_profile_chrome(self.profile_dir, process=self.process)
        finally:
            if self.relay is not None:
                try:
                    self.relay.close()
                except Exception:
                    pass


def _launch_shardbrowser(
    profile_dir: Path,
    proxy: ProxyConfig | None,
    *,
    existing_profile_id: str = "",
    on_progress=None,
) -> ManagedBrowserSession:
    try:
        from shardx import ShardX
    except ImportError as err:
        raise BrowserEngineError(
            "Chưa cài ShardBrowser SDK (shardx). Chạy: python -m pip install shardx"
        ) from err

    if on_progress:
        on_progress("Đang chuẩn bị ShardBrowser (lần đầu sẽ tự tải Chromium 158 ~200MB)...")

    sdk = ShardX()
    profile_dir.mkdir(parents=True, exist_ok=True)
    id_marker = profile_dir / ".shardx_profile_id"
    saved_id = existing_profile_id.strip()
    if not saved_id and id_marker.is_file():
        try:
            saved_id = id_marker.read_text(encoding="utf-8").strip()
        except OSError:
            saved_id = ""

    profile_obj = None
    if saved_id:
        try:
            profile_obj = sdk.open_profile(saved_id)
        except Exception:
            profile_obj = None

    if profile_obj is None:
        profile_obj = sdk.create_profile(platform="Windows")
        profile_obj.set_noise("canvas", "audio", "webgl", "fonts")
        cfg = getattr(profile_obj, "config", None)
        if isinstance(cfg, dict):
            cfg["timezone"] = "auto"
            nav = cfg.setdefault("navigator", {})
            if isinstance(nav, dict):
                nav["language"] = "auto"
            cfg["geolocation"] = {"mode": "auto"}
        sdk.save_profile(profile_obj)
    else:
        cfg = getattr(profile_obj, "config", None)
        if isinstance(cfg, dict):
            cfg["timezone"] = "auto"
            nav = cfg.setdefault("navigator", {})
            if isinstance(nav, dict):
                nav["language"] = "auto"
            cfg["geolocation"] = {"mode": "auto"}

    try:
        id_marker.write_text(profile_obj.id, encoding="utf-8")
    except OSError:
        pass

    relay = None
    proxy_url = format_shardx_proxy(proxy)
    if proxy is not None and proxy.requires_relay:
        relay = LocalProxyRelay(proxy)
        relay.start()
        proxy_url = relay.chrome_proxy_server

    try:
        if on_progress:
            on_progress(f"Đang khởi chạy ShardBrowser (profile {profile_obj.id})...")
        session = sdk.launch(
            profile_obj,
            proxy=proxy_url,
            cdp=True,
            headless=False,
            user_data_dir=profile_dir,
            extra_args=[f"--proxy-bypass-list={PROXY_BYPASS_DEFAULT}"],
        )
    except Exception as err:
        if relay is not None:
            relay.close()
        raise BrowserEngineError(f"Không khởi chạy được ShardBrowser: {err}") from err

    if not session.cdp_url:
        session.stop()
        if relay is not None:
            relay.close()
        raise BrowserEngineError("ShardBrowser đã mở nhưng không trả về cổng kết nối CDP.")

    return ManagedBrowserSession(
        engine=ENGINE_SHARDBROWSER,
        profile_dir=session.user_data_dir,
        cdp_url=session.cdp_url,
        external_profile_id=profile_obj.id,
        process=session.process,
        relay=relay,
        _shard_session=session,
    )


def _launch_gpm_api(
    profile_dir: Path,
    email: str,
    proxy: ProxyConfig | None,
    *,
    api_url: str = DEFAULT_GPM_API_URL,
    existing_profile_id: str = "",
    on_progress=None,
) -> ManagedBrowserSession:
    base = api_url.rstrip("/")
    try:
        probe = requests.get(f"{base}/api/v3/profiles", timeout=5)
        if probe.status_code >= 500:
            raise BrowserEngineError(f"GPMLogin API trả lỗi HTTP {probe.status_code}.")
    except requests.RequestException as err:
        raise BrowserEngineError(
            f"Không kết nối được GPMLogin API tại {base}. "
            "Hãy mở ứng dụng GPMLogin trước, hoặc chuyển sang 'ShardBrowser' / 'GPMLogin Browser Core'."
        ) from err

    gpm_id = existing_profile_id.strip()
    if not gpm_id:
        if on_progress:
            on_progress("Đang tạo profile mới trên GPMLogin API...")
        payload = {
            "profile_name": f"TT_{email.split('@')[0][:24]}",
            "group_name": "All",
            "browser_core": "chromium",
            "browser_name": "Chrome",
            "raw_proxy": format_gpm_raw_proxy(proxy),
            "startup_urls": "",
            "is_masked_font": True,
            "is_noise_canvas": True,
            "is_noise_webgl": True,
            "is_noise_client_rect": True,
            "is_noise_audio_context": True,
            "is_masked_webgl_data": True,
            "is_masked_media_device": True,
            "os": "Windows 11",
        }
        try:
            res = requests.post(f"{base}/api/v3/profiles/create", json=payload, timeout=20).json()
        except (requests.RequestException, ValueError) as err:
            raise BrowserEngineError(f"Lỗi tạo profile trên GPMLogin API ({type(err).__name__}).") from err
        if not res.get("success") or not (res.get("data") or {}).get("id"):
            raise BrowserEngineError(f"GPMLogin không tạo được profile: {res.get('message', res)}")
        gpm_id = str(res["data"]["id"])

    if on_progress:
        on_progress(f"Đang mở profile GPMLogin ({gpm_id})...")
    try:
        start_res = requests.get(f"{base}/api/v3/profiles/start/{gpm_id}", timeout=30).json()
    except (requests.RequestException, ValueError) as err:
        raise BrowserEngineError(f"Lỗi mở profile GPMLogin ({type(err).__name__}).") from err

    data = start_res.get("data") or {}
    debug_addr = str(data.get("remote_debugging_address") or "").strip()
    if not start_res.get("success") or not debug_addr:
        raise BrowserEngineError(f"GPMLogin không mở được profile: {start_res.get('message', start_res)}")

    cdp_url = debug_addr if debug_addr.startswith(("http://", "https://", "ws://")) else f"http://{debug_addr}"
    time.sleep(1.5)
    return ManagedBrowserSession(
        engine=ENGINE_GPM_API,
        profile_dir=profile_dir,
        cdp_url=cdp_url,
        external_profile_id=gpm_id,
        _gpm_api_url=base,
    )


def _launch_gpm_core(
    profile_dir: Path,
    proxy: ProxyConfig | None,
    *,
    on_progress=None,
) -> ManagedBrowserSession:
    exe = find_gpm_chromium_core()
    if exe is None:
        raise BrowserEngineError(
            "Không tìm thấy GPMLogin Browser Core (gpm_browser_chromium_core_*/chrome.exe). "
            "Hãy kiểm tra cài đặt GPMLogin hoặc chuyển sang ShardBrowser."
        )

    profile_dir.mkdir(parents=True, exist_ok=True)
    if profile_is_active(profile_dir):
        close_profile_chrome(profile_dir)
    (profile_dir / "DevToolsActivePort").unlink(missing_ok=True)
    disable_chrome_password_bubble(profile_dir)

    relay = LocalProxyRelay(proxy)
    relay.start()
    cmd = chrome_command(
        exe,
        profile_dir,
        automation=True,
        proxy_server=relay.chrome_proxy_server,
        proxy_bypass=PROXY_BYPASS_DEFAULT if relay.chrome_proxy_server else None,
    )
    if on_progress:
        on_progress(f"Đang mở GPMLogin Browser Core ({exe.parent.name})...")
    try:
        proc = subprocess.Popen(cmd)
    except OSError as err:
        relay.close()
        raise BrowserEngineError(f"Không mở được GPMLogin Browser Core: {err}") from err

    return ManagedBrowserSession(
        engine=ENGINE_GPM_CORE,
        profile_dir=profile_dir,
        cdp_url=None,
        external_profile_id=exe.parent.name,
        process=proc,
        relay=relay,
    )


def launch_managed_browser(
    engine: str,
    *,
    profile_dir: Path,
    email: str,
    proxy: ProxyConfig | None = None,
    gpm_api_url: str = DEFAULT_GPM_API_URL,
    existing_profile_id: str = "",
    on_progress=None,
) -> ManagedBrowserSession:
    """Launch an anti-detect Chromium browser using ShardBrowser or GPMLogin."""
    if engine == ENGINE_SHARDBROWSER:
        return _launch_shardbrowser(
            profile_dir, proxy, existing_profile_id=existing_profile_id, on_progress=on_progress
        )
    if engine == ENGINE_GPM_API:
        return _launch_gpm_api(
            profile_dir,
            email,
            proxy,
            api_url=gpm_api_url,
            existing_profile_id=existing_profile_id,
            on_progress=on_progress,
        )
    if engine == ENGINE_GPM_CORE:
        return _launch_gpm_core(profile_dir, proxy, on_progress=on_progress)
    raise BrowserEngineError(f"Trình duyệt không được hỗ trợ: {engine}")
