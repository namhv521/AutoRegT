"""Hành động 06: Nhập mật khẩu theo quy tắc cũ (mật khẩu gốc + @123) và bấm Sign up."""

from __future__ import annotations

from registration_stages import S_CREDENTIALS, S_SEND_CODE
from scripts.context import ActionContext

ACTION_NAME = "06_nhap_mat_khau"


def run(ctx: ActionContext) -> ActionContext:
    """Điền mật khẩu (+ @123) trên trang Create password và bấm nút Sign up."""
    if not ctx.email or not ctx.password:
        return ctx
    ctx.emit_stage(S_CREDENTIALS, "Đã qua bước Email, đang nhập mật khẩu (+@123)")
    filled, submitted = ctx.controller.complete_chrome_password_page(
        ctx.serial,
        ctx.password,
        submit=ctx.submit_password,
        timeout=ctx.password_timeout,
        on_progress=ctx.on_progress,
    )
    ctx.password_filled = bool(filled)
    ctx.password_submitted = bool(submitted)
    if ctx.password_submitted:
        ctx.emit_stage(S_SEND_CODE, "Đã nhập mật khẩu (+@123) và bấm nút Sign up")
    return ctx
