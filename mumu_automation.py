"""MuMuPlayer Android 12 emulator lifecycle & TikTok Asia APK registration automation."""

from __future__ import annotations

import argparse
import base64
import calendar
from dataclasses import dataclass
from datetime import date, datetime
import io
import json
import os
from pathlib import Path
import random
import re
import socket
import string
import struct
import subprocess
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from birthday_automation import (
    RegistrationOutcome,
    SignupCompletionError,
    generate_candidate_username,
    random_birthday,
)
from mail_automation import MailVerificationError, read_mail_code_smart
from profile_manager import (
    append_line_atomic,
    append_unique_line_atomic,
    remove_first_registration_line,
    strip_leading_row_number,
)
from proxy_relay import LocalProxyRelay, ProxyConfig, parse_proxies_text
from registration_stages import (
    S_BIRTHDAY,
    S_CHROME,
    S_CLICK_NEXT,
    S_CREDENTIALS,
    S_DONE,
    S_ENTER_CODE,
    S_READ_MAIL,
    S_SEND_CODE,
    S_START,
    S_USERNAME,
)


TIKTOK_ASIA_PACKAGE = "com.ss.android.ugc.trill"
DEFAULT_XAPK_NAME = "TikTok_37.5.22_APKPure.xapk"
TUNPROXY_APK_NAME = "TunProxy.apk"
TUNPROXY_PACKAGE = "tun.proxy"
TIKTOK_SIGNUP_URL = "https://www.tiktok.com/signup"
SOCIALAUTOPRO_MAIL_URL = "https://socialautopro.com/tools/hotmail-oauth"
CHROME_PACKAGE_CANDIDATES = (
    "com.android.chrome",
    "com.android.chromium",
    "com.chrome.beta",
    "com.chrome.dev",
)

# Realistic Android phones for randomizing each newly created Android 12 VM.
DEVICE_PROFILES = (
    ("Xiaomi", "Redmi Note 12", "23021RAA2Y"),
    ("Xiaomi", "Redmi Note 13", "23129RAA4G"),
    ("Xiaomi", "POCO X5 5G", "22111317PG"),
    ("Samsung", "Galaxy A54 5G", "SM-A546E"),
    ("Samsung", "Galaxy A34 5G", "SM-A346E"),
    ("Samsung", "Galaxy A52s 5G", "SM-A528B"),
    ("Samsung", "Galaxy S22", "SM-S901E"),
    ("OPPO", "Reno8 T", "CPH2481"),
    ("OPPO", "A78 5G", "CPH2483"),
    ("vivo", "V27e", "V2237"),
    ("vivo", "Y36", "V2247"),
    ("realme", "realme 11", "RMX3636"),
    ("realme", "realme C55", "RMX3710"),
)

# Unused language splits in APKPure XAPK bundles (keep en, vi, and all non-language/arm64/xhdpi splits).
_SKIP_LANG_SUFFIXES = (".de.apk", ".it.apk", ".ko.apk", ".km.apk", ".fil.apk", ".in.apk", ".th.apk")


class MuMuError(RuntimeError):
    """User-facing error for MuMuPlayer / Android TikTok automation."""


@dataclass(frozen=True)
class MuMuVMInfo:
    """Metadata describing an existing MuMuPlayer virtual machine."""

    index: str
    name: str
    android_version: str = ""
    is_started: bool = False
    adb_host: str = "127.0.0.1"
    adb_port: int | None = None

    @property
    def serial(self) -> str | None:
        if self.adb_port:
            return f"{self.adb_host}:{self.adb_port}"
        return None

    @property
    def display_label(self) -> str:
        ver = f" — Android {self.android_version}" if self.android_version else ""
        state = " [Đang chạy]" if self.is_started else ""
        return f"#{self.index} — {self.name}{ver}{state}"


@dataclass(frozen=True)
class MuMuChromeSession:
    """Result returned after launching an existing MuMuPlayer VM and opening Chrome."""

    vm_index: str
    vm_name: str
    serial: str
    chrome_package: str
    url: str
    birthday: date | None = None
    email: str = ""
    email_submitted: bool = False
    password_filled: bool = False
    password_submitted: bool = False
    otp_code: str = ""
    otp_submitted: bool = False
    username: str = ""
    username_submitted: bool = False
    proxy: str = ""
    last_stage: str = ""
    incognito: bool = False
    vm_shut_down: bool = False
    vm_deleted: bool = False


@dataclass(frozen=True)
class Option1AccountResult:
    """Outcome of one account processed in Option 1 (Clone Template VM + Rotate Proxy + Delete Temp VM)."""

    index: int
    email: str
    proxy_label: str
    exit_ip: str
    vm_index: str
    succeeded: bool
    stage: str
    username: str = ""
    otp_code: str = ""
    birthday: str = ""
    error: str = ""
    duration_seconds: float = 0.0


@dataclass(frozen=True)
class Option1BatchReport:
    """Aggregated summary returned by run_mumu_chrome_option1_batch."""

    template_index: str
    total: int
    succeeded: int
    failed: int
    results: tuple[Option1AccountResult, ...]

    @property
    def success_rate(self) -> float:
        return (self.succeeded / self.total * 100.0) if self.total else 0.0

    @property
    def failure_rate(self) -> float:
        return (self.failed / self.total * 100.0) if self.total else 0.0

    def to_dict(self) -> dict:
        return {
            "template_index": self.template_index,
            "total": self.total,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "success_rate": round(self.success_rate, 2),
            "failure_rate": round(self.failure_rate, 2),
            "results": [
                {
                    "index": r.index,
                    "email": r.email,
                    "proxy_label": r.proxy_label,
                    "exit_ip": r.exit_ip,
                    "vm_index": r.vm_index,
                    "succeeded": r.succeeded,
                    "stage": r.stage,
                    "username": r.username,
                    "otp_code": r.otp_code,
                    "birthday": r.birthday,
                    "error": r.error,
                    "duration_seconds": round(r.duration_seconds, 1),
                }
                for r in self.results
            ],
        }


@dataclass(frozen=True)
class UsernamePageState:
    """Parsed UI hierarchy snapshot of TikTok's mobile Chrome Create username page."""

    is_username_page: bool
    username_input_bounds: tuple[int, int, int, int] | None = None
    username_input_text: str = ""
    signup_button_bounds: tuple[int, int, int, int] | None = None
    signup_button_enabled: bool = False
    username_taken: bool = False
    error_text: str = ""
    url_bar_text: str = ""


@dataclass(frozen=True)
class SocialAutoProPageState:
    """Parsed UI hierarchy snapshot of socialautopro.com/tools/hotmail-oauth in Chrome."""

    is_loaded: bool
    server_v2_bounds: tuple[int, int, int, int] | None = None
    input_bounds: tuple[int, int, int, int] | None = None
    input_text: str = ""
    read_button_bounds: tuple[int, int, int, int] | None = None
    read_button_text: str = ""
    result_header_bounds: tuple[int, int, int, int] | None = None
    url_bar_text: str = ""


@dataclass(frozen=True)
class ParsedMailCard:
    """One email entry extracted from socialautopro.com Server V2 results."""

    sender: str
    timestamp_text: str
    sent_at: datetime | None
    raw_text: str
    code: str = ""


@dataclass(frozen=True)
class OtpPageState:
    """Parsed UI hierarchy snapshot of TikTok's mobile Chrome 6-digit OTP verification page."""

    is_otp_page: bool
    is_captcha_visible: bool = False
    code_input_bounds: tuple[int, int, int, int] | None = None
    entered_digits: str = ""
    submit_button_bounds: tuple[int, int, int, int] | None = None
    button_candidates: tuple[tuple[int, int, int, int], ...] = ()
    error_text: str = ""
    url_bar_text: str = ""


@dataclass(frozen=True)
class EmailSignupPageState:
    """Parsed UI hierarchy snapshot of TikTok's mobile Chrome Phone/Email signup page."""

    is_phone_or_email_page: bool
    is_phone_tab: bool = False
    is_email_tab: bool = False
    email_tab_bounds: tuple[int, int, int, int] | None = None
    email_input_bounds: tuple[int, int, int, int] | None = None
    email_input_text: str = ""
    consent_checkbox_bounds: tuple[int, int, int, int] | None = None
    consent_circle_bounds: tuple[int, int, int, int] | None = None
    consent_checked: bool = False
    next_button_bounds: tuple[int, int, int, int] | None = None
    next_button_enabled: bool = False
    cookie_dismiss_bounds: tuple[int, int, int, int] | None = None
    error_text: str = ""
    url_bar_text: str = ""


@dataclass(frozen=True)
class PasswordPageState:
    """Parsed UI hierarchy snapshot of TikTok's mobile Chrome Create password page."""

    is_password_page: bool
    password_input_bounds: tuple[int, int, int, int] | None = None
    password_input_text: str = ""
    submit_button_bounds: tuple[int, int, int, int] | None = None
    submit_button_enabled: bool = False
    cookie_dismiss_bounds: tuple[int, int, int, int] | None = None
    error_text: str = ""
    url_bar_text: str = ""


@dataclass(frozen=True)
class BirthdayWheelColumn:
    """Geometry and visible items of one TikTok mobile web birthday scroll wheel."""

    kind: str  # "year", "month", or "day"
    bounds: tuple[int, int, int, int]
    center_y: int
    item_height: int
    current_value: int
    ascending: bool
    visible_items: dict[int, tuple[int, int, int, int]]


@dataclass(frozen=True)
class BirthdayPageState:
    """Parsed UI hierarchy snapshot of TikTok's mobile Chrome signup / age-gate page."""

    is_birthday_page: bool
    year_wheel: BirthdayWheelColumn | None = None
    month_wheel: BirthdayWheelColumn | None = None
    day_wheel: BirthdayWheelColumn | None = None
    next_button_bounds: tuple[int, int, int, int] | None = None
    birthday_input_bounds: tuple[int, int, int, int] | None = None
    birthday_input_text: str = ""
    use_phone_or_email_bounds: tuple[int, int, int, int] | None = None
    cookie_dismiss_bounds: tuple[int, int, int, int] | None = None
    url_bar_text: str = ""


_MONTH_NAME_TO_NUMBER: dict[str, int] = {
    "january": 1,
    "jan": 1,
    "tháng 1": 1,
    "tháng một": 1,
    "thg 1": 1,
    "february": 2,
    "feb": 2,
    "tháng 2": 2,
    "tháng hai": 2,
    "thg 2": 2,
    "march": 3,
    "mar": 3,
    "tháng 3": 3,
    "tháng ba": 3,
    "thg 3": 3,
    "april": 4,
    "apr": 4,
    "tháng 4": 4,
    "tháng tư": 4,
    "thg 4": 4,
    "may": 5,
    "tháng 5": 5,
    "tháng năm": 5,
    "thg 5": 5,
    "june": 6,
    "jun": 6,
    "tháng 6": 6,
    "tháng sáu": 6,
    "thg 6": 6,
    "july": 7,
    "jul": 7,
    "tháng 7": 7,
    "tháng bảy": 7,
    "thg 7": 7,
    "august": 8,
    "aug": 8,
    "tháng 8": 8,
    "tháng tám": 8,
    "thg 8": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "tháng 9": 9,
    "tháng chín": 9,
    "thg 9": 9,
    "october": 10,
    "oct": 10,
    "tháng 10": 10,
    "tháng mười": 10,
    "thg 10": 10,
    "november": 11,
    "nov": 11,
    "tháng 11": 11,
    "tháng mười một": 11,
    "thg 11": 11,
    "december": 12,
    "dec": 12,
    "tháng 12": 12,
    "tháng mười hai": 12,
    "thg 12": 12,
}


def random_mumu_birthday(min_year: int = 1990, max_year: int = 2005) -> date:
    """Pre-randomize a valid birthday: day in [1, 28], month in [1, 12], year in [min_year, max_year]."""
    day = random.randint(1, 28)
    month = random.randint(1, 12)
    year = random.randint(min_year, max_year)
    return date(year, month, day)


def _valid_rect(bounds_str: str) -> tuple[int, int, int, int] | None:
    rect = _parse_bounds(bounds_str)
    if rect is None:
        return None
    x1, y1, x2, y2 = rect
    if x2 <= x1 or y2 <= y1:
        return None
    return rect


def _parse_wheel_item_value(kind: str, text: str) -> int | None:
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    if kind == "year":
        if cleaned.isdigit() and len(cleaned) == 4:
            val = int(cleaned)
            if 1900 <= val <= 2100:
                return val
        return None
    if kind == "month":
        low = cleaned.lower()
        if low in _MONTH_NAME_TO_NUMBER:
            return _MONTH_NAME_TO_NUMBER[low]
        m = re.match(r"^th(?:áng|g)\s*(\d{1,2})$", low)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 12:
                return val
        return None
    if kind == "day":
        if cleaned.isdigit():
            val = int(cleaned)
            if 1 <= val <= 31:
                return val
        return None
    return None


def _build_wheel_column(
    kind: str,
    items_container: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
) -> BirthdayWheelColumn | None:
    container_rect = _valid_rect(items_container.attrib.get("bounds") or "")
    wheel_rect = container_rect
    highlight_cy: int | None = None

    parent = parent_map.get(items_container)
    if parent is not None:
        parent_rect = _valid_rect(parent.attrib.get("bounds") or "")
        if parent_rect is not None:
            p_w = parent_rect[2] - parent_rect[0]
            c_w = (container_rect[2] - container_rect[0]) if container_rect else p_w
            if p_w <= max(c_w * 1.25, c_w + 40):
                wheel_rect = parent_rect
                # Check for the center highlight band child inside the column wrapper.
                p_h = parent_rect[3] - parent_rect[1]
                for sibling in parent:
                    if sibling is items_container:
                        continue
                    sib_rect = _valid_rect(sibling.attrib.get("bounds") or "")
                    if sib_rect is None:
                        continue
                    sib_h = sib_rect[3] - sib_rect[1]
                    if 0.12 * p_h <= sib_h <= 0.32 * p_h:
                        highlight_cy = (sib_rect[1] + sib_rect[3]) // 2
                        break

    if wheel_rect is None:
        return None

    wx1, wy1, wx2, wy2 = wheel_rect
    wheel_cy = highlight_cy if highlight_cy is not None else (wy1 + wy2) // 2

    visible_items: dict[int, tuple[int, int, int, int]] = {}
    full_heights: list[int] = []
    for child in items_container:
        val = _parse_wheel_item_value(kind, child.attrib.get("text") or "")
        if val is None:
            continue
        rect = _valid_rect(child.attrib.get("bounds") or "")
        if rect is None:
            continue
        ix1, iy1, ix2, iy2 = rect
        item_cy = (iy1 + iy2) // 2
        if wy1 - 40 <= item_cy <= wy2 + 40:
            visible_items[val] = rect
            if wy1 <= iy1 and iy2 <= wy2:
                full_heights.append(iy2 - iy1)

    if not visible_items:
        return None

    if full_heights:
        full_heights.sort()
        item_height = max(24, full_heights[len(full_heights) // 2])
    else:
        item_height = max(24, (wy2 - wy1) // 5)

    current_value = min(
        visible_items.keys(),
        key=lambda v: abs(((visible_items[v][1] + visible_items[v][3]) // 2) - wheel_cy),
    )

    ordered = sorted(visible_items.items(), key=lambda kv: (kv[1][1] + kv[1][3]) // 2)
    ascending = True
    if len(ordered) >= 2:
        ascending = ordered[0][0] < ordered[-1][0]

    return BirthdayWheelColumn(
        kind=kind,
        bounds=wheel_rect,
        center_y=wheel_cy,
        item_height=item_height,
        current_value=current_value,
        ascending=ascending,
        visible_items=visible_items,
    )


def _parse_chrome_birthday_page(xml_text: str) -> BirthdayPageState:
    """Parse Android uiautomator XML from Chrome showing TikTok's mobile signup / age-gate page."""
    cleaned = (xml_text or "").strip()
    if not cleaned.startswith("<"):
        return BirthdayPageState(is_birthday_page=False)
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        return BirthdayPageState(is_birthday_page=False)

    parent_map: dict[ET.Element, ET.Element] = {}
    for elem in root.iter():
        for child in elem:
            parent_map[child] = elem

    year_wheel: BirthdayWheelColumn | None = None
    month_wheel: BirthdayWheelColumn | None = None
    day_wheel: BirthdayWheelColumn | None = None
    next_button_bounds: tuple[int, int, int, int] | None = None
    birthday_input_bounds: tuple[int, int, int, int] | None = None
    birthday_input_text = ""
    use_phone_or_email_bounds: tuple[int, int, int, int] | None = None
    cookie_dismiss_bounds: tuple[int, int, int, int] | None = None
    url_bar_text = ""
    saw_birthday_heading = False

    birthday_heading_re = re.compile(
        r"when.s your birth(?:day|date)|ngày sinh của bạn|sinh nhật của bạn",
        re.IGNORECASE,
    )
    next_btn_re = re.compile(r"^(?:next|continue|tiếp|tiếp tục)$", re.IGNORECASE)
    use_phone_email_re = re.compile(
        r"use phone or email|sử dụng số điện thoại hoặc email",
        re.IGNORECASE,
    )
    cookie_re = re.compile(
        r"^(?:decline optional cookies|allow all|accept all|từ chối cookie tùy chọn|cho phép tất cả)$",
        re.IGNORECASE,
    )

    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        res_id = (node.attrib.get("resource-id") or "").strip()
        cls = (node.attrib.get("class") or "").strip()
        rect = _valid_rect(node.attrib.get("bounds") or "")

        if res_id.endswith(":id/url_bar") and text:
            url_bar_text = text

        if birthday_heading_re.search(text) or birthday_heading_re.search(desc):
            saw_birthday_heading = True

        if rect is not None:
            if "EditText" in cls and not res_id.endswith(":id/url_bar") and birthday_input_bounds is None:
                birthday_input_bounds = rect
                birthday_input_text = text

            if next_btn_re.search(text) or next_btn_re.search(desc):
                if next_button_bounds is None or "Button" in cls:
                    next_button_bounds = rect

            if use_phone_or_email_bounds is None and (
                use_phone_email_re.search(text) or use_phone_email_re.search(desc)
            ):
                use_phone_or_email_bounds = rect

            if cookie_dismiss_bounds is None and (cookie_re.search(text) or cookie_re.search(desc)):
                cookie_dismiss_bounds = rect

        children = list(node)
        if len(children) >= 6:
            if year_wheel is None:
                year_hits = sum(1 for c in children if _parse_wheel_item_value("year", c.attrib.get("text") or "") is not None)
                if year_hits >= 10:
                    year_wheel = _build_wheel_column("year", node, parent_map)
            if month_wheel is None:
                month_hits = sum(1 for c in children if _parse_wheel_item_value("month", c.attrib.get("text") or "") is not None)
                if month_hits >= 6:
                    month_wheel = _build_wheel_column("month", node, parent_map)
            if day_wheel is None:
                day_hits = sum(1 for c in children if _parse_wheel_item_value("day", c.attrib.get("text") or "") is not None)
                if day_hits >= 20:
                    day_wheel = _build_wheel_column("day", node, parent_map)

    has_wheels = year_wheel is not None and month_wheel is not None and day_wheel is not None
    is_age_gate_url = "age-gate" in url_bar_text.lower()
    is_birthday_page = bool(saw_birthday_heading or has_wheels or is_age_gate_url)

    return BirthdayPageState(
        is_birthday_page=is_birthday_page,
        year_wheel=year_wheel,
        month_wheel=month_wheel,
        day_wheel=day_wheel,
        next_button_bounds=next_button_bounds,
        birthday_input_bounds=birthday_input_bounds,
        birthday_input_text=birthday_input_text,
        use_phone_or_email_bounds=use_phone_or_email_bounds,
        cookie_dismiss_bounds=cookie_dismiss_bounds,
        url_bar_text=url_bar_text,
    )


def _compute_wheel_swipe(
    wheel: BirthdayWheelColumn,
    target_value: int,
    *,
    stuck_boost: float = 1.0,
) -> tuple[int, int, int, int, int, float]:
    """Compute (x1, y1, x2, y2, duration_ms, settle_seconds) for one smooth ADB swipe toward ``target_value``."""
    wx1, wy1, wx2, wy2 = wheel.bounds
    cx = (wx1 + wx2) // 2
    wheel_h = max(100, wy2 - wy1)
    item_h = max(24, wheel.item_height)
    pad = max(16, int(wheel_h * 0.08))
    min_y = wy1 + pad
    max_y = wy2 - pad
    max_span = max(item_h, max_y - min_y)

    # steps_signed < 0 means target is ABOVE current -> drag finger DOWN (+y).
    # steps_signed > 0 means target is BELOW current -> drag finger UP (-y).
    steps_signed = (target_value - wheel.current_value) if wheel.ascending else (wheel.current_value - target_value)
    drag_down = steps_signed < 0
    remaining = abs(steps_signed)

    # 1. Fast fling ONLY when very far away (>= 14 items, e.g. jumping 20-35 years).
    if remaining >= 14:
        y_top = wy1 + int(wheel_h * 0.14)
        y_bot = wy2 - int(wheel_h * 0.14)
        duration_ms = 140
        settle_s = 0.70
        return (cx, y_top, cx, y_bot, duration_ms, settle_s) if drag_down else (cx, y_bot, cx, y_top, duration_ms, settle_s)

    # 2. If the target item is already visible inside the wheel, drag it directly to center_y with zero fling momentum!
    target_rect = wheel.visible_items.get(target_value)
    if target_rect is not None:
        target_cy = (target_rect[1] + target_rect[3]) // 2
        raw_dist = abs(wheel.center_y - target_cy)
        slop = int(item_h * 0.10) if stuck_boost >= 1.0 else 0
        dist = int((raw_dist + slop) * stuck_boost)
        dist = max(int(item_h * 0.65), min(max_span, dist))
        if drag_down:
            start_y = max(min_y, min(max_y - dist, target_cy))
            end_y = min(max_y, start_y + dist)
            start_y = max(min_y, end_y - dist)
        else:
            start_y = min(max_y, max(min_y + dist, target_cy))
            end_y = max(min_y, start_y - dist)
            start_y = min(max_y, end_y + dist)
        duration_ms = 560 if remaining <= 2 else 520
        return cx, start_y, cx, end_y, duration_ms, 0.40

    # 3. Medium distance (target not yet visible, < 14 items): controlled slow drag with NO fling overshoot.
    raw_dist = remaining * item_h
    slop = int(item_h * 0.12) if stuck_boost >= 1.0 else 0
    dist = int((raw_dist + slop) * stuck_boost)
    dist = max(int(item_h * 0.85), min(max_span, dist))

    if drag_down:
        start_y = max(min_y, wheel.center_y - dist // 2)
        end_y = min(max_y, start_y + dist)
        start_y = max(min_y, end_y - dist)
    else:
        start_y = min(max_y, wheel.center_y + dist // 2)
        end_y = max(min_y, start_y - dist)
        start_y = min(max_y, end_y + dist)

    # Slow duration (>= 480ms) prevents fling momentum so Month/Day land cleanly without ping-ponging.
    duration_ms = 480 if remaining >= 5 else 540
    settle_s = 0.45
    return cx, start_y, cx, end_y, duration_ms, settle_s


def _random_human_delay(min_s: float = 2.0, max_s: float = 5.0) -> float:
    """Return a random pause in seconds between ``min_s`` and ``max_s`` (default 2–5s)."""
    return round(random.uniform(min_s, max_s), 2)


def _shell_quote_adb_text(value: str) -> str:
    """Safely encode text for ``adb shell input text`` without Android sh metacharacter expansion."""
    encoded = value.replace(" ", "%s")
    return "'" + encoded.replace("'", "'\\''") + "'"


def _red_pixel_ratio_in_png(png_bytes: bytes, rect: tuple[int, int, int, int]) -> float:
    """Return the fraction of TikTok-red/pink pixels inside ``rect`` of a PNG screenshot."""
    from PIL import Image

    im = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    w, h = im.size
    x1 = max(0, min(w - 1, int(rect[0])))
    y1 = max(0, min(h - 1, int(rect[1])))
    x2 = max(x1 + 1, min(w, int(rect[2])))
    y2 = max(y1 + 1, min(h, int(rect[3])))
    crop = im.crop((x1, y1, x2, y2))
    raw = crop.tobytes()
    total = len(raw) // 3
    if total <= 0:
        return 0.0
    red_px = 0
    for idx in range(0, len(raw), 3):
        r = raw[idx]
        g = raw[idx + 1]
        b = raw[idx + 2]
        if r >= 180 and g <= 110 and b <= 130 and (r - g) >= 90:
            red_px += 1
    return red_px / total


def _is_rect_red_in_png(
    png_bytes: bytes,
    rect: tuple[int, int, int, int],
    *,
    min_red_ratio: float = 0.08,
) -> bool:
    """Return True if the cropped region contains enough red pixels (white circle turned red)."""
    return _red_pixel_ratio_in_png(png_bytes, rect) >= min_red_ratio


def _detect_chrome_blocking_error(texts: list[str]) -> str:
    """Inspect visible UI strings on Chrome for blocking TikTok signup errors."""
    joined = "\n".join(t for t in texts if t).lower()
    if not joined:
        return ""
    if any(k in joined for k in ("already registered", "already signed up", "đã được đăng ký", "email is already")):
        return "Email này đã được đăng ký tài khoản TikTok trước đó."
    if any(k in joined for k in ("maximum number of attempts", "too many attempts", "try again later", "quá nhiều lần")):
        return "TikTok giới hạn số lần thử (Too many attempts) trên IP/thiết bị này."
    if any(k in joined for k in ("enter a valid email", "invalid email", "email không hợp lệ", "địa chỉ email không hợp lệ")):
        return "TikTok báo địa chỉ email không hợp lệ."
    if any(k in joined for k in ("login expired", "session expired", "phiên đăng nhập", "đăng nhập đã hết hạn")):
        return "TikTok báo phiên đăng ký đã hết hạn (Login expired)."
    return ""


def _find_inner_circle_rect(
    checkbox_node: ET.Element,
    checkbox_rect: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    """Locate the inner square visual circle inside TikTok's email-consent CheckBox, if present."""
    cx1, cy1, cx2, cy2 = checkbox_rect
    best: tuple[int, int, int, int] | None = None
    best_area = (cx2 - cx1) * (cy2 - cy1) + 1
    for child in checkbox_node.iter("node"):
        if child is checkbox_node:
            continue
        r = _valid_rect(child.attrib.get("bounds") or "")
        if r is None:
            continue
        rx1, ry1, rx2, ry2 = r
        rw, rh = rx2 - rx1, ry2 - ry1
        if rw < 18 or rh < 18:
            continue
        if rx1 >= cx1 - 2 and ry1 >= cy1 - 2 and rx2 <= cx2 + 2 and ry2 <= cy2 + 2:
            ratio = rw / rh
            area = rw * rh
            if 0.75 <= ratio <= 1.33 and area <= best_area:
                # Prefer the outer circle frame (~32x32) over tiny inner tick Image (~20x20).
                if best is None or (rw >= 28 and (best[2] - best[0]) < 28):
                    best = r
                    best_area = area
    return best or checkbox_rect


def _parse_chrome_email_page(xml_text: str) -> EmailSignupPageState:
    """Parse Android uiautomator XML from Chrome showing TikTok's mobile Phone/Email signup page."""
    cleaned = (xml_text or "").strip()
    if not cleaned.startswith("<"):
        return EmailSignupPageState(is_phone_or_email_page=False)
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        return EmailSignupPageState(is_phone_or_email_page=False)

    email_tab_bounds: tuple[int, int, int, int] | None = None
    phone_tab_seen = False
    send_code_seen = False
    email_input_bounds: tuple[int, int, int, int] | None = None
    email_input_text = ""
    consent_checkbox_bounds: tuple[int, int, int, int] | None = None
    consent_circle_bounds: tuple[int, int, int, int] | None = None
    consent_checked = False
    consent_label_rect: tuple[int, int, int, int] | None = None
    next_button_bounds: tuple[int, int, int, int] | None = None
    next_button_enabled = False
    cookie_dismiss_bounds: tuple[int, int, int, int] | None = None
    url_bar_text = ""
    page_texts: list[str] = []
    small_square_rects: list[tuple[int, int, int, int]] = []

    email_tab_re = re.compile(r"^email$", re.IGNORECASE)
    phone_tab_re = re.compile(r"^(?:phone|điện thoại|số điện thoại)$", re.IGNORECASE)
    send_code_re = re.compile(r"^(?:send code|gửi mã)$", re.IGNORECASE)
    next_btn_re = re.compile(r"^(?:next|continue|tiếp|tiếp tục)$", re.IGNORECASE)
    cookie_re = re.compile(
        r"^(?:decline optional cookies|allow all|accept all|từ chối cookie tùy chọn|cho phép tất cả)$",
        re.IGNORECASE,
    )
    consent_label_re = re.compile(
        r"trending content|newsletters|account updates sent to your email|nội dung thịnh hành|bản tin|khuyến mãi",
        re.IGNORECASE,
    )

    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        res_id = (node.attrib.get("resource-id") or "").strip()
        cls = (node.attrib.get("class") or "").strip()
        enabled = (node.attrib.get("enabled") or "true").lower() == "true"
        checked = (node.attrib.get("checked") or "false").lower() == "true"
        rect = _valid_rect(node.attrib.get("bounds") or "")

        if res_id.endswith(":id/url_bar") and text:
            url_bar_text = text
            continue

        if text:
            page_texts.append(text)
        if desc:
            page_texts.append(desc)

        if rect is None:
            continue

        x1, y1, x2, y2 = rect
        rw, rh = x2 - x1, y2 - y1

        if email_tab_re.search(text) or email_tab_re.search(desc):
            if email_tab_bounds is None or y1 < email_tab_bounds[1]:
                email_tab_bounds = rect

        if phone_tab_re.search(text) or phone_tab_re.search(desc):
            phone_tab_seen = True

        if send_code_re.search(text) or send_code_re.search(desc):
            send_code_seen = True

        if "EditText" in cls and not res_id.endswith(":id/url_bar") and email_input_bounds is None:
            email_input_bounds = rect
            email_input_text = text

        if res_id == "email-consent" or ("CheckBox" in cls and y1 >= 180):
            if consent_checkbox_bounds is None or res_id == "email-consent":
                consent_checkbox_bounds = rect
                consent_circle_bounds = _find_inner_circle_rect(node, rect)
                consent_checked = checked

        if res_id == "signup-email-consent-label" or consent_label_re.search(text):
            if consent_label_rect is None and "CheckBox" not in cls:
                consent_label_rect = rect

        if next_btn_re.search(text) or next_btn_re.search(desc):
            if next_button_bounds is None or "Button" in cls:
                next_button_bounds = rect
                next_button_enabled = enabled

        if cookie_dismiss_bounds is None and (cookie_re.search(text) or cookie_re.search(desc)):
            cookie_dismiss_bounds = rect

        if y1 >= 300 and 20 <= rw <= 90 and 20 <= rh <= 90 and 0.75 <= (rw / rh) <= 1.33:
            small_square_rects.append(rect)

    # Fallback: if no explicit CheckBox node was present, find the small square circle to the left of the consent text.
    if consent_checkbox_bounds is None and consent_label_rect is not None:
        lx1, ly1, _lx2, ly2 = consent_label_rect
        for sq in small_square_rects:
            sx1, sy1, sx2, sy2 = sq
            if sx2 <= lx1 + 12 and sy1 >= ly1 - 24 and sy2 <= ly2 + 24:
                consent_checkbox_bounds = sq
                consent_circle_bounds = sq
                break

    url_low = url_bar_text.lower()
    is_email_url = "/signup/phone-or-email/email" in url_low
    is_phone_email_url = "/signup/phone-or-email" in url_low
    is_email_tab = bool(
        is_email_url
        or consent_checkbox_bounds is not None
        or (email_tab_bounds is not None and next_button_bounds is not None and not send_code_seen)
    )
    is_phone_tab = bool(
        not is_email_tab
        and (send_code_seen or (phone_tab_seen and email_tab_bounds is not None))
    )
    is_phone_or_email_page = bool(
        is_phone_email_url
        or (phone_tab_seen and email_tab_bounds is not None)
        or (email_tab_bounds is not None and (is_email_tab or is_phone_tab))
    )

    return EmailSignupPageState(
        is_phone_or_email_page=is_phone_or_email_page,
        is_phone_tab=is_phone_tab,
        is_email_tab=is_email_tab,
        email_tab_bounds=email_tab_bounds,
        email_input_bounds=email_input_bounds,
        email_input_text=email_input_text,
        consent_checkbox_bounds=consent_checkbox_bounds,
        consent_circle_bounds=consent_circle_bounds or consent_checkbox_bounds,
        consent_checked=consent_checked,
        next_button_bounds=next_button_bounds,
        next_button_enabled=next_button_enabled,
        cookie_dismiss_bounds=cookie_dismiss_bounds,
        error_text=_detect_chrome_blocking_error(page_texts),
        url_bar_text=url_bar_text,
    )


def _parse_chrome_password_page(xml_text: str) -> PasswordPageState:
    """Parse Android uiautomator XML from Chrome showing TikTok's mobile Create password page."""
    cleaned = (xml_text or "").strip()
    if not cleaned.startswith("<"):
        return PasswordPageState(is_password_page=False)
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        return PasswordPageState(is_password_page=False)

    saw_password_heading = False
    password_input_bounds: tuple[int, int, int, int] | None = None
    password_input_is_pw = False
    password_input_text = ""
    submit_button_bounds: tuple[int, int, int, int] | None = None
    submit_button_enabled = False
    cookie_dismiss_bounds: tuple[int, int, int, int] | None = None
    url_bar_text = ""
    page_texts: list[str] = []

    pw_heading_re = re.compile(
        r"create\s*password|tạo\s*mật\s*khẩu|enter\s*password|nhập\s*mật\s*khẩu|your password must have|mật khẩu của bạn phải có",
        re.IGNORECASE,
    )
    submit_btn_re = re.compile(
        r"^(?:sign\s*up|đăng\s*ký|next|continue|tiếp|tiếp\s*tục)$",
        re.IGNORECASE,
    )
    cookie_re = re.compile(
        r"^(?:decline optional cookies|allow all|accept all|từ chối cookie tùy chọn|cho phép tất cả)$",
        re.IGNORECASE,
    )

    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        res_id = (node.attrib.get("resource-id") or "").strip()
        cls = (node.attrib.get("class") or "").strip()
        is_pw = (node.attrib.get("password") or "false").lower() == "true"
        enabled = (node.attrib.get("enabled") or "true").lower() == "true"
        rect = _valid_rect(node.attrib.get("bounds") or "")

        if res_id.endswith(":id/url_bar") and text:
            url_bar_text = text
            continue

        if text:
            page_texts.append(text)
        if desc:
            page_texts.append(desc)

        if pw_heading_re.search(text) or pw_heading_re.search(desc):
            saw_password_heading = True

        if rect is None:
            continue

        if "EditText" in cls and not res_id.endswith(":id/url_bar"):
            if password_input_bounds is None or (is_pw and not password_input_is_pw):
                password_input_bounds = rect
                password_input_is_pw = is_pw
                password_input_text = text

        if submit_btn_re.search(text) or submit_btn_re.search(desc):
            # Ignore top header "Sign up" TextView; prefer actual Button below y=260.
            if "Button" in cls and rect[1] >= 260:
                submit_button_bounds = rect
                submit_button_enabled = enabled
            elif submit_button_bounds is None and rect[1] >= 300:
                submit_button_bounds = rect
                submit_button_enabled = enabled

        if cookie_dismiss_bounds is None and (cookie_re.search(text) or cookie_re.search(desc)):
            cookie_dismiss_bounds = rect

    url_low = url_bar_text.lower()
    is_pw_url = "create-password" in url_low or "set-password" in url_low
    is_password_page = bool(saw_password_heading or is_pw_url or password_input_is_pw)

    return PasswordPageState(
        is_password_page=is_password_page,
        password_input_bounds=password_input_bounds,
        password_input_text=password_input_text,
        submit_button_bounds=submit_button_bounds,
        submit_button_enabled=submit_button_enabled,
        cookie_dismiss_bounds=cookie_dismiss_bounds,
        error_text=_detect_chrome_blocking_error(page_texts),
        url_bar_text=url_bar_text,
    )


_MAIL_TS_PATTERNS = (
    # "19:56 - 20/11/2026" or "19:56:12 - 20/11/2026" (exact socialautopro.com format)
    (
        re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*[-–—]\s*(\d{1,2})/(\d{1,2})/(\d{4})"),
        "hm_dmy",
    ),
    # "19:56 20/11/2026"
    (
        re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s+(\d{1,2})/(\d{1,2})/(\d{4})"),
        "hm_dmy",
    ),
    # "20/11/2026 19:56" or "20/11/2026 - 19:56:12"
    (
        re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})\s*(?:[-–—,]|\s)\s*(\d{1,2}):(\d{2})(?::(\d{2}))?"),
        "dmy_hm",
    ),
    # "2026-11-23 01:45" or "2026-11-23T01:45:12"
    (
        re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?"),
        "ymd_hm",
    ),
)


def _parse_mail_timestamp(text: str) -> tuple[datetime | None, str, bool]:
    """Extract (sent_at, matched_text, has_seconds) from a socialautopro.com email card."""
    for pat, kind in _MAIL_TS_PATTERNS:
        m = pat.search(text or "")
        if not m:
            continue
        try:
            if kind == "hm_dmy":
                hour, minute, sec_s, day, month, year = m.groups()
            elif kind == "dmy_hm":
                day, month, year, hour, minute, sec_s = m.groups()
            else:
                year, month, day, hour, minute, sec_s = m.groups()
            has_seconds = sec_s is not None
            dt = datetime(
                int(year),
                int(month),
                int(day),
                int(hour),
                int(minute),
                int(sec_s) if has_seconds else 0,
            )
            return dt, m.group(0), has_seconds
        except ValueError:
            continue
    return None, "", False


def _is_timestamp_within_tolerance(
    sent_at: datetime,
    reference_now: datetime,
    *,
    tolerance_seconds: int = 600,
    has_seconds: bool = False,
) -> bool:
    """Return True if ``sent_at`` matches ``reference_now`` within +/- ``tolerance_seconds`` (default +/- 10 minutes)."""
    if has_seconds:
        ref = reference_now.replace(microsecond=0)
        cmp_dt = sent_at.replace(microsecond=0)
    else:
        ref = reference_now.replace(second=0, microsecond=0)
        cmp_dt = sent_at.replace(second=0, microsecond=0)
    return abs((cmp_dt - ref).total_seconds()) <= tolerance_seconds


def _extract_otp_5_or_6_digits(text: str) -> str:
    """Extract a 5- or 6-digit verification code from an email card."""
    cleaned = text or ""
    for pat, _ in _MAIL_TS_PATTERNS:
        cleaned = pat.sub(" ", cleaned)

    labelled = re.findall(
        r"(?:verification\s+code|security\s+code|your\s+code|code|mã\s+xác\s+(?:minh|thực)|mã)"
        r"\s*(?:is\b|là\b)?\s*[:：\-]?\s*(\d{5,6})(?!\d)",
        cleaned,
        re.IGNORECASE,
    )
    if labelled:
        return labelled[0]

    subject_lead = re.findall(
        r"(?<!\d)(\d{5,6})\s+(?:là\s+mã|is\s+your|jest\s+twoim|es\s+tu|ist\s+dein|est\s+votre|verification)",
        cleaned,
        re.IGNORECASE,
    )
    if subject_lead:
        return subject_lead[0]

    six_digits = list(dict.fromkeys(re.findall(r"(?<!\d)\d{6}(?!\d)", cleaned)))
    if len(six_digits) == 1:
        return six_digits[0]
    five_digits = list(dict.fromkeys(re.findall(r"(?<!\d)\d{5}(?!\d)", cleaned)))
    if len(five_digits) == 1:
        return five_digits[0]
    if six_digits:
        return six_digits[0]
    if five_digits:
        return five_digits[0]
    return ""


def _select_fresh_otp_from_mail_cards(
    cards_text: list[str],
    *,
    reference_now: datetime | None = None,
    tolerance_seconds: int = 600,
) -> ParsedMailCard | None:
    """Pick the best email card sent within +/- 10 minutes of PC local time containing a 5- or 6-digit OTP."""
    now = reference_now or datetime.now()
    matches: list[tuple[int, datetime, ParsedMailCard]] = []

    for raw in cards_text:
        text = (raw or "").strip()
        if not text:
            continue
        sent_at, ts_text, has_seconds = _parse_mail_timestamp(text)
        if sent_at is None:
            continue
        if not _is_timestamp_within_tolerance(
            sent_at,
            now,
            tolerance_seconds=tolerance_seconds,
            has_seconds=has_seconds,
        ):
            continue
        code = _extract_otp_5_or_6_digits(text)
        if not code:
            continue
        first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        is_tiktok = 1 if "tiktok" in text.lower() else 0
        card = ParsedMailCard(
            sender=first_line,
            timestamp_text=ts_text,
            sent_at=sent_at,
            raw_text=text,
            code=code,
        )
        matches.append((is_tiktok, sent_at, card))

    if not matches:
        return None
    matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return matches[0][2]


def _find_red_button_rect_in_png(
    png_bytes: bytes,
    *,
    min_y: int = 380,
    min_width: int = 180,
    min_height: int = 40,
) -> tuple[int, int, int, int] | None:
    """Locate a wide solid TikTok-red action button in a screenshot PNG below ``min_y``."""
    from PIL import Image

    im = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    w, h = im.size
    y_start = max(0, min(h - 1, int(min_y)))
    y_end = max(y_start + 1, h - 60)
    raw = im.tobytes()

    step_y = 4
    step_x = 4
    row_spans: list[tuple[int, int, int]] = []  # (y, x1, x2)
    for y in range(y_start, y_end, step_y):
        row_offset = y * w * 3
        best_x1 = best_x2 = -1
        cur_x1 = -1
        for x in range(0, w, step_x):
            idx = row_offset + x * 3
            r, g, b = raw[idx], raw[idx + 1], raw[idx + 2]
            is_red = r >= 180 and g <= 110 and b <= 130 and (r - g) >= 90
            if is_red:
                if cur_x1 == -1:
                    cur_x1 = x
            else:
                if cur_x1 != -1:
                    if (x - cur_x1) > (best_x2 - best_x1):
                        best_x1, best_x2 = cur_x1, x
                    cur_x1 = -1
        if cur_x1 != -1 and (w - cur_x1) > (best_x2 - best_x1):
            best_x1, best_x2 = cur_x1, w
        if (best_x2 - best_x1) >= min_width:
            row_spans.append((y, best_x1, best_x2))

    if not row_spans:
        return None

    # Group vertically contiguous red spans into candidate button rectangles.
    best_rect: tuple[int, int, int, int] | None = None
    best_area = 0
    grp_y1, grp_x1, grp_x2 = row_spans[0]
    grp_y2 = grp_y1
    for y, x1, x2 in row_spans[1:]:
        if y - grp_y2 <= step_y * 2 and abs(x1 - grp_x1) <= 80 and abs(x2 - grp_x2) <= 80:
            grp_y2 = y
            grp_x1 = min(grp_x1, x1)
            grp_x2 = max(grp_x2, x2)
        else:
            gh = grp_y2 - grp_y1 + step_y
            gw = grp_x2 - grp_x1
            if gh >= min_height and gw * gh > best_area:
                best_area = gw * gh
                best_rect = (grp_x1, grp_y1, grp_x2, grp_y2 + step_y)
            grp_y1, grp_y2, grp_x1, grp_x2 = y, y, x1, x2

    gh = grp_y2 - grp_y1 + step_y
    gw = grp_x2 - grp_x1
    if gh >= min_height and gw * gh > best_area:
        best_rect = (grp_x1, grp_y1, grp_x2, grp_y2 + step_y)
    return best_rect


def _parse_socialautopro_page(xml_text: str, *, target_email: str = "") -> SocialAutoProPageState:
    """Parse Android uiautomator XML from Chrome showing socialautopro.com/tools/hotmail-oauth."""
    cleaned = (xml_text or "").strip()
    if not cleaned.startswith("<"):
        return SocialAutoProPageState(is_loaded=False)
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        return SocialAutoProPageState(is_loaded=False)

    server_v2_bounds: tuple[int, int, int, int] | None = None
    input_bounds: tuple[int, int, int, int] | None = None
    input_text = ""
    read_button_bounds: tuple[int, int, int, int] | None = None
    read_button_text = ""
    result_header_bounds: tuple[int, int, int, int] | None = None
    url_bar_text = ""

    v2_re = re.compile(r"^server\s*v2$", re.IGNORECASE)
    read_btn_re = re.compile(r"đọc\s*(?:email|mail)", re.IGNORECASE)
    emails_count_re = re.compile(r"\bemails?\b", re.IGNORECASE)
    target_email_low = (target_email or "").strip().lower()

    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        res_id = (node.attrib.get("resource-id") or "").strip()
        cls = (node.attrib.get("class") or "").strip()
        rect = _valid_rect(node.attrib.get("bounds") or "")

        if res_id.endswith(":id/url_bar") and text:
            url_bar_text = text
            continue

        if rect is None:
            continue

        if v2_re.search(text) or v2_re.search(desc):
            if server_v2_bounds is None or "Button" in cls:
                server_v2_bounds = rect

        if "EditText" in cls and not res_id.endswith(":id/url_bar") and input_bounds is None:
            input_bounds = rect
            input_text = text

        if (read_btn_re.search(text) or read_btn_re.search(desc)) and "Button" in cls:
            read_button_bounds = rect
            read_button_text = text or desc

        # Result header row sits below the "Đọc Email" button and shows the email address or "N emails".
        if rect[1] >= 1000 and "EditText" not in cls and "Button" not in cls:
            low_t = text.lower()
            if target_email_low and target_email_low in low_t and result_header_bounds is None:
                result_header_bounds = rect
            elif "@" in low_t and "." in low_t and "socialauto" not in low_t and result_header_bounds is None:
                result_header_bounds = rect
            elif emails_count_re.search(text) and result_header_bounds is None:
                result_header_bounds = rect

    is_loaded = bool(server_v2_bounds is not None or (input_bounds is not None and read_button_bounds is not None))
    return SocialAutoProPageState(
        is_loaded=is_loaded,
        server_v2_bounds=server_v2_bounds,
        input_bounds=input_bounds,
        input_text=input_text,
        read_button_bounds=read_button_bounds,
        read_button_text=read_button_text,
        result_header_bounds=result_header_bounds,
        url_bar_text=url_bar_text,
    )


def _parse_chrome_otp_page(xml_text: str) -> OtpPageState:
    """Parse Android uiautomator XML from Chrome showing TikTok's mobile 6-digit OTP page."""
    cleaned = (xml_text or "").strip()
    if not cleaned.startswith("<"):
        return OtpPageState(is_otp_page=False)
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        return OtpPageState(is_otp_page=False)

    saw_otp_heading = False
    is_captcha_visible = False
    edittext_rect: tuple[int, int, int, int] | None = None
    first_digit_box_rect: tuple[int, int, int, int] | None = None
    otp_container_rect: tuple[int, int, int, int] | None = None
    digit_boxes: list[tuple[int, str, tuple[int, int, int, int]]] = []
    submit_button_bounds: tuple[int, int, int, int] | None = None
    button_candidates: list[tuple[int, int, int, int]] = []
    url_bar_text = ""
    page_texts: list[str] = []

    otp_heading_re = re.compile(
        r"enter\s*[56][\s-]*digit|6[\s-]*digit\s*code|your code was sent|resend code|"
        r"nhập\s*mã.*[56]|gửi\s*lại\s*mã|mã\s*đã\s*được\s*gửi",
        re.IGNORECASE,
    )
    captcha_re = re.compile(
        r"verify to continue|drag the slider|select two objects|xác minh để tiếp tục|kéo thanh trượt",
        re.IGNORECASE,
    )
    submit_btn_re = re.compile(
        r"^(?:next|continue|sign\s*up|verify|confirm|tiếp|tiếp\s*tục|đăng\s*ký|xác\s*nhận)$",
        re.IGNORECASE,
    )

    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        res_id = (node.attrib.get("resource-id") or "").strip()
        cls = (node.attrib.get("class") or "").strip()
        rect = _valid_rect(node.attrib.get("bounds") or "")

        if res_id.endswith(":id/url_bar") and text:
            url_bar_text = text
            continue

        if text:
            page_texts.append(text)
        if desc:
            page_texts.append(desc)

        if otp_heading_re.search(text) or otp_heading_re.search(desc):
            saw_otp_heading = True
        if captcha_re.search(text) or captcha_re.search(desc):
            is_captcha_visible = True

        # Detect the 6-box OTP container: a clickable View containing an EditText and 5-6 TextView digit cells.
        children = list(node)
        if otp_container_rect is None and len(children) >= 5:
            child_tvs = [
                (c, _valid_rect(c.attrib.get("bounds") or ""))
                for c in children
                if "TextView" in (c.attrib.get("class") or "")
            ]
            valid_tvs = [(c, r) for c, r in child_tvs if r is not None and 50 <= (r[2] - r[0]) <= 180 and 50 <= (r[3] - r[1]) <= 160]
            if len(valid_tvs) >= 5:
                ys = {r[1] for _, r in valid_tvs}
                if len(ys) <= 2:
                    valid_tvs.sort(key=lambda item: item[1][0])
                    otp_container_rect = rect
                    first_digit_box_rect = valid_tvs[0][1]
                    for c, r in valid_tvs:
                        digit_boxes.append((r[0], (c.attrib.get("text") or "").strip(), r))

        if rect is None:
            continue

        if "EditText" in cls and not res_id.endswith(":id/url_bar") and edittext_rect is None:
            edittext_rect = rect

        if "Button" in cls and rect[1] >= 260 and not res_id.startswith("com.android.chromium:id/"):
            button_candidates.append(rect)
            if submit_btn_re.search(text) or submit_btn_re.search(desc):
                submit_button_bounds = rect

    url_low = url_bar_text.lower()
    is_otp_url = "digit-code" in url_low or "email-code" in url_low or "verify" in url_low
    is_otp_page = bool(saw_otp_heading or is_otp_url or first_digit_box_rect is not None)
    code_input_bounds = edittext_rect or first_digit_box_rect or otp_container_rect
    entered_digits = "".join(ch for _, ch, _ in sorted(digit_boxes, key=lambda item: item[0]) if ch.isdigit())

    return OtpPageState(
        is_otp_page=is_otp_page,
        is_captcha_visible=is_captcha_visible,
        code_input_bounds=code_input_bounds,
        entered_digits=entered_digits,
        submit_button_bounds=submit_button_bounds,
        button_candidates=tuple(button_candidates),
        error_text=_detect_chrome_blocking_error(page_texts),
        url_bar_text=url_bar_text,
    )


def generate_mumu_username() -> str:
    """Return ``zusername`` followed by 8 random lowercase chars from 0-9 and a-z (no uppercase)."""
    alphabet = string.ascii_lowercase + string.digits
    return "zusername" + "".join(random.choices(alphabet, k=8))


def _parse_chrome_username_page(xml_text: str) -> UsernamePageState:
    """Parse Android uiautomator XML from Chrome showing TikTok's mobile Create username page."""
    cleaned = (xml_text or "").strip()
    if not cleaned.startswith("<"):
        return UsernamePageState(is_username_page=False)
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        return UsernamePageState(is_username_page=False)

    saw_username_heading = False
    username_input_bounds: tuple[int, int, int, int] | None = None
    username_input_text = ""
    signup_button_bounds: tuple[int, int, int, int] | None = None
    signup_button_enabled = False
    username_taken = False
    url_bar_text = ""
    page_texts: list[str] = []

    heading_re = re.compile(
        r"create\s*(?:username|nickname|tiktok\s*id)|you can always change this later|"
        r"tạo\s*(?:tên\s*người\s*dùng|biệt\s*danh|tiktok\s*id)|bạn luôn có thể thay đổi sau",
        re.IGNORECASE,
    )
    signup_btn_re = re.compile(
        r"^(?:sign\s*up|đăng\s*ký|confirm|xác\s*nhận|next|continue|tiếp|tiếp\s*tục)$",
        re.IGNORECASE,
    )
    taken_re = re.compile(
        r"isn't available|not available|already taken|đã được sử dụng|không khả dụng|đã có người dùng",
        re.IGNORECASE,
    )

    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        res_id = (node.attrib.get("resource-id") or "").strip()
        cls = (node.attrib.get("class") or "").strip()
        enabled = (node.attrib.get("enabled") or "true").lower() == "true"
        rect = _valid_rect(node.attrib.get("bounds") or "")

        if res_id.endswith(":id/url_bar") and text:
            url_bar_text = text
            continue

        if text:
            page_texts.append(text)
        if desc:
            page_texts.append(desc)

        if heading_re.search(text) or heading_re.search(desc):
            saw_username_heading = True
        if taken_re.search(text) or taken_re.search(desc):
            username_taken = True

        if rect is None:
            continue

        if "EditText" in cls and not res_id.endswith(":id/url_bar") and username_input_bounds is None:
            username_input_bounds = rect
            username_input_text = text

        if (signup_btn_re.search(text) or signup_btn_re.search(desc)) and not res_id.startswith("com.android.chromium:id/"):
            # Ignore top header "Sign up" TextView; match actual submit Button below y=260.
            if "Button" in cls and rect[1] >= 260:
                signup_button_bounds = rect
                signup_button_enabled = enabled
            elif signup_button_bounds is None and rect[1] >= 320:
                signup_button_bounds = rect
                signup_button_enabled = enabled

    url_low = url_bar_text.lower()
    is_username_url = "create-username" in url_low or "create-nickname" in url_low or "set-username" in url_low
    is_username_page = bool(saw_username_heading or is_username_url)

    return UsernamePageState(
        is_username_page=is_username_page,
        username_input_bounds=username_input_bounds,
        username_input_text=username_input_text,
        signup_button_bounds=signup_button_bounds,
        signup_button_enabled=signup_button_enabled,
        username_taken=username_taken,
        error_text=_detect_chrome_blocking_error(page_texts),
        url_bar_text=url_bar_text,
    )


def _cdp_eval_ws(
    host: str,
    port: int,
    ws_path: str,
    expression: str,
    *,
    timeout: float = 10.0,
) -> object:
    """Evaluate a JS expression on a single Chrome DevTools tab over raw RFC6455 WebSocket (zero external deps)."""
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {ws_path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise EOFError("WebSocket handshake closed early")
            buf += chunk
        rest = buf.split(b"\r\n\r\n", 1)[1]

        def _send_text(text: str) -> None:
            data = text.encode("utf-8")
            mask = os.urandom(4)
            hdr = bytearray([0x81])
            ln = len(data)
            if ln < 126:
                hdr.append(0x80 | ln)
            elif ln < 65536:
                hdr.append(0x80 | 126)
                hdr += struct.pack("!H", ln)
            else:
                hdr.append(0x80 | 127)
                hdr += struct.pack("!Q", ln)
            hdr += mask
            masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            sock.sendall(bytes(hdr) + masked)

        def _recv_exact(n: int) -> bytes:
            nonlocal rest
            while len(rest) < n:
                chunk = sock.recv(65536)
                if not chunk:
                    raise EOFError("WebSocket closed")
                rest += chunk
            out, rest = rest[:n], rest[n:]
            return out

        def _recv_message() -> str:
            chunks: list[bytes] = []
            while True:
                b1, b2 = _recv_exact(2)
                fin = (b1 & 0x80) != 0
                opcode = b1 & 0x0F
                ln = b2 & 0x7F
                if ln == 126:
                    ln = struct.unpack("!H", _recv_exact(2))[0]
                elif ln == 127:
                    ln = struct.unpack("!Q", _recv_exact(8))[0]
                if b2 & 0x80:
                    mkey = _recv_exact(4)
                    payload = bytes(b ^ mkey[i % 4] for i, b in enumerate(_recv_exact(ln)))
                else:
                    payload = _recv_exact(ln)
                if opcode == 8:
                    raise EOFError("WebSocket close frame")
                if opcode == 9:
                    # Ignore ping frames and continue reading.
                    continue
                chunks.append(payload)
                if fin:
                    return b"".join(chunks).decode("utf-8", errors="replace")

        _send_text(
            json.dumps(
                {
                    "id": 1,
                    "method": "Runtime.evaluate",
                    "params": {"expression": expression, "returnByValue": True},
                }
            )
        )
        while True:
            msg = json.loads(_recv_message())
            if msg.get("id") == 1:
                return msg.get("result", {}).get("result", {}).get("value")
    finally:
        sock.close()


def _parse_vm_info(raw: object, fallback_index: str = "") -> MuMuVMInfo | None:
    if not isinstance(raw, dict):
        return None
    if raw.get("errcode", 0) != 0 or raw.get("error_code", 0) != 0:
        return None
    index = str(raw.get("index", fallback_index)).strip()
    if not index:
        return None
    name = str(raw.get("name") or f"MuMu #{index}").strip()
    android_version = str(raw.get("android_version") or "").strip()
    is_started = bool(raw.get("is_android_started"))
    adb_host = str(raw.get("adb_host_ip") or "127.0.0.1").strip() or "127.0.0.1"
    port_raw = raw.get("adb_port")
    adb_port = int(port_raw) if port_raw not in (None, "", 0, "0") else None
    return MuMuVMInfo(
        index=index,
        name=name,
        android_version=android_version,
        is_started=is_started,
        adb_host=adb_host,
        adb_port=adb_port,
    )


def find_mumu_manager() -> Path | None:
    """Locate MuMuManager.exe on Windows."""
    candidates = [
        Path(r"C:\Program Files\Netease\MuMuPlayer\nx_main\MuMuManager.exe"),
        Path(r"C:\Program Files\Netease\MuMuPlayerGlobal-12.0\shell\MuMuManager.exe"),
        Path(r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\MuMuManager.exe"),
        Path(r"D:\Program Files\Netease\MuMuPlayer\nx_main\MuMuManager.exe"),
        Path(r"D:\Program Files\Netease\MuMuPlayerGlobal-12.0\shell\MuMuManager.exe"),
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def find_mumu_adb(manager_path: Path | None = None) -> Path | None:
    """Locate adb.exe bundled with MuMuPlayer."""
    if manager_path is not None:
        sibling = manager_path.parent / "adb.exe"
        if sibling.is_file():
            return sibling
    candidates = [
        Path(r"C:\Program Files\Netease\MuMuPlayer\nx_main\adb.exe"),
        Path(r"C:\Program Files\Netease\MuMuPlayer\nx_device\12.0\shell\adb.exe"),
        Path(r"C:\Program Files\Netease\MuMuPlayerGlobal-12.0\shell\adb.exe"),
        Path(r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe"),
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def generate_random_imei() -> str:
    """Generate a valid 15-digit Luhn IMEI."""
    tac = random.choice(("864219", "867531", "352941", "358912", "861924", "865432"))
    body = tac + "".join(str(random.randint(0, 9)) for _ in range(8))
    total = 0
    for idx, ch in enumerate(body):
        digit = int(ch)
        if idx % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    check = (10 - (total % 10)) % 10
    return body + str(check)


def generate_random_android_id() -> str:
    """Generate a random 16-char lowercase hex Android ID."""
    return "".join(random.choices("0123456789abcdef", k=16))


def generate_random_mac() -> str:
    """Generate a locally administered unicast MAC address."""
    first = (random.randint(0, 255) & 0xFC) | 0x02
    rest = [random.randint(0, 255) for _ in range(5)]
    return ":".join(f"{b:02X}" for b in [first, *rest])


def random_device_spec() -> dict[str, str]:
    brand, model, miit = random.choice(DEVICE_PROFILES)
    return {
        "brand": brand,
        "model": model,
        "miit": miit,
        "imei": generate_random_imei(),
        "android_id": generate_random_android_id(),
        "mac_address": generate_random_mac(),
    }


def _run_subprocess(cmd: list[str], *, timeout: int = 120) -> subprocess.CompletedProcess:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=creationflags,
    )


def _parse_json_output(raw: str) -> dict:
    text = (raw or "").strip()
    if not text:
        return {}
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return {}
    try:
        data = json.loads(text[start : end + 1])
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


class MuMuController:
    """Wrapper around MuMuManager.exe and adb.exe for Android 12 VM lifecycle."""

    def __init__(self, manager_path: Path | None = None, adb_path: Path | None = None):
        self.manager = manager_path or find_mumu_manager()
        if self.manager is None:
            raise MuMuError(
                "Không tìm thấy MuMuManager.exe. Hãy kiểm tra đã cài MuMuPlayer tại C:\\Program Files\\Netease\\MuMuPlayer."
            )
        self.adb = adb_path or find_mumu_adb(self.manager)
        if self.adb is None:
            raise MuMuError("Không tìm thấy adb.exe của MuMuPlayer.")

    def _mumu(self, *args: str, timeout: int = 120) -> dict:
        proc = _run_subprocess([str(self.manager), *args], timeout=timeout)
        data = _parse_json_output(proc.stdout)
        if proc.returncode != 0 and not data:
            raise MuMuError(f"Lệnh MuMuManager thất bại ({' '.join(args[:3])}): {proc.stderr.strip() or proc.stdout.strip()}")
        return data

    def _adb(self, serial: str | None, *args: str, timeout: int = 120) -> subprocess.CompletedProcess:
        cmd = [str(self.adb)]
        if serial:
            cmd += ["-s", serial]
        cmd += list(args)
        return _run_subprocess(cmd, timeout=timeout)

    def list_vms(self) -> list[MuMuVMInfo]:
        """List all existing MuMuPlayer VMs without modifying them."""
        data = self._mumu("info", "-v", "all", timeout=30)
        if not data:
            return []
        vms: list[MuMuVMInfo] = []
        has_nested = any(isinstance(val, dict) for val in data.values())
        if "index" in data and not has_nested:
            vm = _parse_vm_info(data)
            if vm is not None:
                vms.append(vm)
        else:
            for key, val in data.items():
                vm = _parse_vm_info(val, fallback_index=str(key))
                if vm is not None:
                    vms.append(vm)
        vms.sort(key=lambda item: (0, int(item.index)) if item.index.isdigit() else (1, item.index))
        return vms

    def get_vm_info(self, vm_index: str) -> MuMuVMInfo | None:
        """Inspect a single existing MuMuPlayer VM by index."""
        idx = str(vm_index).strip()
        data = self._mumu("info", "-v", idx, timeout=30)
        if not data:
            return None
        raw = data.get(idx) if isinstance(data.get(idx), dict) else data
        return _parse_vm_info(raw, fallback_index=idx)

    def ensure_vm_running(self, vm_index: str, *, timeout: int = 120, on_progress=None) -> tuple[str, str]:
        """Launch an existing MuMuPlayer VM (or reuse if running) without touching its static proxy."""
        idx = str(vm_index).strip()
        vm = self.get_vm_info(idx)
        if vm is None:
            raise MuMuError(
                f"Không tìm thấy máy ảo MuMuPlayer #{idx}. Hãy kiểm tra danh sách máy ảo trong MuMuPlayer."
            )

        if vm.is_started and vm.serial:
            serial = vm.serial
            try:
                self._mumu("control", "-v", idx, "show_window", timeout=15)
            except Exception:
                pass
            self._adb(None, "connect", serial, timeout=20)
            if on_progress:
                on_progress(f"Máy ảo #{idx} ({vm.name}) đang chạy sẵn (ADB {serial}). Giữ nguyên proxy tĩnh.")
            return serial, vm.name

        if on_progress:
            on_progress(f"Đang mở máy ảo MuMuPlayer #{idx} ({vm.name}) và chờ Android khởi động xong...")
        res = self._mumu("control", "-v", idx, "launch", timeout=60)
        if res.get("errcode", 0) != 0:
            raise MuMuError(f"Không mở được máy ảo #{idx} ({vm.name}): {res.get('errmsg', res)}")

        deadline = time.monotonic() + timeout
        serial: str | None = None
        while time.monotonic() < deadline:
            cur = self.get_vm_info(idx)
            if cur is not None and cur.is_started and cur.serial:
                serial = cur.serial
                break
            time.sleep(2.0)

        if not serial:
            raise MuMuError(f"Máy ảo #{idx} ({vm.name}) khởi động quá thời gian ({timeout}s).")

        self._adb(None, "connect", serial, timeout=20)
        while time.monotonic() < deadline:
            chk = self._adb(serial, "shell", "getprop", "sys.boot_completed", timeout=15)
            if chk.returncode == 0 and chk.stdout.strip() == "1":
                break
            if chk.returncode != 0:
                self._adb(None, "connect", serial, timeout=15)
            time.sleep(1.5)
        time.sleep(1.5)

        try:
            self._mumu("control", "-v", idx, "show_window", timeout=15)
        except Exception:
            pass
        if on_progress:
            on_progress(f"Máy ảo #{idx} ({vm.name}) đã mở xong (ADB {serial}). Giữ nguyên proxy tĩnh.")
        return serial, vm.name

    def detect_chrome_package(self, serial: str) -> str:
        """Return the installed Chrome/Chromium Android package name inside the VM."""
        res = self._adb(serial, "shell", "pm", "list", "packages", timeout=20)
        if res.returncode != 0:
            raise MuMuError(f"Không kiểm tra được ứng dụng trên máy ảo ({serial}): {(res.stderr or res.stdout).strip()}")
        installed = {
            line.strip().split("package:", 1)[1].strip()
            for line in (res.stdout or "").splitlines()
            if line.strip().startswith("package:")
        }
        for candidate in CHROME_PACKAGE_CANDIDATES:
            if candidate in installed:
                return candidate
        raise MuMuError(
            "Không tìm thấy trình duyệt Chrome trong máy ảo MuMuPlayer. Hãy cài đặt Chrome vào máy ảo trước."
        )

    def dismiss_chrome_first_run_if_needed(
        self, serial: str, chrome_package: str, *, timeout: float = 12.0
    ) -> bool:
        """Dismiss Chrome's one-time welcome/sign-in prompts via pure ADB if shown on a fresh VM."""
        dismissed_any = False
        deadline = time.monotonic() + timeout
        fre_id_suffixes = (
            ":id/terms_accept",
            ":id/signin_fre_dismiss_button",
            ":id/negative_button",
            ":id/button_secondary",
            ":id/ack_button",
        )
        fre_text_re = re.compile(
            r"^(?:accept\s*&\s*continue|use without an account|continue without an account|"
            r"no thanks|got it|chấp nhận và tiếp tục|sử dụng mà không cần tài khoản|"
            r"không,?\s*cảm ơn|đã hiểu)$",
            re.IGNORECASE,
        )

        while time.monotonic() < deadline:
            focus = self._adb(serial, "shell", "dumpsys", "window", "displays", timeout=15)
            focus_lines = "\n".join(
                line for line in (focus.stdout or "").splitlines() if "mCurrentFocus" in line or "mFocusedApp" in line
            )
            if not re.search(r"firstrun|fre|signin", focus_lines, re.IGNORECASE):
                break

            dump_path = "/sdcard/_mumu_chrome_fre.xml"
            self._adb(serial, "shell", "uiautomator", "dump", dump_path, timeout=15)
            xml_res = self._adb(serial, "shell", "cat", dump_path, timeout=15)
            self._adb(serial, "shell", "rm", "-f", dump_path, timeout=10)

            xml_text = (xml_res.stdout or "").strip()
            if not xml_text.startswith("<"):
                time.sleep(1.0)
                continue

            try:
                root = ET.fromstring(xml_text)
            except ET.ParseError:
                time.sleep(1.0)
                continue

            clicked = False
            for node in root.iter("node"):
                res_id = (node.attrib.get("resource-id") or "").strip()
                text = (node.attrib.get("text") or "").strip()
                desc = (node.attrib.get("content-desc") or "").strip()
                if res_id.endswith(fre_id_suffixes) or fre_text_re.search(text) or fre_text_re.search(desc):
                    rect = _parse_bounds(node.attrib.get("bounds") or "")
                    if rect:
                        cx = (rect[0] + rect[2]) // 2
                        cy = (rect[1] + rect[3]) // 2
                        self._adb(serial, "shell", "input", "tap", str(cx), str(cy), timeout=10)
                        dismissed_any = True
                        clicked = True
                        time.sleep(1.5)
                        break
            if not clicked:
                break

        return dismissed_any

    def open_chrome_incognito_url(
        self,
        serial: str,
        url: str = TIKTOK_SIGNUP_URL,
        *,
        package_name: str | None = None,
        wait_before_navigate: float = 10.0,
        on_progress=None,
    ) -> str:
        """Open Chrome in Incognito (ẩn danh) mode inside MuMuPlayer and navigate to ``url``."""
        pkg = package_name or self.detect_chrome_package(serial)
        if on_progress:
            on_progress(f"Đang mở Chrome ({pkg}) ở chế độ ẩn danh (Incognito) trên MuMuPlayer và vào {url}...")

        def _launch_incognito_activity() -> bool:
            res = self._adb(
                serial,
                "shell",
                "am",
                "start",
                "-n",
                f"{pkg}/org.chromium.chrome.browser.incognito.IncognitoTabLauncher",
                timeout=25,
            )
            out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
            return res.returncode == 0 and not re.search(
                r"error:|unable to resolve|permission denial|exception|does not exist",
                out,
                re.IGNORECASE,
            )

        launched = _launch_incognito_activity()
        if not launched:
            self._adb(
                serial,
                "shell",
                "monkey",
                "-p",
                pkg,
                "-c",
                "android.intent.category.LAUNCHER",
                "1",
                timeout=20,
            )
        time.sleep(2.5)

        if self.dismiss_chrome_first_run_if_needed(serial, pkg):
            launched = _launch_incognito_activity()
            time.sleep(2.0)

        def _inspect_chrome_bar(xml_text: str):
            is_inc = False
            url_rect = None
            url_txt = ""
            menu_rect = None
            del_rect = None
            inc_menu_rect = None
            cleaned = (xml_text or "").strip()
            if not cleaned.startswith("<"):
                return is_inc, url_rect, url_txt, menu_rect, del_rect, inc_menu_rect
            try:
                root = ET.fromstring(cleaned)
            except ET.ParseError:
                return is_inc, url_rect, url_txt, menu_rect, del_rect, inc_menu_rect
            inc_item_re = re.compile(r"new\s+incognito\s+tab|tab\s+ẩn\s+danh\s+mới", re.IGNORECASE)
            for node in root.iter("node"):
                res_id = (node.attrib.get("resource-id") or "").strip()
                text = (node.attrib.get("text") or "").strip()
                desc = (node.attrib.get("content-desc") or "").strip()
                rect = _valid_rect(node.attrib.get("bounds") or "")
                low = (res_id + " " + text + " " + desc).lower()
                if "incognito" in low or "ẩn danh" in low:
                    if not inc_item_re.search(text) and not inc_item_re.search(desc):
                        is_inc = True
                if rect is None:
                    continue
                if res_id.endswith(":id/url_bar") or (url_rect is None and res_id.endswith(":id/search_box_text")):
                    url_rect = rect
                    url_txt = text
                if res_id.endswith(":id/menu_button"):
                    menu_rect = rect
                if res_id.endswith(":id/delete_button"):
                    del_rect = rect
                if inc_item_re.search(text) or inc_item_re.search(desc):
                    inc_menu_rect = rect
            return is_inc, url_rect, url_txt, menu_rect, del_rect, inc_menu_rect

        is_inc, url_rect, _url_txt, menu_rect, _del_rect, _ = _inspect_chrome_bar(self.dump_ui_xml(serial))

        # Retry briefly if Chrome UI was still initializing on a freshly cloned VM.
        if url_rect is None and menu_rect is None:
            for retry_idx in range(4):
                time.sleep(2.0)
                if retry_idx == 1:
                    _launch_incognito_activity()
                    time.sleep(2.0)
                self.dismiss_chrome_first_run_if_needed(serial, pkg, timeout=4.0)
                is_inc, url_rect, _url_txt, menu_rect, _del_rect, _ = _inspect_chrome_bar(self.dump_ui_xml(serial))
                if url_rect is not None or menu_rect is not None:
                    break

        # Fallback: open Incognito tab via Chrome's 3-dot menu if IncognitoTabLauncher wasn't active.
        if not is_inc and menu_rect is not None:
            self._tap_rect(serial, menu_rect)
            time.sleep(1.2)
            _, _, _, _, _, inc_menu_rect = _inspect_chrome_bar(self.dump_ui_xml(serial))
            if inc_menu_rect is not None:
                self._tap_rect(serial, inc_menu_rect)
                time.sleep(2.0)
                is_inc, url_rect, _url_txt, _, _, _ = _inspect_chrome_bar(self.dump_ui_xml(serial))

        if url_rect is None:
            raise MuMuError("Đã mở Chrome ẩn danh nhưng không tìm thấy thanh địa chỉ (url_bar) để vào TikTok.")

        if wait_before_navigate > 0:
            if on_progress:
                on_progress(
                    f"Đã mở chế độ ẩn danh (Incognito) Chrome. Chờ {wait_before_navigate:g}s rồi mới nhập địa chỉ {url}..."
                )
            time.sleep(wait_before_navigate)
            _, refreshed_url_rect, _, _, _, _ = _inspect_chrome_bar(self.dump_ui_xml(serial))
            if refreshed_url_rect is not None:
                url_rect = refreshed_url_rect

        target_host = ""
        host_m = re.search(r"https?://(?:www\.)?([^/]+)", url, re.IGNORECASE)
        if host_m:
            target_host = host_m.group(1).lower()

        for attempt in range(2):
            self._tap_rect(serial, url_rect)
            time.sleep(0.8)
            _, _, focused_txt, _, del_rect, _ = _inspect_chrome_bar(self.dump_ui_xml(serial))
            if del_rect is not None:
                self._tap_rect(serial, del_rect)
                time.sleep(0.4)
            elif focused_txt and not re.search(r"search or type|tìm kiếm hoặc nhập", focused_txt, re.IGNORECASE):
                self._clear_edittext_adb(serial, focused_txt)
                time.sleep(0.3)

            self._input_text_adb(serial, url)
            time.sleep(0.4)
            self._adb(serial, "shell", "input", "keyevent", "66", timeout=10)
            time.sleep(3.0)

            _, cur_url_rect, cur_url_txt, _, _, _ = _inspect_chrome_bar(self.dump_ui_xml(serial))
            if not target_host or target_host in cur_url_txt.lower():
                break
            if cur_url_rect is not None:
                url_rect = cur_url_rect

        if on_progress:
            on_progress(f"Đã mở Chrome ẩn danh (Incognito) trên MuMuPlayer và truy cập {url}.")
        return pkg

    def open_chrome_url(
        self,
        serial: str,
        url: str = TIKTOK_SIGNUP_URL,
        *,
        package_name: str | None = None,
        incognito: bool = False,
        on_progress=None,
    ) -> str:
        """Open Chrome inside the MuMuPlayer VM and navigate to ``url`` (optionally in Incognito mode)."""
        if incognito:
            return self.open_chrome_incognito_url(
                serial,
                url=url,
                package_name=package_name,
                on_progress=on_progress,
            )
        pkg = package_name or self.detect_chrome_package(serial)
        if on_progress:
            on_progress(f"Đang mở Chrome ({pkg}) trên MuMuPlayer và vào {url}...")
        res = self._adb(
            serial,
            "shell",
            "am",
            "start",
            "-a",
            "android.intent.action.VIEW",
            "-d",
            url,
            "-p",
            pkg,
            timeout=25,
        )
        output = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
        if res.returncode != 0 or re.search(r"error:|unable to resolve|permission denial|exception", output, re.IGNORECASE):
            raise MuMuError(f"Không mở được Chrome tới {url}: {output[:240]}")

        time.sleep(2.5)
        if self.dismiss_chrome_first_run_if_needed(serial, pkg):
            self._adb(
                serial,
                "shell",
                "am",
                "start",
                "-a",
                "android.intent.action.VIEW",
                "-d",
                url,
                "-p",
                pkg,
                timeout=25,
            )
            time.sleep(2.0)

        if on_progress:
            on_progress(f"Đã mở Chrome trên MuMuPlayer và truy cập {url}.")
        return pkg

    def dump_ui_xml(self, serial: str, *, remote_path: str = "/sdcard/_mumu_ui.xml") -> str:
        """Dump the current Android UI hierarchy XML using pure ADB uiautomator."""
        self._adb(serial, "shell", "uiautomator", "dump", remote_path, timeout=15)
        xml_res = self._adb(serial, "shell", "cat", remote_path, timeout=15)
        self._adb(serial, "shell", "rm", "-f", remote_path, timeout=10)
        return (xml_res.stdout or "").strip()

    def _tap_rect(self, serial: str, rect: tuple[int, int, int, int]) -> None:
        cx = (rect[0] + rect[2]) // 2
        cy = (rect[1] + rect[3]) // 2
        self._adb(serial, "shell", "input", "tap", str(cx), str(cy), timeout=10)

    def scroll_chrome_birthday_wheel(
        self,
        serial: str,
        field: str,
        target_value: int,
        *,
        max_attempts: int = 20,
        on_progress=None,
    ) -> int:
        """Scroll one TikTok mobile Chrome birthday wheel ('month', 'day', or 'year') cleanly to ``target_value``."""
        attr = f"{field}_wheel"
        prev_value: int | None = None
        prev_diff: int | None = None
        drag_scale = 1.0
        last_seen: int | None = None

        for _ in range(max_attempts):
            state = _parse_chrome_birthday_page(self.dump_ui_xml(serial))
            wheel: BirthdayWheelColumn | None = getattr(state, attr, None)
            if wheel is None:
                time.sleep(0.5)
                continue

            last_seen = wheel.current_value
            if wheel.current_value == target_value:
                return wheel.current_value

            cur_diff = target_value - wheel.current_value
            if prev_value is not None and wheel.current_value == prev_value:
                # Stuck on same value -> boost drag slightly.
                drag_scale = min(1.85, drag_scale + 0.25)
            elif prev_diff is not None and ((cur_diff > 0) != (prev_diff > 0)):
                # Crossed past target -> dampen drag to stop oscillation immediately.
                drag_scale = max(0.55, drag_scale * 0.72)
            else:
                drag_scale = 1.0

            x1, y1, x2, y2, duration_ms, settle_s = _compute_wheel_swipe(
                wheel,
                target_value,
                stuck_boost=drag_scale,
            )
            if drag_scale < 1.0:
                duration_ms += 120
            self._adb(
                serial,
                "shell",
                "input",
                "swipe",
                str(x1),
                str(y1),
                str(x2),
                str(y2),
                str(duration_ms),
                timeout=15,
            )
            prev_value = wheel.current_value
            prev_diff = cur_diff
            time.sleep(settle_s)

        state = _parse_chrome_birthday_page(self.dump_ui_xml(serial))
        wheel = getattr(state, attr, None)
        if wheel is not None:
            last_seen = wheel.current_value
            if wheel.current_value == target_value:
                return wheel.current_value

        if on_progress:
            on_progress(f"Cảnh báo: cột {field} dừng ở {last_seen} thay vì {target_value}.")
        raise MuMuError(
            f"Không kéo được cột {field} đến giá trị {target_value} trên trang ngày sinh (đang dừng ở {last_seen})."
        )

    def complete_chrome_birthday_page(
        self,
        serial: str,
        *,
        birthday: date | None = None,
        timeout: float = 45.0,
        on_progress=None,
    ) -> date:
        """Pre-randomize birthday (Month 1–12 EN, Day 1–28, Year 1990–2005), scroll Month -> 2–5s -> Day -> 2–5s -> Year, then click Next."""
        target = birthday or random_mumu_birthday(1990, 2005)
        month_en = calendar.month_name[target.month]
        if on_progress:
            on_progress(
                f"Đã random sẵn ngày sinh mục tiêu: {month_en} {target.day}, {target.year} "
                f"({target:%d/%m/%Y} — tháng 1–12, ngày 1–28, năm 1990–2005). "
                "Đang chờ trang chọn ngày sinh trên Chrome..."
            )

        deadline = time.monotonic() + timeout
        ready_state: BirthdayPageState | None = None
        while time.monotonic() < deadline:
            state = _parse_chrome_birthday_page(self.dump_ui_xml(serial))
            if state.cookie_dismiss_bounds is not None:
                self._tap_rect(serial, state.cookie_dismiss_bounds)
                time.sleep(1.0)
                continue
            if state.year_wheel is not None and state.month_wheel is not None and state.day_wheel is not None:
                ready_state = state
                break
            if state.is_birthday_page and state.birthday_input_bounds is not None:
                self._tap_rect(serial, state.birthday_input_bounds)
                time.sleep(1.0)
                continue
            if not state.is_birthday_page and state.use_phone_or_email_bounds is not None:
                if on_progress:
                    on_progress("Đang bấm 'Use phone or email' để vào trang chọn ngày sinh...")
                self._tap_rect(serial, state.use_phone_or_email_bounds)
                time.sleep(2.0)
                continue
            time.sleep(1.0)

        if ready_state is None:
            raise MuMuError("Chưa thấy trang chọn ngày sinh (3 cột tháng/ngày/năm) trên Chrome của MuMuPlayer.")

        if on_progress:
            on_progress(f"Đã vào trang ngày sinh. Đang kéo cột tháng tới {month_en} (tháng {target.month})...")
        self.scroll_chrome_birthday_wheel(serial, "month", target.month, on_progress=on_progress)

        wait_day = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Đã chọn xong tháng {month_en}. Chờ ngẫu nhiên {wait_day:.1f}s rồi kéo ngày tới {target.day} (1–28)...")
        time.sleep(wait_day)
        self.scroll_chrome_birthday_wheel(serial, "day", target.day, on_progress=on_progress)

        wait_year = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Đã chọn xong ngày {target.day}. Chờ ngẫu nhiên {wait_year:.1f}s rồi kéo năm tới {target.year} (1990–2005)...")
        time.sleep(wait_year)
        self.scroll_chrome_birthday_wheel(serial, "year", target.year, on_progress=on_progress)

        time.sleep(0.4)
        final_state = _parse_chrome_birthday_page(self.dump_ui_xml(serial))
        next_rect = final_state.next_button_bounds or ready_state.next_button_bounds
        if next_rect is None:
            raise MuMuError("Đã chọn ngày sinh nhưng không tìm thấy nút Next trên màn hình Chrome.")

        if on_progress:
            on_progress(f"Đã chọn ngày sinh {target:%d/%m/%Y}. Đang bấm nút Next...")
        self._tap_rect(serial, next_rect)
        time.sleep(2.0)

        after_state = _parse_chrome_birthday_page(self.dump_ui_xml(serial))
        if after_state.is_birthday_page and after_state.next_button_bounds is not None:
            self._tap_rect(serial, after_state.next_button_bounds)
            time.sleep(2.0)

        if on_progress:
            on_progress(f"Đã chọn ngày sinh {target:%d/%m/%Y} và bấm Next thành công.")
        return target

    def capture_screen_png(self, serial: str) -> bytes | None:
        """Capture the current emulator screen as raw PNG bytes via pure ADB (returns None if FLAG_SECURE/black)."""
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                [str(self.adb), "-s", serial, "exec-out", "screencap", "-p"],
                capture_output=True,
                timeout=15,
                creationflags=creationflags,
            )
            if proc.returncode == 0 and proc.stdout and proc.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
                try:
                    from PIL import Image

                    im = Image.open(io.BytesIO(proc.stdout)).convert("RGB")
                    raw = im.tobytes()
                    step = max(3, (len(raw) // 3 // 600) * 3)
                    sampled = 0
                    non_black = 0
                    for idx in range(0, len(raw) - 2, step):
                        sampled += 1
                        if raw[idx] > 5 or raw[idx + 1] > 5 or raw[idx + 2] > 5:
                            non_black += 1
                    if sampled > 0 and (non_black / sampled) < 0.01:
                        return None
                except Exception:
                    pass
                return proc.stdout
        except Exception:
            pass
        return None

    def is_consent_circle_red(
        self,
        serial: str,
        rect: tuple[int, int, int, int],
        *,
        fallback_xml_checked: bool = False,
        min_red_ratio: float = 0.08,
    ) -> tuple[bool, float | None]:
        """Check whether the white circular consent button has turned red (pixel check with XML fallback)."""
        png_bytes = self.capture_screen_png(serial)
        if png_bytes:
            try:
                ratio = _red_pixel_ratio_in_png(png_bytes, rect)
                return ratio >= min_red_ratio, ratio
            except Exception:
                pass
        return fallback_xml_checked, None

    def _input_text_adb(self, serial: str, text: str) -> None:
        quoted = _shell_quote_adb_text(text)
        self._adb(serial, "shell", f"input text {quoted}", timeout=20)

    def _clear_edittext_adb(self, serial: str, current_text: str) -> None:
        if not current_text:
            return
        self._adb(serial, "shell", "input", "keyevent", "123", timeout=10)
        count = min(64, len(current_text) + 5)
        self._adb(serial, "shell", "input", "keyevent", *(["67"] * count), timeout=15)

    def complete_chrome_email_page(
        self,
        serial: str,
        email: str,
        *,
        timeout: float = 45.0,
        on_progress=None,
    ) -> bool:
        """Switch from Phone to Email tab, type email, wait 2–5s, tap white circle, wait 2–5s, tap Next & verify red."""
        target_email = (email or "").strip()
        if not target_email:
            raise MuMuError("Chưa có địa chỉ email để điền vào trang đăng ký TikTok.")

        if on_progress:
            on_progress("Đang chờ giao diện nhập SĐT / Email sau bước ngày sinh...")

        deadline = time.monotonic() + timeout
        email_state: EmailSignupPageState | None = None
        while time.monotonic() < deadline:
            xml = self.dump_ui_xml(serial)
            pw_check = _parse_chrome_password_page(xml)
            if pw_check.is_password_page:
                if on_progress:
                    on_progress("Đã ở sẵn trang nhập mật khẩu (Create password).")
                return True

            state = _parse_chrome_email_page(xml)
            if state.cookie_dismiss_bounds is not None:
                self._tap_rect(serial, state.cookie_dismiss_bounds)
                time.sleep(1.0)
                continue

            if state.is_email_tab and state.email_input_bounds is not None:
                email_state = state
                break

            if state.is_phone_tab and state.email_tab_bounds is not None:
                if on_progress:
                    on_progress("Đang ở giao diện nhập SĐT. Nhấn vào giữa nút 'Email' ở trên...")
                self._tap_rect(serial, state.email_tab_bounds)
                time.sleep(1.5)
                continue

            if state.email_tab_bounds is not None and not state.is_email_tab:
                if on_progress:
                    on_progress("Đang nhấn vào giữa nút 'Email' ở trên...")
                self._tap_rect(serial, state.email_tab_bounds)
                time.sleep(1.5)
                continue

            time.sleep(1.0)

        if email_state is None or email_state.email_input_bounds is None:
            raise MuMuError("Chưa thấy giao diện nhập Email trên Chrome sau bước chọn ngày sinh.")

        if on_progress:
            on_progress(f"Đã chuyển sang tab Email. Đang nhập email {target_email} (từ reg.txt)...")
        self._tap_rect(serial, email_state.email_input_bounds)
        time.sleep(0.6)
        if email_state.email_input_text and email_state.email_input_text.strip().lower() != target_email.lower():
            self._clear_edittext_adb(serial, email_state.email_input_text)
            time.sleep(0.3)
        if email_state.email_input_text.strip().lower() != target_email.lower():
            self._input_text_adb(serial, target_email)
            time.sleep(0.8)
            verify_state = _parse_chrome_email_page(self.dump_ui_xml(serial))
            if not verify_state.email_input_text and verify_state.email_input_bounds is not None:
                self._tap_rect(serial, verify_state.email_input_bounds)
                time.sleep(0.5)
                self._input_text_adb(serial, target_email)
                time.sleep(0.8)

        wait_circle = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Đã nhập email {target_email}. Chờ ngẫu nhiên {wait_circle:.1f}s rồi bấm nút tròn màu trắng...")
        time.sleep(wait_circle)

        state = _parse_chrome_email_page(self.dump_ui_xml(serial))
        circle_rect = state.consent_circle_bounds or state.consent_checkbox_bounds
        if circle_rect is not None:
            if on_progress:
                on_progress("Đang bấm nút tròn màu trắng...")
            self._tap_rect(serial, circle_rect)
        elif on_progress:
            on_progress("Cảnh báo: chưa thấy nút tròn màu trắng trên trang Email, tiếp tục bước bấm Next...")

        wait_next = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Chờ ngẫu nhiên {wait_next:.1f}s trước khi bấm nút Next...")
        time.sleep(wait_next)

        state = _parse_chrome_email_page(self.dump_ui_xml(serial))
        next_rect = state.next_button_bounds or email_state.next_button_bounds
        if next_rect is None:
            raise MuMuError("Đã nhập email nhưng không tìm thấy nút Next trên màn hình Chrome.")

        if on_progress:
            on_progress("Đang bấm nút Next sau khi nhập email...")
        self._tap_rect(serial, next_rect)
        time.sleep(2.8)

        # Verify page transitioned; if Next did nothing, check whether the white circle turned red.
        for attempt in range(1, 4):
            xml = self.dump_ui_xml(serial)
            pw_state = _parse_chrome_password_page(xml)
            if pw_state.is_password_page:
                if on_progress:
                    on_progress("Đã chuyển sang trang tạo mật khẩu (Create password).")
                return True

            cur_state = _parse_chrome_email_page(xml)
            if not cur_state.is_phone_or_email_page:
                time.sleep(1.0)
                return True

            if cur_state.error_text:
                raise MuMuError(cur_state.error_text)

            check_rect = cur_state.consent_circle_bounds or cur_state.consent_checkbox_bounds
            if check_rect is not None:
                turned_red, red_ratio = self.is_consent_circle_red(
                    serial,
                    check_rect,
                    fallback_xml_checked=cur_state.consent_checked,
                )
                ratio_note = f" (tỉ lệ đỏ {red_ratio * 100:.1f}%)" if red_ratio is not None else ""
                if not turned_red:
                    if on_progress:
                        on_progress(
                            f"Bấm Next chưa có phản hồi (lần {attempt}) — kiểm tra thấy ô tròn vẫn màu trắng, "
                            f"chưa chuyển sang màu đỏ{ratio_note}. Đang bấm lại ô tròn..."
                        )
                    tap_rect = (
                        cur_state.consent_checkbox_bounds
                        if (attempt % 2 == 0 and cur_state.consent_checkbox_bounds is not None)
                        else check_rect
                    )
                    self._tap_rect(serial, tap_rect)
                    wait_after_circle = _random_human_delay(2.0, 5.0)
                    if on_progress:
                        on_progress(f"Đã bấm lại ô tròn. Chờ ngẫu nhiên {wait_after_circle:.1f}s rồi bấm Next...")
                    time.sleep(wait_after_circle)
                    recheck_red, recheck_ratio = self.is_consent_circle_red(
                        serial,
                        check_rect,
                        fallback_xml_checked=True,
                    )
                    if on_progress:
                        r_note = f" ({recheck_ratio * 100:.1f}%)" if recheck_ratio is not None else ""
                        status_txt = "đã chuyển sang màu đỏ" if recheck_red else "vẫn chưa thấy màu đỏ"
                        on_progress(f"Kiểm tra lại ô tròn: {status_txt}{r_note}.")
                else:
                    if on_progress:
                        on_progress(
                            f"Bấm Next chưa chuyển trang (lần {attempt}) — kiểm tra thấy ô tròn đã chuyển sang màu đỏ"
                            f"{ratio_note}. Đang bấm lại nút Next..."
                        )
                    time.sleep(1.5)
            else:
                if on_progress:
                    on_progress(f"Bấm Next chưa chuyển trang (lần {attempt}). Đang bấm lại nút Next...")
                time.sleep(1.5)

            fresh_xml = self.dump_ui_xml(serial)
            if _parse_chrome_password_page(fresh_xml).is_password_page:
                if on_progress:
                    on_progress("Đã chuyển sang trang tạo mật khẩu (Create password).")
                return True
            fresh_email_state = _parse_chrome_email_page(fresh_xml)
            if not fresh_email_state.is_phone_or_email_page:
                return True
            if fresh_email_state.error_text:
                raise MuMuError(fresh_email_state.error_text)

            retry_next = fresh_email_state.next_button_bounds or next_rect
            self._tap_rect(serial, retry_next)
            time.sleep(2.8)

        final_xml = self.dump_ui_xml(serial)
        if _parse_chrome_password_page(final_xml).is_password_page:
            if on_progress:
                on_progress("Đã chuyển sang trang tạo mật khẩu (Create password).")
            return True
        final_state = _parse_chrome_email_page(final_xml)
        if not final_state.is_phone_or_email_page:
            return True
        if final_state.error_text:
            raise MuMuError(final_state.error_text)
        raise MuMuError(
            "Đã bấm Next trên trang Email nhiều lần nhưng trang không chuyển sang bước nhập mật khẩu."
        )

    def complete_chrome_password_page(
        self,
        serial: str,
        password: str,
        *,
        submit: bool = True,
        timeout: float = 35.0,
        on_progress=None,
    ) -> tuple[bool, bool]:
        """Fill password on TikTok's mobile Chrome Create password page using the old rule (password + '@123')."""
        base_password = (password or "").strip()
        if not base_password:
            raise MuMuError("Chưa có mật khẩu trong reg.txt để điền vào trang tạo mật khẩu.")
        tiktok_password = base_password + "@123"

        if on_progress:
            on_progress("Đang chờ giao diện tạo mật khẩu (Create password)...")

        deadline = time.monotonic() + timeout
        pw_state: PasswordPageState | None = None
        while time.monotonic() < deadline:
            state = _parse_chrome_password_page(self.dump_ui_xml(serial))
            if state.cookie_dismiss_bounds is not None:
                self._tap_rect(serial, state.cookie_dismiss_bounds)
                time.sleep(1.0)
                continue
            if state.is_password_page and state.password_input_bounds is not None:
                pw_state = state
                break
            time.sleep(1.0)

        if pw_state is None or pw_state.password_input_bounds is None:
            raise MuMuError("Chưa thấy giao diện nhập mật khẩu (Create password) trên Chrome của MuMuPlayer.")

        if on_progress:
            on_progress("Đã vào trang tạo mật khẩu. Đang nhập mật khẩu theo quy tắc cũ (mật khẩu gốc + @123)...")
        self._tap_rect(serial, pw_state.password_input_bounds)
        time.sleep(0.6)
        if pw_state.password_input_text:
            self._clear_edittext_adb(serial, pw_state.password_input_text)
            time.sleep(0.3)
        self._input_text_adb(serial, tiktok_password)
        time.sleep(0.8)

        if not submit:
            if on_progress:
                on_progress("Đã điền mật khẩu theo quy tắc cũ (+ @123).")
            return True, False

        wait_submit = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Đã nhập mật khẩu (+ @123). Chờ ngẫu nhiên {wait_submit:.1f}s rồi bấm nút Sign up / Next...")
        time.sleep(wait_submit)

        after_state = _parse_chrome_password_page(self.dump_ui_xml(serial))
        if after_state.error_text:
            raise MuMuError(after_state.error_text)

        submit_rect = after_state.submit_button_bounds or pw_state.submit_button_bounds
        if submit_rect is None:
            if on_progress:
                on_progress("Đã nhập mật khẩu (+ @123) nhưng không tìm thấy nút Sign up / Next trên màn hình.")
            return True, False

        self._tap_rect(serial, submit_rect)
        time.sleep(2.5)
        if on_progress:
            on_progress("Đã nhập mật khẩu (+ @123) và bấm nút Sign up / Next.")
        return True, True

    def _input_text_adb_chunked(self, serial: str, text: str, *, chunk_size: int = 120) -> None:
        """Type long strings (e.g. OAuth refresh token rows) reliably via chunked ADB input text."""
        if not text:
            return
        for idx in range(0, len(text), max(20, chunk_size)):
            self._input_text_adb(serial, text[idx : idx + chunk_size])

    def _with_chrome_devtools_port(self, serial: str):
        """Context-free helper returning forwarded local TCP port for Android Chrome DevTools (or None)."""
        fwd = self._adb(serial, "forward", "tcp:0", "localabstract:chrome_devtools_remote", timeout=10)
        port_txt = (fwd.stdout or "").strip()
        if fwd.returncode != 0 or not port_txt.isdigit():
            return None
        return int(port_txt)

    def _remove_adb_forward(self, serial: str, port: int) -> None:
        try:
            self._adb(serial, "forward", "--remove", f"tcp:{port}", timeout=10)
        except Exception:
            pass

    def _list_chrome_devtools_tabs(self, port: int) -> list[dict]:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return data if isinstance(data, list) else []

    def _read_socialautopro_mail_cards_dom(self, serial: str) -> list[str]:
        """Read email result cards from ONLY the socialautopro.com Chrome tab (never attaches to TikTok)."""
        port = self._with_chrome_devtools_port(serial)
        if port is None:
            return []
        try:
            tabs = self._list_chrome_devtools_tabs(port)
            target = next(
                (t for t in tabs if "socialautopro.com" in (t.get("url") or "").lower() and t.get("webSocketDebuggerUrl")),
                None,
            )
            if target is None:
                return []
            ws_url = str(target["webSocketDebuggerUrl"])
            ws_path = "/" + ws_url.split("/", 3)[3]

            # If the account result card is collapsed, click its header inside socialautopro to render email items.
            expand_js = """(() => {
                const items = document.querySelectorAll('div.bg-white.rounded-lg');
                if (items.length > 0) return items.length;
                const header = document.querySelector('div.rounded-xl.border.bg-green-50 div.cursor-pointer');
                if (header) { header.click(); return -1; }
                return 0;
            })()"""
            expanded = _cdp_eval_ws("127.0.0.1", port, ws_path, expand_js, timeout=10.0)
            if expanded == -1:
                time.sleep(1.2)

            extract_js = """(() => {
                const items = [...document.querySelectorAll('div.bg-white.rounded-lg')];
                if (items.length > 0) {
                    return items.map(el => (el.innerText || '').trim()).filter(Boolean);
                }
                const green = [...document.querySelectorAll('div.rounded-xl.border.bg-green-50')];
                return green.map(el => (el.innerText || '').trim()).filter(Boolean);
            })()"""
            result = _cdp_eval_ws("127.0.0.1", port, ws_path, extract_js, timeout=10.0)
            if isinstance(result, list):
                return [str(x) for x in result if str(x).strip()]
            return []
        except Exception:
            return []
        finally:
            self._remove_adb_forward(serial, port)

    def _close_socialautopro_tabs_and_focus_tiktok(self, serial: str) -> bool:
        """Close ONLY socialautopro.com tab(s) in Android Chrome and return focus to the active TikTok tab."""
        port = self._with_chrome_devtools_port(serial)
        if port is not None:
            try:
                tabs = self._list_chrome_devtools_tabs(port)
                social_ids = [
                    str(t["id"])
                    for t in tabs
                    if t.get("id") and "socialautopro.com" in (t.get("url") or "").lower()
                ]
                tiktok_tab = next(
                    (
                        t
                        for t in tabs
                        if t.get("id")
                        and "tiktok.com/signup" in (t.get("url") or "").lower()
                        and ("digit-code" in (t.get("url") or "").lower() or "verify" in (t.get("url") or "").lower())
                    ),
                    None,
                ) or next(
                    (t for t in tabs if t.get("id") and "tiktok.com/signup" in (t.get("url") or "").lower()),
                    None,
                )

                for tab_id in social_ids:
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/close/{tab_id}", timeout=5).read()
                    except Exception:
                        pass

                if tiktok_tab is not None:
                    try:
                        urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/json/activate/{tiktok_tab['id']}", timeout=5
                        ).read()
                    except Exception:
                        pass

                if social_ids:
                    time.sleep(1.5)
                    self._ensure_tiktok_incognito_tab_foreground(serial)
                    return True
            except Exception:
                pass
            finally:
                self._remove_adb_forward(serial, port)

        # Fallback: press Android Back key if DevTools tab close wasn't available.
        self._adb(serial, "shell", "input", "keyevent", "4", timeout=10)
        time.sleep(1.5)
        self._ensure_tiktok_incognito_tab_foreground(serial)
        return False

    def _ensure_tiktok_incognito_tab_foreground(self, serial: str) -> bool:
        """If Chrome remained on the Normal tab strip after closing socialautopro, switch back to the Incognito TikTok tab."""
        try:
            xml = self.dump_ui_xml(serial)
        except Exception:
            return False
        if _parse_chrome_otp_page(xml).is_otp_page or "tiktok.com" in (xml or "").lower():
            return True

        def _find_node_rect(xml_text: str, *, res_suffixes: tuple[str, ...] = (), text_re: re.Pattern | None = None):
            cleaned = (xml_text or "").strip()
            if not cleaned.startswith("<"):
                return None
            try:
                root = ET.fromstring(cleaned)
            except ET.ParseError:
                return None
            for node in root.iter("node"):
                res_id = (node.attrib.get("resource-id") or "").strip()
                text = (node.attrib.get("text") or "").strip()
                desc = (node.attrib.get("content-desc") or "").strip()
                rect = _valid_rect(node.attrib.get("bounds") or "")
                if rect is None:
                    continue
                if res_suffixes and res_id.endswith(res_suffixes):
                    return rect
                if text_re is not None and (text_re.search(text) or text_re.search(desc)):
                    return rect
            return None

        switcher_rect = _find_node_rect(xml, res_suffixes=(":id/tab_switcher_button",))
        if switcher_rect is None:
            return False
        self._tap_rect(serial, switcher_rect)
        time.sleep(1.2)

        sw_xml = self.dump_ui_xml(serial)
        inc_tab_btn = _find_node_rect(
            sw_xml,
            text_re=re.compile(r"incognito|ẩn\s*danh", re.IGNORECASE),
        )
        if inc_tab_btn is not None:
            self._tap_rect(serial, inc_tab_btn)
            time.sleep(1.2)
            sw_xml = self.dump_ui_xml(serial)

        tiktok_card = _find_node_rect(
            sw_xml,
            text_re=re.compile(r"tiktok|sign\s*up|verify|6-digit|mã\s*xác", re.IGNORECASE),
        ) or _find_node_rect(sw_xml, res_suffixes=(":id/tab_thumbnail", ":id/card_view"))
        if tiktok_card is not None:
            self._tap_rect(serial, tiktok_card)
            time.sleep(1.5)
            return True
        return False

    def _find_otp_red_button_rect(
        self,
        serial: str,
        otp_state: OtpPageState,
    ) -> tuple[int, int, int, int] | None:
        """Locate the red submit button on TikTok's OTP screen using both UI XML and PNG pixel color."""
        png_bytes = self.capture_screen_png(serial)
        if png_bytes:
            # Prefer a Button node whose actual pixels are TikTok red.
            for rect in otp_state.button_candidates:
                try:
                    if _is_rect_red_in_png(png_bytes, rect, min_red_ratio=0.15):
                        return rect
                except Exception:
                    pass
            # If no XML Button was red (or rendered as View), scan screenshot directly for the red button rectangle.
            try:
                scanned = _find_red_button_rect_in_png(png_bytes, min_y=380)
                if scanned is not None:
                    return scanned
            except Exception:
                pass

        if otp_state.submit_button_bounds is not None:
            return otp_state.submit_button_bounds
        if otp_state.button_candidates:
            return otp_state.button_candidates[-1]
        return None

    def read_otp_from_socialautopro_tab(
        self,
        serial: str,
        registration_line: str,
        *,
        chrome_package: str | None = None,
        email: str = "",
        mail_wait_seconds: float = 30.0,
        tolerance_seconds: int = 600,
        timeout: float = 45.0,
        on_progress=None,
    ) -> str:
        """Open socialautopro.com/tools/hotmail-oauth in a new Chrome tab, read fresh OTP (±10 min), then close tab."""
        clean_row = strip_leading_row_number(registration_line)
        if not clean_row:
            raise MuMuError("Chưa có dữ liệu dòng reg.txt để đọc mail trên socialautopro.com.")
        target_email = (email or clean_row.split("|", 1)[0]).strip()
        pkg = chrome_package or self.detect_chrome_package(serial)

        if on_progress:
            on_progress(f"Đang mở thêm tab {SOCIALAUTOPRO_MAIL_URL} trên Chrome...")
        self.open_chrome_url(serial, SOCIALAUTOPRO_MAIL_URL, package_name=pkg, on_progress=on_progress)

        deadline = time.monotonic() + timeout
        page_state: SocialAutoProPageState | None = None
        while time.monotonic() < deadline:
            state = _parse_socialautopro_page(self.dump_ui_xml(serial), target_email=target_email)
            if state.server_v2_bounds is not None:
                page_state = state
                break
            time.sleep(1.0)

        if page_state is None or page_state.server_v2_bounds is None:
            self._close_socialautopro_tabs_and_focus_tiktok(serial)
            raise MuMuError("Không tải được trang socialautopro.com/tools/hotmail-oauth (không thấy nút Server V2).")

        wait_v2 = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Đã mở socialautopro. Chờ ngẫu nhiên {wait_v2:.1f}s rồi nhấn 'Server V2'...")
        time.sleep(wait_v2)

        fresh_v2 = _parse_socialautopro_page(self.dump_ui_xml(serial), target_email=target_email)
        v2_rect = fresh_v2.server_v2_bounds or page_state.server_v2_bounds
        if on_progress:
            on_progress("Đang nhấn vào 'Server V2'...")
        self._tap_rect(serial, v2_rect)

        wait_input = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Đã chọn Server V2. Chờ ngẫu nhiên {wait_input:.1f}s rồi nhập toàn bộ dòng reg.txt...")
        time.sleep(wait_input)

        state = _parse_socialautopro_page(self.dump_ui_xml(serial), target_email=target_email)
        if state.input_bounds is None:
            self._close_socialautopro_tabs_and_focus_tiktok(serial)
            raise MuMuError("Không tìm thấy ô nhập liệu bên dưới 'Server V2' trên socialautopro.com.")

        self._tap_rect(serial, state.input_bounds)
        time.sleep(0.6)
        if state.input_text:
            self._clear_edittext_adb(serial, state.input_text)
            time.sleep(0.3)
        if on_progress:
            on_progress("Đang nhập toàn bộ dòng tài khoản vào ô Server V2...")
        self._input_text_adb_chunked(serial, clean_row)
        time.sleep(1.0)

        wait_read = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Đã nhập dòng tài khoản. Chờ ngẫu nhiên {wait_read:.1f}s rồi bấm nút 'Đọc Email'...")
        time.sleep(wait_read)

        state = _parse_socialautopro_page(self.dump_ui_xml(serial), target_email=target_email)
        read_rect = state.read_button_bounds or page_state.read_button_bounds
        if read_rect is None:
            self._close_socialautopro_tabs_and_focus_tiktok(serial)
            raise MuMuError("Không tìm thấy nút 'Đọc Email' trên socialautopro.com.")

        matched_card: ParsedMailCard | None = None
        last_seen_timestamps: list[str] = []

        for attempt in range(1, 3):
            wait_sec = mail_wait_seconds if attempt == 1 else min(15.0, mail_wait_seconds)
            if on_progress:
                on_progress(
                    f"Đang nhấn nút 'Đọc Email' (lần {attempt}) và chờ {int(wait_sec)}s để nhận thư mới từ TikTok..."
                )
            self._tap_rect(serial, read_rect)
            time.sleep(wait_sec)

            # Expand result row via ADB if visible in XML.
            after_xml = self.dump_ui_xml(serial)
            after_state = _parse_socialautopro_page(after_xml, target_email=target_email)
            if after_state.result_header_bounds is not None:
                self._tap_rect(serial, after_state.result_header_bounds)
                time.sleep(1.5)

            cards = self._read_socialautopro_mail_cards_dom(serial)
            now_pc = datetime.now()
            matched_card = _select_fresh_otp_from_mail_cards(
                cards,
                reference_now=now_pc,
                tolerance_seconds=tolerance_seconds,
            )
            if matched_card is not None:
                break

            last_seen_timestamps = []
            for c in cards:
                _, ts_txt, _ = _parse_mail_timestamp(c)
                if ts_txt:
                    last_seen_timestamps.append(ts_txt)

            tol_min = max(1, round(tolerance_seconds / 60))
            if attempt == 1 and on_progress:
                seen_note = f" (các mốc giờ đang có: {', '.join(last_seen_timestamps[:3])})" if last_seen_timestamps else ""
                on_progress(
                    f"Chưa thấy email có giờ gửi khớp giờ máy ({now_pc:%H:%M - %d/%m/%Y} ± {tol_min} phút){seen_note}. "
                    "Đang bấm 'Đọc Email' kiểm tra lại thêm 1 lần..."
                )
                read_rect = after_state.read_button_bounds or read_rect

        tol_min = max(1, round(tolerance_seconds / 60))
        if matched_card is None:
            self._close_socialautopro_tabs_and_focus_tiktok(serial)
            seen_note = f" (chỉ thấy thư lúc: {', '.join(last_seen_timestamps[:3])})" if last_seen_timestamps else ""
            raise MuMuError(
                f"Không tìm thấy email chứa mã 5–6 số có thời gian gửi khớp giờ hiện tại trên máy (± {tol_min} phút){seen_note}."
            )

        wait_close = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(
                f"Đã lấy được mã OTP {matched_card.code} (gửi lúc {matched_card.timestamp_text}, "
                f"khớp giờ máy ± {tol_min} phút). Chờ ngẫu nhiên {wait_close:.1f}s rồi đóng tab socialautopro..."
            )
        time.sleep(wait_close)
        self._close_socialautopro_tabs_and_focus_tiktok(serial)
        return matched_card.code

    def complete_chrome_otp_page(
        self,
        serial: str,
        otp_code: str,
        *,
        timeout: float = 30.0,
        on_progress=None,
        on_stage=None,
    ) -> bool:
        """Return to TikTok OTP screen, wait 2–5s, enter 5/6-digit code, wait 2–5s, and click the red button."""
        code = re.sub(r"\D+", "", otp_code or "")
        if len(code) not in (5, 6):
            raise MuMuError(f"Mã OTP không hợp lệ (cần 5 hoặc 6 chữ số, nhận được: {otp_code!r}).")

        if on_stage:
            on_stage(S_ENTER_CODE, f"Đã lấy mã OTP {code}, chuẩn bị nhập vào TikTok")

        deadline = time.monotonic() + timeout
        otp_state: OtpPageState | None = None
        while time.monotonic() < deadline:
            state = _parse_chrome_otp_page(self.dump_ui_xml(serial))
            if state.is_otp_page and state.code_input_bounds is not None:
                otp_state = state
                break
            time.sleep(1.0)

        if otp_state is None or otp_state.code_input_bounds is None:
            raise MuMuError("Chưa thấy ô nhập mã xác minh TikTok sau khi đóng tab socialautopro.")

        wait_enter = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Đã quay về ô nhập mã TikTok. Chờ ngẫu nhiên {wait_enter:.1f}s rồi nhập mã {code}...")
        time.sleep(wait_enter)

        self._tap_rect(serial, otp_state.code_input_bounds)
        time.sleep(0.6)
        self._input_text_adb(serial, code)
        time.sleep(0.8)

        if on_stage:
            on_stage(S_CLICK_NEXT, f"Đã nhập mã OTP {code}, chuẩn bị bấm nút đỏ")

        wait_red = _random_human_delay(2.0, 5.0)
        if on_progress:
            on_progress(f"Đã nhập mã OTP {code}. Chờ ngẫu nhiên {wait_red:.1f}s rồi bấm ô button màu đỏ...")
        time.sleep(wait_red)

        after_state = _parse_chrome_otp_page(self.dump_ui_xml(serial))
        if not after_state.is_otp_page:
            if on_progress:
                on_progress("TikTok đã tự chuyển trang sau khi nhập mã OTP.")
            return True

        if after_state.error_text:
            raise MuMuError(after_state.error_text)

        red_btn = self._find_otp_red_button_rect(serial, after_state)
        if red_btn is not None:
            if on_progress:
                on_progress("Đang bấm ô button màu đỏ xác nhận mã OTP...")
            self._tap_rect(serial, red_btn)
            time.sleep(3.0)
            if on_progress:
                on_progress("Đã bấm ô button màu đỏ sau khi nhập mã OTP.")
            return True

        if on_progress:
            on_progress("Đã nhập mã OTP nhưng không thấy thêm button màu đỏ (TikTok có thể đã tự gửi mã).")
        return True

    def complete_chrome_otp_via_socialautopro(
        self,
        serial: str,
        registration_line: str,
        *,
        chrome_package: str | None = None,
        email: str = "",
        mail_wait_seconds: float = 30.0,
        tolerance_seconds: int = 600,
        otp_screen_timeout: float = 120.0,
        fail_on_captcha: bool = False,
        on_progress=None,
        on_stage=None,
        on_field_update=None,
    ) -> tuple[str, bool]:
        """Wait for TikTok OTP screen after Sign up, fetch fresh 5/6-digit OTP via socialautopro, enter & submit."""
        if on_progress:
            on_progress("Đang chờ giao diện nhập mã xác minh TikTok sau khi bấm Sign up...")

        deadline = time.monotonic() + otp_screen_timeout
        captcha_notified = False
        while time.monotonic() < deadline:
            state = _parse_chrome_otp_page(self.dump_ui_xml(serial))
            if state.is_otp_page:
                break
            if state.is_captcha_visible:
                if fail_on_captcha:
                    raise MuMuError("TikTok yêu cầu giải CAPTCHA sau khi bấm Sign up.")
                if not captcha_notified and on_progress:
                    on_progress(
                        "Phát hiện CAPTCHA sau khi bấm Sign up — vui lòng giải CAPTCHA trên màn hình MuMuPlayer, "
                        "công cụ sẽ tự tiếp tục ngay khi vào màn hình nhập mã..."
                    )
                    captcha_notified = True
                time.sleep(2.0)
                continue
            if state.error_text:
                raise MuMuError(state.error_text)
            time.sleep(1.5)
        else:
            raise MuMuError("Quá thời gian chờ màn hình nhập mã xác minh TikTok sau khi bấm Sign up.")

        if on_stage:
            on_stage(S_READ_MAIL, "Đang mở socialautopro.com (Server V2) đọc mã OTP")

        code = self.read_otp_from_socialautopro_tab(
            serial,
            registration_line,
            chrome_package=chrome_package,
            email=email,
            mail_wait_seconds=mail_wait_seconds,
            tolerance_seconds=tolerance_seconds,
            on_progress=on_progress,
        )
        if on_field_update:
            on_field_update({"otp_code": code})
        submitted = self.complete_chrome_otp_page(
            serial,
            code,
            on_progress=on_progress,
            on_stage=on_stage,
        )
        return code, submitted

    def detect_vm_proxy_label(self, vm_index: str, vm_name: str, serial: str) -> str:
        """Read-only detection of the MuMu VM's static proxy / exit IP for Excel & log tracking."""
        http_proxy = ""
        try:
            res = self._adb(serial, "shell", "settings", "get", "global", "http_proxy", timeout=10)
            val = (res.stdout or "").strip()
            if val and val.lower() not in ("null", "none", ":0"):
                http_proxy = val
        except Exception:
            pass

        exit_ip = ""
        try:
            curl_args = ["shell", "curl", "-s", "--max-time", "8"]
            if http_proxy:
                proxy_arg = http_proxy if "://" in http_proxy else f"http://{http_proxy}"
                curl_args += ["-x", proxy_arg]
            curl_args.append("https://api.ipify.org")
            ip_res = self._adb(serial, *curl_args, timeout=14)
            raw_ip = (ip_res.stdout or "").strip()
            if re.fullmatch(r"[0-9a-fA-F:.]{7,45}", raw_ip):
                exit_ip = raw_ip
        except Exception:
            pass

        parts: list[str] = []
        if http_proxy:
            parts.append(http_proxy)
        if exit_ip:
            parts.append(f"IP: {exit_ip}")
        if parts:
            return " | ".join(parts) + f" (MuMu #{vm_index})"
        return f"Proxy tĩnh MuMu #{vm_index} ({vm_name})"

    def complete_chrome_username_page(
        self,
        serial: str,
        *,
        username: str | None = None,
        timeout: float = 45.0,
        on_progress=None,
        on_stage=None,
        on_field_update=None,
    ) -> tuple[str, bool]:
        """Wait for Create username page, wait 2–5s, enter zusernameXXXXXXXX (0-9/a-Z), wait 2–5s, click Sign up."""
        if on_stage:
            on_stage(S_USERNAME, "Đang chờ trang tạo Username (Create username)")
        if on_progress:
            on_progress("Đang chờ giao diện tạo Username (www.tiktok.com/signup/create-username)...")

        deadline = time.monotonic() + timeout
        page_state: UsernamePageState | None = None
        while time.monotonic() < deadline:
            state = _parse_chrome_username_page(self.dump_ui_xml(serial))
            if state.is_username_page and state.username_input_bounds is not None:
                page_state = state
                break
            if state.error_text:
                raise MuMuError(state.error_text)
            time.sleep(1.2)

        if page_state is None or page_state.username_input_bounds is None:
            raise MuMuError("Chưa thấy trang tạo Username (Create username) sau khi xác nhận mã 6 số.")

        chosen_username = ""
        for attempt in range(1, 4):
            candidate = username if (username and attempt == 1) else generate_mumu_username()
            chosen_username = candidate

            wait_before_type = _random_human_delay(2.0, 5.0)
            if on_progress:
                on_progress(
                    f"Đã vào trang Create username. Chờ ngẫu nhiên {wait_before_type:.1f}s rồi đặt username {candidate}..."
                )
            time.sleep(wait_before_type)

            fresh = _parse_chrome_username_page(self.dump_ui_xml(serial))
            input_rect = fresh.username_input_bounds or page_state.username_input_bounds
            if input_rect is None:
                raise MuMuError("Không tìm thấy ô nhập Username trên trang Create username.")

            self._tap_rect(serial, input_rect)
            time.sleep(0.6)
            if fresh.username_input_text:
                self._clear_edittext_adb(serial, fresh.username_input_text)
                time.sleep(0.3)
            self._input_text_adb(serial, candidate)
            time.sleep(1.2)

            after_type = _parse_chrome_username_page(self.dump_ui_xml(serial))
            if after_type.error_text:
                raise MuMuError(after_type.error_text)
            if after_type.username_taken:
                if on_progress:
                    on_progress(f"Username {candidate} đã tồn tại, thử tạo username ngẫu nhiên khác (lần {attempt + 1})...")
                continue

            typed_val = (after_type.username_input_text or "").strip().lstrip("@")
            if typed_val and typed_val.lower().startswith("zusername"):
                chosen_username = typed_val

            wait_before_signup = _random_human_delay(2.0, 5.0)
            if on_progress:
                on_progress(
                    f"Đã nhập username {chosen_username}. Chờ ngẫu nhiên {wait_before_signup:.1f}s rồi bấm nút 'Sign up'..."
                )
            time.sleep(wait_before_signup)

            ready = _parse_chrome_username_page(self.dump_ui_xml(serial))
            if ready.error_text:
                raise MuMuError(ready.error_text)
            if ready.username_taken:
                if on_progress:
                    on_progress(f"Username {chosen_username} báo không khả dụng, thử mã khác...")
                continue

            signup_rect = ready.signup_button_bounds or after_type.signup_button_bounds or page_state.signup_button_bounds
            if signup_rect is None:
                png = self.capture_screen_png(serial)
                if png:
                    signup_rect = _find_red_button_rect_in_png(png, min_y=320)
            if signup_rect is None:
                raise MuMuError(f"Đã nhập username {chosen_username} nhưng không tìm thấy nút 'Sign up'.")

            if on_progress:
                on_progress(f"Đang nhấn nút 'Sign up' để hoàn tất đăng ký với username @{chosen_username}...")
            self._tap_rect(serial, signup_rect)
            time.sleep(3.5)

            post = _parse_chrome_username_page(self.dump_ui_xml(serial))
            if post.error_text:
                raise MuMuError(post.error_text)
            if post.username_taken:
                if on_progress:
                    on_progress(f"Username {chosen_username} bị báo trùng sau khi bấm Sign up, thử tên khác...")
                continue
            if post.is_username_page and post.signup_button_bounds is not None and post.signup_button_enabled:
                self._tap_rect(serial, post.signup_button_bounds)
                time.sleep(3.0)

            if on_field_update:
                on_field_update({"username": chosen_username})
            if on_progress:
                on_progress(f"Đã đặt username @{chosen_username} và nhấn nút 'Sign up' thành công.")
            return chosen_username, True

        raise MuMuError("Không thể hoàn tất đặt Username ngẫu nhiên sau 3 lần thử.")

    def create_android12_portrait_vm(self, on_progress=None) -> tuple[str, dict[str, str]]:
        """Create a fresh Android 12 VM, configure portrait 720x1280, and randomize device props."""
        if on_progress:
            on_progress("Đang khởi tạo máy ảo MuMuPlayer Android 12 mới...")
        created = self._mumu("create", "-ver", "12", timeout=120)
        vm_index = None
        for key, val in created.items():
            if key.isdigit() and isinstance(val, dict) and val.get("errcode", 0) == 0:
                vm_index = key
                break
        if vm_index is None:
            raise MuMuError(f"Không tạo được máy ảo Android 12 mới trên MuMuPlayer: {created}")

        spec = random_device_spec()
        if on_progress:
            on_progress(
                f"Đã tạo máy ảo #{vm_index} (Android 12). Đang đặt màn hình dọc 720x1280 & random thiết bị "
                f"({spec['brand']} {spec['model']})..."
            )
        self._mumu(
            "setting", "-v", vm_index,
            "-k", "resolution_mode", "-val", "custom",
            "-k", "resolution_width.custom", "-val", "720",
            "-k", "resolution_height.custom", "-val", "1280",
            "-k", "resolution_dpi.custom", "-val", "320",
            "-k", "window_auto_rotate", "-val", "true",
            "-k", "phone_brand", "-val", spec["brand"],
            "-k", "phone_model", "-val", spec["model"],
            "-k", "phone_miit", "-val", spec["miit"],
            "-k", "phone_imei", "-val", spec["imei"],
            timeout=60,
        )
        self._mumu("simulation", "-v", vm_index, "-sk", "android_id", "-sv", spec["android_id"], timeout=30)
        self._mumu("simulation", "-v", vm_index, "-sk", "mac_address", "-sv", spec["mac_address"], timeout=30)
        self._mumu("simulation", "-v", vm_index, "-sk", "imei", "-sv", spec["imei"], timeout=30)
        return vm_index, spec

    def clone_template_vm(
        self,
        template_index: str,
        *,
        randomize_device: bool = True,
        on_progress=None,
    ) -> tuple[str, dict[str, str]]:
        """Clone one clean Template MuMuPlayer VM and randomize device identity on the clone."""
        tpl_idx = str(template_index).strip()
        if not tpl_idx:
            raise MuMuError("Chưa chỉ định chỉ số máy ảo mẫu (Template VM) để clone.")

        tpl_vm = self.get_vm_info(tpl_idx)
        if tpl_vm is None:
            raise MuMuError(f"Không tìm thấy máy ảo mẫu (Template VM) #{tpl_idx} trong MuMuPlayer.")

        if on_progress:
            on_progress(f"Đang clone máy ảo sạch từ Template #{tpl_idx} ({tpl_vm.name})...")
        before_indices = {vm.index for vm in self.list_vms()}
        cloned = self._mumu("clone", "-v", tpl_idx, "-n", "1", timeout=120)

        vm_index: str | None = None
        for key, val in cloned.items():
            if key.isdigit() and key != tpl_idx and isinstance(val, dict) and val.get("errcode", 0) == 0:
                vm_index = key
                break
        if vm_index is None:
            after_vms = self.list_vms()
            new_indices = [vm.index for vm in after_vms if vm.index not in before_indices and vm.index != tpl_idx]
            if new_indices:
                vm_index = new_indices[-1]
        if vm_index is None or vm_index == tpl_idx:
            raise MuMuError(f"Không clone được máy ảo mới từ Template #{tpl_idx}: {cloned}")

        spec = random_device_spec()
        if randomize_device:
            if on_progress:
                on_progress(
                    f"Đã clone máy ảo tạm #{vm_index}. Đang random thiết bị "
                    f"({spec['brand']} {spec['model']} | IMEI {spec['imei'][-6:]})..."
                )
            try:
                self._mumu(
                    "setting", "-v", vm_index,
                    "-k", "phone_brand", "-val", spec["brand"],
                    "-k", "phone_model", "-val", spec["model"],
                    "-k", "phone_miit", "-val", spec["miit"],
                    "-k", "phone_imei", "-val", spec["imei"],
                    timeout=60,
                )
            except Exception:
                pass
            for sim_key, sim_val in (
                ("android_id", spec["android_id"]),
                ("mac_address", spec["mac_address"]),
                ("imei", spec["imei"]),
            ):
                try:
                    self._mumu("simulation", "-v", vm_index, "-sk", sim_key, "-sv", sim_val, timeout=30)
                except Exception:
                    pass
        return vm_index, spec

    def attach_local_relay_proxy(
        self,
        serial: str,
        relay_port: int,
        proxy: ProxyConfig,
        *,
        verify_ip: bool = True,
        on_progress=None,
    ) -> str:
        """Route Android VM Chrome traffic through host LocalProxyRelay via adb reverse + global http_proxy."""
        port = int(relay_port)
        rev = self._adb(serial, "reverse", f"tcp:{port}", f"tcp:{port}", timeout=20)
        if rev.returncode != 0:
            raise MuMuError(
                f"Không chuyển tiếp được Local Proxy Relay (adb reverse tcp:{port}): {(rev.stderr or rev.stdout).strip()}"
            )

        target = f"127.0.0.1:{port}"
        res = self._adb(serial, "shell", "settings", "put", "global", "http_proxy", target, timeout=15)
        if res.returncode != 0:
            raise MuMuError(
                f"Không gắn được global http_proxy={target} vào máy ảo: {(res.stderr or res.stdout).strip()}"
            )

        try:
            self._adb(serial, "shell", "setprop", "persist.sys.timezone", "Asia/Ho_Chi_Minh", timeout=15)
        except Exception:
            pass

        exit_ip = ""
        if verify_ip:
            for attempt in range(2):
                ip_res = self._adb(
                    serial,
                    "shell",
                    "curl",
                    "-s",
                    "--max-time",
                    "12",
                    "-x",
                    f"http://{target}",
                    "https://api.ipify.org",
                    timeout=20,
                )
                raw_ip = (ip_res.stdout or "").strip()
                if re.fullmatch(r"[0-9a-fA-F:.]{7,45}", raw_ip):
                    exit_ip = raw_ip
                    break
                if attempt == 0:
                    time.sleep(2.0)
            if not exit_ip:
                raise MuMuError(
                    f"Proxy {proxy.display_label} không phản hồi khi kiểm tra IP thoát từ máy ảo (dừng để tránh lộ IP thật)."
                )

        if on_progress:
            ip_note = f" | IP thoát xác nhận: {exit_ip}" if exit_ip else ""
            on_progress(f"Đã gắn proxy {proxy.display_label} qua Local Relay ({target}){ip_note}.")
        return exit_ip

    def launch_and_wait_boot(self, vm_index: str, *, timeout: int = 120, on_progress=None) -> str:
        """Start the VM, wait for Android 12 boot completion, and return ADB serial (host:port)."""
        if on_progress:
            on_progress(f"Đang khởi động máy ảo #{vm_index} và chờ Android 12 chạy xong...")
        res = self._mumu("control", "-v", vm_index, "launch", timeout=60)
        if res.get("errcode", 0) != 0:
            raise MuMuError(f"Không khởi động được máy ảo #{vm_index}: {res.get('errmsg', res)}")

        deadline = time.monotonic() + timeout
        serial = None
        while time.monotonic() < deadline:
            info = self._mumu("info", "-v", vm_index, timeout=30)
            if info.get("is_android_started") and info.get("adb_port"):
                host = info.get("adb_host_ip") or "127.0.0.1"
                port = int(info["adb_port"])
                serial = f"{host}:{port}"
                break
            time.sleep(2.0)

        if not serial:
            raise MuMuError(f"Máy ảo #{vm_index} khởi động quá thời gian ({timeout}s).")

        self._adb(None, "connect", serial, timeout=20)
        while time.monotonic() < deadline:
            chk = self._adb(serial, "shell", "getprop", "sys.boot_completed", timeout=15)
            if chk.returncode == 0 and chk.stdout.strip() == "1":
                break
            time.sleep(1.5)
        time.sleep(2.0)

        # Ensure Vietnam timezone matches Vietnam ProxyXoay IP.
        self._adb(serial, "shell", "setprop", "persist.sys.timezone", "Asia/Ho_Chi_Minh", timeout=15)
        if on_progress:
            on_progress(f"Máy ảo #{vm_index} đã khởi động xong (ADB {serial}).")
        return serial

    def configure_proxy(
        self,
        serial: str,
        proxy: ProxyConfig | None,
        *,
        vpn_apk_path: Path | None = None,
        on_progress=None,
    ) -> LocalProxyRelay | None:
        """Attach ProxyXoay / HTTP proxy to the Android emulator via TunProxy VPN (TUN) or global http_proxy."""
        if proxy is None:
            self._adb(serial, "shell", "settings", "put", "global", "http_proxy", ":0", timeout=15)
            return None

        relay: LocalProxyRelay | None = None
        if proxy.requires_relay:
            relay = LocalProxyRelay(proxy)
            relay.start()
            port = relay._port
            rev = self._adb(serial, "reverse", f"tcp:{port}", f"tcp:{port}", timeout=20)
            if rev.returncode != 0:
                relay.close()
                raise MuMuError(f"Không chuyển tiếp được proxy vào máy ảo: {rev.stderr.strip()}")
            target = f"127.0.0.1:{port}"
        else:
            target = f"{proxy.host}:{proxy.port}"

        if vpn_apk_path is not None and Path(vpn_apk_path).is_file():
            try:
                self._setup_tunproxy_vpn(serial, target, Path(vpn_apk_path), proxy.display_label, on_progress=on_progress)
                return relay
            except Exception:
                if relay is not None:
                    relay.close()
                raise

        res = self._adb(serial, "shell", "settings", "put", "global", "http_proxy", target, timeout=15)
        if res.returncode != 0:
            if relay is not None:
                relay.close()
            raise MuMuError(f"Không gắn được proxy {target} vào Android: {res.stderr.strip()}")
        if on_progress:
            on_progress(f"Đã gắn proxy {proxy.display_label} vào máy ảo Android (http_proxy).")
        return relay

    def _setup_tunproxy_vpn(
        self,
        serial: str,
        target_host_port: str,
        vpn_apk_path: Path,
        proxy_label: str,
        *,
        on_progress=None,
    ) -> str:
        """Install TunProxy APK, start Android VpnService (tun0), and verify VPN route."""
        import uiautomator2 as u2

        if on_progress:
            on_progress(f"Đang cài VPN-proxy ({vpn_apk_path.name}) và bật đường hầm TUN cho {proxy_label}...")
        inst = self._adb(serial, "install", "-r", "-g", str(vpn_apk_path), timeout=90)
        if inst.returncode != 0 or "Success" not in (inst.stdout + inst.stderr):
            raise MuMuError(f"Cài {vpn_apk_path.name} thất bại: {(inst.stderr or inst.stdout).strip()}")

        self._adb(
            serial, "shell", "monkey", "-p", TUNPROXY_PACKAGE, "-c", "android.intent.category.LAUNCHER", "1", timeout=20
        )
        time.sleep(2.5)

        device = u2.connect(serial)
        host_field = device(resourceId=f"{TUNPROXY_PACKAGE}:id/host")
        if not host_field.wait(timeout=15):
            raise MuMuError("Không mở được giao diện TunProxy trong máy ảo Android.")
        host_field.set_text(target_host_port)
        time.sleep(0.4)
        device(resourceId=f"{TUNPROXY_PACKAGE}:id/start").click()
        time.sleep(1.5)
        # Accept Android's "Connection request" VPN consent dialog.
        device(resourceId="android:id/button1").click_exists(timeout=6)
        time.sleep(2.5)

        routes = self._adb(serial, "shell", "ip", "route", "show", "table", "all", timeout=15)
        if "tun0" not in (routes.stdout or ""):
            raise MuMuError("TunProxy chưa bật được giao diện VPN (tun0) trong máy ảo Android.")

        ip_res = self._adb(serial, "shell", "curl", "-s", "--max-time", "8", "https://api.ipify.org", timeout=15)
        exit_ip = (ip_res.stdout or "").strip()
        if on_progress:
            ip_note = f" (IP thoát thực tế: {exit_ip})" if exit_ip else ""
            on_progress(f"Đã bật VPN-proxy TunProxy (tun0) thành công cho {proxy_label}{ip_note}.")
        return exit_ip

    def install_xapk(self, serial: str, xapk_path: Path, cache_root: Path, on_progress=None) -> str:
        """Install TikTok Asia .xapk (or .apk) via adb install-multiple with compatible splits."""
        xapk_path = Path(xapk_path)
        if not xapk_path.is_file():
            raise MuMuError(f"Không tìm thấy file cài đặt TikTok: {xapk_path}")

        if xapk_path.suffix.lower() == ".apk":
            if on_progress:
                on_progress(f"Đang cài đặt {xapk_path.name} vào máy ảo...")
            res = self._adb(serial, "install", "-r", "-g", str(xapk_path), timeout=180)
            if res.returncode != 0 or "Success" not in (res.stdout + res.stderr):
                raise MuMuError(f"Cài {xapk_path.name} thất bại: {(res.stderr or res.stdout).strip()}")
            return TIKTOK_ASIA_PACKAGE

        extract_dir = cache_root / "xapk_cache" / xapk_path.stem
        extract_dir.mkdir(parents=True, exist_ok=True)
        package_name = TIKTOK_ASIA_PACKAGE

        if on_progress:
            on_progress(f"Đang giải nén & cài đặt {xapk_path.name} vào máy ảo Android 12...")
        apk_files: list[Path] = []
        with zipfile.ZipFile(xapk_path, "r") as zf:
            names = zf.namelist()
            if "manifest.json" in names:
                try:
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    package_name = manifest.get("package_name") or package_name
                except Exception:
                    pass
            for name in names:
                if not name.endswith(".apk"):
                    continue
                # Portrait 720x1280 @ 320dpi is xhdpi — skip conflicting xxhdpi & unused languages.
                if name.endswith(".xxhdpi.apk") or name.endswith(_SKIP_LANG_SUFFIXES):
                    continue
                target = extract_dir / Path(name).name
                if not target.is_file():
                    with zf.open(name) as src, open(target, "wb") as dst:
                        dst.write(src.read())
                apk_files.append(target)

        if not apk_files:
            raise MuMuError(f"Không tìm thấy file .apk hợp lệ bên trong {xapk_path.name}.")

        res = self._adb(
            serial,
            "install-multiple",
            "-r",
            "-g",
            *(str(p) for p in apk_files),
            timeout=240,
        )
        output = (res.stdout or "") + "\n" + (res.stderr or "")
        if res.returncode != 0 or "Success" not in output:
            raise MuMuError(f"Cài {xapk_path.name} thất bại: {output.strip()[:260]}")

        verify = self._adb(serial, "shell", "pm", "list", "packages", package_name, timeout=20)
        if package_name not in (verify.stdout or ""):
            raise MuMuError(f"Đã chạy cài đặt nhưng chưa thấy gói {package_name} trong Android.")

        if on_progress:
            on_progress(f"Đã cài xong TikTok Asia ({package_name}).")
        return package_name

    def close_all_apps_and_clear_chrome(
        self,
        serial: str,
        chrome_package: str,
        *,
        on_progress=None,
    ) -> None:
        """Force-stop all user apps on Android and wipe all Chrome cache, cookies, and browsing data."""
        if on_progress:
            on_progress("Đang tắt hết tất cả các app trên máy ảo MuMuPlayer...")

        # Go Home first and kill background app processes.
        self._adb(serial, "shell", "input", "keyevent", "3", timeout=10)
        self._adb(serial, "shell", "am", "kill-all", timeout=15)

        pkgs_to_stop: list[str] = []
        if chrome_package:
            pkgs_to_stop.append(chrome_package)
        try:
            third_party = self._adb(serial, "shell", "pm", "list", "packages", "-3", timeout=20)
            for line in (third_party.stdout or "").splitlines():
                line = line.strip()
                if line.startswith("package:"):
                    pkg = line.split("package:", 1)[1].strip()
                    if pkg and pkg not in pkgs_to_stop:
                        pkgs_to_stop.append(pkg)
        except Exception:
            pass

        for candidate in CHROME_PACKAGE_CANDIDATES:
            if candidate not in pkgs_to_stop:
                pkgs_to_stop.append(candidate)

        for pkg in pkgs_to_stop:
            try:
                self._adb(serial, "shell", "am", "force-stop", pkg, timeout=10)
            except Exception:
                pass

        if on_progress:
            on_progress(f"Đang xóa toàn bộ cache và cookie của Chrome ({chrome_package})...")
        if chrome_package:
            self._adb(serial, "shell", "pm", "clear", chrome_package, timeout=20)
            self._adb(
                serial,
                "shell",
                "rm",
                "-rf",
                f"/sdcard/Android/data/{chrome_package}/cache",
                timeout=15,
            )
        time.sleep(1.0)
        if on_progress:
            on_progress("Đã tắt hết tất cả các app và xóa sạch toàn bộ cache, cookie của Chrome.")

    def shutdown_vm(self, vm_index: str, *, timeout: int = 35, on_progress=None) -> None:
        """Shut down an existing MuMuPlayer VM cleanly without deleting it (preserving static proxy)."""
        idx = str(vm_index).strip()
        if on_progress:
            on_progress(f"Đang tắt máy ảo MuMuPlayer #{idx} (giữ nguyên máy ảo và proxy tĩnh)...")
        try:
            self._mumu("control", "-v", idx, "shutdown", timeout=60)
        except Exception:
            pass

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                info = self._mumu("info", "-v", idx, timeout=20)
                raw = info.get(idx) if isinstance(info.get(idx), dict) else info
                if not raw or not raw.get("is_process_started", False):
                    break
            except Exception:
                break
            time.sleep(1.5)

        if on_progress:
            on_progress(f"Đã tắt máy ảo MuMuPlayer #{idx}.")

    def cleanup_chrome_and_shutdown_vm(
        self,
        vm_index: str,
        serial: str,
        chrome_package: str,
        *,
        shutdown_timeout: int = 35,
        on_progress=None,
    ) -> None:
        """Close all apps, clear all Chrome cache & cookies, and shut down the MuMuPlayer VM."""
        self.close_all_apps_and_clear_chrome(serial, chrome_package, on_progress=on_progress)
        self.shutdown_vm(vm_index, timeout=shutdown_timeout, on_progress=on_progress)

    def shutdown_and_delete_vm(self, vm_index: str, on_progress=None) -> None:
        """Stop the virtual phone, wait for process exit, and delete it completely."""
        if on_progress:
            on_progress(f"Đang tắt và xóa máy ảo #{vm_index}...")
        try:
            self._mumu("control", "-v", vm_index, "shutdown", timeout=60)
        except Exception:
            pass

        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            try:
                info = self._mumu("info", "-v", vm_index, timeout=20)
                if not info or not info.get("is_process_started", False):
                    break
            except Exception:
                break
            time.sleep(1.5)

        try:
            res = self._mumu("delete", "-v", vm_index, timeout=60)
            if res.get("errcode", 0) != 0:
                time.sleep(3.0)
                self._mumu("delete", "-v", vm_index, timeout=60)
        except Exception:
            pass
        if on_progress:
            on_progress(f"Đã tắt và xóa sạch máy ảo #{vm_index}.")


def _fetch_otp_from_server_v2_headless(registration_line: str, on_progress=None) -> str:
    """Read the 6-digit TikTok OTP from Server V2 using Playwright Chromium on the host PC."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            page = context.new_page()
            return read_mail_code_smart(page, registration_line, on_progress=on_progress)
        finally:
            browser.close()


def _parse_bounds(bounds: str) -> tuple[int, int, int, int] | None:
    match = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not match:
        return None
    return tuple(int(v) for v in match.groups())


def _dump_nodes(device) -> list[dict[str, str]]:
    xml_text = device.dump_hierarchy()
    root = ET.fromstring(xml_text)
    nodes: list[dict[str, str]] = []
    for node in root.iter("node"):
        nodes.append(
            {
                "text": (node.attrib.get("text") or "").strip(),
                "desc": (node.attrib.get("content-desc") or "").strip(),
                "id": (node.attrib.get("resource-id") or "").strip(),
                "cls": (node.attrib.get("class") or "").strip(),
                "bounds": (node.attrib.get("bounds") or "").strip(),
                "clickable": node.attrib.get("clickable", "false"),
                "enabled": node.attrib.get("enabled", "true"),
            }
        )
    return nodes


def _all_screen_text(nodes: list[dict[str, str]]) -> str:
    parts = []
    for n in nodes:
        if n["text"]:
            parts.append(n["text"])
        if n["desc"]:
            parts.append(n["desc"])
    return "\n".join(parts)


def _find_node(nodes: list[dict[str, str]], pattern: re.Pattern, *, cls_contains: str = "") -> dict[str, str] | None:
    for n in nodes:
        if cls_contains and cls_contains not in n["cls"]:
            continue
        if pattern.search(n["text"]) or pattern.search(n["desc"]):
            return n
    return None


def _click_node(device, node: dict[str, str], *, bias_x: float = 0.5) -> bool:
    rect = _parse_bounds(node["bounds"])
    if not rect:
        return False
    x1, y1, x2, y2 = rect
    cx = int(x1 + (x2 - x1) * bias_x)
    cy = int((y1 + y2) / 2)
    device.click(cx, cy)
    return True


def _swipe_picker(device, node: dict[str, str], steps: int, *, direction: str = "down") -> None:
    rect = _parse_bounds(node["bounds"])
    if not rect:
        return
    x1, y1, x2, y2 = rect
    cx = (x1 + x2) // 2
    top_y = y1 + int((y2 - y1) * 0.25)
    bot_y = y1 + int((y2 - y1) * 0.85)
    for _ in range(steps):
        if direction == "down":
            device.swipe(cx, top_y, cx, bot_y, 0.14)
        else:
            device.swipe(cx, bot_y, cx, top_y, 0.14)
        time.sleep(0.22)


def _type_into_edittext(device, serial: str, controller: MuMuController, node: dict[str, str], value: str) -> None:
    _click_node(device, node)
    time.sleep(0.5)
    try:
        device.send_keys(value, clear=True)
    except Exception:
        escaped = value.replace(" ", "%s")
        controller._adb(serial, "shell", "input", "text", escaped, timeout=20)
    time.sleep(0.6)


def _select_birthday_on_android(device, nodes: list[dict[str, str]], target_bday: date) -> None:
    """Swipe the Month/Day/Year SeekBar pickers to an adult birthday (>= 22 years old)."""
    year_node = _find_node(nodes, re.compile(r"year\s*picker|năm", re.IGNORECASE))
    month_node = _find_node(nodes, re.compile(r"month\s*picker|tháng", re.IGNORECASE))
    day_node = _find_node(nodes, re.compile(r"day\s*picker|ngày", re.IGNORECASE))

    # Each downward swipe moves the year wheel back ~3–4 years; 6–8 swipes reliably lands in 1994–2002.
    year_swipes = max(5, min(9, (date.today().year - target_bday.year) // 3))
    if year_node:
        _swipe_picker(device, year_node, year_swipes, direction="down")
    if month_node:
        _swipe_picker(device, month_node, random.randint(1, 3), direction=random.choice(("up", "down")))
    if day_node:
        _swipe_picker(device, day_node, random.randint(1, 4), direction=random.choice(("up", "down")))
    time.sleep(0.8)


def run_mumu_registration(
    *,
    email: str,
    password: str,
    registration_line: str,
    proxy: ProxyConfig | None,
    xapk_path: Path,
    cache_root: Path,
    on_progress=None,
    on_stage=None,
    verification_timeout: int = 120,
) -> RegistrationOutcome:
    """End-to-end TikTok Asia signup on a fresh portrait MuMuPlayer Android 12 VM, then delete VM."""
    import uiautomator2 as u2

    def report(msg: str):
        if on_progress is not None:
            on_progress(msg)

    def stage(key: str):
        if on_stage is not None:
            on_stage(key)

    controller = MuMuController()
    vm_index: str | None = None
    relay: LocalProxyRelay | None = None
    birthday = random_birthday()
    tiktok_password = password + "@123"
    generated_username = generate_candidate_username()

    try:
        stage(S_CHROME)
        vm_index, spec = controller.create_android12_portrait_vm(on_progress=report)
        serial = controller.launch_and_wait_boot(vm_index, on_progress=report)
        vpn_apk = Path(xapk_path).parent / TUNPROXY_APK_NAME
        relay = controller.configure_proxy(serial, proxy, vpn_apk_path=vpn_apk, on_progress=report)
        package_name = controller.install_xapk(serial, xapk_path, cache_root, on_progress=report)

        report("Đang mở TikTok Asia trên máy ảo Android 12...")
        controller._adb(
            serial, "shell", "monkey", "-p", package_name, "-c", "android.intent.category.LAUNCHER", "1", timeout=30
        )
        time.sleep(8.0)

        device = u2.connect(serial)
        # Dismiss any leftover MuMu store popup if present.
        try:
            device(resourceId="com.mumu.store:id/button1").click_exists(timeout=1.5)
        except Exception:
            pass

        birthday_done = False
        email_submitted = False
        password_submitted = False
        otp_submitted = False
        username_submitted = False
        signup_started = False

        deadline = time.monotonic() + max(240, verification_timeout + 180)
        while time.monotonic() < deadline:
            nodes = _dump_nodes(device)
            screen_text = _all_screen_text(nodes)
            lower = screen_text.lower()

            # 1. Dismiss system permission / cookie / terms popups.
            allow_btn = _find_node(
                nodes,
                re.compile(r"^(?:allow|agree and continue|accept all|chấp nhận|đồng ý và tiếp tục|cho phép)$", re.IGNORECASE),
            )
            if allow_btn:
                _click_node(device, allow_btn)
                time.sleep(2.0)
                continue

            # 2. First-launch AgeGate screen ("Get more great features? Sign up").
            age_signup = _find_node(nodes, re.compile(r"get more great features\?\s*sign up|đăng ký ngay", re.IGNORECASE))
            if age_signup and not signup_started:
                report("Đã mở TikTok Asia. Đang bấm nút Đăng ký (Sign up)...")
                _click_node(device, age_signup, bias_x=0.78)
                time.sleep(2.5)
                continue

            # 3. Sign up method screen ("Use phone or email").
            use_phone_email = _find_node(
                nodes,
                re.compile(r"use phone or email|sử dụng số điện thoại hoặc email", re.IGNORECASE),
            )
            if use_phone_email:
                signup_started = True
                report("Đang chọn 'Use phone or email'...")
                _click_node(device, use_phone_email)
                time.sleep(2.5)
                continue

            # 4. Birthday screen ("When's your birthday?" / "Ngày sinh của bạn").
            if not birthday_done and re.search(r"when.s your birth(?:day|date)|ngày sinh của bạn", lower):
                stage(S_BIRTHDAY)
                report(f"Đang chọn ngày sinh ngẫu nhiên ({birthday:%d/%m/%Y})...")
                _select_birthday_on_android(device, nodes, birthday)
                next_btn = _find_node(nodes, re.compile(r"^(?:next|continue|tiếp|tiếp tục)$", re.IGNORECASE))
                if next_btn:
                    _click_node(device, next_btn)
                    birthday_done = True
                    time.sleep(2.5)
                    continue

            # 5. Email tab + Email input screen.
            if not email_submitted and re.search(r"\bemail\b", lower) and re.search(
                r"phone|số điện thoại|email address|địa chỉ email", lower
            ):
                email_tab = _find_node(nodes, re.compile(r"^email$", re.IGNORECASE))
                email_box = _find_node(
                    nodes,
                    re.compile(r"email\s*address|địa chỉ email|enter\s*email", re.IGNORECASE),
                    cls_contains="EditText",
                )
                if email_tab and not email_box:
                    _click_node(device, email_tab)
                    time.sleep(1.5)
                    nodes = _dump_nodes(device)
                    email_box = _find_node(
                        nodes,
                        re.compile(r"email\s*address|địa chỉ email|enter\s*email", re.IGNORECASE),
                        cls_contains="EditText",
                    ) or next((n for n in nodes if "EditText" in n["cls"]), None)
                if email_box:
                    stage(S_CREDENTIALS)
                    report(f"Đang điền email {email}...")
                    _type_into_edittext(device, serial, controller, email_box, email)
                    nodes = _dump_nodes(device)
                    cont_btn = _find_node(nodes, re.compile(r"^(?:continue|next|tiếp|tiếp tục)$", re.IGNORECASE))
                    if cont_btn:
                        _click_node(device, cont_btn)
                        email_submitted = True
                        time.sleep(3.0)
                        continue

            # 6. Password screen ("Create password" / "Tạo mật khẩu").
            if not password_submitted and re.search(r"create password|tạo mật khẩu|enter password", lower):
                stage(S_CREDENTIALS)
                pwd_box = next((n for n in nodes if "EditText" in n["cls"]), None)
                if pwd_box:
                    report("Đang điền mật khẩu (@123)...")
                    _type_into_edittext(device, serial, controller, pwd_box, tiktok_password)
                    nodes = _dump_nodes(device)
                    next_btn = _find_node(nodes, re.compile(r"^(?:next|continue|tiếp|tiếp tục)$", re.IGNORECASE))
                    if next_btn:
                        _click_node(device, next_btn)
                        password_submitted = True
                        time.sleep(3.0)
                        continue

            # 7. OTP verification screen ("Enter 6-digit code" / "Nhập mã gồm 6 chữ số").
            if not otp_submitted and re.search(
                r"enter\s*6[\s-]*digit|6[\s-]*digit\s*code|nhập\s*mã.*6|resend\s*code|gửi\s*lại\s*mã", lower
            ):
                stage(S_SEND_CODE)
                stage(S_READ_MAIL)
                report("TikTok đã gửi mã OTP. Đang đọc mail Server V2 để lấy mã 6 số...")
                code = _fetch_otp_from_server_v2_headless(registration_line, on_progress=report)
                stage(S_ENTER_CODE)
                wait_before = random.randint(5, 10)
                report(f"Đã lấy được mã OTP. Chờ ngẫu nhiên {wait_before}s trước khi nhập vào TikTok...")
                time.sleep(wait_before)

                nodes = _dump_nodes(device)
                otp_box = next((n for n in nodes if "EditText" in n["cls"]), None)
                if otp_box:
                    _type_into_edittext(device, serial, controller, otp_box, code)
                else:
                    controller._adb(serial, "shell", "input", "text", code, timeout=20)
                otp_submitted = True

                wait_after = random.randint(5, 10)
                report(f"Đã nhập mã OTP 6 số. Chờ ngẫu nhiên {wait_after}s trước khi bấm Tiếp...")
                time.sleep(wait_after)
                stage(S_CLICK_NEXT)
                nodes = _dump_nodes(device)
                next_btn = _find_node(nodes, re.compile(r"^(?:next|continue|tiếp|tiếp tục|verify)$", re.IGNORECASE))
                if next_btn:
                    _click_node(device, next_btn)
                time.sleep(3.5)
                continue

            # 8. Create nickname / username screen.
            if not username_submitted and re.search(
                r"create\s*(?:nickname|username)|tạo\s*(?:biệt\s*danh|tên\s*người\s*dùng)", lower
            ):
                stage(S_USERNAME)
                name_box = next((n for n in nodes if "EditText" in n["cls"]), None)
                if name_box:
                    report(f"Đang nhập tên người dùng {generated_username}...")
                    _type_into_edittext(device, serial, controller, name_box, generated_username)
                    nodes = _dump_nodes(device)
                confirm_btn = _find_node(
                    nodes,
                    re.compile(r"^(?:confirm|sign up|next|xác nhận|đăng ký|tiếp|skip|bỏ qua)$", re.IGNORECASE),
                )
                if confirm_btn:
                    _click_node(device, confirm_btn)
                    username_submitted = True
                    time.sleep(4.0)
                    continue

            # 9. CAPTCHA / verification prompt — wait for user or auto-resolve.
            if re.search(r"verify to continue|drag the slider|xác minh để tiếp tục|kéo thanh trượt", lower):
                report("Phát hiện CAPTCHA trên MuMuPlayer — vui lòng giải CAPTCHA trên màn hình giả lập...")
                time.sleep(3.0)
                continue

            # 10. Check for TikTok error banners.
            if re.search(r"maximum number of attempts|too many attempts|quá nhiều lần thử", lower):
                raise SignupCompletionError("TikTok giới hạn số lần thử (Too many attempts) trên IP/thiết bị này.")
            if re.search(r"already registered|already signed up|đã được đăng ký", lower):
                raise SignupCompletionError("Email này đã được đăng ký tài khoản TikTok trước đó.")

            # 11. Detect logged-in feed / Profile tab after OTP/signup completed!
            if (otp_submitted or username_submitted) and re.search(
                r"\b(?:for you|following|friends|inbox|profile|hồ sơ|hộp thư|dành cho bạn)\b", lower
            ):
                stage(S_DONE)
                report(f"Đăng ký TikTok Asia trên MuMuPlayer thành công! Username: @{generated_username}")
                return RegistrationOutcome(
                    birthday=birthday,
                    username=generated_username,
                    logged_in=True,
                    note=f"Đăng ký hoàn tất trên MuMuPlayer Android 12 ({spec['brand']} {spec['model']}).",
                )

            # 12. If on feed before signup started (e.g. skipped agegate), tap Profile -> Sign up.
            if not signup_started:
                skip_btn = _find_node(nodes, re.compile(r"^(?:skip|start watching|bỏ qua|bắt đầu xem)$", re.IGNORECASE))
                if skip_btn:
                    _click_node(device, skip_btn)
                    time.sleep(2.0)
                    continue
                profile_tab = _find_node(nodes, re.compile(r"^(?:profile|me|hồ sơ|tôi)$", re.IGNORECASE))
                if profile_tab:
                    _click_node(device, profile_tab)
                    time.sleep(2.0)
                    continue
                signup_btn = _find_node(nodes, re.compile(r"^(?:sign up|đăng ký)$", re.IGNORECASE))
                if signup_btn:
                    _click_node(device, signup_btn)
                    time.sleep(2.5)
                    continue

            time.sleep(2.0)

        raise SignupCompletionError("Quá thời gian hoàn tất đăng ký TikTok Asia trên MuMuPlayer.")
    finally:
        if relay is not None:
            try:
                relay.close()
            except Exception:
                pass
        if vm_index is not None:
            controller.shutdown_and_delete_vm(vm_index, on_progress=report)


class _MuMuStepTracker:
    """Step-by-step Excel tracker + structured run.log recorder for MuMu Chrome signup."""

    def __init__(
        self,
        *,
        email: str,
        tiktok_password: str,
        reg_line: str,
        profile_id: str,
        tracker=None,
        log_path: Path | None = None,
        on_tracker_updated=None,
    ):
        self.email = (email or "").strip()
        self.tiktok_password = tiktok_password
        self.reg_line = reg_line
        self.profile_id = profile_id
        self.proxy = ""
        self.birthday = ""
        self.username = ""
        self.otp_code = ""
        self.stage_key = S_START
        self.tracker = tracker
        self.log_path = Path(log_path) if log_path is not None else None
        self.on_tracker_updated = on_tracker_updated

    def _write_log(self, line: str) -> None:
        if self.log_path is None:
            return
        try:
            from excel_tracker import now_text
            from profile_manager import append_line_atomic

            append_line_atomic(self.log_path, f"[{now_text()}] {line}")
        except Exception:
            pass

    def _upsert(
        self,
        *,
        stage_text: str,
        reusable: str,
        reg_result: str,
        live_status: str,
        note: str,
        clear_username: bool = False,
    ) -> None:
        if self.tracker is None or not self.email:
            return
        try:
            from excel_tracker import now_text

            self.tracker.upsert(
                self.email,
                tiktok_password=self.tiktok_password,
                username=("" if clear_username else (self.username or None)),
                birthday=self.birthday or None,
                proxy=self.proxy or None,
                profile_id=self.profile_id or None,
                reg_result=reg_result,
                live_status=live_status,
                checked_at=now_text(),
                note=note,
                reg_line=self.reg_line or None,
                stage=stage_text,
                reusable=reusable,
            )
            if self.on_tracker_updated is not None:
                self.on_tracker_updated()
        except Exception:
            pass

    def update_fields(self, fields: dict) -> None:
        changed = False
        for key in ("email", "tiktok_password", "reg_line", "profile_id", "proxy", "birthday", "username", "otp_code"):
            val = fields.get(key)
            if val is not None and str(val) != getattr(self, key):
                setattr(self, key, str(val))
                changed = True
        if changed:
            self.set_stage(self.stage_key, fields.get("note", ""))

    def set_stage(self, stage_key: str, detail: str = "") -> None:
        from excel_tracker import STATUS_UNKNOWN, now_text
        from registration_stages import REUSE_RUNNING, stage_label

        self.stage_key = stage_key
        ts_hms = now_text()[11:]
        stage_text = f"[{ts_hms}] {stage_label(stage_key)}"
        self._upsert(
            stage_text=stage_text,
            reusable=REUSE_RUNNING,
            reg_result="Đang xử lý",
            live_status=STATUS_UNKNOWN,
            note=detail,
        )
        self._write_log(
            f"[STEP:{stage_key}] Email={self.email} | Username={self.username or '-'} | "
            f"Birthday={self.birthday or '-'} | Proxy={self.proxy or '-'} | Profile={self.profile_id or '-'} | "
            f"{detail or stage_label(stage_key)}"
        )

    def finish_success(self, note: str = "", *, clear_username: bool = False) -> None:
        from excel_tracker import LIVE_NEW, channel_url, normalize_username, now_text
        from registration_stages import REUSE_DONE, stage_label

        if clear_username:
            self.username = ""
        self.stage_key = S_DONE
        ts_hms = now_text()[11:]
        stage_text = f"[{ts_hms}] {stage_label(S_DONE)}"
        self._upsert(
            stage_text=stage_text,
            reusable=REUSE_DONE,
            reg_result="Thành công",
            live_status=LIVE_NEW,
            note=note,
            clear_username=clear_username,
        )
        norm_u = normalize_username(self.username)
        link = channel_url(norm_u)
        self._write_log(
            f"[THÀNH CÔNG] Bước={S_DONE} | Email={self.email} | Mật khẩu TikTok={self.tiktok_password} | "
            f"Username={norm_u or '-'} | Link={link or '-'} | Ngày sinh={self.birthday or '-'} | "
            f"Proxy={self.proxy or '-'} | Profile={self.profile_id or '-'} | OTP={self.otp_code or '-'} | "
            f"Trạng thái={LIVE_NEW} | Ghi chú={note}"
        )

    def finish_failure(self, err: Exception) -> None:
        from excel_tracker import STATUS_REG_FAILED, channel_url, normalize_username, now_text
        from registration_stages import failure_info

        failed_text, reusable = failure_info(self.stage_key, str(err))
        ts_hms = now_text()[11:]
        stage_text = f"[{ts_hms}] {failed_text}"
        err_note = f"[Lỗi tại bước: {self.stage_key}] {err}"
        self._upsert(
            stage_text=stage_text,
            reusable=reusable,
            reg_result="Thất bại",
            live_status=STATUS_REG_FAILED,
            note=err_note,
        )
        norm_u = normalize_username(self.username)
        link = channel_url(norm_u)
        self._write_log(
            f"[THẤT BẠI] Lỗi tại bước={self.stage_key} ({failed_text}) | Email={self.email} | "
            f"Mật khẩu TikTok={self.tiktok_password} | Username={norm_u or '-'} | Link={link or '-'} | "
            f"Ngày sinh={self.birthday or '-'} | Proxy={self.proxy or '-'} | Profile={self.profile_id or '-'} | "
            f"OTP={self.otp_code or '-'} | Trạng thái={STATUS_REG_FAILED} | Dùng lại={reusable} | Chi tiết lỗi={err}"
        )


def open_mumu_chrome_signup(
    vm_index: str | None = None,
    *,
    url: str = TIKTOK_SIGNUP_URL,
    timeout: int = 120,
    complete_birthday: bool = True,
    birthday: date | None = None,
    birthday_timeout: float = 45.0,
    email: str | None = None,
    password: str | None = None,
    registration_line: str | None = None,
    raw_reg_line: str | None = None,
    reg_file_path: Path | None = None,
    failed_log_path: Path | None = None,
    email_timeout: float = 45.0,
    password_timeout: float = 35.0,
    submit_password: bool = True,
    complete_otp: bool = True,
    otp_wait_seconds: float = 30.0,
    otp_screen_timeout: float = 120.0,
    fail_on_captcha: bool = False,
    complete_username: bool = True,
    username: str | None = None,
    username_timeout: float = 45.0,
    incognito: bool = True,
    cleanup_and_shutdown: bool = True,
    delete_vm_after: bool = False,
    proxy_config: ProxyConfig | None = None,
    proxy_relay: LocalProxyRelay | None = None,
    verify_proxy_ip: bool = True,
    tracker=None,
    log_path: Path | None = None,
    on_tracker_updated=None,
    on_reg_updated=None,
    on_progress=None,
    on_stage=None,
    on_field_update=None,
    controller: MuMuController | None = None,
) -> MuMuChromeSession:
    """Launch a MuMuPlayer VM (optionally attaching LocalProxyRelay), run full Chrome signup, and log every step to Excel."""
    ctrl = controller or MuMuController()
    target_index = str(vm_index).strip() if vm_index is not None and str(vm_index).strip() else None
    if target_index is None:
        vms = ctrl.list_vms()
        if not vms:
            raise MuMuError(
                "Chưa có máy ảo nào trong MuMuPlayer. Hãy tạo máy ảo và gắn proxy tĩnh trong MuMuPlayer trước."
            )
        target_index = vms[0].index

    clean_line = strip_leading_row_number(registration_line or "")
    full_reg_line = (raw_reg_line or registration_line or "").strip()
    clean_email = (email or "").strip()
    clean_password = (password or "").strip()
    if clean_line and (not clean_email or not clean_password):
        parts = clean_line.split("|", 2)
        if not clean_email and parts:
            clean_email = parts[0].strip()
        if not clean_password and len(parts) > 1:
            clean_password = parts[1].strip()
    tiktok_password = (clean_password + "@123") if clean_password else ""

    step_recorder = _MuMuStepTracker(
        email=clean_email,
        tiktok_password=tiktok_password,
        reg_line=full_reg_line,
        profile_id=f"MuMu #{target_index}",
        tracker=tracker,
        log_path=log_path,
        on_tracker_updated=on_tracker_updated,
    )

    def _emit_stage(stage_key: str, detail: str = "") -> None:
        step_recorder.set_stage(stage_key, detail)
        if on_stage is not None:
            on_stage(stage_key, detail)

    def _emit_fields(fields: dict) -> None:
        step_recorder.update_fields(fields)
        if on_field_update is not None:
            on_field_update(fields)

    owned_relay: LocalProxyRelay | None = None
    vm_deleted = False
    try:
        if clean_email:
            _emit_stage(S_START, f"Bắt đầu đăng ký trên MuMu #{target_index}")

        _emit_stage(S_CHROME, f"Đang mở máy ảo MuMu #{target_index} và Chrome")
        serial, vm_name = ctrl.ensure_vm_running(target_index, timeout=timeout, on_progress=on_progress)
        profile_label = f"MuMu #{target_index} ({vm_name})"
        proxy_label = ""
        if proxy_config is not None:
            active_relay = proxy_relay
            if active_relay is None:
                owned_relay = LocalProxyRelay(proxy_config, listen_port=0, always_relay=True)
                owned_relay.start()
                active_relay = owned_relay
            else:
                active_relay.set_upstream(proxy_config)
            relay_port = active_relay.port
            if relay_port is None:
                active_relay.start()
                relay_port = active_relay.port
            assert relay_port is not None
            exit_ip = ctrl.attach_local_relay_proxy(
                serial,
                relay_port,
                proxy_config,
                verify_ip=verify_proxy_ip,
                on_progress=on_progress,
            )
            ip_part = f" | IP: {exit_ip}" if exit_ip else ""
            proxy_label = f"{proxy_config.display_label}{ip_part} (MuMu #{target_index})"
        else:
            try:
                detected_proxy = ctrl.detect_vm_proxy_label(target_index, vm_name, serial)
                if isinstance(detected_proxy, str):
                    proxy_label = detected_proxy
            except Exception:
                proxy_label = f"Proxy tĩnh MuMu #{target_index} ({vm_name})"
            if not proxy_label:
                proxy_label = f"Proxy tĩnh MuMu #{target_index} ({vm_name})"
        _emit_fields({"profile_id": profile_label, "proxy": proxy_label, "note": f"Đã mở {profile_label}"})

        chrome_pkg = ctrl.open_chrome_url(serial, url=url, incognito=incognito, on_progress=on_progress)

        selected_birthday: date | None = None
        if complete_birthday:
            _emit_stage(S_BIRTHDAY, "Đang chọn ngày sinh ngẫu nhiên (ngày 1–28, tháng 1–12, năm 1990–2005) và bấm Next")
            selected_birthday = ctrl.complete_chrome_birthday_page(
                serial,
                birthday=birthday,
                timeout=birthday_timeout,
                on_progress=on_progress,
            )
            if isinstance(selected_birthday, date):
                _emit_fields(
                    {
                        "birthday": f"{selected_birthday:%d/%m/%Y}",
                        "note": f"Đã chọn ngày sinh {selected_birthday:%d/%m/%Y}",
                    }
                )

        email_submitted = False
        password_filled = False
        password_submitted = False
        otp_code = ""
        otp_submitted = False
        chosen_username = ""
        username_submitted = False

        if clean_email:
            _emit_stage(S_CREDENTIALS, f"Đang chuyển tab Email, nhập {clean_email}, tick ô tròn & bấm Next")
            email_submitted = bool(
                ctrl.complete_chrome_email_page(
                    serial,
                    clean_email,
                    timeout=email_timeout,
                    on_progress=on_progress,
                )
            )
            if clean_password:
                _emit_stage(S_CREDENTIALS, "Đã qua bước Email, đang nhập mật khẩu (+@123)")
                password_filled, password_submitted = ctrl.complete_chrome_password_page(
                    serial,
                    clean_password,
                    submit=submit_password,
                    timeout=password_timeout,
                    on_progress=on_progress,
                )
                if password_submitted:
                    _emit_stage(S_SEND_CODE, "Đã nhập mật khẩu (+@123) và bấm nút Sign up")
                if password_submitted and complete_otp and clean_line:
                    otp_kwargs = {}
                    if tracker is not None or log_path is not None or on_stage is not None:
                        otp_kwargs["on_stage"] = _emit_stage
                    if tracker is not None or log_path is not None or on_field_update is not None:
                        otp_kwargs["on_field_update"] = _emit_fields
                    if otp_screen_timeout != 120.0:
                        otp_kwargs["otp_screen_timeout"] = otp_screen_timeout
                    if fail_on_captcha:
                        otp_kwargs["fail_on_captcha"] = True
                    otp_code, otp_submitted = ctrl.complete_chrome_otp_via_socialautopro(
                        serial,
                        clean_line,
                        chrome_package=chrome_pkg,
                        email=clean_email,
                        mail_wait_seconds=otp_wait_seconds,
                        on_progress=on_progress,
                        **otp_kwargs,
                    )
                    if otp_code:
                        _emit_fields({"otp_code": otp_code})
                    if otp_submitted and complete_username:
                        user_kwargs = {}
                        if tracker is not None or log_path is not None or on_stage is not None:
                            user_kwargs["on_stage"] = _emit_stage
                        if tracker is not None or log_path is not None or on_field_update is not None:
                            user_kwargs["on_field_update"] = _emit_fields
                        chosen_username, username_submitted = ctrl.complete_chrome_username_page(
                            serial,
                            username=username,
                            timeout=username_timeout,
                            on_progress=on_progress,
                            **user_kwargs,
                        )
                        if chosen_username:
                            _emit_fields({"username": chosen_username})

        vm_shut_down = False
        if clean_email and (username_submitted or (not complete_username and otp_submitted)):
            done_note = f"Hoàn tất đăng ký trên {profile_label}"
            if otp_code:
                done_note += f" | OTP: {otp_code}"
            if chosen_username:
                done_note += f" | Username: @{chosen_username}"
            if cleanup_and_shutdown and username_submitted:
                if delete_vm_after:
                    ctrl.close_all_apps_and_clear_chrome(serial, chrome_pkg, on_progress=on_progress)
                    ctrl.shutdown_and_delete_vm(target_index, on_progress=on_progress)
                    vm_shut_down = True
                    vm_deleted = True
                    done_note += " | Đã đóng app, xóa cache/cookie Chrome & xóa máy ảo tạm"
                else:
                    ctrl.cleanup_chrome_and_shutdown_vm(
                        target_index,
                        serial,
                        chrome_pkg,
                        on_progress=on_progress,
                    )
                    vm_shut_down = True
                    done_note += " | Đã đóng app, xóa cache/cookie Chrome & tắt MuMu"
            step_recorder.finish_success(done_note)
        elif clean_email and tracker is not None:
            # Partial run (e.g. --no-otp or --no-submit-password): keep latest progress synced in Excel.
            step_recorder.set_stage(step_recorder.stage_key, "Đã dừng theo cấu hình chạy một phần")

        return MuMuChromeSession(
            vm_index=target_index,
            vm_name=vm_name,
            serial=serial,
            chrome_package=chrome_pkg,
            url=url,
            birthday=selected_birthday,
            email=clean_email,
            email_submitted=email_submitted,
            password_filled=password_filled,
            password_submitted=password_submitted,
            otp_code=otp_code,
            otp_submitted=otp_submitted,
            username=chosen_username,
            username_submitted=username_submitted,
            proxy=proxy_label,
            last_stage=step_recorder.stage_key,
            incognito=incognito,
            vm_shut_down=vm_shut_down,
            vm_deleted=vm_deleted,
        )
    except Exception as err:
        step_recorder.finish_failure(err)
        if failed_log_path is not None and full_reg_line:
            try:
                append_unique_line_atomic(failed_log_path, full_reg_line)
            except Exception:
                pass
        raise
    finally:
        if delete_vm_after and not vm_deleted:
            try:
                ctrl.shutdown_and_delete_vm(target_index, on_progress=on_progress)
            except Exception:
                pass
        if owned_relay is not None:
            try:
                owned_relay.close()
            except Exception:
                pass
        if reg_file_path is not None and full_reg_line:
            try:
                remove_first_registration_line(reg_file_path, full_reg_line)
                if on_reg_updated is not None:
                    on_reg_updated()
            except Exception:
                pass


def complete_mumu_chrome_birthday(
    vm_index: str | None = None,
    *,
    birthday: date | None = None,
    timeout: int = 120,
    birthday_timeout: float = 45.0,
    on_progress=None,
    controller: MuMuController | None = None,
) -> MuMuChromeSession:
    """Complete the TikTok birthday page already open in Chrome on an existing MuMuPlayer VM."""
    ctrl = controller or MuMuController()
    target_index = str(vm_index).strip() if vm_index is not None and str(vm_index).strip() else None
    if target_index is None:
        vms = ctrl.list_vms()
        if not vms:
            raise MuMuError(
                "Chưa có máy ảo nào trong MuMuPlayer. Hãy tạo máy ảo và gắn proxy tĩnh trong MuMuPlayer trước."
            )
        target_index = vms[0].index

    serial, vm_name = ctrl.ensure_vm_running(target_index, timeout=timeout, on_progress=on_progress)
    chrome_pkg = ctrl.detect_chrome_package(serial)
    selected_birthday = ctrl.complete_chrome_birthday_page(
        serial,
        birthday=birthday,
        timeout=birthday_timeout,
        on_progress=on_progress,
    )
    return MuMuChromeSession(
        vm_index=target_index,
        vm_name=vm_name,
        serial=serial,
        chrome_package=chrome_pkg,
        url=TIKTOK_SIGNUP_URL,
        birthday=selected_birthday,
    )


def open_all_mumu_chrome_signup(
    vm_indices: list[str] | None = None,
    *,
    url: str = TIKTOK_SIGNUP_URL,
    timeout: int = 120,
    complete_birthday: bool = True,
    birthday_timeout: float = 45.0,
    accounts: list[tuple[str, ...]] | None = None,
    email_timeout: float = 45.0,
    password_timeout: float = 35.0,
    submit_password: bool = True,
    complete_otp: bool = True,
    otp_wait_seconds: float = 30.0,
    complete_username: bool = True,
    username_timeout: float = 45.0,
    incognito: bool = True,
    cleanup_and_shutdown: bool = True,
    reg_file_path: Path | None = None,
    failed_log_path: Path | None = None,
    tracker=None,
    log_path: Path | None = None,
    on_tracker_updated=None,
    on_reg_updated=None,
    on_progress=None,
    controller: MuMuController | None = None,
) -> list[MuMuChromeSession]:
    """Launch one or more existing MuMuPlayer VMs sequentially, run full Chrome signup, and log every step to Excel."""
    ctrl = controller or MuMuController()
    if vm_indices:
        targets = [str(idx).strip() for idx in vm_indices if str(idx).strip()]
    else:
        vms = ctrl.list_vms()
        if not vms:
            raise MuMuError(
                "Chưa có máy ảo nào trong MuMuPlayer. Hãy tạo máy ảo và gắn proxy tĩnh trong MuMuPlayer trước."
            )
        targets = [vm.index for vm in vms]

    sessions: list[MuMuChromeSession] = []
    total = len(targets)
    for pos, idx in enumerate(targets, start=1):
        def _prefixed_progress(msg: str, p: int = pos, t: int = total, i: str = idx):
            if on_progress is not None:
                on_progress(f"[{p}/{t} | MuMu #{i}] {msg}")

        row_email: str | None = None
        row_password: str | None = None
        row_line: str | None = None
        row_raw_line: str | None = None
        if accounts and (pos - 1) < len(accounts):
            entry = accounts[pos - 1]
            if len(entry) >= 4:
                row_email, row_password, row_line, row_raw_line = entry[0], entry[1], entry[2], entry[3]
            elif len(entry) == 3:
                row_email, row_password, row_line = entry[0], entry[1], entry[2]
                row_raw_line = row_line
            elif len(entry) == 2:
                row_email, row_password = entry[0], entry[1]

        sessions.append(
            open_mumu_chrome_signup(
                idx,
                url=url,
                timeout=timeout,
                complete_birthday=complete_birthday,
                birthday_timeout=birthday_timeout,
                email=row_email,
                password=row_password,
                registration_line=row_line,
                raw_reg_line=row_raw_line,
                reg_file_path=reg_file_path,
                failed_log_path=failed_log_path,
                email_timeout=email_timeout,
                password_timeout=password_timeout,
                submit_password=submit_password,
                complete_otp=complete_otp,
                otp_wait_seconds=otp_wait_seconds,
                complete_username=complete_username,
                username_timeout=username_timeout,
                incognito=incognito,
                cleanup_and_shutdown=cleanup_and_shutdown,
                tracker=tracker,
                log_path=log_path,
                on_tracker_updated=on_tracker_updated,
                on_reg_updated=on_reg_updated,
                on_progress=_prefixed_progress,
                controller=ctrl,
            )
        )
    return sessions


def run_mumu_chrome_option1_batch(
    *,
    accounts: list[tuple[str, ...]],
    proxies: list[ProxyConfig],
    template_index: str = "0",
    url: str = TIKTOK_SIGNUP_URL,
    timeout: int = 120,
    complete_birthday: bool = True,
    birthday_timeout: float = 45.0,
    email_timeout: float = 45.0,
    password_timeout: float = 35.0,
    submit_password: bool = True,
    complete_otp: bool = True,
    otp_wait_seconds: float = 30.0,
    otp_screen_timeout: float = 120.0,
    fail_on_captcha: bool = False,
    complete_username: bool = True,
    username_timeout: float = 45.0,
    incognito: bool = True,
    verify_proxy_ip: bool = True,
    pause_between_accounts: float = 2.0,
    reg_file_path: Path | None = None,
    registered_log_path: Path | None = None,
    failed_log_path: Path | None = None,
    tracker=None,
    log_path: Path | None = None,
    on_tracker_updated=None,
    on_reg_updated=None,
    on_account_done=None,
    on_progress=None,
    stop_event=None,
    controller: MuMuController | None = None,
    relay_factory=None,
) -> Option1BatchReport:
    """Option 1 batch runner: clone 1 clean Template VM -> randomize device -> rotate static proxy via LocalProxyRelay -> signup -> delete temp VM."""
    if not accounts:
        raise MuMuError("Danh sách tài khoản đang trống.")
    if not proxies:
        raise MuMuError("Danh sách proxy tĩnh (proxies.txt) đang trống.")

    ctrl = controller or MuMuController()
    tpl_idx = str(template_index).strip()
    if ctrl.get_vm_info(tpl_idx) is None:
        raise MuMuError(f"Không tìm thấy máy ảo mẫu (Template VM) #{tpl_idx} trong MuMuPlayer.")

    make_relay = relay_factory or (lambda initial: LocalProxyRelay(initial, listen_port=0, always_relay=True))
    relay = make_relay(proxies[0])
    relay.start()

    results: list[Option1AccountResult] = []
    total = len(accounts)
    try:
        for pos, entry in enumerate(accounts, start=1):
            if stop_event is not None and stop_event.is_set():
                if on_progress:
                    on_progress("Đã nhận yêu cầu dừng batch Phương án 1.")
                break

            if len(entry) >= 4:
                row_email, row_password, row_line, row_raw_line = entry[0], entry[1], entry[2], entry[3]
            elif len(entry) == 3:
                row_email, row_password, row_line = entry[0], entry[1], entry[2]
                row_raw_line = row_line
            elif len(entry) == 2:
                row_email, row_password = entry[0], entry[1]
                row_line = ""
                row_raw_line = ""
            else:
                raise MuMuError(f"Dòng tài khoản #{pos} không hợp lệ.")

            proxy = proxies[(pos - 1) % len(proxies)]
            started_at = time.monotonic()
            temp_vm_idx = ""
            last_stage = S_START

            def _prefixed_progress(msg: str, p: int = pos, t: int = total, em: str = row_email):
                if on_progress is not None:
                    on_progress(f"[{p}/{t} | {em}] {msg}")

            def _track_stage(stage_key: str, _detail: str = ""):
                nonlocal last_stage
                last_stage = stage_key

            _prefixed_progress(
                f"Bắt đầu Phương án 1 với proxy {proxy.display_label} (proxy #{((pos - 1) % len(proxies)) + 1}/{len(proxies)})..."
            )
            try:
                temp_vm_idx, _spec = ctrl.clone_template_vm(
                    tpl_idx,
                    randomize_device=True,
                    on_progress=_prefixed_progress,
                )
                if temp_vm_idx == tpl_idx:
                    raise MuMuError(f"Lỗi an toàn: chỉ số máy ảo clone trùng với Template #{tpl_idx}.")

                session = open_mumu_chrome_signup(
                    temp_vm_idx,
                    url=url,
                    timeout=timeout,
                    complete_birthday=complete_birthday,
                    birthday_timeout=birthday_timeout,
                    email=row_email,
                    password=row_password,
                    registration_line=row_line,
                    raw_reg_line=row_raw_line,
                    reg_file_path=reg_file_path,
                    failed_log_path=failed_log_path,
                    email_timeout=email_timeout,
                    password_timeout=password_timeout,
                    submit_password=submit_password,
                    complete_otp=complete_otp,
                    otp_wait_seconds=otp_wait_seconds,
                    otp_screen_timeout=otp_screen_timeout,
                    fail_on_captcha=fail_on_captcha,
                    complete_username=complete_username,
                    username_timeout=username_timeout,
                    incognito=incognito,
                    cleanup_and_shutdown=True,
                    delete_vm_after=True,
                    proxy_config=proxy,
                    proxy_relay=relay,
                    verify_proxy_ip=verify_proxy_ip,
                    tracker=tracker,
                    log_path=log_path,
                    on_tracker_updated=on_tracker_updated,
                    on_reg_updated=on_reg_updated,
                    on_progress=_prefixed_progress,
                    on_stage=_track_stage,
                    controller=ctrl,
                )
                succeeded = bool(session.username_submitted or (not complete_username and session.otp_submitted))
                ip_match = re.search(r"IP:\s*([0-9a-fA-F:.]+)", session.proxy or "")
                exit_ip = ip_match.group(1) if ip_match else ""
                bday_txt = f"{session.birthday:%d/%m/%Y}" if session.birthday else ""

                if succeeded and registered_log_path is not None:
                    tiktok_pass = (row_password + "@123") if row_password else ""
                    try:
                        append_line_atomic(
                            registered_log_path,
                            f"{session.email}|{tiktok_pass}|{session.username}|{bday_txt}|{session.proxy}|Clone #{temp_vm_idx}",
                        )
                    except Exception:
                        pass

                acc_res = Option1AccountResult(
                    index=pos,
                    email=row_email,
                    proxy_label=proxy.display_label,
                    exit_ip=exit_ip,
                    vm_index=temp_vm_idx,
                    succeeded=succeeded,
                    stage=session.last_stage or S_DONE,
                    username=session.username,
                    otp_code=session.otp_code,
                    birthday=bday_txt,
                    error="" if succeeded else "Chưa hoàn tất bước cuối.",
                    duration_seconds=time.monotonic() - started_at,
                )
            except Exception as err:
                if temp_vm_idx and temp_vm_idx != tpl_idx:
                    try:
                        if ctrl.get_vm_info(temp_vm_idx) is not None:
                            ctrl.shutdown_and_delete_vm(temp_vm_idx, on_progress=_prefixed_progress)
                    except Exception:
                        pass
                # Ensure failed line is recorded & consumed from reg.txt even if failure happened during clone before open_mumu_chrome_signup.
                if not temp_vm_idx:
                    if failed_log_path is not None and row_raw_line:
                        try:
                            append_unique_line_atomic(failed_log_path, row_raw_line)
                        except Exception:
                            pass
                    if reg_file_path is not None and row_raw_line:
                        try:
                            remove_first_registration_line(reg_file_path, row_raw_line)
                            if on_reg_updated is not None:
                                on_reg_updated()
                        except Exception:
                            pass
                acc_res = Option1AccountResult(
                    index=pos,
                    email=row_email,
                    proxy_label=proxy.display_label,
                    exit_ip="",
                    vm_index=temp_vm_idx,
                    succeeded=False,
                    stage=last_stage,
                    error=str(err),
                    duration_seconds=time.monotonic() - started_at,
                )
                _prefixed_progress(f"THẤT BẠI tại bước {last_stage}: {err}")

            results.append(acc_res)
            if on_account_done is not None:
                try:
                    on_account_done(acc_res)
                except Exception:
                    pass
            if pos < total and pause_between_accounts > 0:
                if stop_event is not None and stop_event.is_set():
                    break
                time.sleep(pause_between_accounts)
    finally:
        try:
            relay.close()
        except Exception:
            pass

    succeeded_count = sum(1 for r in results if r.succeeded)
    failed_count = len(results) - succeeded_count
    return Option1BatchReport(
        template_index=tpl_idx,
        total=len(results),
        succeeded=succeeded_count,
        failed=failed_count,
        results=tuple(results),
    )


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Mở máy ảo MuMuPlayer có sẵn (hoặc chạy Phương án 1: Clone VM gốc + xoay proxy tĩnh + xóa VM tạm), mở Chrome vào tiktok.com/signup và tự đăng ký."
    )
    parser.add_argument("--list", action="store_true", help="Liệt kê các máy ảo MuMuPlayer hiện có.")
    parser.add_argument("--vm", dest="vm_index", help="Chỉ số máy ảo MuMuPlayer muốn mở (ví dụ: 1).")
    parser.add_argument("--all", action="store_true", help="Mở lần lượt tất cả máy ảo MuMuPlayer hiện có.")
    parser.add_argument(
        "--option1-batch",
        action="store_true",
        help="Chạy hàng loạt Phương án 1: Clone Template VM -> Random thiết bị -> Xoay proxy tĩnh (proxies.txt) qua LocalProxyRelay -> Đăng ký Chrome ẩn danh -> Xóa VM tạm.",
    )
    parser.add_argument(
        "--template",
        default="0",
        help="Chỉ số máy ảo mẫu (Template VM) để clone khi chạy --option1-batch (mặc định: 0, KHÔNG bao giờ bị xóa).",
    )
    parser.add_argument(
        "--proxies",
        dest="proxies_file",
        help="Đường dẫn tới file proxies.txt cho --option1-batch (mặc định: proxies.txt cùng thư mục với --reg).",
    )
    parser.add_argument(
        "--fail-on-captcha",
        action="store_true",
        help="Đánh dấu thất bại ngay khi gặp CAPTCHA thay vì chờ người dùng giải tay.",
    )
    parser.add_argument(
        "--otp-screen-timeout",
        type=float,
        default=120.0,
        help="Thời gian chờ màn hình OTP sau khi bấm Sign up (giây, mặc định: 120).",
    )
    parser.add_argument(
        "--report-json",
        dest="report_json",
        help="Lưu báo cáo chi tiết JSON sau khi chạy --option1-batch.",
    )
    parser.add_argument("--url", default=TIKTOK_SIGNUP_URL, help=f"URL cần mở trên Chrome (mặc định: {TIKTOK_SIGNUP_URL}).")
    parser.add_argument("--timeout", type=int, default=120, help="Thời gian chờ Android khởi động (giây).")
    parser.add_argument(
        "--reg",
        dest="reg_file",
        help="Đọc dòng tài khoản từ file reg.txt (định dạng [stt.] email|password|refreshToken|client_id).",
    )
    parser.add_argument("--email", help="Email để điền vào tab Email (ghi đè --reg).")
    parser.add_argument("--password", help="Mật khẩu gốc để điền vào trang Create password (tự cộng @123).")
    parser.add_argument(
        "--no-submit-password",
        action="store_true",
        help="Chỉ điền mật khẩu (+ @123) mà không bấm nút Sign up / Next.",
    )
    parser.add_argument(
        "--no-otp",
        action="store_true",
        help="Không mở tab socialautopro.com để đọc và điền mã OTP sau khi bấm Sign up.",
    )
    parser.add_argument(
        "--no-username",
        action="store_true",
        help="Không tự điền Username và bấm Sign up sau khi nhập mã OTP.",
    )
    parser.add_argument(
        "--no-incognito",
        action="store_true",
        help="Mở Chrome chế độ thường thay vì chế độ ẩn danh (Incognito).",
    )
    parser.add_argument(
        "--no-shutdown",
        action="store_true",
        help="Không tự tắt app, xóa cache/cookie Chrome và tắt máy ảo MuMu sau khi hoàn tất.",
    )
    parser.add_argument(
        "--birthday-only",
        action="store_true",
        help="Chỉ thao tác chọn ngày sinh ngẫu nhiên (ngày 1–28, tháng 1–12, năm 1990–2005) và bấm Next trên trang đang mở sẵn.",
    )
    parser.add_argument(
        "--no-birthday",
        action="store_true",
        help="Chỉ mở Chrome tới URL mà không tự chọn ngày sinh.",
    )
    args = parser.parse_args(argv)

    try:
        ctrl = MuMuController()
        if args.list:
            vms = ctrl.list_vms()
            if not vms:
                print("Chưa có máy ảo MuMuPlayer nào.")
                return 0
            for vm in vms:
                print(vm.display_label)
            return 0

        if args.birthday_only:
            session = complete_mumu_chrome_birthday(
                args.vm_index,
                timeout=args.timeout,
                on_progress=print,
                controller=ctrl,
            )
            bday_txt = f" | Birthday={session.birthday:%d/%m/%Y}" if session.birthday else ""
            print(f"OK: MuMu #{session.vm_index} ({session.vm_name}) | ADB={session.serial}{bday_txt}")
            return 0

        if args.option1_batch:
            if not args.reg_file:
                raise MuMuError("Cần truyền --reg <đường_dẫn_reg.txt> khi chạy --option1-batch.")
            from excel_tracker import AccountTracker
            from profile_manager import read_all_registrations

            reg_path = Path(args.reg_file).resolve()
            proxies_path = (
                Path(args.proxies_file).resolve()
                if args.proxies_file
                else (reg_path.parent / "proxies.txt")
            )
            if not proxies_path.is_file():
                raise MuMuError(f"Không tìm thấy file proxy tĩnh: {proxies_path}")
            proxies = parse_proxies_text(proxies_path.read_text(encoding="utf-8-sig"))
            rows = read_all_registrations(reg_path)
            accounts = [(r.exact_email, r.password, r.clean_line, r.raw_line) for r in rows]

            data_dir = reg_path.parent / "data"
            cli_tracker = AccountTracker(data_dir)
            report = run_mumu_chrome_option1_batch(
                accounts=accounts,
                proxies=proxies,
                template_index=args.template,
                url=args.url,
                timeout=args.timeout,
                complete_birthday=not args.no_birthday,
                submit_password=not args.no_submit_password,
                complete_otp=not args.no_otp,
                otp_screen_timeout=args.otp_screen_timeout,
                fail_on_captcha=args.fail_on_captcha,
                complete_username=not args.no_username,
                incognito=not args.no_incognito,
                reg_file_path=reg_path,
                registered_log_path=data_dir / "registered.txt",
                failed_log_path=data_dir / "failed.txt",
                tracker=cli_tracker,
                log_path=data_dir / "run.log",
                on_progress=print,
                controller=ctrl,
            )
            if args.report_json:
                out_json = Path(args.report_json).resolve()
                out_json.parent.mkdir(parents=True, exist_ok=True)
                out_json.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            print(
                f"=== KẾT QUẢ PHƯƠNG ÁN 1 === Tổng: {report.total} | "
                f"Thành công: {report.succeeded} ({report.success_rate:.1f}%) | "
                f"Thất bại: {report.failed} ({report.failure_rate:.1f}%)"
            )
            return 0

        cli_accounts: list[tuple[str, str, str, str]] | None = None
        cli_email = args.email
        cli_password = args.password
        cli_reg_line: str | None = None
        cli_raw_line: str | None = None
        cli_tracker = None
        cli_log_path: Path | None = None
        cli_failed_path: Path | None = None
        cli_reg_path = Path(args.reg_file).resolve() if (args.reg_file and not cli_email) else None
        if cli_reg_path is not None:
            from excel_tracker import AccountTracker
            from profile_manager import read_all_registrations, read_first_registration

            data_dir = cli_reg_path.parent / "data"
            cli_tracker = AccountTracker(data_dir)
            cli_log_path = data_dir / "run.log"
            cli_failed_path = data_dir / "failed.txt"
            if args.all:
                rows = read_all_registrations(cli_reg_path)
                cli_accounts = [(r.exact_email, r.password, r.clean_line, r.raw_line) for r in rows]
            else:
                first = read_first_registration(cli_reg_path)
                cli_email = first.exact_email
                cli_password = first.password
                cli_reg_line = first.clean_line
                cli_raw_line = first.raw_line

        if args.all:
            sessions = open_all_mumu_chrome_signup(
                url=args.url,
                timeout=args.timeout,
                complete_birthday=not args.no_birthday,
                accounts=cli_accounts,
                submit_password=not args.no_submit_password,
                complete_otp=not args.no_otp,
                complete_username=not args.no_username,
                incognito=not args.no_incognito,
                cleanup_and_shutdown=not args.no_shutdown,
                reg_file_path=cli_reg_path,
                failed_log_path=cli_failed_path,
                tracker=cli_tracker,
                log_path=cli_log_path,
                on_progress=print,
                controller=ctrl,
            )
            print(f"Hoàn tất mở Chrome -> {args.url} trên {len(sessions)} máy ảo MuMuPlayer.")
            return 0

        session = open_mumu_chrome_signup(
            args.vm_index,
            url=args.url,
            timeout=args.timeout,
            complete_birthday=not args.no_birthday,
            email=cli_email,
            password=cli_password,
            registration_line=cli_reg_line,
            raw_reg_line=cli_raw_line,
            reg_file_path=cli_reg_path,
            failed_log_path=cli_failed_path,
            submit_password=not args.no_submit_password,
            complete_otp=not args.no_otp,
            complete_username=not args.no_username,
            incognito=not args.no_incognito,
            cleanup_and_shutdown=not args.no_shutdown,
            tracker=cli_tracker,
            log_path=cli_log_path,
            on_progress=print,
            controller=ctrl,
        )
        bday_txt = f" | Birthday={session.birthday:%d/%m/%Y}" if session.birthday else ""
        email_txt = f" | Email={session.email}" if session.email else ""
        pw_txt = " | Password=+@123" if session.password_filled else ""
        otp_txt = f" | OTP={session.otp_code}" if session.otp_code else ""
        user_txt = f" | Username=@{session.username}" if session.username else ""
        print(
            f"OK: MuMu #{session.vm_index} ({session.vm_name}) | ADB={session.serial} | "
            f"Chrome={session.chrome_package} | URL={session.url}{bday_txt}{email_txt}{pw_txt}{otp_txt}{user_txt}"
        )
        return 0
    except (MuMuError, ValueError, OSError) as err:
        print(f"[LỖI] {err}")
        return 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())
