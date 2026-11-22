"""Select a random birthday and complete TikTok email registration in Chrome."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
import random
import re
import string
import time
from urllib.parse import urlsplit

from registration_stages import (
    S_BIRTHDAY,
    S_CREDENTIALS,
    S_CREDENTIALS_DONE,
    S_SEND_CODE,
    S_SEND_CODE_CLICKED,
    S_USERNAME,
)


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
    """Create a TikTok username as ``zusername`` plus eight lowercase alphanumeric characters."""
    del email
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
    return f"zusername{suffix}"


def wait_between_form_actions(page) -> int:
    """Pause for a random 2–5 seconds after a signup form action."""
    seconds = random.randint(2, 5)
    page.wait_for_timeout(seconds * 1000)
    return seconds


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
                    'div[class*="DivTextContainer"] span',
                    'div[class*="error" i]',
                    'span[class*="error" i]',
                    'p[class*="error" i]'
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

    try:
        current_url = (page.url or "").lower()
        if "/login/download-app" in current_url:
            return "TikTok yêu cầu tiếp tục trên ứng dụng (QR download-app — nghi ngờ bảo mật/IP/fingerprint)."
    except Exception:
        pass

    if not isinstance(error_text, str) or not error_text:
        return None
    lower = error_text.lower()
    if any(k in lower for k in ("login expired", "session expired", "phiên đăng nhập", "đăng nhập đã hết hạn")):
        return "TikTok báo Login expired (phiên đăng ký hết hạn hoặc IP bị hạn chế — thử gắn Proxy sạch)."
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
        wait_between_form_actions(page)
    return birthday


def connect_profile(playwright, profile, timeout=30, on_progress=None, cdp_url=None):
    deadline = time.monotonic() + timeout
    last_error = None
    from playwright.sync_api import Error

    if on_progress is not None:
        on_progress("Đang chờ Chrome khởi động và bật kết nối tự động...")

    while time.monotonic() < deadline:
        try:
            if cdp_url:
                endpoint = cdp_url
            else:
                lines = (Path(profile) / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()
                port = int(lines[0])
                if not 1 <= port <= 65535 or not lines[1].startswith("/devtools/browser/"):
                    raise ValueError("Invalid Chrome debugging endpoint")
                endpoint = f"ws://127.0.0.1:{port}{lines[1]}"
            remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
            return playwright.chromium.connect_over_cdp(endpoint, timeout=remaining_ms)
        except (OSError, ValueError, IndexError, Error) as error:
            last_error = error
            time.sleep(0.2)
    raise ChromeConnectionError(
        f"Không kết nối được Chrome trong {timeout:g} giây. Đóng cửa sổ Chrome của profile này "
        "rồi thử lại; nếu vẫn lỗi, kiểm tra ShardBrowser/GPMLogin đã được khởi chạy."
    ) from last_error


def signup_page(browser, on_progress=None):
    for context in browser.contexts:
        for page in reversed(context.pages):
            url = urlsplit(page.url)
            if url.hostname in ("www.tiktok.com", "tiktok.com") and url.path.startswith("/signup"):
                return page
    existing_pages = [page for context in browser.contexts for page in context.pages]
    page = existing_pages[0] if existing_pages else browser.contexts[0].new_page()
    page.bring_to_front()
    if on_progress is not None:
        on_progress("Đã mở Chrome. Đang chờ 2 giây trước khi vào trang đăng ký TikTok...")
    page.wait_for_timeout(2000)
    page.goto(SIGNUP_URL, wait_until="domcontentloaded", timeout=45000)
    return page


def fill_registration_fields(page, email, password):
    fill_registration_email(page, email)
    password_input = page.locator('input[type="password"]')
    password_input.scroll_into_view_if_needed(timeout=30000)
    password_input.fill(password + "@123", timeout=30000)
    password_input.press("Tab")


def fill_registration_email(page, email):
    email_input = page.locator('input[name="email"]')
    email_input.scroll_into_view_if_needed(timeout=30000)
    email_input.fill(email, timeout=30000)
    wait_between_form_actions(page)

def wait_for_send_code_button(page, button, timeout=30):
    """Wait until TikTok validates the credentials and enables Send code."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if button.is_enabled():
            return
        blocking = detect_blocking_form_error(page)
        if blocking:
            raise SendCodeError(blocking)
        page.wait_for_timeout(500)
    raise SendCodeError(
        "Nút Send code chưa sẵn sàng sau khi nhập mật khẩu. "
        "Kiểm tra email, mật khẩu, CAPTCHA hoặc giới hạn TikTok."
    )

def send_code_and_check_countdown(page, on_progress=None, timeout=90):
    from playwright.sync_api import Error

    def report(message):
        if on_progress is not None:
            on_progress(message)

    button = page.locator('button[data-e2e="send-code-button"]')
    try:
        button.scroll_into_view_if_needed(timeout=15000)
        wait_for_send_code_button(page, button)
        button.click(timeout=15000)
        wait_between_form_actions(page)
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


def send_code_fast(page, on_progress=None, timeout=60, verification_timeout=120, on_stage=None):
    """Send the email code, retry once if its timer has not started, then proceed on a ticking timer."""
    from playwright.sync_api import Error

    def report(message):
        if on_progress is not None:
            on_progress(message)

    def stage(key):
        if on_stage is not None:
            on_stage(key)

    button = page.locator('button[data-e2e="send-code-button"]')
    try:
        stage(S_SEND_CODE)
        button.scroll_into_view_if_needed(timeout=15000)
        report("Đã nhập mật khẩu. Chờ TikTok xác thực trước khi bấm Send code...")
        wait_for_send_code_button(page, button)
        button.click(timeout=15000)
        stage(S_SEND_CODE_CLICKED)
        report("Đã bấm Send code. Chờ 2 giây trước khi kiểm tra đồng hồ đếm ngược...")
        page.wait_for_timeout(2000)
        deadline = time.monotonic() + timeout
        observed = []
        retried = False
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
            elif not observed and not retried and button.is_enabled():
                retried = True
                report("Chưa thấy đồng hồ Send code chạy. Bấm lại nút Send code một lần...")
                button.click(timeout=15000)
                wait_between_form_actions(page)
                continue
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


USERNAME_INPUT_SELECTORS = (
    'input[name="username"]',
    'input[name="new-username"]',
    'input[placeholder*="Username" i]',
    'input[placeholder*="Tên người dùng" i]',
    'input[placeholder*="TikTok ID" i]',
    'input[placeholder*="ID TikTok" i]',
    'input[aria-label*="Username" i]',
    'input[aria-label*="Tên người dùng" i]',
    'input[data-e2e*="username" i]',
)

USERNAME_FALLBACK_SELECTORS = (
    'form input[type="text"]:not([name="q"])',
    'input[type="text"]:not([name="q"])',
    'form input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]):not([type="password"]):not([type="search"]):not([name="q"])',
)


def _has_visible_locator(page, selector: str) -> bool:
    try:
        loc = page.locator(selector)
        return loc.count() > 0 and loc.first.is_visible()
    except Exception:
        return False


def _find_username_input(page):
    """Locate the visible Create username input box in the center of the TikTok page."""
    selectors = list(USERNAME_INPUT_SELECTORS)
    try:
        url = (page.url or "").lower()
        path = urlsplit(url).path
        on_create_username = "create-username" in url
        on_signup_without_credentials = (
            path.startswith("/signup")
            and not _has_visible_locator(page, 'input[type="password"]')
            and not _has_visible_locator(page, 'input[name="email"]')
        )
        if on_create_username or on_signup_without_credentials:
            selectors.extend(USERNAME_FALLBACK_SELECTORS)
    except Exception:
        pass

    for sel in selectors:
        try:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                return loc.first
        except Exception:
            continue
    return None


def _click_viewport_center(page) -> tuple[int, int]:
    """Click the exact center of the Chrome viewport to focus the active signup view."""
    width, height = 1280, 720
    try:
        size = page.evaluate("() => ({ width: window.innerWidth, height: window.innerHeight })")
        if isinstance(size, dict) and size.get("width") and size.get("height"):
            width = int(size["width"])
            height = int(size["height"])
    except Exception:
        try:
            vp = getattr(page, "viewport_size", None)
            if isinstance(vp, dict) and vp.get("width") and vp.get("height"):
                width = int(vp["width"])
                height = int(vp["height"])
        except Exception:
            pass
    cx, cy = max(1, width // 2), max(1, height // 2)
    page.mouse.click(cx, cy)
    return cx, cy


def _try_fill_username_and_signup(page, on_progress=None, enable_timeout=12) -> str | None:
    """Click the blank Username box in the center of the screen, wait 2–5s, fill zusername, and Sign up."""
    def report(message):
        if on_progress is not None:
            on_progress(message)

    username_input = _find_username_input(page)
    if username_input is None:
        return None

    candidate = generate_candidate_username()
    report("Đã thấy ô trống nhập Username ở giữa màn hình. Đang click vào ô trống...")
    try:
        username_input.scroll_into_view_if_needed(timeout=5000)
    except Exception:
        pass
    username_input.click(timeout=10000)

    seconds = wait_between_form_actions(page)
    report(f"Đã click vào ô nhập Username và chờ {seconds}s. Đang nhập tự động ({candidate})...")

    username_input.fill(candidate, timeout=10000)
    try:
        current_val = username_input.input_value(timeout=2000)
        if isinstance(current_val, str) and current_val.strip() != candidate:
            username_input.click(timeout=5000)
            page.keyboard.press("Control+A")
            page.keyboard.type(candidate, delay=40)
    except Exception:
        pass

    report("Đã nhập Username. Đang chờ TikTok kiểm tra và bật nút Sign up...")
    seconds = wait_between_form_actions(page)
    report(f"Đã chờ {seconds}s. Đang tìm nút Sign up/Đăng ký...")

    submit_selectors = (
        'button[type="submit"]:has-text("Sign up")',
        'button[type="submit"]:has-text("Đăng ký")',
        'button[type="submit"]',
        'button:has-text("Sign up")',
        'button:has-text("Đăng ký")',
    )
    enable_deadline = time.monotonic() + enable_timeout
    while True:
        blocking = detect_blocking_form_error(page)
        if blocking and "login expired" in blocking.lower():
            report(f"{blocking} Đang thử bấm Skip...")
            if _try_click_skip_username(page):
                page.wait_for_timeout(2000)
                if _left_signup_page(page):
                    return ""
            raise SignupCompletionError(blocking)

        for sel in submit_selectors:
            try:
                btn = page.locator(sel)
                if btn.count() > 0 and btn.first.is_visible() and btn.first.is_enabled():
                    btn.first.click(timeout=10000)
                    report("Đã bấm Sign up/Đăng ký. Đang chờ TikTok xử lý...")
                    seconds = wait_between_form_actions(page)
                    report(f"Đã chờ {seconds}s sau Sign up/Đăng ký.")
                    return f"@{candidate}"
            except Exception:
                continue
        if time.monotonic() >= enable_deadline:
            break
        page.wait_for_timeout(400)

    report("Đã nhập Username nhưng nút Sign up/Đăng ký chưa sẵn sàng (có thể username trùng hoặc cần kiểm tra).")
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
    return _find_username_input(page) is not None


def _is_on_create_username_page(page) -> bool:
    """Return True while the browser is still on TikTok's Create username step."""
    try:
        path = urlsplit(page.url or "").path.lower()
        if "create-username" in path:
            return True
    except Exception:
        pass
    return _is_username_step_visible(page)


def complete_username_and_verify(page, email: str, on_progress=None, timeout=300, verification_timeout=120) -> tuple[str, bool]:
    """Automatically create a username, submit signup, verify login, and browse the feed."""
    def report(message):
        if on_progress is not None:
            on_progress(message)

    report("Đang kiểm tra bước tạo Username / xác nhận tài khoản sau khi bấm Next...")
    deadline = time.monotonic() + timeout
    username_submitted = False
    submitted_username = ""
    username_attempts = 0

    while time.monotonic() < deadline:
        if wait_if_verification_modal(page, on_progress=report, timeout=verification_timeout):
            deadline = max(deadline, time.monotonic() + 25)

        dismiss_cookie_banner(page)

        on_username_page = _is_on_create_username_page(page)
        left_signup = _left_signup_page(page)

        if not username_submitted:
            generated = _try_fill_username_and_signup(page, on_progress=report)
            if generated:
                username_submitted = True
                submitted_username = generated
                report(f"Đã tự điền username {generated} và bấm Sign up/Đăng ký...")
                deadline = max(deadline, time.monotonic() + 25)
                page.wait_for_timeout(1500)
                continue
            if on_username_page:
                username_attempts += 1
                if username_attempts >= 3:
                    report("Không bật được nút Sign up sau 3 lần thử Username — đang thử bấm Skip...")
                    if _try_click_skip_username(page):
                        username_submitted = True
                        deadline = max(deadline, time.monotonic() + 20)
                        page.wait_for_timeout(2000)
                        continue
                    raise SignupCompletionError(
                        "Không hoàn tất được bước Create username sau 3 lần thử (nút Sign up không bật)."
                    )
                page.wait_for_timeout(700)
                continue
            if left_signup:
                report("Đã xác nhận phiên đăng nhập TikTok! Đang lấy @username...")
                page.wait_for_timeout(1500)
                extracted = extract_logged_in_username(page) or submitted_username
                browse_tiktok_feed(page, on_progress=report)
                return extracted, True
        else:
            blocking = detect_blocking_form_error(page)
            if blocking:
                raise SignupCompletionError(blocking)
            if left_signup or has_authenticated_session(page):
                report("Đã xác nhận phiên đăng nhập TikTok! Đang lấy @username...")
                page.wait_for_timeout(1500)
                extracted = extract_logged_in_username(page) or submitted_username
                browse_tiktok_feed(page, on_progress=report)
                return extracted, True

        page.wait_for_timeout(700)

    if _left_signup_page(page) or (username_submitted and has_authenticated_session(page)):
        extracted = extract_logged_in_username(page) or submitted_username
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


def fill_profile_birthday(
    profile,
    email=None,
    password=None,
    on_progress=None,
    registration_line=None,
    complete_username: bool = False,
    cdp_url=None,
):
    # Import here so the UI can explain a missing dependency without failing at startup.
    from playwright.sync_api import sync_playwright

    def report(message):
        if on_progress is not None:
            on_progress(message)

    with sync_playwright() as playwright:
        browser = connect_profile(playwright, profile, on_progress=report, cdp_url=cdp_url)
        page = signup_page(browser, on_progress=report)
        page.bring_to_front()
        report("Đã kết nối Chrome. Đang chọn ngày sinh...")
        birthday = select_birthday(page)
        if email is not None and password is None:
            report("Đang điền email đã chọn vào TikTok...")
            fill_registration_email(page, email)
        elif email is not None and password is not None:
            report("Đang điền email và mật khẩu từ reg.txt...")
            fill_registration_fields(page, email, password)
            send_code_fast(page, on_progress=report)
            if registration_line is not None:
                from mail_automation import complete_email_verification
                complete_email_verification(page, registration_line, on_progress)
                if complete_username:
                    complete_username_and_verify(page, email, on_progress=report)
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
    on_stage=None,
    cdp_url=None,
) -> RegistrationOutcome:
    """Execute the complete end-to-end TikTok signup workflow for one account.

    ``on_stage(key)`` is called synchronously each time a new stage starts (see
    ``registration_stages``) so callers can log progress before the step runs.
    """
    from playwright.sync_api import sync_playwright
    from mail_automation import complete_email_verification

    def report(message):
        if on_progress is not None:
            on_progress(message)

    def stage(key):
        if on_stage is not None:
            on_stage(key)

    with sync_playwright() as playwright:
        browser = connect_profile(playwright, profile, on_progress=report, cdp_url=cdp_url)
        try:
            page = signup_page(browser, on_progress=report)
            page.bring_to_front()
            dismiss_cookie_banner(page)

            report("Đã kết nối Chrome. Đang chọn ngày sinh...")
            stage(S_BIRTHDAY)
            birthday = select_birthday(page)

            report("Đang điền email và mật khẩu (@123)...")
            stage(S_CREDENTIALS)
            fill_registration_fields(page, email, password)
            # Emitted before Send code so the caller can persist the account row first.
            stage(S_CREDENTIALS_DONE)

            if fast_mode:
                send_code_fast(
                    page, on_progress=report, verification_timeout=verification_timeout, on_stage=on_stage
                )
            else:
                stage(S_SEND_CODE)
                send_code_and_check_countdown(page, on_progress=report)
                stage(S_SEND_CODE_CLICKED)

            complete_email_verification(
                page, registration_line, on_progress=report, smart_poll=fast_mode, on_stage=on_stage
            )
            stage(S_USERNAME)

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
