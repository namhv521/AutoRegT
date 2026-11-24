"""Hành động 02: Gắn proxy tĩnh vào máy ảo MuMuPlayer qua Local Proxy Relay + adb reverse."""

from __future__ import annotations

from proxy_relay import LocalProxyRelay
from scripts.context import ActionContext

ACTION_NAME = "02_gan_proxy"


def run(ctx: ActionContext) -> ActionContext:
    """Chuyển upstream proxy tĩnh, gắn vào máy ảo và xác nhận IP thoát thật."""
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
        ctx.proxy_label = f"{ctx.proxy.display_label}{ip_part} (MuMu #{ctx.vm_index})"
    else:
        try:
            detected = ctx.controller.detect_vm_proxy_label(ctx.vm_index, ctx.vm_name, ctx.serial)
            ctx.proxy_label = detected if isinstance(detected, str) and detected else f"MuMu #{ctx.vm_index}"
        except Exception:
            ctx.proxy_label = f"MuMu #{ctx.vm_index} ({ctx.vm_name})"

    ctx.emit_fields({"proxy": ctx.proxy_label})
    return ctx
