"""Read the current registration row in a temporary tab and submit its email code."""

import random
import re
import time

from registration_stages import S_CLICK_NEXT, S_ENTER_CODE, S_READ_MAIL


MAIL_URL = "https://socialautopro.com/tools/hotmail-oauth"
SIX_DIGITS = re.compile(r"(?<!\d)\d{6}(?!\d)")
CODE_PLACEHOLDER_PATTERN = re.compile(
    r"(?:enter\s+6[\s-]*digit\s+code|nhập\s+mã.*6\s*(?:chữ\s*)?số|6[\s-]*(?:digit|chữ\s*số|số))",
    re.IGNORECASE,
)
NEXT_BUTTON_PATTERN = re.compile(r"^(?:next|tiếp(?:\s+theo)?|continue)$", re.IGNORECASE)


def _locate_code_input(signup_page):
    primary = signup_page.get_by_placeholder(CODE_PLACEHOLDER_PATTERN)
    try:
        if primary.count() > 0:
            return primary.first
    except Exception:
        return primary
    for selector in (
        'input[autocomplete="one-time-code"]',
        'input[name="code"]',
        'input[inputmode="numeric"]',
        'input[placeholder*="6"]',
    ):
        try:
            loc = signup_page.locator(selector)
            if loc.count() > 0 and loc.first.is_visible():
                return loc.first
        except Exception:
            continue
    return primary


def _locate_next_button(signup_page):
    primary = signup_page.get_by_role("button", name=NEXT_BUTTON_PATTERN)
    try:
        if primary.count() > 0:
            return primary.first
    except Exception:
        return primary
    for selector in (
        'button[data-e2e="next-button"]',
        'form button[type="submit"]',
        'button[type="submit"]',
    ):
        try:
            loc = signup_page.locator(selector)
            if loc.count() > 0 and loc.first.is_visible():
                return loc.first
        except Exception:
            continue
    return primary


def wait_between_form_actions(page, min_seconds: int = 2, max_seconds: int = 5) -> int:
    """Pause for a random interval between automated browser actions."""
    seconds = random.randint(min_seconds, max_seconds)
    page.wait_for_timeout(seconds * 1000)
    return seconds


class MailVerificationError(RuntimeError):
    """A user-facing failure that excludes account rows and email contents."""


def extract_verification_code(text):
    # Prefer a code beside its label over unrelated six-digit numbers in a footer.
    labelled = re.findall(
        r"(?:verification\s+code|security\s+code|your\s+code|code|mã\s+xác\s+(?:minh|thực))"
        r"\s*(?:is\b|là\b)?\s*[:：\-]?\s*(\d{6})(?!\d)", text, re.IGNORECASE)
    codes = set(labelled) if labelled else set(SIX_DIGITS.findall(text))
    if len(codes) != 1:
        raise MailVerificationError("Không tìm được một mã xác minh 6 số rõ ràng trong thư TikTok.")
    return codes.pop()


def _extract_modal_content(mail_page):
    modal = mail_page.locator("div.fixed.inset-0").filter(has=mail_page.locator("h4"))
    modal.wait_for(state="visible", timeout=15000)
    content = modal.inner_text(timeout=15000)
    iframe = modal.locator('iframe[title="Email content"]')
    if iframe.count():
        content += "\n" + iframe.content_frame.locator("body").inner_text(timeout=15000)
    return content


def read_mail_code(mail_page, registration_line, on_progress=None):
    def report(message):
        if on_progress is not None:
            on_progress(message)

    mail_page.goto(MAIL_URL, wait_until="domcontentloaded", timeout=45000)
    wait_between_form_actions(mail_page)
    mail_page.get_by_role("button", name="Server V2", exact=True).click(timeout=30000)
    wait_between_form_actions(mail_page)
    mail_page.get_by_role("textbox").fill(registration_line, timeout=30000)
    mail_page.get_by_role("button", name=re.compile(r"Đọc\s+(?:Email|mail)", re.IGNORECASE)).click(timeout=30000)
    report("Đã bấm đọc mail Server V2. Đang chờ 30 giây.")
    mail_page.wait_for_timeout(30000)

    result = mail_page.locator("div.rounded-xl.border.bg-green-50.border-green-200").first
    result.wait_for(state="visible", timeout=60000)
    result.locator("div.cursor-pointer").first.click(timeout=15000)
    message = result.locator("div.bg-white.rounded-lg.cursor-pointer").first
    message.wait_for(state="visible", timeout=15000)
    message.click(timeout=15000)
    report("Đã mở thư TikTok. Đang lấy mã xác minh.")

    content = _extract_modal_content(mail_page)
    return extract_verification_code(content)


def read_mail_code_smart(
    mail_page,
    registration_line,
    on_progress=None,
    max_attempts=None,
    wait_ms=15000,
    max_wait_seconds=300,
):
    """Keep the Server V2 mail tab open and poll it until its five-minute deadline."""
    from playwright.sync_api import Error

    def report(message):
        if on_progress is not None:
            on_progress(message)

    mail_page.goto(MAIL_URL, wait_until="domcontentloaded", timeout=45000)
    # Do not touch the default Server V1 form immediately after opening the
    # OAuth tab. Give the page a human-like settling interval first.
    wait_between_form_actions(mail_page)
    server_v2 = mail_page.get_by_role("button", name="Server V2", exact=True)
    server_v2.wait_for(state="visible", timeout=30000)
    server_v2.click(timeout=30000)
    # Server V2 must be selected and allowed to settle before locating/filling
    # its textbox or pressing "Đọc Email".
    wait_between_form_actions(mail_page)
    # The provider briefly disables its server selector while changing backend.
    # Wait for it to be usable again before entering the row and reading mail.
    settle_deadline = time.monotonic() + 30
    while time.monotonic() < settle_deadline:
        if server_v2.is_enabled():
            break
        mail_page.wait_for_timeout(500)
    else:
        raise MailVerificationError("Server V2 không sẵn sàng để đọc mail.")
    mail_page.get_by_role("textbox").fill(registration_line, timeout=30000)
    read_btn = mail_page.get_by_role("button", name=re.compile(r"Đọc\s+(?:Email|mail)", re.IGNORECASE))

    last_error = None
    deadline = time.monotonic() + max_wait_seconds
    attempt = 0
    while time.monotonic() < deadline and (max_attempts is None or attempt < max_attempts):
        attempt += 1
        try:
            read_btn.scroll_into_view_if_needed(timeout=15000)
            read_btn.click(timeout=30000)
            remaining = max(0, int(deadline - time.monotonic()))
            report(f"Đọc mail Server V2 (lần {attempt}, còn tối đa {remaining}s) — đang chờ thư TikTok...")
            mail_page.wait_for_timeout(wait_ms)

            result = mail_page.locator("div.rounded-xl.border.bg-green-50.border-green-200").first
            result.wait_for(state="visible", timeout=45000)
            items = result.locator("div.bg-white.rounded-lg.cursor-pointer")
            if items.count() == 0 or not items.first.is_visible():
                result.locator("div.cursor-pointer").first.click(timeout=15000)
                items.first.wait_for(state="visible", timeout=12000)

            tiktok_items = items.filter(has_text=re.compile(r"tiktok", re.IGNORECASE))
            if tiktok_items.count() == 0:
                raise MailVerificationError("Chưa thấy thư từ TikTok trong hộp thư Server V2.")
            tiktok_items.first.click(timeout=15000)
            report("Đã mở thư TikTok. Đang trích xuất mã xác minh 6 số...")

            content = _extract_modal_content(mail_page)
            return extract_verification_code(content)
        except (Error, MailVerificationError) as err:
            last_error = err
            if time.monotonic() < deadline and (max_attempts is None or attempt < max_attempts):
                try:
                    mail_page.keyboard.press("Escape")
                except Exception:
                    pass
                report(f"Chưa thấy thư/mã OTP TikTok ở lần {attempt}; giữ tab Server V2 mở và thử lại...")

    raise MailVerificationError("Không lấy được mã xác minh TikTok từ Server V2 trong 5 phút.") from last_error


def complete_email_verification(signup_page, registration_line, on_progress=None, smart_poll=False, on_stage=None):
    from playwright.sync_api import Error

    def stage(key):
        if on_stage is not None:
            on_stage(key)

    mail_page = None
    stage_text = "đọc mail Server V2 và lấy mã từ thư TikTok"
    try:
        try:
            stage(S_READ_MAIL)
            mail_page = signup_page.context.new_page()
            mail_page.bring_to_front()
            if smart_poll:
                code = read_mail_code_smart(mail_page, registration_line, on_progress)
            else:
                code = read_mail_code(mail_page, registration_line, on_progress)
        finally:
            if mail_page is not None and not mail_page.is_closed():
                mail_page.close()
            signup_page.bring_to_front()

        stage_text = "điền mã vào TikTok"
        stage(S_ENTER_CODE)
        if on_progress is not None:
            on_progress("Đã lấy được mã OTP và quay về tab TikTok. Đang chờ ngẫu nhiên 5–10 giây trước khi nhập mã...")
        wait_between_form_actions(signup_page, 5, 10)
        code_input = _locate_code_input(signup_page)
        code_input.scroll_into_view_if_needed(timeout=30000)
        code_input.fill(code, timeout=30000)
        if on_progress is not None:
            on_progress("Đã nhập mã OTP 6 số. Đang chờ ngẫu nhiên 5–10 giây trước khi bấm Next...")
        wait_between_form_actions(signup_page, 5, 10)
        stage_text = "bấm Next"
        stage(S_CLICK_NEXT)
        next_button = _locate_next_button(signup_page)
        next_button.scroll_into_view_if_needed(timeout=30000)
        next_button.click(timeout=30000)
        wait_between_form_actions(signup_page)
        if on_progress is not None:
            on_progress("Đã đóng tab đọc mail, nhập mã 6 số trên TikTok và bấm Next.")
        return code
    except Error as error:
        raise MailVerificationError(
            f"Không hoàn tất bước {stage_text}. Kiểm tra trang đang mở và thử lại."
        ) from error
