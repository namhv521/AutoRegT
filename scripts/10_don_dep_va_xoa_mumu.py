"""Hành động 10: Tắt hết app, xóa toàn bộ cache/cookie Chrome, tắt và xóa sạch máy ảo tạm (giữ nguyên Template VM)."""

from __future__ import annotations

from scripts.context import ActionContext

ACTION_NAME = "10_don_dep_va_xoa_mumu"


def run(ctx: ActionContext) -> ActionContext:
    """Dọn dẹp Chrome và tắt/xóa máy ảo tạm. Tuyệt đối không xóa máy ảo mẫu (Template VM)."""
    if not ctx.vm_index:
        return ctx

    tpl_idx = str(ctx.template_index).strip()
    is_temp_clone = bool(ctx.delete_vm_after and ctx.vm_index != tpl_idx)

    if ctx.serial and ctx.chrome_package:
        try:
            ctx.controller.close_all_apps_and_clear_chrome(
                ctx.serial,
                ctx.chrome_package,
                on_progress=ctx.on_progress,
            )
        except Exception:
            pass

    if is_temp_clone:
        ctx.controller.shutdown_and_delete_vm(ctx.vm_index, on_progress=ctx.on_progress)
        ctx.vm_deleted = True
    else:
        ctx.controller.shutdown_vm(ctx.vm_index, on_progress=ctx.on_progress)
    return ctx
