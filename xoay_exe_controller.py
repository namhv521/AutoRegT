"""Điều khiển tự động ứng dụng Proxy Xoay (Xoay.exe) trên Windows để lấy & xoay proxy FPT theo từng tài khoản."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Callable

from proxy_relay import ProxyConfig, parse_proxy_line

DEFAULT_XOAY_EXE_PATH = Path(r"C:\Users\Lenovo\Downloads\ProxyXoay\ProxyXoay\Xoay.exe")
XOAY_NETWORK_ITEMS: tuple[str, ...] = ("Random", "Viettel", "FPT", "VNPT")
DEFAULT_XOAY_NETWORK = "FPT"
DEFAULT_XOAY_TTL_SECONDS = 600  # 10 phút

# Win32 constants
_WM_SETTEXT = 0x000C
_WM_COMMAND = 0x0111
_BM_GETCHECK = 0x00F0
_BM_CLICK = 0x00F5
_CB_GETCOUNT = 0x0146
_CB_GETLBTEXT = 0x0148
_CB_SETCURSEL = 0x014E
_CBN_SELCHANGE = 1
_LVM_GETITEMCOUNT = 0x1004
_CF_UNICODETEXT = 13


class XoayExeError(RuntimeError):
    """Lỗi khi điều khiển hoặc lấy proxy từ ứng dụng Xoay.exe."""


@dataclass(frozen=True)
class XoayProxyResult:
    """Proxy HTTP nhận được từ Xoay.exe cho 1 tài khoản."""

    proxy: ProxyConfig
    real_ip: str = ""
    network: str = DEFAULT_XOAY_NETWORK
    ttl_seconds: int = DEFAULT_XOAY_TTL_SECONDS

    @property
    def display_label(self) -> str:
        ip_part = f" | IP thật: {self.real_ip}" if self.real_ip else ""
        return f"Xoay.exe ({self.network}, {self.ttl_seconds}s) -> {self.proxy.display_label}{ip_part}"


def parse_xoay_status_message(status_text: str) -> tuple[str, int]:
    """Phân loại thông báo trạng thái ở dòng đỏ dưới cùng của Xoay.exe.

    Trả về tuple (kind, wait_seconds):
    - ("expired", 0): key không tồn tại / hết hạn
    - ("cooldown", N): cần đợi N giây trước khi xoay IP mới
    - ("ok", 0): trạng thái bình thường / không có lỗi
    """
    text = (status_text or "").strip()
    if not text:
        return "ok", 0
    low = text.lower()
    if any(token in low for token in ("không tồn tại", "hết hạn", "key sai", "invalid", "expired")):
        return "expired", 0
    if any(token in low for token in ("đợi", "chờ", "wait", "giây", "sau")):
        m = re.search(r"(\d+)\s*(?:s|giây)?", low)
        if m:
            wait_s = max(2, min(120, int(m.group(1))))
            # Tránh nhầm dòng "Hiện tại 48 tỉnh thành 15/5/2026"
            if "tỉnh thành" not in low:
                return "cooldown", wait_s
    return "ok", 0


def extract_first_proxy_from_text(raw_text: str) -> ProxyConfig | None:
    """Trích xuất dòng proxy hợp lệ đầu tiên (ip:port hoặc ip:port:user:pass) từ clipboard hoặc proxya.txt."""
    for line in (raw_text or "").splitlines():
        candidate = line.strip()
        if not candidate or ":" not in candidate:
            continue
        try:
            return parse_proxy_line(candidate)
        except ValueError:
            continue
    return None


def _win32_clipboard_clear() -> None:
    if os.name != "nt":
        return
    user32 = ctypes.windll.user32
    if user32.OpenClipboard(0):
        try:
            user32.EmptyClipboard()
        finally:
            user32.CloseClipboard()


def _win32_clipboard_read() -> str:
    if os.name != "nt":
        return ""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(0):
        return ""
    try:
        handle = user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _kill_xoay_processes() -> None:
    if os.name != "nt":
        return
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            ["taskkill", "/IM", "Xoay.exe", "/T", "/F"],
            capture_output=True,
            timeout=10,
            creationflags=creationflags,
        )
    except Exception:
        pass


class XoayExeController:
    """Khởi chạy, điền key, chọn mạng FPT + tỉnh bất kì + Time Quay 600s và xoay proxy trên Xoay.exe."""

    def __init__(
        self,
        exe_path: Path | str | None = None,
        *,
        network: str = DEFAULT_XOAY_NETWORK,
        province_index: int = 0,
        ttl_seconds: int = DEFAULT_XOAY_TTL_SECONDS,
    ):
        self.exe_path = Path(exe_path) if exe_path else DEFAULT_XOAY_EXE_PATH
        self.network = (network or DEFAULT_XOAY_NETWORK).strip()
        self.province_index = int(province_index)
        self.ttl_seconds = max(60, int(ttl_seconds))
        self._proc: subprocess.Popen | None = None
        self._last_real_ip: str = ""

    def _validate_exe(self) -> Path:
        if os.name != "nt":
            raise XoayExeError("Xoay.exe chỉ chạy được trên Windows.")
        if not self.exe_path.is_file():
            raise XoayExeError(
                f"Không tìm thấy file Xoay.exe tại: {self.exe_path}. "
                "Hãy kiểm tra lại đường dẫn thư mục ProxyXoay."
            )
        return self.exe_path

    def _find_main_window(self, pid: int, timeout: float = 12.0) -> int:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            found: list[int] = []

            def _cb(hwnd, _lparam):
                proc_id = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
                if proc_id.value == pid and user32.IsWindowVisible(hwnd):
                    buf = ctypes.create_unicode_buffer(256)
                    user32.GetWindowTextW(hwnd, buf, 256)
                    if "proxy xoay" in buf.value.lower() or buf.value.strip():
                        found.append(int(hwnd))
                return True

            user32.EnumWindows(WNDENUMPROC(_cb), 0)
            if found:
                return found[0]
            time.sleep(0.35)
        raise XoayExeError("Đã mở Xoay.exe nhưng không tìm thấy cửa sổ chính 'Proxy Xoay'.")

    def _enumerate_controls(self, parent_hwnd: int) -> dict[str, int]:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        controls: dict[str, int] = {}
        edits: list[tuple[int, int, int, str]] = []  # (height, width, hwnd, text)
        statics: list[tuple[int, int, str]] = []     # (top, hwnd, text)
        combos: list[tuple[int, int]] = []           # (left, hwnd)

        def _cb(hwnd, _lparam):
            cls_buf = ctypes.create_unicode_buffer(256)
            txt_buf = ctypes.create_unicode_buffer(512)
            user32.GetClassNameW(hwnd, cls_buf, 256)
            user32.GetWindowTextW(hwnd, txt_buf, 512)
            cls_u = cls_buf.value.upper()
            txt = txt_buf.value.strip()
            rect = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            width = rect.right - rect.left
            height = rect.bottom - rect.top

            if "BUTTON" in cls_u and txt:
                controls[f"BTN:{txt.lower()}"] = int(hwnd)
            elif "COMBOBOX" in cls_u:
                combos.append((rect.left, int(hwnd)))
            elif "SYSLISTVIEW" in cls_u:
                controls["LISTVIEW"] = int(hwnd)
            elif "EDIT" in cls_u:
                edits.append((height, width, int(hwnd), txt))
            elif "STATIC" in cls_u:
                statics.append((rect.top, int(hwnd), txt))
            return True

        user32.EnumChildWindows(parent_hwnd, WNDENUMPROC(_cb), 0)

        # Key box là ô EDIT lớn nhất (cao nhất / rộng nhất).
        if edits:
            edits_by_area = sorted(edits, key=lambda item: item[0] * item[1], reverse=True)
            controls["EDIT_KEY"] = edits_by_area[0][2]
            # Time Quay là ô EDIT nhỏ chứa số (mặc định "60").
            time_candidates = [e for e in edits if e[2] != controls["EDIT_KEY"] and (e[3].isdigit() or e[1] <= 90)]
            if time_candidates:
                controls["EDIT_TIME"] = time_candidates[0][2]

        # 2 ComboBox: bên trái là Chọn mạng (4 mục: Random, Viettel, FPT, VNPT), bên phải là Chọn tỉnh (49 mục).
        combos.sort(key=lambda item: item[0])
        if len(combos) >= 1:
            controls["COMBO_NETWORK"] = combos[0][1]
        if len(combos) >= 2:
            controls["COMBO_PROVINCE"] = combos[1][1]

        # Dòng trạng thái đỏ ở dưới cùng là STATIC có tọa độ top lớn nhất.
        if statics:
            statics.sort(key=lambda item: item[0], reverse=True)
            controls["STATUS_LABEL"] = statics[0][1]

        return controls

    def _get_window_text(self, hwnd: int) -> str:
        user32 = ctypes.windll.user32
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, buf, 512)
        return buf.value.strip()

    def _set_text(self, hwnd: int, value: str) -> None:
        user32 = ctypes.windll.user32
        user32.SendMessageW(hwnd, _WM_SETTEXT, 0, str(value))

    def _click_button(self, hwnd: int) -> None:
        user32 = ctypes.windll.user32
        user32.SendMessageW(hwnd, _BM_CLICK, 0, 0)

    def _ensure_checkbox(self, hwnd: int, checked: bool) -> None:
        user32 = ctypes.windll.user32
        cur = int(user32.SendMessageW(hwnd, _BM_GETCHECK, 0, 0))
        if bool(cur) != bool(checked):
            self._click_button(hwnd)

    def _select_combo_by_name_or_index(self, parent_hwnd: int, combo_hwnd: int, *, name: str = "", index: int = 0) -> None:
        user32 = ctypes.windll.user32
        count = int(user32.SendMessageW(combo_hwnd, _CB_GETCOUNT, 0, 0))
        target_idx = max(0, min(index, max(0, count - 1)))
        if name:
            want = name.strip().lower()
            for idx in range(count):
                buf = ctypes.create_unicode_buffer(256)
                user32.SendMessageW(combo_hwnd, _CB_GETLBTEXT, idx, buf)
                if want in buf.value.strip().lower():
                    target_idx = idx
                    break
        user32.SendMessageW(combo_hwnd, _CB_SETCURSEL, target_idx, 0)
        ctrl_id = int(user32.GetDlgCtrlID(combo_hwnd))
        wparam = (_CBN_SELCHANGE << 16) | (ctrl_id & 0xFFFF)
        user32.SendMessageW(parent_hwnd, _WM_COMMAND, wparam, combo_hwnd)

    def rotate_proxy(
        self,
        key: str,
        *,
        network: str | None = None,
        province_index: int | None = None,
        ttl_seconds: int | None = None,
        max_retries: int = 3,
        on_progress: Callable[[str], None] | None = None,
    ) -> XoayProxyResult:
        """Mở mới (hoặc xoay mới) Xoay.exe với key, chọn mạng FPT, tỉnh bất kì, limit 10 phút (600s) và trả về proxy."""
        clean_key = (key or "").strip()
        if not clean_key:
            raise XoayExeError("Chưa nhập Key cho Proxy Xoay (Xoay.exe).")

        exe = self._validate_exe()
        target_network = (network or self.network or DEFAULT_XOAY_NETWORK).strip()
        target_province = self.province_index if province_index is None else int(province_index)
        target_ttl = self.ttl_seconds if ttl_seconds is None else max(60, int(ttl_seconds))
        proxya_path = exe.parent / "proxya.txt"

        def report(msg: str) -> None:
            if on_progress is not None:
                on_progress(msg)

        # Khởi động lại Xoay.exe sạch để ép lấy 1 IP FPT mới hoàn toàn cho tài khoản hiện tại.
        self.close()
        try:
            if proxya_path.exists():
                proxya_path.write_text("", encoding="utf-8")
        except OSError:
            pass

        report(
            f"Đang mở Xoay.exe để xoay proxy mới (Mạng: {target_network}, Tỉnh: 0.Random, Time sống: {target_ttl}s)..."
        )
        self._proc = subprocess.Popen([str(exe)], cwd=str(exe.parent))
        hwnd = self._find_main_window(self._proc.pid, timeout=15.0)
        time.sleep(0.8)
        ctrls = self._enumerate_controls(hwnd)

        key_hwnd = ctrls.get("EDIT_KEY")
        add_btn = ctrls.get("BTN:add key")
        if not key_hwnd or not add_btn:
            raise XoayExeError("Không nhận diện được ô nhập Key hoặc nút 'ADD Key' trên giao diện Xoay.exe.")

        # 1. Đặt Time Quay = 600 giây (10 phút)
        if ctrls.get("EDIT_TIME"):
            self._set_text(ctrls["EDIT_TIME"], str(target_ttl))
            time.sleep(0.15)

        # 2. Chọn mạng (mặc định FPT)
        net_chk = ctrls.get("BTN:chọn mạng")
        net_cb = ctrls.get("COMBO_NETWORK")
        use_specific_net = target_network.lower() != "random"
        if net_chk:
            self._ensure_checkbox(net_chk, use_specific_net)
            time.sleep(0.15)
        if net_cb:
            self._select_combo_by_name_or_index(hwnd, net_cb, name=target_network, index=2 if use_specific_net else 0)
            time.sleep(0.15)

        # 3. Chọn tỉnh bất kì (0.Random)
        prov_chk = ctrls.get("BTN:chọn tỉnh")
        prov_cb = ctrls.get("COMBO_PROVINCE")
        if prov_chk:
            self._ensure_checkbox(prov_chk, target_province != 0)
            time.sleep(0.15)
        if prov_cb:
            self._select_combo_by_name_or_index(hwnd, prov_cb, index=target_province)
            time.sleep(0.15)

        # 4. Nhập Key
        self._set_text(key_hwnd, clean_key)
        time.sleep(0.2)

        copy_http_btn = ctrls.get("BTN:copy list http")
        lv_hwnd = ctrls.get("LISTVIEW")
        status_hwnd = ctrls.get("STATUS_LABEL")
        user32 = ctypes.windll.user32

        for attempt in range(1, max_retries + 1):
            report(f"Đang bấm 'ADD Key' trên Xoay.exe để lấy proxy {target_network} (lần {attempt}/{max_retries})...")
            self._click_button(add_btn)

            poll_deadline = time.monotonic() + 22.0
            need_cooldown_wait = 0

            while time.monotonic() < poll_deadline:
                time.sleep(1.0)
                # Kiểm tra lỗi ở dòng đỏ dưới cùng
                if status_hwnd:
                    st_text = self._get_window_text(status_hwnd)
                    kind, wait_s = parse_xoay_status_message(st_text)
                    if kind == "expired":
                        raise XoayExeError(f"Key ProxyXoay báo lỗi trên Xoay.exe: {st_text}")
                    if kind == "cooldown":
                        need_cooldown_wait = wait_s
                        break

                # Kiểm tra bảng ListView đã có dòng proxy hay chưa
                row_count = int(user32.SendMessageW(lv_hwnd, _LVM_GETITEMCOUNT, 0, 0)) if lv_hwnd else 0
                proxya_proxy = None
                if proxya_path.is_file():
                    try:
                        proxya_proxy = extract_first_proxy_from_text(proxya_path.read_text(encoding="utf-8-sig"))
                    except OSError:
                        proxya_proxy = None

                http_proxy = None
                if row_count > 0 and copy_http_btn:
                    _win32_clipboard_clear()
                    self._click_button(copy_http_btn)
                    time.sleep(0.35)
                    clip_text = _win32_clipboard_read()
                    http_proxy = extract_first_proxy_from_text(clip_text)

                chosen = http_proxy or proxya_proxy
                if chosen is not None:
                    real_ip = proxya_proxy.host if proxya_proxy is not None else chosen.host
                    self._last_real_ip = real_ip
                    result = XoayProxyResult(
                        proxy=chosen,
                        real_ip=real_ip,
                        network=target_network,
                        ttl_seconds=target_ttl,
                    )
                    report(f"Đã lấy proxy mới từ Xoay.exe: {result.display_label}")
                    return result

            if need_cooldown_wait > 0 and attempt < max_retries:
                wait_total = need_cooldown_wait + 2
                report(f"Xoay.exe yêu cầu đợi {need_cooldown_wait}s trước khi xoay IP mới. Đang chờ {wait_total}s...")
                time.sleep(wait_total)
                self._set_text(key_hwnd, clean_key)
                time.sleep(0.2)
                continue

        last_status = self._get_window_text(status_hwnd) if status_hwnd else ""
        detail = f" ({last_status})" if last_status else ""
        raise XoayExeError(
            f"Không lấy được proxy từ Xoay.exe sau {max_retries} lần thử{detail}. "
            "Kiểm tra lại Key, kết nối mạng hoặc cửa sổ Xoay.exe."
        )

    def close(self) -> None:
        """Đóng tiến trình Xoay.exe gọn gàng."""
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        _kill_xoay_processes()
