"""Hành động 08: Nhập mã OTP vào ô xác minh TikTok và bấm nút màu đỏ xác nhận."""

from __future__ import annotations

from scripts.context import ActionContext

ACTION_NAME = "08_nhap_ma_otp"


def run(ctx: ActionContext) -> ActionContext:
    """Nhập mã OTP 5–6 chữ số đã lấy được vào TikTok và bấm nút đỏ."""
    if not ctx.otp_code:
        return ctx
    ctx.otp_submitted = bool(
        ctx.controller.complete_chrome_otp_page(
            ctx.serial,
            ctx.otp_code,
            on_progress=ctx.on_progress,
            on_stage=ctx.emit_stage,
        )
    )
    return ctx
