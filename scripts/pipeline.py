"""Bộ điều phối chạy tuần tự từng file hành động trong thư mục scripts/ (nghỉ ngẫu nhiên 2–5s giữa mỗi hành động)."""

from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
import time
from typing import Callable

from mumu_automation import (
    MuMuController,
    MuMuError,
    Option1AccountResult,
    Option1BatchReport,
    TIKTOK_SIGNUP_URL,
    _MuMuStepTracker,
)
from profile_manager import (
    append_line_atomic,
    append_unique_line_atomic,
    read_all_registrations,
    remove_first_registration_line,
    strip_leading_row_number,
)
from proxy_relay import LocalProxyRelay, ProxyConfig, parse_proxies_text
from registration_stages import S_DONE
from scripts.context import ActionContext, wait_between_actions
from xoay_exe_controller import (
    DEFAULT_XOAY_EXE_PATH,
    DEFAULT_XOAY_NETWORK,
    DEFAULT_XOAY_TTL_SECONDS,
    XoayExeController,
    XoayExeError,
)

# Thứ tự chạy chuẩn từ bước 01 đến bước 09 (bước 10 luôn chạy để dọn dẹp & xóa VM tạm).
MAIN_ACTION_MODULES: tuple[str, ...] = (
    "01_clone_va_mo_mumu",
    "02_gan_proxy",
    "03_mo_an_danh_chrome",
    "04_chon_ngay_sinh",
    "05_nhap_email",
    "06_nhap_mat_khau",
    "07_doc_ma_otp",
    "08_nhap_ma_otp",
    "09_tao_username",
)
CLEANUP_ACTION_MODULE = "10_don_dep_va_xoa_mumu"
ACTION_MODULES: tuple[str, ...] = (*MAIN_ACTION_MODULES, CLEANUP_ACTION_MODULE)


def _load_action(module_name: str):
    return importlib.import_module(f"scripts.{module_name}")


def run_account_pipeline(
    ctx: ActionContext,
    *,
    action_modules: tuple[str, ...] = MAIN_ACTION_MODULES,
    cleanup_module: str = CLEANUP_ACTION_MODULE,
    tracker=None,
    log_path: Path | None = None,
    on_tracker_updated: Callable[[], None] | None = None,
    on_reg_updated: Callable[[], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> ActionContext:
    """Chạy tuần tự từng file hành động cho 1 tài khoản, tự nghỉ ngẫu nhiên 2–5s sau mỗi file."""
    clean_line = strip_leading_row_number(ctx.registration_line or "")
    if clean_line and not ctx.registration_line:
        ctx.registration_line = clean_line
    full_reg_line = (ctx.raw_reg_line or ctx.registration_line or "").strip()
    tiktok_password = (ctx.password + "@123") if ctx.password else ""

    if ctx.step_recorder is None and (tracker is not None or log_path is not None):
        ctx.step_recorder = _MuMuStepTracker(
            email=ctx.email,
            tiktok_password=tiktok_password,
            reg_line=full_reg_line,
            profile_id=f"Template #{ctx.template_index}",
            tracker=tracker,
            log_path=log_path,
            on_tracker_updated=on_tracker_updated,
        )

    min_delay, max_delay = ctx.action_delay_range
    cleanup_done = False
    preserve_reg_line = False

    try:
        total_steps = len(action_modules)
        for idx, mod_name in enumerate(action_modules):
            mod = _load_action(mod_name)
            action_label = getattr(mod, "ACTION_NAME", mod_name)
            ctx.progress(f"▶ Chạy hành động [{action_label}]...")
            mod.run(ctx)

            # Sau mỗi file hành động, nghỉ ngẫu nhiên 2–5s trước khi sang file tiếp theo.
            next_name = action_modules[idx + 1] if (idx + 1) < total_steps else cleanup_module
            if min_delay > 0 or max_delay > 0:
                wait_between_actions(
                    min_delay,
                    max_delay,
                    action_done=action_label,
                    next_action=next_name,
                    on_progress=ctx.on_progress,
                    sleep_fn=sleep_fn,
                )

        # Chạy bước 10: dọn dẹp Chrome và tắt/xóa máy ảo tạm.
        if cleanup_module:
            cleanup_mod = _load_action(cleanup_module)
            cleanup_label = getattr(cleanup_mod, "ACTION_NAME", cleanup_module)
            ctx.progress(f"▶ Chạy hành động [{cleanup_label}]...")
            cleanup_mod.run(ctx)
            cleanup_done = True

        if ctx.username_submitted or ctx.account_created_without_username:
            ctx.last_stage = S_DONE
            if ctx.username_submitted:
                done_note = f"Hoàn tất đăng ký trên MuMu #{ctx.vm_index} | OTP: {ctx.otp_code} | Username: @{ctx.username}"
                clear_u = False
                reg_username = ctx.username
            else:
                err_suffix = f" ({ctx.username_error})" if ctx.username_error else ""
                done_note = (
                    f"Hoàn tất đăng ký trên MuMu #{ctx.vm_index} | OTP: {ctx.otp_code} | "
                    f"Lỗi bước tạo Username{err_suffix} — không ghi Username vào Excel"
                )
                clear_u = True
                reg_username = ""
            if ctx.vm_deleted:
                done_note += " | Đã xóa máy ảo tạm"
            if ctx.step_recorder is not None:
                ctx.step_recorder.finish_success(done_note, clear_username=clear_u)
            if ctx.registered_log_path is not None and ctx.email:
                bday_txt = f"{ctx.birthday:%d/%m/%Y}" if ctx.birthday else ""
                try:
                    append_line_atomic(
                        ctx.registered_log_path,
                        f"{ctx.email}|{tiktok_password}|{reg_username}|{bday_txt}|{ctx.proxy_label}|Clone #{ctx.vm_index}",
                    )
                except Exception:
                    pass
        return ctx
    except XoayExeError as err:
        # Lỗi cấu hình/hết hạn key Xoay.exe -> giữ nguyên dòng trong reg.txt để bạn sửa key rồi chạy lại.
        preserve_reg_line = True
        if ctx.step_recorder is not None:
            ctx.step_recorder.finish_failure(err)
        raise
    except Exception as err:
        if ctx.step_recorder is not None:
            ctx.step_recorder.finish_failure(err)
        if ctx.failed_log_path is not None and full_reg_line:
            try:
                append_unique_line_atomic(ctx.failed_log_path, full_reg_line)
            except Exception:
                pass
        raise
    finally:
        if not cleanup_done and ctx.vm_index and cleanup_module:
            try:
                cleanup_mod = _load_action(cleanup_module)
                cleanup_mod.run(ctx)
            except Exception:
                pass
        if not preserve_reg_line and ctx.reg_file_path is not None and full_reg_line:
            try:
                remove_first_registration_line(ctx.reg_file_path, full_reg_line)
                if on_reg_updated is not None:
                    on_reg_updated()
            except Exception:
                pass


def run_batch_pipeline(
    *,
    accounts: list[tuple[str, ...]],
    proxies: list[ProxyConfig] | None = None,
    proxy_mode: str = "static",
    xoay_exe_path: Path | str | None = None,
    xoay_key: str = "",
    xoay_network: str = DEFAULT_XOAY_NETWORK,
    xoay_ttl_seconds: int = DEFAULT_XOAY_TTL_SECONDS,
    xoay_controller: XoayExeController | None = None,
    template_index: str = "0",
    url: str = TIKTOK_SIGNUP_URL,
    timeout: int = 120,
    incognito: bool = True,
    wait_before_navigate: float = 10.0,
    otp_wait_seconds: float = 30.0,
    otp_tolerance_seconds: int = 600,
    otp_screen_timeout: float = 120.0,
    fail_on_captcha: bool = False,
    verify_proxy_ip: bool = True,
    action_delay_range: tuple[float, float] = (2.0, 5.0),
    pause_between_accounts: float = 2.0,
    reg_file_path: Path | None = None,
    registered_log_path: Path | None = None,
    failed_log_path: Path | None = None,
    tracker=None,
    log_path: Path | None = None,
    on_tracker_updated: Callable[[], None] | None = None,
    on_reg_updated: Callable[[], None] | None = None,
    on_account_start: Callable[[str], None] | None = None,
    on_account_done: Callable[[Option1AccountResult], None] | None = None,
    on_progress: Callable[[str], None] | None = None,
    stop_event=None,
    controller: MuMuController | None = None,
    relay_factory=None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Option1BatchReport:
    """Chạy hàng loạt Phương án 1 bằng bộ 10 file hành động tách riêng trong scripts/ (hỗ trợ Proxy tĩnh & Xoay.exe)."""
    if not accounts:
        raise MuMuError("Danh sách tài khoản đang trống.")

    mode = (proxy_mode or "static").strip().lower()
    use_xoay = mode == "xoay_exe"
    static_proxies = list(proxies or [])

    if use_xoay:
        if not (xoay_key or "").strip():
            raise MuMuError("Chưa nhập Key cho Proxy Xoay (Xoay.exe).")
    else:
        if not static_proxies:
            raise MuMuError("Danh sách proxy tĩnh (proxies.txt) đang trống.")

    ctrl = controller or MuMuController()
    tpl_idx = str(template_index).strip()
    if ctrl.get_vm_info(tpl_idx) is None:
        raise MuMuError(f"Không tìm thấy máy ảo mẫu (Template VM) #{tpl_idx} trong MuMuPlayer.")

    owned_xoay = False
    active_xoay = xoay_controller
    if use_xoay and active_xoay is None:
        active_xoay = XoayExeController(
            exe_path=xoay_exe_path or DEFAULT_XOAY_EXE_PATH,
            network=xoay_network,
            province_index=0,
            ttl_seconds=xoay_ttl_seconds,
        )
        owned_xoay = True

    make_relay = relay_factory or (lambda initial: LocalProxyRelay(initial, listen_port=0, always_relay=True))
    relay = make_relay(static_proxies[0] if static_proxies else None)
    relay.start()

    results: list[Option1AccountResult] = []
    total = len(accounts)
    try:
        for pos, entry in enumerate(accounts, start=1):
            if stop_event is not None and stop_event.is_set():
                if on_progress:
                    on_progress("Đã nhận yêu cầu dừng batch. Các email chưa chạy vẫn được giữ nguyên trong reg.txt.")
                break

            # Kiểm tra máy ảo mẫu còn tồn tại trước khi bắt đầu từng acc; nếu mất -> dừng ngay, KHÔNG xóa reg.txt!
            if ctrl.get_vm_info(tpl_idx) is None:
                raise MuMuError(
                    f"Không tìm thấy máy ảo mẫu (Template VM) #{tpl_idx} trong MuMuPlayer. "
                    "Đã dừng batch và giữ nguyên các email chưa chạy trong reg.txt."
                )

            if len(entry) >= 4:
                row_email, row_password, row_line, row_raw_line = entry[0], entry[1], entry[2], entry[3]
            elif len(entry) == 3:
                row_email, row_password, row_line = entry[0], entry[1], entry[2]
                row_raw_line = row_line
            elif len(entry) == 2:
                row_email, row_password = entry[0], entry[1]
                row_line = ""
                row_raw_line = ""
            else:
                raise MuMuError(f"Dòng tài khoản #{pos} không hợp lệ.")

            if on_account_start is not None:
                try:
                    on_account_start(row_email)
                except Exception:
                    pass

            proxy = None if use_xoay else static_proxies[(pos - 1) % len(static_proxies)]
            started_at = time.monotonic()

            def _prefixed_progress(msg: str, p: int = pos, t: int = total, em: str = row_email):
                if on_progress is not None:
                    on_progress(f"[{p}/{t} | {em}] {msg}")

            ctx = ActionContext(
                controller=ctrl,
                template_index=tpl_idx,
                email=row_email,
                password=row_password,
                registration_line=strip_leading_row_number(row_line),
                raw_reg_line=row_raw_line,
                proxy=proxy,
                proxy_relay=relay,
                verify_proxy_ip=verify_proxy_ip,
                xoay_controller=active_xoay if use_xoay else None,
                xoay_key=xoay_key.strip() if use_xoay else "",
                xoay_network=xoay_network,
                xoay_ttl_seconds=xoay_ttl_seconds,
                url=url,
                boot_timeout=timeout,
                incognito=incognito,
                wait_before_navigate=wait_before_navigate,
                otp_wait_seconds=otp_wait_seconds,
                otp_tolerance_seconds=otp_tolerance_seconds,
                otp_screen_timeout=otp_screen_timeout,
                fail_on_captcha=fail_on_captcha,
                delete_vm_after=True,
                randomize_device=True,
                action_delay_range=action_delay_range,
                on_progress=_prefixed_progress,
                reg_file_path=reg_file_path,
                failed_log_path=failed_log_path,
                registered_log_path=registered_log_path,
            )

            if use_xoay:
                _prefixed_progress(
                    f"Bắt đầu luồng scripts/ (01 -> 10) với Proxy Xoay (Xoay.exe | Mạng {xoay_network}, "
                    f"Tỉnh 0.Random, sống {xoay_ttl_seconds}s)..."
                )
            else:
                assert proxy is not None
                _prefixed_progress(
                    f"Bắt đầu luồng scripts/ (01 -> 10) với proxy {proxy.display_label} "
                    f"(proxy #{((pos - 1) % len(static_proxies)) + 1}/{len(static_proxies)})..."
                )
            try:
                run_account_pipeline(
                    ctx,
                    tracker=tracker,
                    log_path=log_path,
                    on_tracker_updated=on_tracker_updated,
                    on_reg_updated=on_reg_updated,
                    sleep_fn=sleep_fn,
                )
                succeeded = bool(ctx.username_submitted or ctx.account_created_without_username)
                bday_txt = f"{ctx.birthday:%d/%m/%Y}" if ctx.birthday else ""
                used_proxy_label = ctx.proxy_label or (proxy.display_label if proxy is not None else "")
                acc_res = Option1AccountResult(
                    index=pos,
                    email=row_email,
                    proxy_label=used_proxy_label,
                    exit_ip=ctx.exit_ip,
                    vm_index=ctx.vm_index,
                    succeeded=succeeded,
                    stage=ctx.last_stage,
                    username=ctx.username if ctx.username_submitted else "",
                    otp_code=ctx.otp_code,
                    birthday=bday_txt,
                    error="" if succeeded else "Chưa hoàn tất bước cuối.",
                    duration_seconds=time.monotonic() - started_at,
                )
            except XoayExeError as err:
                # Lỗi từ Xoay.exe (hết hạn key / không xoay được) -> dừng batch, giữ nguyên các dòng chưa chạy!
                raise MuMuError(str(err)) from err
            except Exception as err:
                used_proxy_label = ctx.proxy_label or (proxy.display_label if proxy is not None else "")
                acc_res = Option1AccountResult(
                    index=pos,
                    email=row_email,
                    proxy_label=used_proxy_label,
                    exit_ip=ctx.exit_ip,
                    vm_index=ctx.vm_index,
                    succeeded=False,
                    stage=ctx.last_stage,
                    otp_code=ctx.otp_code,
                    birthday=f"{ctx.birthday:%d/%m/%Y}" if ctx.birthday else "",
                    error=str(err),
                    duration_seconds=time.monotonic() - started_at,
                )
                _prefixed_progress(f"THẤT BẠI tại bước {ctx.last_stage}: {err}")

            results.append(acc_res)
            if on_account_done is not None:
                try:
                    on_account_done(acc_res)
                except Exception:
                    pass

            if pos < total and pause_between_accounts > 0:
                if stop_event is not None and stop_event.is_set():
                    break
                sleep_fn(pause_between_accounts)
    finally:
        try:
            relay.close()
        except Exception:
            pass
        if owned_xoay and active_xoay is not None:
            try:
                active_xoay.close()
            except Exception:
                pass

    succeeded_count = sum(1 for r in results if r.succeeded)
    failed_count = len(results) - succeeded_count
    return Option1BatchReport(
        template_index=tpl_idx,
        total=len(results),
        succeeded=succeeded_count,
        failed=failed_count,
        results=tuple(results),
    )


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Chạy luồng đăng ký TikTok tách từng file hành động trong thư mục scripts/ (nghỉ 2–5s giữa mỗi bước)."
    )
    parser.add_argument("--template", default="0", help="Chỉ số máy ảo mẫu (Template VM) để clone (mặc định: 0).")
    parser.add_argument("--reg", default="reg.txt", help="Đường dẫn file reg.txt (mặc định: reg.txt).")
    parser.add_argument("--proxies", default="proxies.txt", help="Đường dẫn file proxies.txt (mặc định: proxies.txt).")
    parser.add_argument(
        "--proxy-mode",
        choices=("static", "xoay_exe"),
        default="static",
        help="Chế độ proxy: static (proxies.txt) hoặc xoay_exe (Xoay.exe).",
    )
    parser.add_argument("--xoay-exe", default=str(DEFAULT_XOAY_EXE_PATH), help="Đường dẫn tới file Xoay.exe.")
    parser.add_argument("--xoay-key", default="", help="Key nhập vào Xoay.exe khi chạy --proxy-mode xoay_exe.")
    parser.add_argument("--xoay-network", default=DEFAULT_XOAY_NETWORK, help="Nhà mạng trên Xoay.exe (mặc định: FPT).")
    parser.add_argument("--xoay-ttl", type=int, default=DEFAULT_XOAY_TTL_SECONDS, help="Time Quay trên Xoay.exe tính bằng giây (mặc định: 600 = 10 phút).")
    parser.add_argument("--fail-on-captcha", action="store_true", help="Báo lỗi ngay khi gặp CAPTCHA.")
    parser.add_argument("--otp-screen-timeout", type=float, default=120.0, help="Thời gian chờ màn hình OTP (giây).")
    parser.add_argument("--report-json", help="Lưu báo cáo kết quả dạng JSON.")
    args = parser.parse_args(argv)

    try:
        from excel_tracker import AccountTracker

        reg_path = Path(args.reg).resolve()
        proxies = []
        if args.proxy_mode == "static":
            proxies_path = Path(args.proxies).resolve()
            if not proxies_path.is_file():
                raise MuMuError(f"Không tìm thấy file proxy tĩnh: {proxies_path}")
            proxies = parse_proxies_text(proxies_path.read_text(encoding="utf-8-sig"))
        rows = read_all_registrations(reg_path)
        accounts = [(r.exact_email, r.password, r.clean_line, r.raw_line) for r in rows]

        data_dir = reg_path.parent / "data"
        tracker = AccountTracker(data_dir)
        report = run_batch_pipeline(
            accounts=accounts,
            proxies=proxies,
            proxy_mode=args.proxy_mode,
            xoay_exe_path=args.xoay_exe,
            xoay_key=args.xoay_key,
            xoay_network=args.xoay_network,
            xoay_ttl_seconds=args.xoay_ttl,
            template_index=args.template,
            otp_screen_timeout=args.otp_screen_timeout,
            fail_on_captcha=args.fail_on_captcha,
            reg_file_path=reg_path,
            registered_log_path=data_dir / "registered.txt",
            failed_log_path=data_dir / "failed.txt",
            tracker=tracker,
            log_path=data_dir / "run.log",
            on_progress=print,
        )
        if args.report_json:
            out_json = Path(args.report_json).resolve()
            out_json.parent.mkdir(parents=True, exist_ok=True)
            out_json.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            f"=== KẾT QUẢ SCRIPTS PIPELINE === Tổng: {report.total} | "
            f"Thành công: {report.succeeded} ({report.success_rate:.1f}%) | "
            f"Thất bại: {report.failed} ({report.failure_rate:.1f}%)"
        )
        return 0
    except (MuMuError, ValueError, OSError) as err:
        print(f"[LỖI] {err}")
        return 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())
