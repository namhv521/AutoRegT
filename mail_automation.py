"""Read the current registration row in a temporary tab and submit its email code."""

import re


MAIL_URL = "https://socialautopro.com/tools/hotmail-oauth"
SIX_DIGITS = re.compile(r"(?<!\d)\d{6}(?!\d)")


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
    mail_page.get_by_role("button", name="Server V2", exact=True).click(timeout=30000)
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


def read_mail_code_smart(mail_page, registration_line, on_progress=None, max_attempts=3, wait_ms=12000):
    """Poll Server V2 up to max_attempts and prioritize messages matching TikTok."""
    from playwright.sync_api import Error

    def report(message):
        if on_progress is not None:
            on_progress(message)

    mail_page.goto(MAIL_URL, wait_until="domcontentloaded", timeout=45000)
    mail_page.get_by_role("button", name="Server V2", exact=True).click(timeout=30000)
    mail_page.get_by_role("textbox").fill(registration_line, timeout=30000)
    read_btn = mail_page.get_by_role("button", name=re.compile(r"Đọc\s+(?:Email|mail)", re.IGNORECASE))

    last_error = None
    for attempt in range(1, max_attempts + 1):
        try:
            read_btn.click(timeout=30000)
            report(f"Đọc mail Server V2 (lần {attempt}/{max_attempts}) — đang chờ thư TikTok...")
            mail_page.wait_for_timeout(wait_ms)

            result = mail_page.locator("div.rounded-xl.border.bg-green-50.border-green-200").first
            result.wait_for(state="visible", timeout=45000)
            result.locator("div.cursor-pointer").first.click(timeout=15000)

            items = result.locator("div.bg-white.rounded-lg.cursor-pointer")
            items.first.wait_for(state="visible", timeout=12000)

            tiktok_items = items.filter(has_text=re.compile(r"tiktok|verification|xác\s*(?:minh|thực)", re.IGNORECASE))
            target_item = tiktok_items.first if tiktok_items.count() > 0 else items.first
            target_item.click(timeout=15000)
            report("Đã mở thư. Đang trích xuất mã xác minh 6 số...")

            content = _extract_modal_content(mail_page)
            return extract_verification_code(content)
        except (Error, MailVerificationError) as err:
            last_error = err
            if attempt < max_attempts:
                try:
                    mail_page.keyboard.press("Escape")
                except Exception:
                    pass
                report(f"Chưa thấy mã OTP rõ ràng ở lần {attempt}, chờ thêm 8s rồi thử đọc lại...")
                mail_page.wait_for_timeout(8000)

    if isinstance(last_error, MailVerificationError):
        raise last_error
    raise MailVerificationError("Không lấy được thư xác minh TikTok từ Server V2 sau các lần thử.") from last_error


def complete_email_verification(signup_page, registration_line, on_progress=None, smart_poll=False):
    from playwright.sync_api import Error

    mail_page = None
    stage = "đọc mail Server V2 và lấy mã từ thư TikTok"
    try:
        try:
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

        stage = "điền mã vào TikTok và bấm Next"
        code_input = signup_page.get_by_placeholder(re.compile(r"enter\s+6[\s-]*digit\s+code", re.IGNORECASE))
        code_input.scroll_into_view_if_needed(timeout=30000)
        code_input.fill(code, timeout=30000)
        next_button = signup_page.get_by_role("button", name="Next", exact=True)
        next_button.scroll_into_view_if_needed(timeout=30000)
        next_button.click(timeout=30000)
        if on_progress is not None:
            on_progress("Đã đóng tab đọc mail, nhập mã 6 số trên TikTok và bấm Next.")
        return code
    except Error as error:
        raise MailVerificationError(
            f"Không hoàn tất bước {stage}. Kiểm tra trang đang mở và thử lại."
        ) from error
