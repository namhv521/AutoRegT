"""Hành động 07: Chờ màn hình OTP TikTok, đọc mã OTP từ socialautopro.com (Server V2, ±10 phút) bằng trình duyệt ẩn (headless) trên máy tính — KHÔNG rời tab ẩn danh TikTok."""

from __future__ import annotations

from datetime import datetime
import random
import re
import time
import xml.etree.ElementTree as ET

from mumu_automation import (
    MuMuError,
    SOCIALAUTOPRO_MAIL_URL,
    _parse_chrome_otp_page,
    _parse_mail_timestamp,
    _select_fresh_otp_from_mail_cards,
)
from profile_manager import strip_leading_row_number
from registration_stages import S_READ_MAIL
from scripts.context import ActionContext

ACTION_NAME = "07_doc_ma_otp"

_CHROME_UI_NOISE_RE = re.compile(
    r"^(?:back|home|overview|switch or close tabs|more options|customize and control|"
    r"incognito|close|search or type.*|https?://.*|\d+)$",
    re.IGNORECASE,
)


def extract_visible_screen_summary(xml_text: str, *, max_chars: int = 280) -> str:
    """Trích xuất nhanh các dòng chữ đang hiển thị trên màn hình TikTok để ghi log chẩn đoán lỗi."""
    cleaned = (xml_text or "").strip()
    if not cleaned.startswith("<"):
        return ""
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        return ""

    url_text = ""
    snippets: list[str] = []
    seen: set[str] = set()
    for node in root.iter("node"):
        res_id = (node.attrib.get("resource-id") or "").strip()
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        if res_id.endswith(":id/url_bar") and text:
            url_text = text
            continue
        for val in (text, desc):
            if not val or _CHROME_UI_NOISE_RE.fullmatch(val):
                continue
            key = val.lower()
            if key in seen:
                continue
            seen.add(key)
            snippets.append(val)

    parts: list[str] = []
    if url_text:
        parts.append(f"URL={url_text}")
    if snippets:
        parts.append("Text=" + " | ".join(snippets[:10]))
    summary = " ; ".join(parts)
    if len(summary) > max_chars:
        summary = summary[: max_chars - 3] + "..."
    return summary


def read_otp_from_socialautopro_headless(
    registration_line: str,
    *,
    mail_wait_seconds: float = 30.0,
    tolerance_seconds: int = 600,
    on_progress=None,
) -> str:
    """Mở socialautopro.com/tools/hotmail-oauth ẩn (headless) trên máy tính, đọc mã OTP mới (±10 phút)."""
    from playwright.sync_api import sync_playwright

    clean_row = strip_leading_row_number(registration_line)
    if not clean_row:
        raise MuMuError("Chưa có dữ liệu dòng reg.txt để đọc mail trên socialautopro.com.")

    def report(msg: str) -> None:
        if on_progress is not None:
            on_progress(msg)

    report(f"Đang mở {SOCIALAUTOPRO_MAIL_URL} ẩn (headless) trên máy tính (giữ nguyên tab ẩn danh TikTok)...")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            page = context.new_page()
            page.goto(SOCIALAUTOPRO_MAIL_URL, wait_until="domcontentloaded", timeout=45000)

            wait_v2 = random.uniform(2.0, 4.0)
            time.sleep(wait_v2)

            server_v2 = page.get_by_role("button", name="Server V2", exact=True)
            server_v2.wait_for(state="visible", timeout=30000)
            report("Đang chọn 'Server V2' trên socialautopro (headless)...")
            server_v2.click(timeout=30000)
            time.sleep(random.uniform(2.0, 4.0))

            settle_deadline = time.monotonic() + 30.0
            while time.monotonic() < settle_deadline:
                if server_v2.is_enabled():
                    break
                time.sleep(0.5)
            else:
                raise MuMuError("Server V2 trên socialautopro.com không sẵn sàng để đọc mail.")

            textbox = page.get_by_role("textbox").first
            textbox.wait_for(state="visible", timeout=20000)
            textbox.fill(clean_row, timeout=20000)
            time.sleep(random.uniform(1.5, 3.0))

            read_btn = page.get_by_role("button", name=re.compile(r"Đọc\s+(?:Email|mail)", re.IGNORECASE)).first
            read_btn.wait_for(state="visible", timeout=20000)

            matched_card = None
            last_seen_timestamps: list[str] = []
            tol_min = max(1, round(tolerance_seconds / 60))

            for attempt in range(1, 3):
                wait_sec = mail_wait_seconds if attempt == 1 else min(15.0, mail_wait_seconds)
                report(
                    f"Đang bấm 'Đọc Email' trên máy tính (lần {attempt}) và chờ {int(wait_sec)}s để nhận thư TikTok..."
                )
                read_btn.click(timeout=20000)
                time.sleep(wait_sec)

                # Mở rộng thẻ kết quả nếu đang thu gọn.
                expanded = page.evaluate(
                    """() => {
                        const items = document.querySelectorAll('div.bg-white.rounded-lg');
                        if (items.length > 0) return items.length;
                        const header = document.querySelector('div.rounded-xl.border.bg-green-50 div.cursor-pointer');
                        if (header) { header.click(); return -1; }
                        return 0;
                    }"""
                )
                if expanded == -1:
                    time.sleep(1.5)

                cards = page.evaluate(
                    """() => {
                        const items = [...document.querySelectorAll('div.bg-white.rounded-lg')];
                        if (items.length > 0) {
                            return items.map(el => (el.innerText || '').trim()).filter(Boolean);
                        }
                        const green = [...document.querySelectorAll('div.rounded-xl.border.bg-green-50')];
                        return green.map(el => (el.innerText || '').trim()).filter(Boolean);
                    }"""
                )
                card_list = [str(c) for c in (cards or []) if str(c).strip()]
                now_pc = datetime.now()
                matched_card = _select_fresh_otp_from_mail_cards(
                    card_list,
                    reference_now=now_pc,
                    tolerance_seconds=tolerance_seconds,
                )
                if matched_card is not None:
                    break

                last_seen_timestamps = []
                for c in card_list:
                    _, ts_txt, _ = _parse_mail_timestamp(c)
                    if ts_txt:
                        last_seen_timestamps.append(ts_txt)

                if attempt == 1:
                    seen_note = (
                        f" (các mốc giờ đang có: {', '.join(last_seen_timestamps[:3])})"
                        if last_seen_timestamps
                        else ""
                    )
                    report(
                        f"Chưa thấy email khớp giờ máy ({now_pc:%H:%M - %d/%m/%Y} ± {tol_min} phút){seen_note}. "
                        "Đang bấm 'Đọc Email' kiểm tra lại thêm 1 lần..."
                    )

            if matched_card is None:
                seen_note = (
                    f" (chỉ thấy thư lúc: {', '.join(last_seen_timestamps[:3])})"
                    if last_seen_timestamps
                    else ""
                )
                raise MuMuError(
                    f"Không tìm thấy email chứa mã 5–6 số có thời gian gửi khớp giờ hiện tại trên máy "
                    f"(± {tol_min} phút){seen_note}."
                )

            report(
                f"Đã lấy được mã OTP {matched_card.code} bằng trình duyệt ẩn trên máy tính "
                f"(gửi lúc {matched_card.timestamp_text}, khớp giờ máy ± {tol_min} phút) — "
                "tab ẩn danh TikTok trên MuMu vẫn giữ nguyên!"
            )
            return matched_card.code
        finally:
            browser.close()


def run(ctx: ActionContext) -> ActionContext:
    """Chờ màn hình nhập mã xác minh TikTok, đọc mã OTP bằng trình duyệt ẩn trên PC (±10 phút)."""
    if not ctx.password_submitted or not ctx.registration_line:
        return ctx

    ctx.progress("Đang chờ giao diện nhập mã xác minh TikTok sau khi bấm Sign up...")
    deadline = time.monotonic() + ctx.otp_screen_timeout
    captcha_notified = False
    last_xml = ""

    while time.monotonic() < deadline:
        last_xml = ctx.controller.dump_ui_xml(ctx.serial)
        state = _parse_chrome_otp_page(last_xml)
        if state.is_otp_page:
            break
        if state.is_captcha_visible:
            screen_info = extract_visible_screen_summary(last_xml)
            if ctx.fail_on_captcha:
                detail = f" [{screen_info}]" if screen_info else ""
                raise MuMuError(f"TikTok yêu cầu giải CAPTCHA sau khi bấm Sign up.{detail}")
            if not captcha_notified:
                ctx.progress(
                    "Phát hiện CAPTCHA sau khi bấm Sign up — vui lòng giải CAPTCHA trên màn hình MuMuPlayer, "
                    "công cụ sẽ tự tiếp tục ngay khi vào màn hình nhập mã..."
                )
                captcha_notified = True
            time.sleep(2.0)
            continue
        if state.error_text:
            screen_info = extract_visible_screen_summary(last_xml)
            if screen_info:
                ctx.progress(f"TikTok báo lỗi sau Sign up: {screen_info}")
            raise MuMuError(state.error_text)
        time.sleep(1.5)
    else:
        screen_info = extract_visible_screen_summary(last_xml)
        if screen_info:
            ctx.progress(f"Màn hình TikTok lúc timeout chờ OTP: {screen_info}")
            raise MuMuError(
                f"Quá thời gian chờ màn hình nhập mã xác minh TikTok sau khi bấm Sign up. "
                f"Màn hình hiện tại: {screen_info}"
            )
        raise MuMuError("Quá thời gian chờ màn hình nhập mã xác minh TikTok sau khi bấm Sign up.")

    ctx.emit_stage(S_READ_MAIL, "Đang đọc mã OTP trên socialautopro.com (headless trên máy tính, ±10 phút)")
    code = read_otp_from_socialautopro_headless(
        ctx.registration_line,
        mail_wait_seconds=ctx.otp_wait_seconds,
        tolerance_seconds=ctx.otp_tolerance_seconds,
        on_progress=ctx.on_progress,
    )
    ctx.otp_code = code
    if code:
        ctx.emit_fields({"otp_code": code})
    return ctx
