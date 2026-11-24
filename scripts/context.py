"""Ngữ cảnh dùng chung giữa các file hành động trong thư mục scripts/."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
import random
import time
from typing import Any, Callable

from mumu_automation import MuMuController, TIKTOK_SIGNUP_URL
from proxy_relay import LocalProxyRelay, ProxyConfig
from registration_stages import S_START


def wait_between_actions(
    min_seconds: float = 2.0,
    max_seconds: float = 5.0,
    *,
    action_done: str = "",
    next_action: str = "",
    on_progress: Callable[[str], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> float:
    """Nghỉ ngẫu nhiên từ 2–5 giây giữa 2 file hành động liên tiếp."""
    low = max(0.0, float(min_seconds))
    high = max(low, float(max_seconds))
    delay = random.uniform(low, high)
    if on_progress is not None:
        if action_done and next_action:
            on_progress(f"Xong [{action_done}]. Nghỉ ngẫu nhiên {delay:.1f}s trước khi sang [{next_action}]...")
        elif action_done:
            on_progress(f"Xong [{action_done}]. Nghỉ ngẫu nhiên {delay:.1f}s...")
        else:
            on_progress(f"Nghỉ ngẫu nhiên {delay:.1f}s trước khi sang hành động tiếp theo...")
    if delay > 0:
        sleep_fn(delay)
    return delay


@dataclass
class ActionContext:
    """Trạng thái truyền qua từng file hành động (01 -> 10)."""

    controller: MuMuController
    template_index: str = "0"
    email: str = ""
    password: str = ""
    registration_line: str = ""
    raw_reg_line: str = ""

    # Proxy tĩnh & Local Proxy Relay (hoặc Proxy xoay qua Xoay.exe)
    proxy: ProxyConfig | None = None
    proxy_relay: LocalProxyRelay | None = None
    verify_proxy_ip: bool = True
    xoay_controller: Any = None
    xoay_key: str = ""
    xoay_network: str = "FPT"
    xoay_ttl_seconds: int = 600
    xoay_label: str = ""

    # Cấu hình thời gian & tùy chọn
    url: str = TIKTOK_SIGNUP_URL
    boot_timeout: int = 120
    incognito: bool = True
    wait_before_navigate: float = 10.0
    birthday_timeout: float = 45.0
    email_timeout: float = 45.0
    password_timeout: float = 35.0
    submit_password: bool = True
    otp_wait_seconds: float = 30.0
    otp_tolerance_seconds: int = 600
    otp_screen_timeout: float = 120.0
    fail_on_captcha: bool = False
    username_timeout: float = 45.0
    delete_vm_after: bool = True
    randomize_device: bool = True
    action_delay_range: tuple[float, float] = (2.0, 5.0)

    # Dữ liệu sinh ra trong quá trình chạy
    vm_index: str = ""
    vm_name: str = ""
    serial: str = ""
    device_spec: dict[str, str] = field(default_factory=dict)
    chrome_package: str = ""
    exit_ip: str = ""
    proxy_label: str = ""
    birthday: date | None = None
    email_submitted: bool = False
    password_filled: bool = False
    password_submitted: bool = False
    otp_code: str = ""
    otp_submitted: bool = False
    username: str = ""
    username_submitted: bool = False
    account_created_without_username: bool = False
    username_error: str = ""
    vm_deleted: bool = False
    last_stage: str = S_START

    # Ghi nhật ký & callback
    step_recorder: Any = None
    on_progress: Callable[[str], None] | None = None
    on_stage: Callable[[str, str], None] | None = None
    on_field_update: Callable[[dict[str, Any]], None] | None = None
    reg_file_path: Path | None = None
    failed_log_path: Path | None = None
    registered_log_path: Path | None = None

    def progress(self, message: str) -> None:
        if self.on_progress is not None:
            self.on_progress(message)

    def emit_stage(self, stage_key: str, detail: str = "") -> None:
        self.last_stage = stage_key
        if self.step_recorder is not None:
            self.step_recorder.set_stage(stage_key, detail)
        if self.on_stage is not None:
            self.on_stage(stage_key, detail)

    def emit_fields(self, fields: dict[str, Any]) -> None:
        if self.step_recorder is not None:
            self.step_recorder.update_fields(fields)
        if self.on_field_update is not None:
            self.on_field_update(fields)
