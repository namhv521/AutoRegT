"""Registration stages: what the Excel tracker shows for each account as the run progresses.

Every stage has a "running" label (shown while it is in progress / last reached) and a
failure label + reuse verdict (shown if the run dies while that stage is active).
"""

from dataclasses import dataclass


REUSE_RUNNING = "Đang chạy"
REUSE_YES = "Có - dùng lại được"
REUSE_NO = "Không - bỏ email này"
REUSE_CHECK = "Cần kiểm tra thủ công"
REUSE_DONE = "Đã đăng ký xong (không cần dùng lại)"

# Stage keys, in execution order.
S_START = "start"
S_PROXY = "proxy"
S_CHROME = "chrome"
S_BIRTHDAY = "birthday"
S_CREDENTIALS = "credentials"
S_CREDENTIALS_DONE = "credentials_done"
S_SEND_CODE = "send_code"
S_SEND_CODE_CLICKED = "send_code_clicked"
S_READ_MAIL = "read_mail"
S_ENTER_CODE = "enter_code"
S_CLICK_NEXT = "click_next"
S_USERNAME = "username"
S_DONE = "done"


@dataclass(frozen=True)
class Stage:
    key: str
    running: str  # shown while this stage is active / last reached
    failed: str  # shown when the run fails during this stage
    reusable: str  # reuse verdict when it fails here


STAGES = {
    s.key: s
    for s in (
        Stage(S_START, "Bắt đầu xử lý tài khoản", "Lỗi ngay khi bắt đầu xử lý", REUSE_YES),
        Stage(S_PROXY, "Đang lấy proxy", "Không lấy được proxy", REUSE_YES),
        Stage(S_CHROME, "Đang mở Chrome / kết nối trình duyệt", "Không mở/kết nối được Chrome", REUSE_YES),
        Stage(S_BIRTHDAY, "Đang chọn ngày sinh", "Lỗi chọn ngày sinh trên TikTok", REUSE_YES),
        Stage(S_CREDENTIALS, "Đang nhập email và mật khẩu", "Lỗi nhập email/mật khẩu vào TikTok", REUSE_YES),
        Stage(
            S_CREDENTIALS_DONE,
            "Đã nhập email + mật khẩu (chuẩn bị bấm Send code)",
            "Không bấm được nút Send code",
            REUSE_YES,
        ),
        Stage(S_SEND_CODE, "Đang bấm Send code", "Không bấm được nút Send code", REUSE_YES),
        Stage(
            S_SEND_CODE_CLICKED,
            "Đã bấm Send code (chờ TikTok gửi mã)",
            "Đã bấm Send code nhưng không thấy đồng hồ đếm ngược/mã chưa gửi",
            REUSE_YES,
        ),
        Stage(S_READ_MAIL, "Đang đọc mã OTP từ mail", "Không lấy được mã OTP từ mail", REUSE_NO),
        Stage(S_ENTER_CODE, "Đang nhập mã OTP vào TikTok", "Chưa nhập được mã OTP vào TikTok", REUSE_YES),
        Stage(S_CLICK_NEXT, "Đã nhập mã OTP, đang bấm Next", "Đã nhập mã OTP nhưng chưa bấm được nút Next", REUSE_YES),
        Stage(
            S_USERNAME,
            "Đã bấm Next, đang tạo Username / Sign up",
            "Lỗi ở bước tạo Username / Sign up (email có thể đã bị dùng)",
            REUSE_CHECK,
        ),
        Stage(S_DONE, "Hoàn tất đăng ký, đã đăng nhập", "", REUSE_DONE),
    )
}


def stage_label(key: str) -> str:
    stage = STAGES.get(key) or STAGES[S_START]
    return f"⏳ {stage.running}" if key != S_DONE else f"✅ {stage.running}"


def failure_info(key: str, error_text: str = "") -> tuple[str, str]:
    """Return (stage_text, reuse_verdict) for a run that failed while *key* was active."""
    stage = STAGES.get(key) or STAGES[S_START]
    lowered = (error_text or "").lower()
    reusable = stage.reusable
    if any(k in lowered for k in ("đã được đăng ký", "already registered", "already signed up")):
        reusable = REUSE_NO
    return f"❌ {stage.failed}", reusable
