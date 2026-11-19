"""Select a random birthday and complete TikTok email registration in Chrome."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
import random
import re
import string
import time
from urllib.parse import urlsplit


SIGNUP_URL = "https://www.tiktok.com/signup/phone-or-email/email"

VERIFICATION_SELECTORS = (
    "#captcha-verify-image",
    ".captcha_verify_container",
    '[id^="captcha-verify"]',
    ".secsdk-captcha-drag-icon",
)


class ChromeConnectionError(RuntimeError):
    """Safe connection diagnostic without page values or credentials."""


class SendCodeError(RuntimeError):
    """A safe user-facing error without page contents or credentials."""


class SignupCompletionError(RuntimeError):
    """A safe user-facing error for post-OTP / username / signup verification steps."""


@dataclass(frozen=True)
class RegistrationOutcome:
    birthday: date
    username: str = ""
    logged_in: bool = False
    note: str = ""


def random_birthday():
    month = random.randint(1, 3)
    day = random.randint(1, 20)
    year = random.randint(1990, 2005)
    return date(year, month, day)


def generate_candidate_username(email: str = "") -> str:
    """Create a TikTok username as ``username`` plus eight random alphanumeric characters."""
    del email
    suffix = "".join(random.choices(string.ascii_letters + string.digits, k=8))
    return f"username{suffix}"


def dismiss_cookie_banner(page):
    """Dismiss TikTok cookie banner if it overlaps signup controls."""
    try:
        for label in ("Decline optional cookies", "Allow all", "Từ chối cookie tùy chọn", "Cho phép tất cả"):
            btn = page.get_by_role("button", name=label, exact=False)
            if btn.count() > 0 and btn.first.is_visible():
                btn.first.click(timeout=3000)
                return True
        banner_ok = page.evaluate(
            """() => {
                const host = document.querySelector('tiktok-cookie-banner');
                if (!host || !host.shadowRoot) return false;
                const buttons = host.shadowRoot.querySelectorAll('button');
                if (buttons.length > 0) {
                    buttons[0].click();
                    return true;
                }
                return false;
            }"""
        )
        return bool(banner_ok)
    except Exception:
        return False


def is_verification_visible(page) -> bool:
    """Return True if a verification challenge modal is currently visible."""
    try:
        for selector in VERIFICATION_SELECTORS:
            loc = page.locator(selector)
            if loc.count() > 0 and loc.first.is_visible():
                return True
    except Exception:
        pass
    return False


def wait_if_verification_modal(page, on_progress=None, timeout=120) -> bool:
    """Pause timers and wait if a verification modal is visible on TikTok."""
    if not is_verification_visible(page):
        return False

    if on_progress is not None:
        on_progress(
            f"Phát hiện hộp thoại xác minh (CAPTCHA) trên Chrome — đang chờ hoàn tất (tối đa {timeout}s)..."
        )
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        pass

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_verification_visible(page):
            if on_progress is not None:
                on_progress("Đã qua bước xác minh (CAPTCHA). Đang tiếp tục quy trình...")
            page.wait_for_timeout(800)
            return True
        page.wait_for_timeout(1000)

    raise SignupCompletionError(
        f"Hộp thoại xác minh (CAPTCHA) chưa được giải sau {timeout} giây chờ."
    )


def detect_blocking_form_error(page) -> str | None:
    """Inspect visible inline error alerts on TikTok signup form."""
    try:
        error_text = page.evaluate(
            """() => {
                const selectors = [
                    '[data-e2e*="error"]',
                    'div[type="error"]',
                    'span[role="status"]',
                    'div[class*="DivTextContainer"] span'
                ];
                for (const sel of selectors) {
                    for (const el of document.querySelectorAll(sel)) {
                        if (!el.offsetParent) continue;
                        const t = (el.innerText || '').trim();
                        if (t) return t;
                    }
                }
                return '';
            }"""
        )
    except Exception:
        return None

    if not error_text:
        return None
    lower = error_text.lower()
    if any(k in lower for k in ("maximum number of attempts", "too many attempts", "try again later", "quá nhiều lần")):
        return "TikTok giới hạn số lần thử (Too many attempts / IP bị chặn tạm thời)."
    if any(k in lower for k in ("expired", "incorrect", "invalid code", "mã xác minh không", "hết hạn")):
        return "Mã xác minh 6 số bị báo sai hoặc đã hết hạn."
    if any(k in lower for k in ("already registered", "already signed up", "đã được đăng ký")):
        return "Email này đã được đăng ký tài khoản TikTok trước đó."
    return None


def select_birthday(page, birthday=None):
    birthday = birthday if birthday is not None else random_birthday()
    boxes = page.locator('[data-e2e="select-container"][role="combobox"]')
    for index, value in enumerate((birthday.month, birthday.day, birthday.year)):
        box = boxes.nth(index)
        box.click(timeout=30000)
        if index == 0:
            option = box.get_by_role("option", include_hidden=True).nth(value - 1)
        else:
            option = box.get_by_role("option", name=str(value), exact=True, include_hidden=True)
        option.click(timeout=30000)
        if option.get_attribute("aria-selected") != "true":
            raise RuntimeError(f"TikTok chưa xác nhận lựa chọn {('Month', 'Day', 'Year')[index]}.")
    return birthday


def connect_profile(playwright, profile, timeout=30, on_progress=None):
    deadline = time.monotonic() + timeout
    last_error = None
    from playwright.sync_api import Error

    if on_progress is not None:
        on_progress("Đang chờ Chrome khởi động và bật kết nối tự động...")

    while time.monotonic() < deadline:
        try:
            lines = (Path(profile) / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()
            port = int(lines[0])
            if not 1 <= port <= 65535 or not lines[1].startswith("/devtools/browser/"):
                raise ValueError("Invalid Chrome debugging endpoint")
            remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
            return playwright.chromium.connect_over_cdp(
                f"ws://127.0.0.1:{port}{lines[1]}", timeout=remaining_ms)
        except (OSError, ValueError, IndexError, Error) as error:
            last_error = error
            time.sleep(0.2)
    raise ChromeConnectionError(
        f"Không kết nối được Chrome trong {timeout:g} giây. Đóng cửa sổ Chrome của profile này "
        "rồi thử lại; nếu vẫn lỗi, kiểm tra Chrome đã được khởi chạy bằng ứng dụng."
    ) from last_error


def signup_page(browser):
    for context in browser.contexts:
        for page in reversed(context.pages):
            url = urlsplit(page.url)
            if url.hostname in ("www.tiktok.com", "tiktok.com") and url.path.startswith("/signup"):
                return page
    page = browser.contexts[0].new_page()
    page.goto(SIGNUP_URL, wait_until="domcontentloaded", timeout=45000)
    return page


def fill_registration_fields(page, email, password):
    fill_registration_email(page, email)
    password_input = page.locator('input[type="password"]')
    password_input.scroll_into_view_if_needed(timeout=30000)
    password_input.fill(password + "@123", timeout=30000)


def fill_registration_email(page, email):
    email_input = page.locator('input[name="email"]')
    email_input.scroll_into_view_if_needed(timeout=30000)
    email_input.fill(email, timeout=30000)


def send_code_and_check_countdown(page, on_progress=None, timeout=90):
    from playwright.sync_api import Error

    def report(message):
        if on_progress is not None:
            on_progress(message)

    button = page.locator('button[data-e2e="send-code-button"]')
    try:
        button.scroll_into_view_if_needed(timeout=15000)
        button.click(timeout=15000)
        report("Đã bấm Send code. Đang chờ số giây đếm ngược; kiểm tra CAPTCHA trong Chrome nếu có.")
        deadline = time.monotonic() + timeout
        observed = []
        while time.monotonic() < deadline:
            text = button.inner_text(timeout=2000)
            match = re.search(r"(?<!\d)([1-9]|[1-5]\d|60)\s*(?:s\b|seconds?\b|giây)", text, re.IGNORECASE)
            if match:
                seconds = int(match.group(1))
                if observed and seconds > observed[-1]:
                    raise SendCodeError("Đồng hồ tăng hoặc khởi động lại; chưa xác nhận đếm ngược đến 1s.")
                if not observed or seconds != observed[-1]:
                    observed.append(seconds)
                    report(f"Send code: đã quan sát {observed[0]}s → {seconds}s; đang kiểm tra đến 1s.")
                if seconds == 1 and len(observed) >= 2:
                    report(f"Đã xác nhận đồng hồ Send code giảm từ {observed[0]}s xuống 1s.")
                    return tuple(observed)
            page.wait_for_timeout(200)
    except Error as error:
        raise SendCodeError(
            "Không thao tác hoặc đọc được nút Send code. Kiểm tra nút có bật và trang có báo lỗi/CAPTCHA không."
        ) from error
    raise SendCodeError(
        "Chưa xác nhận được đồng hồ Send code giảm đến 1s trong thời gian chờ. "
        "Kiểm tra CAPTCHA hoặc lỗi trên TikTok; công cụ không tự bấm gửi lại."
    )


def send_code_fast(page, on_progress=None, timeout=60, verification_timeout=120):
    """Click Send code, pause if CAPTCHA appears, and proceed as soon as countdown ticks."""
    from playwright.sync_api import Error

    def report(message):
        if on_progress is not None:
            on_progress(message)

    button = page.locator('button[data-e2e="send-code-button"]')
    try:
        button.scroll_into_view_if_needed(timeout=15000)
        button.click(timeout=15000)
        report("Đã bấm Send code. Đang kiểm tra xác minh & đồng hồ đếm ngược...")
        deadline = time.monotonic() + timeout
        observed = []
        while time.monotonic() < deadline:
            if wait_if_verification_modal(page, on_progress=report, timeout=verification_timeout):
                deadline = max(deadline, time.monotonic() + 30)

            blocking = detect_blocking_form_error(page)
            if blocking and not observed:
                raise SendCodeError(blocking)

            text = button.inner_text(timeout=2000)
            match = re.search(r"(?<!\d)([1-9]|[1-5]\d|60)\s*(?:s\b|seconds?\b|giây)", text, re.IGNORECASE)
            if match:
                seconds = int(match.group(1))
                if not observed or seconds < observed[-1]:
                    observed.append(seconds)
                    if len(observed) >= 2:
                        report(f"Đã xác nhận TikTok gửi mã ({observed[0]}s → {seconds}s). Chuyển sang đọc mail ngay...")
                        return tuple(observed)
            page.wait_for_timeout(300)
    except SignupCompletionError as err:
        raise SendCodeError(str(err)) from err
    except Error as error:
        raise SendCodeError(
            "Không thao tác được nút Send code. Kiểm tra kết nối mạng/proxy hoặc trang TikTok."
        ) from error
    raise SendCodeError(
        "Chưa thấy đồng hồ Send code đếm ngược. Kiểm tra CAPTCHA hoặc giới hạn gửi mã trên TikTok."
    )


def has_authenticated_session(page) -> bool:
    """Check if TikTok session cookies exist in browser context."""
    try:
        cookies = page.context.cookies("https://www.tiktok.com")
        names = {c.get("name", "") for c in cookies if c.get("value")}
        return bool(names & {"sessionid", "sessionid_ss", "sid_tt"})
    except Exception:
        return False


def _left_signup_page(page) -> bool:
    try:
        parsed = urlsplit(page.url)
        return (
            parsed.hostname in ("www.tiktok.com", "tiktok.com")
            and not parsed.path.startswith("/signup")
            and not parsed.path.startswith("/login")
        )
    except Exception:
        return False


def extract_logged_in_username(page) -> str:
    """Extract the registered @username from nav link, hydration JSON, or /profile redirect."""
    try:
        nav = page.locator('a[data-e2e="nav-profile"]')
        if nav.count() > 0:
            href = nav.first.get_attribute("href") or ""
            match = re.search(r"/@([A-Za-z0-9._]+)", href)
            if match:
                return f"@{match.group(1)}"
    except Exception:
        pass

    try:
        unique_id = page.evaluate(
            """() => {
                const el = document.getElementById('__UNIVERSAL_DATA_FOR_REHYDRATION__');
                if (!el) return '';
                try {
                    const data = JSON.parse(el.textContent || '{}');
                    const scope = data['__DEFAULT_SCOPE__'] || {};
                    const appUser = ((scope['webapp.app-context'] || {}).user) || {};
                    return appUser.uniqueId || '';
                } catch (_) {
                    return '';
                }
            }"""
        )
        if unique_id:
            return f"@{unique_id.lstrip('@')}"
    except Exception:
        pass

    if has_authenticated_session(page):
        try:
            page.goto("https://www.tiktok.com/profile", wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(1500)
            match = re.search(r"/@([A-Za-z0-9._]+)", page.url or "")
            if match:
                return f"@{match.group(1)}"
        except Exception:
            pass
    return ""


def _try_click_skip_username(page) -> bool:
    """Click Skip / Bỏ qua on the Create username step if present."""
    selectors = (
        '[data-e2e="skip-button"]',
        'button:has-text("Skip")',
        'button:has-text("Bỏ qua")',
        'div[role="button"]:has-text("Skip")',
        'div[role="button"]:has-text("Bỏ qua")',
    )
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                loc.first.click(timeout=5000)
                return True
        except Exception:
            continue

    try:
        clicked = page.evaluate(
            """() => {
                const candidates = Array.from(document.querySelectorAll('div, button, span, a'));
                for (const el of candidates) {
                    if (!el.offsetParent) continue;
                    const txt = (el.innerText || '').trim().toLowerCase();
                    if (txt === 'skip' || txt === 'bỏ qua') {
                        el.click();
                        return true;
                    }
                }
                return false;
            }"""
        )
        return bool(clicked)
    except Exception:
        return False


def _try_fill_username_and_signup(page) -> str | None:
    """Fill a generated username and click Sign up if username input is present."""
    selectors = (
        'input[name="username"]',
        'input[placeholder*="Username" i]',
        'input[placeholder*="Tên người dùng" i]',
    )
    username_input = None
    for sel in selectors:
        loc = page.locator(sel)
        if loc.count() > 0 and loc.first.is_visible():
            username_input = loc.first
            break
    if username_input is None:
        return None

    candidate = generate_candidate_username()
    username_input.fill(candidate, timeout=10000)
    page.wait_for_timeout(1500)

    submit_selectors = (
        'button[type="submit"]:has-text("Sign up")',
        'button[type="submit"]:has-text("Đăng ký")',
        'button[type="submit"]',
        'button:has-text("Sign up")',
        'button:has-text("Đăng ký")',
    )
    for sel in submit_selectors:
        btn = page.locator(sel)
        if btn.count() > 0 and btn.first.is_visible() and btn.first.is_enabled():
            btn.first.click(timeout=10000)
            return f"@{candidate}"
    return None


def browse_tiktok_feed(page, on_progress=None) -> int:
    """Wait for the new account to load, then browse a few videos with human-paced pauses."""
    def report(message):
        if on_progress is not None:
            on_progress(message)

    report("Đã vào TikTok. Đang chờ 15 giây trước khi lướt video...")
    page.wait_for_timeout(15000)
    scroll_count = random.randint(3, 5)
    report(f"Đang lướt {scroll_count} video ngẫu nhiên...")
    for index in range(scroll_count):
        page.mouse.wheel(0, random.randint(650, 1000))
        wait_seconds = random.randint(10, 18)
        report(f"Đã lướt video {index + 1}/{scroll_count}; chờ {wait_seconds} giây...")
        page.wait_for_timeout(wait_seconds * 1000)
    return scroll_count


def _is_username_step_visible(page) -> bool:
    """Return whether TikTok is showing its editable Create username input."""
    selectors = (
        'input[name="username"]',
        'input[placeholder*="Username" i]',
        'input[placeholder*="Tên người dùng" i]',
    )
    try:
        for selector in selectors:
            field = page.locator(selector)
            if field.count() > 0 and field.first.is_visible():
                return True
    except Exception:
        pass
    return False


def complete_username_and_verify(page, email: str, on_progress=None, timeout=300, verification_timeout=120) -> tuple[str, bool]:
    """Automatically create a username, submit signup, verify login, and browse the feed."""
    def report(message):
        if on_progress is not None:
            on_progress(message)

    report("Đang kiểm tra bước tạo Username / xác nhận tài khoản sau khi bấm Next...")
    deadline = time.monotonic() + timeout
    username_submitted = False

    while time.monotonic() < deadline:
        if wait_if_verification_modal(page, on_progress=report, timeout=verification_timeout):
            deadline = max(deadline, time.monotonic() + 25)

        dismiss_cookie_banner(page)

        if has_authenticated_session(page) or _left_signup_page(page):
            report("Đã xác nhận phiên đăng nhập TikTok! Đang lấy @username...")
            page.wait_for_timeout(1500)
            extracted = extract_logged_in_username(page)
            browse_tiktok_feed(page, on_progress=report)
            return extracted, True

        if not username_submitted:
            generated = _try_fill_username_and_signup(page)
            if generated:
                username_submitted = True
                report(f"Đã tự điền username {generated} và bấm Sign up/Đăng ký...")
                deadline = max(deadline, time.monotonic() + 25)
                page.wait_for_timeout(1500)
                continue
        else:
            blocking = detect_blocking_form_error(page)
            if blocking:
                raise SignupCompletionError(blocking)

        page.wait_for_timeout(700)

    if has_authenticated_session(page) or _left_signup_page(page):
        extracted = extract_logged_in_username(page)
        browse_tiktok_feed(page, on_progress=report)
        return extracted, True

    raise SignupCompletionError(
        "Chưa xác nhận đăng ký hoàn tất sau khi tự tạo Username. Kiểm tra CAPTCHA hoặc lỗi trên TikTok."
    )


def graceful_close_browser(browser) -> None:
    """Close Chrome cleanly over CDP so cookies and storage flush to disk."""
    try:
        if browser.contexts and browser.contexts[0].pages:
            cdp = browser.contexts[0].new_cdp_session(browser.contexts[0].pages[0])
            cdp.send("Browser.close")
            return
    except Exception:
        pass
    try:
        browser.close()
    except Exception:
        pass


def fill_profile_birthday(profile, email=None, password=None, on_progress=None, registration_line=None):
    # Import here so the UI can explain a missing dependency without failing at startup.
    from playwright.sync_api import sync_playwright

    def report(message):
        if on_progress is not None:
            on_progress(message)

    with sync_playwright() as playwright:
        browser = connect_profile(playwright, profile, on_progress=report)
        page = signup_page(browser)
        page.bring_to_front()
        report("Đã kết nối Chrome. Đang chọn ngày sinh...")
        birthday = select_birthday(page)
        if email is not None and password is None:
            report("Đang điền email đã chọn vào TikTok...")
            fill_registration_email(page, email)
        elif email is not None and password is not None:
            report("Đang điền email và mật khẩu từ reg.txt...")
            fill_registration_fields(page, email, password)
            send_code_and_check_countdown(page, on_progress)
            if registration_line is not None:
                from mail_automation import complete_email_verification
                complete_email_verification(page, registration_line, on_progress)
        return birthday
    # Exiting Playwright disconnects; the separately launched Chrome stays open.


def run_complete_registration(
    profile,
    email: str,
    password: str,
    registration_line: str,
    on_progress=None,
    close_browser_on_finish: bool = True,
    fast_mode: bool = True,
    verification_timeout: int = 120,
) -> RegistrationOutcome:
    """Execute the complete end-to-end TikTok signup workflow for one account."""
    from playwright.sync_api import sync_playwright
    from mail_automation import complete_email_verification

    def report(message):
        if on_progress is not None:
            on_progress(message)

    with sync_playwright() as playwright:
        browser = connect_profile(playwright, profile, on_progress=report)
        try:
            page = signup_page(browser)
            page.bring_to_front()
            dismiss_cookie_banner(page)

            report("Đã kết nối Chrome. Đang chọn ngày sinh...")
            birthday = select_birthday(page)

            report("Đang điền email và mật khẩu (@123)...")
            fill_registration_fields(page, email, password)

            if fast_mode:
                send_code_fast(page, on_progress=report, verification_timeout=verification_timeout)
            else:
                send_code_and_check_countdown(page, on_progress=report)

            complete_email_verification(page, registration_line, on_progress=report, smart_poll=fast_mode)

            username, logged_in = complete_username_and_verify(
                page, email, on_progress=report, verification_timeout=verification_timeout
            )
            note = "Đăng ký hoàn tất, đã xác nhận đăng nhập."
            return RegistrationOutcome(
                birthday=birthday,
                username=username,
                logged_in=logged_in,
                note=note,
            )
        finally:
            if close_browser_on_finish:
                graceful_close_browser(browser)
