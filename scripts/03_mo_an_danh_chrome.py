"""Hành động 03: Mở Chrome chế độ ẩn danh (Incognito), chờ 10s rồi truy cập tiktok.com/signup."""

from __future__ import annotations

from registration_stages import S_CHROME
from scripts.context import ActionContext

ACTION_NAME = "03_mo_an_danh_chrome"


def run(ctx: ActionContext) -> ActionContext:
    """Mở Chrome ẩn danh trên MuMuPlayer, chờ 10 giây rồi điều hướng tới TikTok Sign up."""
    ctx.emit_stage(S_CHROME, f"Đang mở Chrome ẩn danh và truy cập {ctx.url}")
    if ctx.incognito:
        chrome_pkg = ctx.controller.open_chrome_incognito_url(
            ctx.serial,
            url=ctx.url,
            wait_before_navigate=ctx.wait_before_navigate,
            on_progress=ctx.on_progress,
        )
    else:
        chrome_pkg = ctx.controller.open_chrome_url(
            ctx.serial,
            url=ctx.url,
            incognito=False,
            on_progress=ctx.on_progress,
        )
    ctx.chrome_package = chrome_pkg
    return ctx
