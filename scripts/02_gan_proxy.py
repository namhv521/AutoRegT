"""Hành động 02: Lấy/xoay proxy (nếu dùng Xoay.exe) và gắn proxy vào máy ảo MuMuPlayer qua Local Proxy Relay + adb reverse."""

from __future__ import annotations

from proxy_relay import LocalProxyRelay
from scripts.context import ActionContext

ACTION_NAME = "02_gan_proxy"


def run(ctx: ActionContext) -> ActionContext:
    """Lấy proxy mới từ Xoay.exe (nếu bật chế độ Xoay.exe) hoặc dùng proxy tĩnh, gắn vào máy ảo và xác nhận IP thoát thật."""
    if ctx.xoay_controller is not None and ctx.proxy is None:
        xoay_res = ctx.xoay_controller.rotate_proxy(
            ctx.xoay_key,
            network=ctx.xoay_network,
            province_index=0,
            ttl_seconds=ctx.xoay_ttl_seconds,
            on_progress=ctx.on_progress,
        )
        ctx.proxy = xoay_res.proxy
        ctx.xoay_label = xoay_res.display_label

    if ctx.proxy is not None:
        relay = ctx.proxy_relay
        if relay is None:
            relay = LocalProxyRelay(ctx.proxy, listen_port=0, always_relay=True)
            relay.start()
            ctx.proxy_relay = relay
        else:
            relay.set_upstream(ctx.proxy)
            if relay.port is None:
                relay.start()

        assert relay.port is not None
        exit_ip = ctx.controller.attach_local_relay_proxy(
            ctx.serial,
            relay.port,
            ctx.proxy,
            verify_ip=ctx.verify_proxy_ip,
            on_progress=ctx.on_progress,
        )
        ctx.exit_ip = exit_ip
        ip_part = f" | IP: {exit_ip}" if exit_ip else ""
        if ctx.xoay_label:
            ctx.proxy_label = f"Xoay.exe ({ctx.xoay_network}){ip_part} (MuMu #{ctx.vm_index})"
        else:
            ctx.proxy_label = f"{ctx.proxy.display_label}{ip_part} (MuMu #{ctx.vm_index})"
    else:
        try:
            detected = ctx.controller.detect_vm_proxy_label(ctx.vm_index, ctx.vm_name, ctx.serial)
            ctx.proxy_label = detected if isinstance(detected, str) and detected else f"MuMu #{ctx.vm_index}"
        except Exception:
            ctx.proxy_label = f"MuMu #{ctx.vm_index} ({ctx.vm_name})"

    ctx.emit_fields({"proxy": ctx.proxy_label})
    return ctx
