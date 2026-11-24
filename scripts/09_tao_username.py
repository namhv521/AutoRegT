"""Hành động 09: Tạo Username ngẫu nhiên (zusername + 8 ký tự thường 0-9/a-z, không chữ hoa) và bấm Sign up."""

from __future__ import annotations

from scripts.context import ActionContext

ACTION_NAME = "09_tao_username"


def run(ctx: ActionContext) -> ActionContext:
    """Chờ trang Create username, nhập zusername + 8 ký tự thường (0-9, a-z) và bấm Sign up."""
    if not ctx.otp_submitted:
        return ctx
    chosen, submitted = ctx.controller.complete_chrome_username_page(
        ctx.serial,
        username=ctx.username or None,
        timeout=ctx.username_timeout,
        on_progress=ctx.on_progress,
        on_stage=ctx.emit_stage,
        on_field_update=ctx.emit_fields,
    )
    ctx.username = chosen
    ctx.username_submitted = bool(submitted)
    if chosen:
        ctx.emit_fields({"username": chosen})
    return ctx
