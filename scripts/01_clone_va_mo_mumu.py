"""Hành động 01: Clone máy ảo sạch từ Template VM (#0), random thiết bị + phần cứng (màn hình/DPI/CPU/RAM/GPU) và mở MuMuPlayer."""

from __future__ import annotations

import random

from mumu_automation import MuMuError
from registration_stages import S_CHROME, S_START
from scripts.context import ActionContext

ACTION_NAME = "01_clone_va_mo_mumu"

# Các cấu hình màn hình điện thoại dọc phổ biến (giữ bố cục mobile web TikTok chuẩn).
SCREEN_PROFILES: tuple[tuple[int, int, int], ...] = (
    (720, 1280, 320),
    (720, 1520, 300),
    (720, 1600, 320),
    (900, 1600, 320),
    (1080, 1920, 420),
    (1080, 2280, 440),
    (1080, 2340, 440),
)

CPU_CHOICES: tuple[int, ...] = (2, 3, 4)
RAM_GB_CHOICES: tuple[int, ...] = (2, 3, 4)
GPU_MODEL_CHOICES: tuple[str, ...] = (
    "Adreno (TM) 530",
    "Adreno (TM) 610",
    "Adreno (TM) 619",
    "Adreno (TM) 640",
    "Adreno (TM) 650",
    "Adreno (TM) 660",
    "Adreno (TM) 730",
    "Adreno (TM) 740",
    "Mali-G68 MC4",
    "Mali-G78 MP14",
)


def random_hardware_profile() -> dict[str, str]:
    """Random độ phân giải màn hình, DPI, CPU, RAM và GPU cho mỗi máy ảo tạm."""
    width, height, dpi = random.choice(SCREEN_PROFILES)
    cpu = random.choice(CPU_CHOICES)
    ram_gb = random.choice(RAM_GB_CHOICES)
    gpu = random.choice(GPU_MODEL_CHOICES)
    return {
        "resolution_width": str(width),
        "resolution_height": str(height),
        "resolution_dpi": str(dpi),
        "cpu": str(cpu),
        "ram_gb": f"{ram_gb}.000000",
        "ram_label": f"{ram_gb}GB",
        "gpu_model": gpu,
    }


def apply_hardware_fingerprint(ctx: ActionContext, vm_index: str) -> dict[str, str]:
    """Áp dụng cấu hình màn hình/DPI/CPU/RAM/GPU ngẫu nhiên lên máy ảo tạm trước khi khởi động."""
    hw = random_hardware_profile()
    ctx.progress(
        f"Đang random phần cứng máy ảo #{vm_index}: "
        f"{hw['resolution_width']}x{hw['resolution_height']} @ {hw['resolution_dpi']}dpi | "
        f"CPU {hw['cpu']} nhân | RAM {hw['ram_label']} | GPU {hw['gpu_model']}..."
    )
    try:
        ctx.controller._mumu(
            "setting",
            "-v",
            vm_index,
            "-k",
            "resolution_mode",
            "-val",
            "custom",
            "-k",
            "resolution_width.custom",
            "-val",
            hw["resolution_width"],
            "-k",
            "resolution_height.custom",
            "-val",
            hw["resolution_height"],
            "-k",
            "resolution_dpi.custom",
            "-val",
            hw["resolution_dpi"],
            "-k",
            "window_auto_rotate",
            "-val",
            "true",
            "-k",
            "performance_mode",
            "-val",
            "custom",
            "-k",
            "performance_cpu.custom",
            "-val",
            hw["cpu"],
            "-k",
            "performance_mem.custom",
            "-val",
            hw["ram_gb"],
            "-k",
            "gpu_mode",
            "-val",
            "custom",
            "-k",
            "gpu_model.custom",
            "-val",
            hw["gpu_model"],
            timeout=60,
        )
    except Exception:
        pass
    return hw


def run(ctx: ActionContext) -> ActionContext:
    """Clone Template VM (nếu chưa có vm_index), random thiết bị + phần cứng và khởi động Android."""
    if ctx.email:
        ctx.emit_stage(S_START, f"Bắt đầu đăng ký (Template #{ctx.template_index})")

    tpl_idx = str(ctx.template_index).strip()
    if not ctx.vm_index:
        vm_idx, spec = ctx.controller.clone_template_vm(
            tpl_idx,
            randomize_device=ctx.randomize_device,
            on_progress=ctx.on_progress,
        )
        if vm_idx == tpl_idx:
            raise MuMuError(f"Lỗi an toàn: chỉ số máy ảo clone trùng với Template #{tpl_idx}.")
        ctx.vm_index = vm_idx
        ctx.device_spec = dict(spec or {})
        if ctx.randomize_device:
            hw = apply_hardware_fingerprint(ctx, vm_idx)
            ctx.device_spec.update(hw)

    ctx.emit_stage(S_CHROME, f"Đang mở máy ảo MuMu #{ctx.vm_index}")
    serial, vm_name = ctx.controller.ensure_vm_running(
        ctx.vm_index,
        timeout=ctx.boot_timeout,
        on_progress=ctx.on_progress,
    )
    ctx.serial = serial
    ctx.vm_name = vm_name
    hw_note = ""
    if ctx.device_spec.get("resolution_width"):
        hw_note = (
            f" | {ctx.device_spec['resolution_width']}x{ctx.device_spec['resolution_height']}@"
            f"{ctx.device_spec.get('resolution_dpi', '')}dpi, {ctx.device_spec.get('cpu', '')}C/"
            f"{ctx.device_spec.get('ram_label', '')}, {ctx.device_spec.get('gpu_model', '')}"
        )
    ctx.emit_fields(
        {
            "profile_id": f"MuMu #{ctx.vm_index} ({ctx.vm_name})",
            "note": f"Đã mở máy ảo MuMu #{ctx.vm_index} ({ctx.vm_name}){hw_note}",
        }
    )
    return ctx
