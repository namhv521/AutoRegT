"""Hành động 05: Chuyển sang tab Email, nhập email từ reg.txt, bấm ô tròn màu trắng và bấm Next."""

from __future__ import annotations

from registration_stages import S_CREDENTIALS
from scripts.context import ActionContext

ACTION_NAME = "05_nhap_email"


def run(ctx: ActionContext) -> ActionContext:
    """Nhập email, tick ô tròn màu trắng (kiểm tra chuyển đỏ) và bấm Next."""
    if not ctx.email:
        return ctx
    ctx.emit_stage(S_CREDENTIALS, f"Đang chuyển tab Email, nhập {ctx.email}, tick ô tròn & bấm Next")
    ctx.email_submitted = bool(
        ctx.controller.complete_chrome_email_page(
            ctx.serial,
            ctx.email,
            timeout=ctx.email_timeout,
            on_progress=ctx.on_progress,
        )
    )
    return ctx
