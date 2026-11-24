"""Hành động 09: Tạo Username ngẫu nhiên (zusername + 8 ký tự thường 0-9/a-z, không chữ hoa) và bấm Sign up.

Nếu bước tạo Username báo lỗi sau khi đã xác minh OTP (tài khoản TikTok đã được tạo thành công):
- Vẫn tính tài khoản Thành công
- KHÔNG ghi Username bị lỗi vào file Excel (để trống Username cho bạn kiểm tra sau).
"""

from __future__ import annotations

from scripts.context import ActionContext

ACTION_NAME = "09_tao_username"


def run(ctx: ActionContext) -> ActionContext:
    """Chờ trang Create username, nhập zusername + 8 ký tự thường (0-9, a-z) và bấm Sign up."""
    if not ctx.otp_submitted:
        return ctx
    try:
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
        if chosen and ctx.username_submitted:
            ctx.emit_fields({"username": chosen})
    except Exception as err:
        # Đã qua xác minh OTP ở bước 08 nên tài khoản đã được tạo; chỉ bỏ qua username lỗi và vẫn tính Thành công.
        ctx.username = ""
        ctx.username_submitted = False
        ctx.account_created_without_username = True
        ctx.username_error = str(err)
        if ctx.step_recorder is not None:
            ctx.step_recorder.username = ""
        ctx.progress(
            f"Bước tạo Username báo lỗi ({err}) — tài khoản đã qua OTP nên vẫn tính Thành công "
            "(không ghi Username vào Excel)."
        )
    return ctx
