"""Hành động 04: Random trước ngày sinh (Tháng 1–12, Ngày 1–28, Năm 1990–2005) và kéo chọn trên TikTok."""

from __future__ import annotations

from datetime import date

from registration_stages import S_BIRTHDAY
from scripts.context import ActionContext

ACTION_NAME = "04_chon_ngay_sinh"


def run(ctx: ActionContext) -> ActionContext:
    """Chọn tháng -> nghỉ 2–5s -> chọn ngày -> nghỉ 2–5s -> chọn năm -> bấm Next."""
    ctx.emit_stage(S_BIRTHDAY, "Đang chọn ngày sinh ngẫu nhiên (Tháng 1–12, Ngày 1–28, Năm 1990–2005) và bấm Next")
    chosen = ctx.controller.complete_chrome_birthday_page(
        ctx.serial,
        birthday=ctx.birthday,
        timeout=ctx.birthday_timeout,
        on_progress=ctx.on_progress,
    )
    ctx.birthday = chosen
    if isinstance(chosen, date):
        ctx.emit_fields(
            {
                "birthday": f"{chosen:%d/%m/%Y}",
                "note": f"Đã chọn ngày sinh {chosen:%d/%m/%Y}",
            }
        )
    return ctx
