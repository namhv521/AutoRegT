"""Desktop helper and automated batch runner for TikTok account registration."""

import argparse
from datetime import date
import json
import os
from pathlib import Path
import queue
import subprocess
from tempfile import NamedTemporaryFile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from birthday_automation import (
    ChromeConnectionError,
    SendCodeError,
    SignupCompletionError,
    fill_profile_birthday,
    run_complete_registration,
)
from browser_engine import (
    BrowserEngineError,
    DEFAULT_GPM_API_URL,
    ENGINE_CHOICES,
    ENGINE_GPM_API,
    ENGINE_GPM_CORE,
    ENGINE_KEY_TO_LABEL,
    ENGINE_LABEL_TO_KEY,
    ENGINE_MUMU_ANDROID12,
    ENGINE_MUMU_CHROME,
    ENGINE_SHARDBROWSER,
    find_gpm_chromium_core,
    launch_managed_browser,
)
from mumu_automation import (
    DEFAULT_XAPK_NAME,
    MuMuController,
    MuMuError,
    TIKTOK_SIGNUP_URL,
    find_mumu_manager,
    open_all_mumu_chrome_signup,
    open_mumu_chrome_signup,
    run_mumu_registration,
)
from scripts.pipeline import run_batch_pipeline
from excel_tracker import (
    AccountTracker,
    LIVE_NEW,
    LIVE_STABLE,
    STATUS_DEAD,
    STATUS_REG_FAILED,
    STATUS_UNKNOWN,
    check_tiktok_live_status,
    now_text,
)
from mail_automation import MailVerificationError
from registration_stages import (
    REUSE_DONE,
    REUSE_RUNNING,
    S_CHROME,
    S_CLICK_NEXT,
    S_DONE,
    S_ENTER_CODE,
    S_START,
    failure_info,
    stage_label,
)
from profile_manager import (
    ProfileStore,
    STATUSES,
    append_line_atomic,
    append_unique_line_atomic,
    chrome_command,
    close_profile_chrome,
    count_registration_rows,
    disable_chrome_password_bubble,
    find_chrome,
    profile_is_active,
    read_all_registrations,
    read_first_registration,
    remove_first_registration_line,
    validate_registration_text,
)
from proxy_relay import (
    LocalProxyRelay,
    PROXY_BYPASS_DEFAULT,
    parse_proxies_text,
    rotate_next_proxy,
)
from xoay_exe_controller import (
    DEFAULT_XOAY_EXE_PATH,
    DEFAULT_XOAY_NETWORK,
    DEFAULT_XOAY_TTL_SECONDS,
    XOAY_NETWORK_ITEMS,
    XoayExeController,
    XoayExeError,
)


BASE = Path(__file__).resolve().parent


class App:
    def __init__(self, root, data_dir):
        self.root = root
        self.store = ProfileStore(data_dir)
        self.tracker = AccountTracker(self.store.root)
        self.birthday_results = queue.Queue()
        self.ui_events = queue.Queue()
        self.automation_running = False
        self.stop_batch_requested = False

        root.title("AutoregTik — Đăng ký TikTok Tự động Hàng loạt & Quản lý Profile/Excel")
        root.geometry("1160x820")
        root.minsize(820, 480)

        frame = self._build_scrollable_container(root)

        ttk.Label(
            frame,
            text="Hệ thống Đăng ký TikTok Hàng loạt, Gắn Proxy & Theo dõi Live/Die (Excel)",
            font=("Segoe UI", 14, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        top_grid = ttk.Frame(frame)
        top_grid.pack(fill="x", pady=(0, 6))
        top_grid.columnconfigure(0, weight=3)
        top_grid.columnconfigure(1, weight=2)

        # Left: reg.txt
        registration = ttk.LabelFrame(top_grid, text="Hàng đợi tài khoản đăng ký (reg.txt)", padding=8)
        registration.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        ttk.Label(
            registration,
            text="Mỗi dòng: email | mật khẩu hoặc 1. email | mật khẩu\n"
                 "Các trường bổ sung sau mật khẩu vẫn được chấp nhận.",
        ).pack(anchor="w")
        self.registration_input = tk.Text(registration, height=4, wrap="none", font=("Consolas", 10))
        self.registration_input.pack(fill="x", pady=(4, 6))
        registration_actions = ttk.Frame(registration)
        registration_actions.pack(fill="x")
        ttk.Button(registration_actions, text="Đọc reg.txt", command=self.load_registration_file).pack(side="left")
        ttk.Button(registration_actions, text="Lưu vào reg.txt", command=self.save_registration_file).pack(
            side="left", padx=6
        )
        self.registration_status = tk.StringVar(value=f"Tệp: {BASE / 'reg.txt'}")
        ttk.Label(registration_actions, textvariable=self.registration_status).pack(side="left", padx=4)

        # Right: Proxy mode selector (Static proxies.txt OR Rotating Xoay.exe)
        proxy_box = ttk.LabelFrame(top_grid, text="Cấu hình Proxy (Proxy tĩnh / Proxy xoay Xoay.exe)", padding=8)
        proxy_box.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        mode_row = ttk.Frame(proxy_box)
        mode_row.pack(fill="x", pady=(0, 4))
        self.proxy_mode_var = tk.StringVar(value="static")
        ttk.Radiobutton(
            mode_row,
            text="Proxy tĩnh (proxies.txt)",
            variable=self.proxy_mode_var,
            value="static",
            command=self._on_proxy_mode_changed,
        ).pack(side="left")
        ttk.Radiobutton(
            mode_row,
            text="Proxy xoay (Xoay.exe — FPT, 10 phút)",
            variable=self.proxy_mode_var,
            value="xoay_exe",
            command=self._on_proxy_mode_changed,
        ).pack(side="left", padx=(12, 0))

        # Static proxy sub-panel
        self.static_proxy_frame = ttk.Frame(proxy_box)
        ttk.Label(
            self.static_proxy_frame,
            text="Mỗi dòng 1 proxy HTTP/SOCKS5: ip:port:user:pass hoặc ip:port",
        ).pack(anchor="w")
        self.proxy_input = tk.Text(self.static_proxy_frame, height=3, wrap="none", font=("Consolas", 10))
        self.proxy_input.pack(fill="x", pady=(3, 4))
        proxy_actions = ttk.Frame(self.static_proxy_frame)
        proxy_actions.pack(fill="x")
        ttk.Button(proxy_actions, text="Đọc proxies.txt", command=self.load_proxy_file).pack(side="left")
        ttk.Button(proxy_actions, text="Lưu vào proxies.txt", command=self.save_proxy_file).pack(side="left", padx=6)
        self.proxy_status = tk.StringVar(value="Chưa dùng proxy (chạy mạng trực tiếp)")
        ttk.Label(proxy_actions, textvariable=self.proxy_status, wraplength=240).pack(side="left", padx=4)

        # Rotating Xoay.exe sub-panel
        self.xoay_proxy_frame = ttk.Frame(proxy_box)
        xoay_r1 = ttk.Frame(self.xoay_proxy_frame)
        xoay_r1.pack(fill="x", pady=(2, 3))
        ttk.Label(xoay_r1, text="Key Xoay.exe:").pack(side="left")
        self.xoay_key_var = tk.StringVar(value="")
        ttk.Entry(xoay_r1, textvariable=self.xoay_key_var, font=("Consolas", 10)).pack(
            side="left", fill="x", expand=True, padx=(6, 0)
        )

        xoay_r2 = ttk.Frame(self.xoay_proxy_frame)
        xoay_r2.pack(fill="x", pady=(0, 3))
        ttk.Label(xoay_r2, text="File Xoay.exe:").pack(side="left")
        self.xoay_exe_var = tk.StringVar(value=str(DEFAULT_XOAY_EXE_PATH))
        ttk.Entry(xoay_r2, textvariable=self.xoay_exe_var, font=("Consolas", 9)).pack(
            side="left", fill="x", expand=True, padx=(6, 0)
        )

        xoay_r3 = ttk.Frame(self.xoay_proxy_frame)
        xoay_r3.pack(fill="x", pady=(0, 3))
        ttk.Label(xoay_r3, text="Mạng:").pack(side="left")
        self.xoay_network_var = tk.StringVar(value=DEFAULT_XOAY_NETWORK)
        ttk.Combobox(
            xoay_r3,
            textvariable=self.xoay_network_var,
            values=list(XOAY_NETWORK_ITEMS),
            state="readonly",
            width=9,
        ).pack(side="left", padx=(4, 8))
        ttk.Label(xoay_r3, text="Tỉnh: Bất kì (0.Random) | Sống (s):").pack(side="left")
        self.xoay_ttl_var = tk.IntVar(value=DEFAULT_XOAY_TTL_SECONDS)
        ttk.Spinbox(xoay_r3, from_=60, to=3600, increment=60, textvariable=self.xoay_ttl_var, width=5).pack(
            side="left", padx=(4, 0)
        )

        xoay_r4 = ttk.Frame(self.xoay_proxy_frame)
        xoay_r4.pack(fill="x")
        ttk.Button(xoay_r4, text="💾 Lưu cấu hình Xoay", command=self.save_xoay_settings).pack(side="left")
        self.test_xoay_button = ttk.Button(xoay_r4, text="🔄 Test xoay 1 proxy", command=self.test_xoay_proxy)
        self.test_xoay_button.pack(side="left", padx=6)
        self.xoay_status = tk.StringVar(value="Xong 1 acc & tắt MuMu → tự xoay IP FPT mới.")
        ttk.Label(xoay_r4, textvariable=self.xoay_status, wraplength=220).pack(side="left", padx=4)

        self._on_proxy_mode_changed(save=False)

        # Automation & Excel Control Panel
        auto_panel = ttk.LabelFrame(frame, text="Điều khiển Tự động Hàng loạt & Theo dõi Excel", padding=8)
        auto_panel.pack(fill="x", pady=(0, 6))

        row1 = ttk.Frame(auto_panel)
        row1.pack(fill="x", pady=(0, 8))
        self.batch_button = tk.Button(
            row1,
            text="▶ CHẠY TỰ ĐỘNG HÀNG LOẠT (reg.txt)",
            command=lambda: self.start_auto_registration(batch=True),
            bg="#16A34A",
            fg="#FFFFFF",
            activebackground="#15803D",
            activeforeground="#FFFFFF",
            disabledforeground="#E5E7EB",
            font=("Segoe UI", 12, "bold"),
            padx=18,
            pady=8,
            relief="flat",
            cursor="hand2",
        )
        self.batch_button.pack(side="left")
        self.single_auto_button = tk.Button(
            row1,
            text="▶ Chạy 1 acc đầu (Full)",
            command=lambda: self.start_auto_registration(batch=False),
            bg="#2563EB",
            fg="#FFFFFF",
            activebackground="#1D4ED8",
            activeforeground="#FFFFFF",
            disabledforeground="#E5E7EB",
            font=("Segoe UI", 11, "bold"),
            padx=14,
            pady=8,
            relief="flat",
            cursor="hand2",
        )
        self.single_auto_button.pack(side="left", padx=8)
        self.stop_batch_button = tk.Button(
            row1,
            text="⏹ Dừng sau acc hiện tại",
            command=self.request_stop_batch,
            state="disabled",
            bg="#9CA3AF",
            fg="#FFFFFF",
            activebackground="#B91C1C",
            activeforeground="#FFFFFF",
            disabledforeground="#F3F4F6",
            font=("Segoe UI", 10, "bold"),
            padx=12,
            pady=8,
            relief="flat",
            cursor="hand2",
        )
        self.stop_batch_button.pack(side="left", padx=(0, 10))

        row_browser = ttk.Frame(auto_panel)
        row_browser.pack(fill="x", pady=(0, 6))
        ttk.Label(row_browser, text="Môi trường chạy:").pack(side="left")
        self.browser_engine_var = tk.StringVar(value=ENGINE_KEY_TO_LABEL[ENGINE_MUMU_CHROME])
        self.browser_engine_combo = ttk.Combobox(
            row_browser,
            textvariable=self.browser_engine_var,
            values=[label for _, label in ENGINE_CHOICES],
            state="readonly",
            width=48,
        )
        self.browser_engine_combo.pack(side="left", padx=(6, 12))
        self.browser_engine_combo.bind("<<ComboboxSelected>>", lambda _e: self.save_browser_engine_settings())

        ttk.Label(row_browser, text="GPMLogin API:").pack(side="left")
        self.gpm_api_url_var = tk.StringVar(value=DEFAULT_GPM_API_URL)
        ttk.Entry(row_browser, textvariable=self.gpm_api_url_var, width=22).pack(side="left", padx=(4, 6))
        ttk.Button(row_browser, text="Lưu trình duyệt", command=self.save_browser_engine_settings).pack(side="left")

        row_mumu = ttk.Frame(auto_panel)
        row_mumu.pack(fill="x", pady=(0, 6))
        ttk.Label(row_mumu, text="Máy ảo mẫu (Template VM — chọn #0):").pack(side="left")
        self._mumu_vm_label_to_index: dict[str, str] = {}
        self.mumu_vm_var = tk.StringVar(value="(Đang tải danh sách MuMuPlayer...)")
        self.mumu_vm_combo = ttk.Combobox(
            row_mumu,
            textvariable=self.mumu_vm_var,
            values=[],
            state="readonly",
            width=40,
        )
        self.mumu_vm_combo.pack(side="left", padx=(6, 6))
        self.mumu_vm_combo.bind("<<ComboboxSelected>>", lambda _e: self.save_browser_engine_settings())
        self.refresh_mumu_button = ttk.Button(
            row_mumu, text="🔄 Tải DS MuMu", command=lambda: self.refresh_mumu_vms(async_load=True)
        )
        self.refresh_mumu_button.pack(side="left", padx=(0, 6))
        self.open_mumu_chrome_button = tk.Button(
            row_mumu,
            text="📱 Mở MuMu → Chrome (tiktok.com/signup)",
            command=lambda: self.start_mumu_chrome_signup(open_all=False),
            bg="#0D9488",
            fg="#FFFFFF",
            activebackground="#0F766E",
            activeforeground="#FFFFFF",
            disabledforeground="#E5E7EB",
            font=("Segoe UI", 10, "bold"),
            padx=12,
            pady=4,
            relief="flat",
            cursor="hand2",
        )
        self.open_mumu_chrome_button.pack(side="left")

        row_opts = ttk.Frame(auto_panel)
        row_opts.pack(fill="x", pady=(0, 6))
        self.close_after_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row_opts, text="Đóng trình duyệt sau mỗi acc", variable=self.close_after_var
        ).pack(side="left", padx=(0, 12))

        ttk.Label(row_opts, text="Nghỉ giữa 2 acc (s):").pack(side="left")
        self.delay_var = tk.IntVar(value=3)
        ttk.Spinbox(row_opts, from_=1, to=120, textvariable=self.delay_var, width=5).pack(side="left", padx=(4, 12))

        ttk.Label(row_opts, text="Chờ CAPTCHA (s):").pack(side="left")
        self.captcha_wait_var = tk.IntVar(value=120)
        ttk.Spinbox(row_opts, from_=30, to=600, textvariable=self.captcha_wait_var, width=5).pack(side="left", padx=4)

        row2 = ttk.Frame(auto_panel)
        row2.pack(fill="x")
        ttk.Button(row2, text="📊 Mở file Excel (.xlsx)", command=self.open_excel_tracker).pack(side="left")
        self.check_all_button = ttk.Button(
            row2, text="🔍 Kiểm tra Live/Die (Tất cả)", command=lambda: self.start_live_check(only_selected=False)
        )
        self.check_all_button.pack(side="left", padx=6)
        self.check_one_button = ttk.Button(
            row2, text="🔍 Kiểm tra Live/Die (Dòng chọn)", command=lambda: self.start_live_check(only_selected=True)
        )
        self.check_one_button.pack(side="left", padx=(0, 12))
        self.tracker_summary = tk.StringVar(value="")
        ttk.Label(row2, textvariable=self.tracker_summary).pack(side="left")

        # Manual single-email import bar (compact)
        manual_bar = ttk.Frame(frame)
        manual_bar.pack(fill="x", pady=(0, 6))
        ttk.Label(manual_bar, text="Nhập lẻ email:").pack(side="left")
        self.input = tk.Text(manual_bar, height=1, width=36, wrap="none", font=("Consolas", 10))
        self.input.pack(side="left", padx=6)
        ttk.Button(manual_bar, text="Thêm email từ ô nhập", command=self.import_input).pack(side="left")
        ttk.Button(manual_bar, text="Nhập tệp TXT", command=self.import_file).pack(side="left", padx=6)
        ttk.Button(manual_bar, text="Xóa ô nhập", command=lambda: self.input.delete("1.0", "end")).pack(side="left")

        # Accounts Treeview (with multi-select checkboxes)
        self.checked_ids: set[str] = set()
        table = ttk.Frame(frame)
        table.pack(fill="both", expand=True)
        columns = ("select", "email", "status", "username", "proxy", "live_status", "detail")
        self.tree = ttk.Treeview(table, columns=columns, show="headings", selectmode="extended")
        self.tree.heading("select", text="☐", command=self.toggle_select_all_rows)
        self.tree.heading("email", text="Email")
        self.tree.heading("status", text="Trạng thái xử lý")
        self.tree.heading("username", text="Username")
        self.tree.heading("proxy", text="Proxy đã gán")
        self.tree.heading("live_status", text="Trạng thái Live/Die")
        self.tree.heading("detail", text="Kiểm tra cuối / Ghi chú")

        self.tree.column("select", width=36, minwidth=32, anchor="center", stretch=False)
        self.tree.column("email", width=230)
        self.tree.column("status", width=110)
        self.tree.column("username", width=145)
        self.tree.column("proxy", width=170)
        self.tree.column("live_status", width=140)
        self.tree.column("detail", width=265)

        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.selection_changed)
        self.tree.bind("<Button-1>", self._on_tree_click)

        # Bottom profile actions
        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=8)
        self.open_button = ttk.Button(
            actions, text="Mở Chrome thủ công / mở lại profile", command=self.open_profile
        )
        self.open_button.pack(side="left")
        self.reopen_tiktok_button = ttk.Button(
            actions, text="🌐 Mở xem kênh dòng chọn", command=self.reopen_selected_channel
        )
        self.reopen_tiktok_button.pack(side="left", padx=6)
        ttk.Button(actions, text="☑ Chọn dòng lỗi", command=self.select_failed_rows).pack(side="left", padx=(0, 4))
        ttk.Button(actions, text="☐ Bỏ chọn", command=self.clear_checked_rows).pack(side="left", padx=(0, 6))
        self.delete_button = ttk.Button(actions, text="Xóa email + profile", command=self.delete_selected)
        self.delete_button.pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="Sao chép email", command=self.copy_email).pack(side="left", padx=(0, 6))
        self.status = tk.StringVar(value=STATUSES[0])
        ttk.Combobox(actions, textvariable=self.status, values=STATUSES, state="readonly", width=14).pack(side="left")
        ttk.Button(actions, text="Lưu trạng thái", command=self.save_status).pack(side="left", padx=6)

        self.notice = tk.StringVar()
        ttk.Label(frame, textvariable=self.notice, wraplength=1100, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        ttk.Label(
            frame,
            text=f"Dữ liệu & Profile: {self.store.root}  |  Excel theo dõi: {self.tracker.excel_path}",
            wraplength=1100,
        ).pack(anchor="w", pady=(4, 0))

        self.refresh()
        self.load_registration_file()
        self.load_proxy_file()
        self.load_xoay_settings()
        self.load_browser_engine_settings()
        self.refresh_mumu_vms(async_load=True)
        self.root.after(150, self.poll_birthday_results)
        self.root.after(150, self.poll_ui_events)

    # ---------------- File Load / Save (reg.txt & proxies.txt) ----------------

    def load_registration_file(self):
        path = BASE / "reg.txt"
        try:
            content = path.read_text(encoding="utf-8-sig") if path.exists() else ""
        except (OSError, UnicodeError) as error:
            messagebox.showerror(
                "Không đọc được reg.txt",
                f"Không thể đọc tệp đăng ký ({type(error).__name__}).",
                parent=self.root,
            )
            return
        self.registration_input.delete("1.0", "end")
        if content:
            self.registration_input.insert("1.0", content)
        count = sum(bool(line.strip()) for line in content.splitlines())
        self.registration_status.set(
            f"Còn {count} tài khoản ({path.name})" if content.strip() else f"Chưa có dữ liệu trong {path}"
        )

    def save_registration_file(self):
        content = self.registration_input.get("1.0", "end-1c")
        path = BASE / "reg.txt"
        temporary_path = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=BASE, prefix=".reg-", suffix=".tmp", delete=False
            ) as handle:
                temporary_path = Path(handle.name)
                handle.write(content)
                if content and not content.endswith(("\n", "\r")):
                    handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            validate_registration_text(content)
            os.replace(temporary_path, path)
            temporary_path = None
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror(
                "Không lưu được reg.txt",
                f"{error} Kiểm tra định dạng email|mật khẩu|...; tệp cũ được giữ nguyên.",
                parent=self.root,
            )
            return
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()

        row_count = sum(bool(line.strip()) for line in content.splitlines())
        self.registration_status.set(f"Đã lưu {row_count} dòng tài khoản vào reg.txt.")
        self.root.after(5000, lambda: self.registration_status.set(f"Tệp: {path}"))

    def load_proxy_file(self):
        """Load static proxies from proxies.txt into the UI editor."""
        if not hasattr(self, "proxy_input"):
            return
        path = BASE / "proxies.txt"
        try:
            content = path.read_text(encoding="utf-8-sig") if path.exists() else ""
        except (OSError, UnicodeError) as error:
            messagebox.showerror(
                "Không đọc được proxies.txt",
                f"Không thể đọc tệp proxy ({type(error).__name__}).",
                parent=self.root,
            )
            return
        self.proxy_input.delete("1.0", "end")
        if content:
            self.proxy_input.insert("1.0", content)
        count = sum(bool(line.strip()) for line in content.splitlines())
        self.proxy_status.set(f"Có {count} proxy sẵn sàng" if count else "Chưa dùng proxy (chạy mạng trực tiếp)")

    def save_proxy_file(self):
        content = self.proxy_input.get("1.0", "end-1c")
        path = BASE / "proxies.txt"
        temporary_path = None
        try:
            proxies = parse_proxies_text(content)
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=BASE, prefix=".proxies-", suffix=".tmp", delete=False
            ) as handle:
                temporary_path = Path(handle.name)
                if content.strip():
                    handle.write(content)
                    if not content.endswith(("\n", "\r")):
                        handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, path)
            temporary_path = None
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror(
                "Không lưu được proxies.txt",
                f"{error}\nTệp proxy cũ được giữ nguyên.",
                parent=self.root,
            )
            return
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()

        self.proxy_status.set(
            f"Đã lưu {len(proxies)} proxy vào proxies.txt." if proxies else "Đã xóa danh sách proxy (chạy trực tiếp)."
        )

    # ---------------- Scrollable layout ----------------

    def _build_scrollable_container(self, root):
        """Return a padded frame inside a vertically scrollable canvas that fills the window."""
        outer = ttk.Frame(root)
        outer.pack(fill="both", expand=True)
        canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0)
        vbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vbar.set)
        vbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        inner = ttk.Frame(canvas, padding=12)
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window_id, width=e.width))

        def on_wheel(event):
            widget = event.widget
            # Let text boxes and tables scroll themselves.
            if isinstance(widget, (tk.Text, ttk.Treeview)):
                return
            if canvas.winfo_height() < inner.winfo_reqheight():
                canvas.yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), "units")

        root.bind_all("<MouseWheel>", on_wheel, add="+")
        self._scroll_canvas = canvas
        return inner

    # ---------------- Settings (saved in data/settings.json) ----------------

    def _settings_path(self) -> Path:
        return self.store.root / "settings.json"

    def _read_settings(self) -> dict:
        try:
            data = json.loads(self._settings_path().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_settings(self, data: dict) -> None:
        path = self._settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".settings-", suffix=".tmp", delete=False
        ) as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            temp = Path(handle.name)
        os.replace(temp, path)

    def _on_proxy_mode_changed(self, save: bool = True):
        mode = self.proxy_mode_var.get() if hasattr(self, "proxy_mode_var") else "static"
        if hasattr(self, "static_proxy_frame") and hasattr(self, "xoay_proxy_frame"):
            if mode == "xoay_exe":
                self.static_proxy_frame.pack_forget()
                self.xoay_proxy_frame.pack(fill="x", expand=True)
            else:
                self.xoay_proxy_frame.pack_forget()
                self.static_proxy_frame.pack(fill="x", expand=True)
        if save:
            try:
                settings = self._read_settings()
                settings["proxy_mode"] = mode
                self._write_settings(settings)
            except OSError:
                pass

    def load_xoay_settings(self):
        settings = self._read_settings()
        mode = str(settings.get("proxy_mode", "static")).strip().lower()
        if mode not in ("static", "xoay_exe"):
            mode = "static"
        if hasattr(self, "proxy_mode_var"):
            self.proxy_mode_var.set(mode)
        if hasattr(self, "xoay_key_var"):
            self.xoay_key_var.set(str(settings.get("xoay_key", "")).strip())
        if hasattr(self, "xoay_exe_var"):
            exe_val = str(settings.get("xoay_exe_path", str(DEFAULT_XOAY_EXE_PATH))).strip() or str(DEFAULT_XOAY_EXE_PATH)
            self.xoay_exe_var.set(exe_val)
        if hasattr(self, "xoay_network_var"):
            net = str(settings.get("xoay_network", DEFAULT_XOAY_NETWORK)).strip()
            self.xoay_network_var.set(net if net in XOAY_NETWORK_ITEMS else DEFAULT_XOAY_NETWORK)
        if hasattr(self, "xoay_ttl_var"):
            try:
                ttl = int(settings.get("xoay_ttl_seconds", DEFAULT_XOAY_TTL_SECONDS))
            except (TypeError, ValueError):
                ttl = DEFAULT_XOAY_TTL_SECONDS
            self.xoay_ttl_var.set(max(60, ttl))
        self._on_proxy_mode_changed(save=False)

    def save_xoay_settings(self):
        settings = self._read_settings()
        settings["proxy_mode"] = self.proxy_mode_var.get() if hasattr(self, "proxy_mode_var") else "static"
        settings["xoay_key"] = self.xoay_key_var.get().strip() if hasattr(self, "xoay_key_var") else ""
        settings["xoay_exe_path"] = (
            self.xoay_exe_var.get().strip() if hasattr(self, "xoay_exe_var") else str(DEFAULT_XOAY_EXE_PATH)
        )
        settings["xoay_network"] = (
            self.xoay_network_var.get().strip() if hasattr(self, "xoay_network_var") else DEFAULT_XOAY_NETWORK
        )
        try:
            ttl = max(60, int(self.xoay_ttl_var.get() or DEFAULT_XOAY_TTL_SECONDS))
        except (TypeError, ValueError):
            ttl = DEFAULT_XOAY_TTL_SECONDS
        settings["xoay_ttl_seconds"] = ttl
        try:
            self._write_settings(settings)
        except OSError as err:
            messagebox.showerror("Không lưu được cấu hình Xoay.exe", str(err), parent=self.root)
            return
        if hasattr(self, "xoay_status"):
            self.xoay_status.set(f"Đã lưu (Mạng {settings['xoay_network']} | Tỉnh bất kì | {ttl}s).")

    def test_xoay_proxy(self):
        key = self.xoay_key_var.get().strip() if hasattr(self, "xoay_key_var") else ""
        exe_path = self.xoay_exe_var.get().strip() if hasattr(self, "xoay_exe_var") else str(DEFAULT_XOAY_EXE_PATH)
        net = self.xoay_network_var.get().strip() if hasattr(self, "xoay_network_var") else DEFAULT_XOAY_NETWORK
        try:
            ttl = max(60, int(self.xoay_ttl_var.get() or DEFAULT_XOAY_TTL_SECONDS))
        except (TypeError, ValueError):
            ttl = DEFAULT_XOAY_TTL_SECONDS
        if not key:
            messagebox.showinfo("Chưa nhập Key", "Hãy nhập Key Xoay.exe trước khi test.", parent=self.root)
            return
        self.save_xoay_settings()
        if hasattr(self, "xoay_status"):
            self.xoay_status.set("Đang mở Xoay.exe và xoay thử 1 proxy...")

        def _worker():
            ctrl = XoayExeController(exe_path=exe_path, network=net, province_index=0, ttl_seconds=ttl)
            try:
                res = ctrl.rotate_proxy(
                    key,
                    network=net,
                    province_index=0,
                    ttl_seconds=ttl,
                    max_retries=1,
                    on_progress=lambda m: self._emit_ui("progress", m),
                )
                msg = f"OK: {res.display_label}"
                self.root.after(0, lambda: self.xoay_status.set(msg))
                self.root.after(0, lambda: self.notice.set(msg))
            except (XoayExeError, OSError) as err:
                err_msg = str(err)
                self.root.after(0, lambda: self.xoay_status.set(f"Lỗi: {err_msg}"))
                self.root.after(0, lambda: messagebox.showerror("Lỗi Xoay.exe", err_msg, parent=self.root))
            finally:
                ctrl.close()

        threading.Thread(target=_worker, daemon=True).start()

    def load_browser_engine_settings(self):
        settings = self._read_settings()
        engine_key = str(settings.get("browser_engine", ENGINE_MUMU_CHROME)).strip()
        label = ENGINE_KEY_TO_LABEL.get(engine_key, ENGINE_KEY_TO_LABEL[ENGINE_MUMU_CHROME])
        if hasattr(self, "browser_engine_var"):
            self.browser_engine_var.set(label)
        api_url = str(settings.get("gpm_api_url", DEFAULT_GPM_API_URL)).strip() or DEFAULT_GPM_API_URL
        if hasattr(self, "gpm_api_url_var"):
            self.gpm_api_url_var.set(api_url)
        self._saved_mumu_vm_index = str(settings.get("mumu_vm_index", "")).strip()

    def save_browser_engine_settings(self):
        settings = self._read_settings()
        settings["browser_engine"] = self._selected_browser_engine()
        settings["gpm_api_url"] = self._gpm_api_url()
        vm_idx = self._selected_mumu_vm_index()
        if vm_idx is not None:
            settings["mumu_vm_index"] = vm_idx
            self._saved_mumu_vm_index = vm_idx
        try:
            self._write_settings(settings)
            self.notice.set(f"Đã lưu cấu hình: {self.browser_engine_var.get()}")
        except OSError:
            pass

    def _selected_browser_engine(self) -> str:
        label = self.browser_engine_var.get() if hasattr(self, "browser_engine_var") else ""
        return ENGINE_LABEL_TO_KEY.get(label, ENGINE_MUMU_CHROME)

    def _selected_mumu_vm_index(self) -> str | None:
        if not hasattr(self, "mumu_vm_var"):
            return None
        label = self.mumu_vm_var.get().strip()
        mapping = getattr(self, "_mumu_vm_label_to_index", {})
        return mapping.get(label)

    def _apply_mumu_vms(self, vms, error_msg: str = ""):
        if not hasattr(self, "mumu_vm_combo"):
            return
        self._mumu_vm_label_to_index = {}
        if error_msg or not vms:
            msg = error_msg or "(Chưa có máy ảo MuMuPlayer nào)"
            self.mumu_vm_combo.configure(values=[msg])
            self.mumu_vm_var.set(msg)
            return

        labels: list[str] = []
        for vm in vms:
            lbl = vm.display_label
            labels.append(lbl)
            self._mumu_vm_label_to_index[lbl] = vm.index
        if len(vms) > 1:
            all_lbl = f"Tất cả máy ảo MuMu ({len(vms)} máy)"
            labels.append(all_lbl)
            self._mumu_vm_label_to_index[all_lbl] = "__ALL__"

        self.mumu_vm_combo.configure(values=labels)
        saved_idx = getattr(self, "_saved_mumu_vm_index", "")
        chosen = next((lbl for lbl, idx in self._mumu_vm_label_to_index.items() if idx == saved_idx), labels[0])
        self.mumu_vm_var.set(chosen)

    def refresh_mumu_vms(self, async_load: bool = True):
        """Reload the list of existing MuMuPlayer VMs without modifying any VM or proxy."""
        def _worker():
            try:
                if find_mumu_manager() is None:
                    self.ui_events.put(("mumu_vms_loaded", ([], "(Chưa cài MuMuPlayer)")))
                    return
                vms = MuMuController().list_vms()
                self.ui_events.put(("mumu_vms_loaded", (vms, "")))
            except Exception as err:
                self.ui_events.put(("mumu_vms_loaded", ([], f"(Không đọc được MuMu: {err})")))

        if async_load:
            threading.Thread(target=_worker, daemon=True).start()
        else:
            _worker()

    def start_mumu_chrome_signup(self, open_all: bool = False):
        """Launch existing MuMuPlayer VM(s) keeping static proxies untouched, open Chrome, and go to tiktok.com/signup."""
        if getattr(self, "automation_running", False):
            self.notice.set("Đang có tiến trình chạy. Hãy chờ hoàn tất.")
            return
        if find_mumu_manager() is None:
            messagebox.showerror(
                "Không tìm thấy MuMuPlayer",
                "Không tìm thấy MuMuManager.exe tại C:\\Program Files\\Netease\\MuMuPlayer.",
                parent=self.root,
            )
            return

        selected_idx = self._selected_mumu_vm_index()
        run_all = bool(open_all or selected_idx == "__ALL__")
        vm_index = None if run_all else selected_idx

        reg_path = BASE / "reg.txt"
        reg_accounts: list[tuple[str, str, str, str]] = []
        if reg_path.exists() and count_registration_rows(reg_path) > 0:
            try:
                if run_all:
                    rows = read_all_registrations(reg_path)
                    reg_accounts = [(row.exact_email, row.password, row.clean_line, row.raw_line) for row in rows]
                else:
                    first_row = read_first_registration(reg_path)
                    reg_accounts = [(first_row.exact_email, first_row.password, first_row.clean_line, first_row.raw_line)]
            except (OSError, ValueError, UnicodeError) as error:
                messagebox.showerror(
                    "Không đọc được reg.txt",
                    f"{error} Kiểm tra reg.txt có dữ liệu theo dạng email|mật khẩu|... ({type(error).__name__}).",
                    parent=self.root,
                )
                return

        proxy_mode = self.proxy_mode_var.get() if hasattr(self, "proxy_mode_var") else "static"
        use_xoay_mode = proxy_mode == "xoay_exe"

        static_proxies = []
        xoay_key = ""
        xoay_exe_path = str(DEFAULT_XOAY_EXE_PATH)
        xoay_network = DEFAULT_XOAY_NETWORK
        xoay_ttl = DEFAULT_XOAY_TTL_SECONDS

        if use_xoay_mode:
            xoay_key = self.xoay_key_var.get().strip() if hasattr(self, "xoay_key_var") else ""
            xoay_exe_path = (
                self.xoay_exe_var.get().strip() if hasattr(self, "xoay_exe_var") else str(DEFAULT_XOAY_EXE_PATH)
            )
            xoay_network = (
                self.xoay_network_var.get().strip() if hasattr(self, "xoay_network_var") else DEFAULT_XOAY_NETWORK
            )
            try:
                xoay_ttl = max(60, int(self.xoay_ttl_var.get() or DEFAULT_XOAY_TTL_SECONDS))
            except (TypeError, ValueError):
                xoay_ttl = DEFAULT_XOAY_TTL_SECONDS
            if not xoay_key:
                messagebox.showerror(
                    "Chưa nhập Key Xoay.exe",
                    "Bạn đang chọn chế độ Proxy xoay (Xoay.exe) nhưng chưa nhập Key. Hãy dán Key rồi bấm Lưu cấu hình Xoay.",
                    parent=self.root,
                )
                return
            if not Path(xoay_exe_path).is_file():
                messagebox.showerror(
                    "Không tìm thấy Xoay.exe",
                    f"Không tìm thấy file Xoay.exe tại:\n{xoay_exe_path}",
                    parent=self.root,
                )
                return
            self.save_xoay_settings()
        else:
            proxy_path = BASE / "proxies.txt"
            if proxy_path.exists():
                try:
                    static_proxies = parse_proxies_text(proxy_path.read_text(encoding="utf-8-sig"))
                except (OSError, UnicodeError, ValueError) as err:
                    messagebox.showerror("Lỗi định dạng proxies.txt", str(err), parent=self.root)
                    return

        use_option1 = bool(reg_accounts and (use_xoay_mode or static_proxies))
        template_idx = (selected_idx if (selected_idx and selected_idx != "__ALL__") else "0")

        # Không import trước toàn bộ reg.txt vào bảng; chỉ import lần lượt từng email khi tới lượt chạy.
        if not use_option1 and reg_accounts and not run_all:
            try:
                self.store.import_text(reg_accounts[0][0])
                self.refresh()
            except Exception:
                pass

        self.stop_batch_requested = False
        self._set_controls_busy(True, is_batch=bool(run_all and use_option1))
        if use_option1 and use_xoay_mode:
            self.notice.set(
                f"Phương án 1 (Proxy Xoay Xoay.exe — Mạng {xoay_network}, Tỉnh bất kì, sống {xoay_ttl}s): "
                f"Clone Template #{template_idx} → chạy lần lượt {len(reg_accounts)} email → xong 1 acc & tắt MuMu sẽ tự xoay IP mới..."
            )
        elif use_option1:
            self.notice.set(
                f"Phương án 1: Clone Template MuMu #{template_idx} → Random thiết bị → xoay {len(static_proxies)} proxy tĩnh "
                f"(proxies.txt) cho {len(reg_accounts)} email → Chrome ẩn danh → xóa VM tạm sau mỗi acc..."
            )
        elif reg_accounts:
            self.notice.set(
                "Đang mở MuMuPlayer (giữ nguyên proxy tĩnh) → Chrome ẩn danh (Incognito) → tiktok.com/signup, "
                "đăng ký tự động, lưu Excel từng bước, xóa cache/cookie Chrome & tắt MuMu..."
            )
        else:
            self.notice.set(
                "Đang mở MuMuPlayer (giữ nguyên proxy tĩnh) → Chrome ẩn danh (Incognito) → tiktok.com/signup, chọn ngày sinh ngẫu nhiên (ngày 1–28, tháng 1–12, năm 1990–2005) & bấm Next..."
            )

        registered_log = self.store.root / "registered.txt"
        failed_log = self.store.root / "failed.txt"
        run_log_path = self.store.root / "run.log"

        def _mark_store_status(email_addr: str, status_val: str) -> None:
            if not email_addr:
                return
            try:
                rec = next((r for r in self.store.records if r["email"] == email_addr.strip().lower()), None)
                if rec is None:
                    self.store.import_text(email_addr)
                    rec = next((r for r in self.store.records if r["email"] == email_addr.strip().lower()), None)
                if rec is not None:
                    self.store.set_status(rec["id"], status_val)
            except Exception:
                pass

        def _finalize_session(session, raw_line: str | None, password_val: str | None) -> None:
            if not session.email:
                return
            if session.username_submitted or session.otp_submitted:
                _mark_store_status(session.email, STATUSES[1])
                bday_str = f"{session.birthday:%d/%m/%Y}" if session.birthday else ""
                tiktok_pass = (password_val + "@123") if password_val else ""
                try:
                    append_line_atomic(
                        registered_log,
                        f"{session.email}|{tiktok_pass}|{session.username}|{bday_str}|{session.proxy}|MuMu #{session.vm_index}",
                    )
                except Exception:
                    pass
                if raw_line:
                    try:
                        remove_first_registration_line(reg_path, raw_line)
                    except Exception:
                        pass

        def _worker():
            try:
                if use_option1:
                    class _StopProxy:
                        def is_set(_self):
                            return bool(getattr(self, "stop_batch_requested", False))

                    def _on_acc_start(email_addr: str):
                        self.ui_events.put(("ensure_account", email_addr))

                    def _on_acc_done(res):
                        _mark_store_status(res.email, STATUSES[1] if res.succeeded else STATUSES[2])
                        self.ui_events.put(("refresh", None))

                    report = run_batch_pipeline(
                        accounts=reg_accounts,
                        proxies=static_proxies,
                        proxy_mode="xoay_exe" if use_xoay_mode else "static",
                        xoay_exe_path=xoay_exe_path,
                        xoay_key=xoay_key,
                        xoay_network=xoay_network,
                        xoay_ttl_seconds=xoay_ttl,
                        template_index=template_idx,
                        url=TIKTOK_SIGNUP_URL,
                        otp_screen_timeout=float(self.captcha_wait_var.get() if hasattr(self, "captcha_wait_var") else 120),
                        pause_between_accounts=float(self.delay_var.get() if hasattr(self, "delay_var") else 3),
                        reg_file_path=reg_path,
                        registered_log_path=registered_log,
                        failed_log_path=failed_log,
                        tracker=self.tracker,
                        log_path=run_log_path,
                        on_tracker_updated=lambda: self.ui_events.put(("refresh", None)),
                        on_reg_updated=lambda: self.ui_events.put(("reg_updated", None)),
                        on_account_start=_on_acc_start,
                        on_account_done=_on_acc_done,
                        on_progress=lambda m: self._emit_ui("progress", m),
                        stop_event=_StopProxy(),
                    )
                    summary = (
                        f"Hoàn tất Phương án 1 (Template #{report.template_index}): "
                        f"Thành công {report.succeeded}/{report.total} ({report.success_rate:.1f}%) | "
                        f"Thất bại {report.failed}/{report.total} ({report.failure_rate:.1f}%). Đã xóa sạch VM tạm & lưu Excel."
                    )
                elif run_all:
                    sessions = open_all_mumu_chrome_signup(
                        url=TIKTOK_SIGNUP_URL,
                        accounts=reg_accounts or None,
                        reg_file_path=reg_path,
                        failed_log_path=failed_log,
                        tracker=self.tracker,
                        log_path=run_log_path,
                        on_tracker_updated=lambda: self.ui_events.put(("refresh", None)),
                        on_reg_updated=lambda: self.ui_events.put(("reg_updated", None)),
                        on_progress=lambda m: self._emit_ui("progress", m),
                    )
                    details = []
                    for pos, s in enumerate(sessions):
                        if pos < len(reg_accounts):
                            _finalize_session(s, reg_accounts[pos][3], reg_accounts[pos][1])
                        parts = []
                        if s.birthday is not None:
                            parts.append(f"{s.birthday:%d/%m/%Y}")
                        if s.email:
                            parts.append(s.email)
                        if s.username:
                            parts.append(f"@{s.username}")
                        elif s.otp_code:
                            parts.append(f"OTP:{s.otp_code}")
                        if parts:
                            details.append(f"#{s.vm_index}: {' / '.join(parts)}")
                    detail_suffix = f" | {'; '.join(details)}" if details else ""
                    summary = (
                        f"Đã hoàn tất trên {len(sessions)} máy ảo MuMuPlayer → Chrome → {TIKTOK_SIGNUP_URL}"
                        f"{detail_suffix} (đã lưu Excel & giữ nguyên proxy tĩnh)."
                    )
                else:
                    email_val, password_val, reg_line_val, raw_line_val = (
                        reg_accounts[0] if reg_accounts else (None, None, None, None)
                    )
                    session = open_mumu_chrome_signup(
                        vm_index=vm_index,
                        url=TIKTOK_SIGNUP_URL,
                        email=email_val,
                        password=password_val,
                        registration_line=reg_line_val,
                        raw_reg_line=raw_line_val,
                        reg_file_path=reg_path,
                        failed_log_path=failed_log,
                        tracker=self.tracker,
                        log_path=run_log_path,
                        on_tracker_updated=lambda: self.ui_events.put(("refresh", None)),
                        on_reg_updated=lambda: self.ui_events.put(("reg_updated", None)),
                        on_progress=lambda m: self._emit_ui("progress", m),
                    )
                    _finalize_session(session, raw_line_val, password_val)
                    suffix_parts = []
                    if session.birthday is not None:
                        suffix_parts.append(f"Ngày sinh: {session.birthday:%d/%m/%Y}")
                    if session.email:
                        suffix_parts.append(f"Email: {session.email}")
                    if session.password_filled:
                        suffix_parts.append("Mật khẩu (+@123)")
                    if session.otp_code:
                        suffix_parts.append(f"OTP: {session.otp_code}")
                    if session.username:
                        suffix_parts.append(f"Username: @{session.username}")
                    detail_suffix = (" | " + " → ".join(suffix_parts)) if suffix_parts else ""
                    summary = (
                        f"Hoàn tất MuMu #{session.vm_index} ({session.vm_name}) → Chrome ({session.chrome_package})"
                        f"{detail_suffix} (đã lưu Excel & giữ nguyên proxy tĩnh)."
                    )
                self._emit_ui("mumu_chrome_done", summary)
            except MuMuError as err:
                if not use_option1 and reg_accounts:
                    _mark_store_status(reg_accounts[0][0], STATUSES[2])
                    try:
                        append_unique_line_atomic(failed_log, reg_accounts[0][3])
                    except Exception:
                        pass
                self.ui_events.put(("refresh", None))
                self._emit_ui("batch_error", str(err))
            except Exception as err:
                if not use_option1 and reg_accounts:
                    _mark_store_status(reg_accounts[0][0], STATUSES[2])
                    try:
                        append_unique_line_atomic(failed_log, reg_accounts[0][3])
                    except Exception:
                        pass
                self.ui_events.put(("refresh", None))
                self._emit_ui("batch_error", f"Lỗi mở MuMuPlayer/Chrome ({type(err).__name__}): {err}")

        threading.Thread(target=_worker, daemon=True).start()

    def _gpm_api_url(self) -> str:
        val = self.gpm_api_url_var.get().strip() if hasattr(self, "gpm_api_url_var") else ""
        return val or DEFAULT_GPM_API_URL

    # ---------------- Table & Manual Controls ----------------

    def refresh(self):
        selected = self.tree.selection()
        checked = getattr(self, "checked_ids", None)
        if checked is None:
            checked = set()
            self.checked_ids = checked
        valid_ids = {r["id"] for r in self.store.records}
        checked.intersection_update(valid_ids)

        self.tree.delete(*self.tree.get_children())
        tracker = getattr(self, "tracker", None)
        for record in self.store.records:
            mark = "☑" if record["id"] in checked else "☐"
            info = tracker.get(record["email"]) if tracker is not None else None
            if info:
                uname = info.get("username", "")
                proxy = info.get("proxy", "")
                live = info.get("live_status", STATUS_UNKNOWN)
                note = info.get("note", "")
                stage = info.get("stage", "")
                reuse = info.get("reusable", "")
                detail = " | ".join(part for part in (stage, f"Dùng lại: {reuse}" if reuse else "", note) if part)
                values = (mark, record["email"], record["status"], uname, proxy, live, detail)
            else:
                values = (mark, record["email"], record["status"], "", "", "", "")
            self.tree.insert("", "end", iid=record["id"], values=values)

        kept_sel = [iid for iid in selected if self.tree.exists(iid)]
        if kept_sel:
            self.tree.selection_set(kept_sel)
        self._update_check_header_and_delete_label()
        self.notice.set(
            f"Có {len(self.store.records)} email (đã tick {len(checked)}). "
            "Tick ô đầu dòng hoặc bấm 'Chọn dòng lỗi' để xóa hàng loạt."
        )
        self._update_tracker_summary()

    def _update_check_header_and_delete_label(self):
        checked = getattr(self, "checked_ids", set())
        total = len(self.store.records) if hasattr(self, "store") else 0
        if hasattr(self, "tree"):
            all_checked = total > 0 and len(checked) >= total
            try:
                self.tree.heading("select", text="☑" if all_checked else "☐")
            except Exception:
                pass
        if hasattr(self, "delete_button"):
            cnt = len(checked)
            label = f"Xóa {cnt} email đã chọn" if cnt > 0 else "Xóa email + profile"
            try:
                self.delete_button.configure(text=label)
            except Exception:
                pass

    def _on_tree_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        col = self.tree.identify_column(event.x)
        if region == "cell" and col == "#1":
            row_id = self.tree.identify_row(event.y)
            if row_id:
                self.toggle_row_check(row_id)
                return "break"
        return None

    def toggle_row_check(self, row_id: str):
        checked = getattr(self, "checked_ids", None)
        if checked is None:
            checked = set()
            self.checked_ids = checked
        if row_id in checked:
            checked.remove(row_id)
            mark = "☐"
        else:
            checked.add(row_id)
            mark = "☑"
        if hasattr(self, "tree") and self.tree.exists(row_id):
            self.tree.set(row_id, "select", mark)
        self._update_check_header_and_delete_label()
        if hasattr(self, "notice"):
            self.notice.set(f"Đang chọn {len(checked)} email.")

    def toggle_select_all_rows(self):
        checked = getattr(self, "checked_ids", None)
        if checked is None:
            checked = set()
            self.checked_ids = checked
        all_ids = [r["id"] for r in self.store.records]
        if all_ids and len(checked) >= len(all_ids):
            checked.clear()
        else:
            checked.update(all_ids)
        for rid in all_ids:
            if hasattr(self, "tree") and self.tree.exists(rid):
                self.tree.set(rid, "select", "☑" if rid in checked else "☐")
        self._update_check_header_and_delete_label()
        if hasattr(self, "notice"):
            self.notice.set(f"Đang chọn {len(checked)}/{len(all_ids)} email.")

    def clear_checked_rows(self):
        checked = getattr(self, "checked_ids", None)
        if checked is None:
            self.checked_ids = set()
            checked = self.checked_ids
        checked.clear()
        if hasattr(self, "tree"):
            for rid in self.tree.get_children():
                self.tree.set(rid, "select", "☐")
            self.tree.selection_remove(*self.tree.selection())
        self._update_check_header_and_delete_label()
        if hasattr(self, "notice"):
            self.notice.set("Đã bỏ chọn tất cả email.")

    def select_failed_rows(self):
        """Tick tất cả các dòng có trạng thái Đăng ký lỗi hoặc Cần kiểm tra."""
        checked = getattr(self, "checked_ids", None)
        if checked is None:
            checked = set()
            self.checked_ids = checked
        checked.clear()
        tracker = getattr(self, "tracker", None)
        for record in self.store.records:
            info = tracker.get(record["email"]) if tracker is not None else None
            live = (info or {}).get("live_status", "")
            is_failed = live == STATUS_REG_FAILED or record.get("status") == STATUSES[2]
            if is_failed:
                checked.add(record["id"])
            if hasattr(self, "tree") and self.tree.exists(record["id"]):
                self.tree.set(record["id"], "select", "☑" if record["id"] in checked else "☐")
        self._update_check_header_and_delete_label()
        if hasattr(self, "notice"):
            if checked:
                self.notice.set(f"Đã tick {len(checked)} dòng bị lỗi. Bấm 'Xóa {len(checked)} email đã chọn' để xóa một lượt.")
            else:
                self.notice.set("Không có dòng nào bị lỗi trong danh sách.")

    def _update_tracker_summary(self):
        tracker = getattr(self, "tracker", None)
        summary_var = getattr(self, "tracker_summary", None)
        if tracker is None or summary_var is None:
            return
        items = tracker.all_records()
        live_cnt = sum(1 for r in items if r.get("live_status") in (LIVE_NEW, LIVE_STABLE))
        dead_cnt = sum(1 for r in items if r.get("live_status") == STATUS_DEAD)
        fail_cnt = sum(1 for r in items if r.get("live_status") == STATUS_REG_FAILED)
        summary_var.set(f"Tổng theo dõi Excel: {len(items)} | Live: {live_cnt} | Đã Die: {dead_cnt} | Lỗi ĐK: {fail_cnt}")

    def selected(self):
        selection = self.tree.selection()
        if not selection:
            checked = getattr(self, "checked_ids", set())
            if checked:
                rec = next((r for r in self.store.records if r["id"] in checked), None)
                if rec is not None:
                    return rec
            messagebox.showinfo("Chọn email", "Hãy chọn một email trong danh sách.", parent=self.root)
            return None
        return next(record for record in self.store.records if record["id"] == selection[0])

    def selected_records(self) -> list[dict]:
        """Return all checked records, or multi-highlighted records, or the single selected record."""
        checked = getattr(self, "checked_ids", None)
        if checked:
            records = [r for r in self.store.records if r["id"] in checked]
            if records:
                return records
        tree = getattr(self, "tree", None)
        if tree is not None:
            try:
                sel = tree.selection()
            except Exception:
                sel = ()
            if isinstance(sel, (list, tuple)) and len(sel) > 1:
                sel_set = set(sel)
                records = [r for r in self.store.records if r["id"] in sel_set]
                if records:
                    return records
        single = self.selected()
        return [single] if single else []

    def selection_changed(self, _event=None):
        selection = self.tree.selection()
        if selection:
            try:
                st = self.tree.set(selection[0], "status")
                if st:
                    self.status.set(st)
            except Exception:
                pass

    def import_text(self, text):
        try:
            count = self.store.import_text(text)
        except (ValueError, OSError) as error:
            messagebox.showerror("Không thể nhập danh sách", str(error), parent=self.root)
            return False
        self.refresh()
        self.notice.set(f"Đã thêm {count} email mới; bỏ qua email trùng. Tổng: {len(self.store.records)}.")
        return True

    def import_input(self):
        if self.import_text(self.input.get("1.0", "end")):
            self.input.delete("1.0", "end")

    def import_file(self):
        filename = filedialog.askopenfilename(
            parent=self.root,
            title="Chọn tệp chỉ chứa email",
            filetypes=[("Danh sách email", "*.txt"), ("Tất cả", "*.*")],
        )
        if filename:
            try:
                text = Path(filename).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as error:
                messagebox.showerror("Không đọc được tệp", str(error), parent=self.root)
                return
            self.import_text(text)

    def copy_email(self):
        record = self.selected()
        if record:
            self.root.clipboard_clear()
            self.root.clipboard_append(record["email"])
            self.notice.set("Đã sao chép email đã chọn.")

    def save_status(self):
        record = self.selected()
        if record:
            try:
                self.store.set_status(record["id"], self.status.get())
            except (OSError, ValueError) as error:
                messagebox.showerror("Không lưu được trạng thái", str(error), parent=self.root)
                return
            self.refresh()

    def delete_selected(self):
        if getattr(self, "automation_running", False):
            self.notice.set("Chờ thao tác Chrome hiện tại hoàn tất trước khi xóa profile.")
            return
        records = self.selected_records()
        if not records:
            return
        if len(records) == 1:
            record = records[0]
            prompt = (
                f"Xóa {record['email']} khỏi danh sách và xóa toàn bộ dữ liệu profile Chrome của email này? "
                "Không thể hoàn tác. Hãy đóng Chrome của profile này trước."
            )
        else:
            preview = "\n".join(f"- {r['email']}" for r in records[:8])
            more = f"\n... và {len(records) - 8} email khác." if len(records) > 8 else ""
            prompt = (
                f"Xóa {len(records)} email đã chọn khỏi danh sách, kèm toàn bộ dữ liệu profile Chrome & dòng Excel?\n\n"
                f"{preview}{more}\n\nKhông thể hoàn tác."
            )
        if not messagebox.askyesno("Xác nhận xóa email và profile", prompt, parent=self.root):
            return

        deleted_count = 0
        active_emails: list[str] = []
        errors: list[str] = []
        checked = getattr(self, "checked_ids", None)

        for record in records:
            try:
                profile = self.store.profile_path(record["id"])
                if profile_is_active(profile):
                    active_emails.append(record["email"])
                    continue
                self.store.delete_account(record["id"])
                if hasattr(self, "tracker"):
                    self.tracker.remove(record["email"])
                if checked is not None:
                    checked.discard(record["id"])
                deleted_count += 1
            except (OSError, ValueError, RuntimeError) as error:
                errors.append(f"{record['email']}: {error}")

        if active_emails:
            messagebox.showerror(
                "Profile đang được Chrome sử dụng",
                "Đóng tất cả cửa sổ Chrome đang dùng các profile sau rồi thử xóa lại:\n"
                + "\n".join(active_emails[:10]),
                parent=self.root,
            )
        if errors:
            messagebox.showerror(
                "Không xóa được một số email/profile",
                "\n".join(errors[:10]),
                parent=self.root,
            )
        if deleted_count > 0:
            self.refresh()
            self.notice.set(
                "Đã xóa email và dữ liệu profile Chrome tương ứng."
                if deleted_count == 1
                else f"Đã xóa {deleted_count} email cùng dữ liệu profile & dòng Excel tương ứng."
            )

    def reopen_selected_channel(self):
        """Reopen https://www.tiktok.com in ShardBrowser or GPMLogin for an already-created profile."""
        if getattr(self, "automation_running", False):
            self.notice.set("Đang chạy tự động. Hãy chờ hoàn tất trước khi mở kênh.")
            return
        record = self.selected()
        if not record:
            return
        profile = self.store.profile_path(record["id"])
        profile.mkdir(parents=True, exist_ok=True)
        engine = self._selected_browser_engine()
        info = self.tracker.get(record["email"]) if hasattr(self, "tracker") else None
        ext_id = (info or {}).get("profile_id", "") if isinstance(info, dict) else ""

        if engine == ENGINE_GPM_CORE:
            executable = find_gpm_chromium_core()
            if not executable:
                messagebox.showerror(
                    "Không tìm thấy GPMLogin Browser Core",
                    "Không tìm thấy chrome.exe trong thư mục gpm_browser của GPMLogin.",
                    parent=self.root,
                )
                return
            cmd = [
                str(executable),
                f"--user-data-dir={profile.resolve()}",
                "--no-first-run",
                "--no-default-browser-check",
                "--new-window",
                "https://www.tiktok.com",
            ]
            try:
                subprocess.Popen(cmd)
                self.notice.set(f"Đã mở lại GPMLogin Core cho {record['email']}.")
            except OSError as err:
                messagebox.showerror("Không mở được trình duyệt", str(err), parent=self.root)
            return

        # For ShardBrowser or GPMLogin API, launch in background thread so UI never freezes.
        gpm_url = self._gpm_api_url()
        existing_id = ext_id if ext_id and ext_id != record["id"] else ""
        self.notice.set(f"Đang mở lại trình duyệt ({engine}) cho {record['email']}...")

        def _reopen_worker():
            try:
                launch_managed_browser(
                    engine,
                    profile_dir=profile,
                    email=record["email"],
                    proxy=None,
                    gpm_api_url=gpm_url,
                    existing_profile_id=existing_id,
                    on_progress=lambda m: self._emit_ui("progress", m),
                )
                self._emit_ui("progress", f"Đã mở lại {engine} cho {record['email']}.")
            except BrowserEngineError as err:
                self._emit_ui("batch_error", str(err))

        threading.Thread(target=_reopen_worker, daemon=True).start()

    # ---------------- Legacy / Manual Single Open ----------------

    def _resolve_chrome(self):
        executable = find_chrome()
        if executable is None:
            executable = filedialog.askopenfilename(
                parent=self.root, title="Chọn chrome.exe", filetypes=[("Chrome", "chrome.exe")]
            )
        return executable or None

    def _set_controls_busy(self, busy: bool, is_batch: bool = False):
        self.automation_running = busy
        btn_state = "disabled" if busy else "normal"
        self.open_button.configure(state=btn_state)
        self.delete_button.configure(state=btn_state)
        for attr in (
            "batch_button",
            "single_auto_button",
            "reopen_tiktok_button",
            "check_all_button",
            "check_one_button",
            "open_mumu_chrome_button",
            "refresh_mumu_button",
        ):
            if hasattr(self, attr):
                getattr(self, attr).configure(state=btn_state)
        if hasattr(self, "batch_button") and isinstance(self.batch_button, tk.Button):
            self.batch_button.configure(bg="#9CA3AF" if busy else "#16A34A")
        if hasattr(self, "single_auto_button") and isinstance(self.single_auto_button, tk.Button):
            self.single_auto_button.configure(bg="#9CA3AF" if busy else "#2563EB")
        if hasattr(self, "open_mumu_chrome_button") and isinstance(self.open_mumu_chrome_button, tk.Button):
            self.open_mumu_chrome_button.configure(bg="#9CA3AF" if busy else "#0D9488")
        if hasattr(self, "stop_batch_button"):
            can_stop = bool(busy and is_batch)
            self.stop_batch_button.configure(state="normal" if can_stop else "disabled")
            if isinstance(self.stop_batch_button, tk.Button):
                self.stop_batch_button.configure(bg="#DC2626" if can_stop else "#9CA3AF")

    def open_profile(self):
        if getattr(self, "automation_running", False):
            self.notice.set("Đang xử lý Chrome. Chờ thao tác hiện tại hoàn tất.")
            return
        if hasattr(self, "browser_engine_var") and self._selected_browser_engine() == ENGINE_MUMU_CHROME:
            self.start_mumu_chrome_signup(open_all=False)
            return
        password = None
        registration_line = None
        registration_path = BASE / "reg.txt"
        if registration_path.exists():
            try:
                account = read_first_registration(registration_path)
                self.store.import_text(account.email)
            except (OSError, ValueError, UnicodeError) as error:
                messagebox.showerror(
                    "Không đọc được reg.txt",
                    f"{error} Kiểm tra reg.txt có dữ liệu theo dạng email|mật khẩu|... ({type(error).__name__}).",
                    parent=self.root,
                )
                return
            record = next(record for record in self.store.records if record["email"] == account.email)
            password = account.password
            registration_line = account.raw_line
            self.refresh()
            self.tree.selection_set(record["id"])
            self.tree.see(record["id"])
        else:
            record = self.selected()
        if not record:
            return
        if hasattr(self, "browser_engine_var"):
            engine = self._selected_browser_engine()
            gpm_url = self._gpm_api_url()
            profile = self.store.profile_path(record["id"])
            profile.mkdir(parents=True, exist_ok=True)
            self._set_controls_busy(True, is_batch=False)
            self.notice.set(f"Đang mở trình duyệt ({engine}) và điền thông tin cho {record['email']}...")
            threading.Thread(
                target=self._open_managed_and_fill,
                args=(engine, gpm_url, profile, record["email"], password, registration_line),
                daemon=True,
            ).start()
            return
        executable = self._resolve_chrome()
        if not executable:
            return
        try:
            profile = self.store.profile_path(record["id"])
            profile.mkdir(parents=True, exist_ok=True)
            devtools_endpoint = profile / "DevToolsActivePort"
            active = profile_is_active(profile)
            if active and not devtools_endpoint.is_file():
                messagebox.showerror(
                    "Profile đang được Chrome sử dụng",
                    "Chrome đã mở profile này nhưng không thể khởi động kết nối tự động. "
                    "Đóng cửa sổ Chrome của profile rồi bấm Mở Chrome lại.",
                    parent=self.root,
                )
                return
            if not active:
                devtools_endpoint.unlink(missing_ok=True)
                disable_chrome_password_bubble(profile)
                subprocess.Popen(chrome_command(executable, profile, automation=True))
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror("Không mở được Chrome", str(error), parent=self.root)
            return
        self._set_controls_busy(True, is_batch=False)
        self.notice.set(f"Đang mở Chrome và điền thông tin cho {record['email']}...")
        threading.Thread(
            target=self.fill_birthday,
            args=(profile, record["email"], password, registration_line),
            daemon=True,
        ).start()

    def _open_managed_and_fill(self, engine, gpm_url, profile, email, password=None, registration_line=None):
        def report_progress(message):
            full = f"{email}: {message}"
            self._append_run_log(full)
            self.birthday_results.put((full, False))

        try:
            session = launch_managed_browser(
                engine,
                profile_dir=profile,
                email=email,
                proxy=None,
                gpm_api_url=gpm_url,
                on_progress=report_progress,
            )
        except BrowserEngineError as err:
            msg = f"{email}: {err}"
            self._append_run_log(f"[ERROR] {msg}")
            self.birthday_results.put((msg, True))
            return
        self.fill_birthday(
            session.profile_dir,
            email,
            password=password,
            registration_line=registration_line,
            cdp_url=session.cdp_url,
        )

    def fill_birthday(self, profile, email, password=None, registration_line=None, cdp_url=None):
        def report_progress(message):
            full = f"{email}: {message}"
            self._append_run_log(full)
            self.birthday_results.put((full, False))

        report_progress("Đang khởi động Playwright và chờ kết nối trình duyệt...")
        failed = False
        try:
            extra_kwargs = {}
            if registration_line is not None:
                extra_kwargs["complete_username"] = True
            if cdp_url is not None:
                extra_kwargs["cdp_url"] = cdp_url
            birthday = fill_profile_birthday(
                profile,
                email,
                password,
                registration_line=registration_line,
                on_progress=report_progress,
                **extra_kwargs,
            )
            fields_message = (
                " Đã điền email, mật khẩu từ reg.txt với đuôi @123, bấm Send code và xác nhận đồng hồ."
                if password is not None
                else " Đã điền email đã chọn."
            )
            if registration_line is not None:
                fields_message += " Đã đọc mail Server V2, điền mã 6 số, bấm Next và hoàn tất tạo Username."
            message = (
                f"{email}: đã chọn ngày sinh {birthday:%d/%m/%Y}.{fields_message} "
                "Bạn tiếp tục hoàn tất đăng ký trong Chrome."
            )
        except ImportError:
            failed = True
            message = "Thiếu Playwright. Chạy: python -m pip install -r requirements.txt rồi mở lại ứng dụng."
        except (ChromeConnectionError, SendCodeError, MailVerificationError, SignupCompletionError) as error:
            failed = True
            message = f"{email}: {error}"
        except Exception as error:
            failed = True
            message = (
                f"{email}: không hoàn tất điền thông tin ({type(error).__name__}). "
                "Kiểm tra kết nối Chrome, trang TikTok và các trường trên trang. "
                "Đóng Chrome của profile này rồi bấm mở lại nếu kết nối bị lỗi."
            )
        self._append_run_log(f"[{'ERROR' if failed else 'DONE'}] {message}")
        self.birthday_results.put((message, True) if failed else message)

    def poll_birthday_results(self):
        try:
            message = self.birthday_results.get_nowait()
        except queue.Empty:
            pass
        else:
            if isinstance(message, tuple) and not message[1]:
                self.notice.set(message[0])
            else:
                failed = isinstance(message, tuple)
                if failed:
                    message = message[0]
                self.notice.set(message)
                self._set_controls_busy(False)
                if failed:
                    messagebox.showerror("Không hoàn tất tự điền", message, parent=self.root)
        self.root.after(150, self.poll_birthday_results)

    # ---------------- Full End-to-End & Batch Automation ----------------

    def request_stop_batch(self):
        self.stop_batch_requested = True
        self.stop_batch_button.configure(state="disabled")
        self.notice.set("Đã nhận lệnh dừng — công cụ sẽ dừng ngay sau khi xong tài khoản hiện tại.")

    def start_auto_registration(self, batch: bool = True):
        if getattr(self, "automation_running", False):
            self.notice.set("Đang có tiến trình chạy. Hãy chờ hoàn tất.")
            return
        engine = self._selected_browser_engine()
        if engine == ENGINE_MUMU_CHROME:
            self.start_mumu_chrome_signup(open_all=batch)
            return
        reg_path = BASE / "reg.txt"
        if count_registration_rows(reg_path) == 0:
            messagebox.showinfo(
                "Chưa có tài khoản trong reg.txt",
                "Hãy dán danh sách tài khoản (email|mật khẩu|...) và bấm 'Lưu vào reg.txt' trước khi chạy.",
                parent=self.root,
            )
            return

        # Validate proxies.txt upfront if present
        proxy_path = BASE / "proxies.txt"
        if proxy_path.exists():
            try:
                parse_proxies_text(proxy_path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, ValueError) as err:
                messagebox.showerror("Lỗi định dạng proxies.txt", str(err), parent=self.root)
                return

        gpm_api_url = self._gpm_api_url()
        if engine == ENGINE_MUMU_ANDROID12:
            if find_mumu_manager() is None:
                messagebox.showerror(
                    "Không tìm thấy MuMuPlayer",
                    "Không tìm thấy MuMuManager.exe tại C:\\Program Files\\Netease\\MuMuPlayer.",
                    parent=self.root,
                )
                return
            xapk_path = BASE / "apk" / DEFAULT_XAPK_NAME
            if not xapk_path.is_file():
                messagebox.showerror(
                    "Không tìm thấy file TikTok Asia APK",
                    f"Không tìm thấy file:\n{xapk_path}",
                    parent=self.root,
                )
                return
        if engine == ENGINE_GPM_CORE and find_gpm_chromium_core() is None:
            messagebox.showerror(
                "Không tìm thấy GPMLogin Browser Core",
                "Không tìm thấy chrome.exe trong thư mục GPMLogin\\gpm_browser. "
                "Hãy chọn 'ShardBrowser' hoặc kiểm tra cài đặt GPMLogin.",
                parent=self.root,
            )
            return
        if engine == ENGINE_SHARDBROWSER:
            try:
                import shardx  # noqa: F401
            except ImportError:
                messagebox.showerror(
                    "Chưa cài ShardBrowser (shardx)",
                    "Chạy lệnh: python -m pip install shardx rồi mở lại ứng dụng.",
                    parent=self.root,
                )
                return

        self.stop_batch_requested = False
        close_after = bool(self.close_after_var.get())
        delay_sec = max(1, int(self.delay_var.get() or 3))
        captcha_wait = max(30, int(self.captcha_wait_var.get() or 120))

        self._set_controls_busy(True, is_batch=batch)
        threading.Thread(
            target=self._batch_worker,
            args=(None, batch, close_after, delay_sec, captcha_wait, engine, gpm_api_url),
            daemon=True,
        ).start()

    def _append_run_log(self, message: str):
        """Append safe progress/error lines (no passwords/tokens) to data/run.log."""
        try:
            store = getattr(self, "store", None)
            log_dir = store.root if store is not None else (BASE / "data")
            append_line_atomic(log_dir / "run.log", f"[{now_text()}] {message}")
        except Exception:
            pass

    def _emit_ui(self, kind: str, payload=None):
        if kind in ("progress", "batch_error", "batch_done", "mumu_chrome_done") and isinstance(payload, str):
            self._append_run_log(payload)
        elif kind == "account_finished" and isinstance(payload, dict):
            self._append_run_log(
                f"[{payload.get('reg_result', '')}] {payload.get('email', '')} | "
                f"{payload.get('stage', '')} | {payload.get('note', '')}"
            )
        self.ui_events.put((kind, payload))

    @staticmethod
    def _stage_fields(key: str, *, failed: bool = False, error: str = "") -> dict:
        """Excel columns describing how far an account got (and whether it can be reused)."""
        if failed:
            text, reusable = failure_info(key, error)
        elif key == S_DONE:
            text, reusable = stage_label(key), REUSE_DONE
        else:
            text, reusable = stage_label(key), REUSE_RUNNING
        return {"stage": f"[{now_text()[11:]}] {text}", "reusable": reusable}

    def _record_stage(self, account, tiktok_pass, profile_id, proxy_label, key, *, failed=False, error=""):
        """Write the account's latest stage straight into the Excel tracker (never raises).

        Called synchronously from the batch worker so that e.g. the reg.txt row is already in
        Excel before the Send code button is pressed.
        """
        try:
            fields = self._stage_fields(key, failed=failed, error=error)
            kwargs = {}
            if failed:
                kwargs.update(reg_result="Thất bại", live_status=STATUS_REG_FAILED, note=error)
            else:
                # New attempt: clear any stale failure from an earlier run of the same email.
                kwargs.update(reg_result="Đang xử lý", live_status=STATUS_UNKNOWN, note="")
            self.tracker.upsert(
                account.email,
                tiktok_password=tiktok_pass,
                proxy=proxy_label,
                profile_id=profile_id,
                reg_line=account.raw_line,
                checked_at=now_text(),
                **fields,
                **kwargs,
            )
            self.ui_events.put(("refresh", None))
        except Exception:
            pass

    def _batch_worker(
        self,
        executable,
        batch: bool,
        close_after: bool,
        delay_sec: int,
        captcha_wait: int,
        browser_engine: str | None = None,
        gpm_api_url: str = DEFAULT_GPM_API_URL,
    ):
        reg_path = BASE / "reg.txt"
        proxy_path = BASE / "proxies.txt"
        registered_log = self.store.root / "registered.txt"
        failed_log = self.store.root / "failed.txt"
        error_log = BASE / "error.txt"

        total_done = 0
        ok_count = 0
        fail_count = 0

        while not self.stop_batch_requested:
            if count_registration_rows(reg_path) == 0:
                break

            try:
                account = read_first_registration(reg_path)
            except Exception as err:
                self._emit_ui("batch_error", f"Dừng do dòng đầu reg.txt không hợp lệ: {err}")
                return

            try:
                proxy_cfg = rotate_next_proxy(proxy_path)
                proxy_label = proxy_cfg.display_label if proxy_cfg is not None else "Trực tiếp (Không proxy)"
            except (ValueError, OSError) as err:
                self._emit_ui("batch_error", f"Dừng do lỗi đọc proxy từ proxies.txt: {err}")
                return
            self._emit_ui("ensure_account", account.email)
            time.sleep(0.15)

            record = next((r for r in self.store.records if r["email"] == account.email), None)
            if record is None:
                self.store.import_text(account.email)
                record = next(r for r in self.store.records if r["email"] == account.email)

            profile = self.store.profile_path(record["id"])
            profile.mkdir(parents=True, exist_ok=True)
            tiktok_pass = account.password + "@123"

            relay = None
            chrome_proc = None
            managed_session = None
            current_stage = {"key": S_START}

            def on_stage(stage_key, account=account, tiktok_pass=tiktok_pass, profile_id=record["id"], proxy_label=proxy_label):
                current_stage["key"] = stage_key
                self._record_stage(account, tiktok_pass, profile_id, proxy_label, stage_key)

            def stage_payload(failed, error="", key_override=None):
                return self._stage_fields(key_override or current_stage["key"], failed=failed, error=error)

            on_stage(S_CHROME)
            try:
                if browser_engine == ENGINE_MUMU_ANDROID12:
                    outcome = run_mumu_registration(
                        email=account.email,
                        password=account.password,
                        registration_line=account.raw_line,
                        proxy=proxy_cfg,
                        xapk_path=BASE / "apk" / DEFAULT_XAPK_NAME,
                        cache_root=self.store.root,
                        on_progress=lambda msg, em=account.email, idx=total_done + 1: self._emit_ui(
                            "progress", f"[{idx}] {em}: {msg}"
                        ),
                        on_stage=on_stage,
                        verification_timeout=captcha_wait,
                    )
                else:
                    if browser_engine:
                        managed_session = launch_managed_browser(
                            browser_engine,
                            profile_dir=profile,
                            email=account.email,
                            proxy=proxy_cfg,
                            gpm_api_url=gpm_api_url,
                            on_progress=lambda msg, em=account.email, idx=total_done + 1: self._emit_ui(
                                "progress", f"[{idx}] {em}: {msg}"
                            ),
                        )
                        run_kwargs = {
                            "profile": managed_session.profile_dir,
                            "cdp_url": managed_session.cdp_url,
                        }
                    else:
                        if profile_is_active(profile):
                            close_profile_chrome(profile)
                        (profile / "DevToolsActivePort").unlink(missing_ok=True)
                        disable_chrome_password_bubble(profile)

                        relay = LocalProxyRelay(proxy_cfg)
                        relay.start()
                        cmd = chrome_command(
                            executable,
                            profile,
                            automation=True,
                            proxy_server=relay.chrome_proxy_server,
                            proxy_bypass=PROXY_BYPASS_DEFAULT if relay.chrome_proxy_server else None,
                        )
                        self._emit_ui(
                            "progress",
                            f"[{total_done + 1}] {account.email} | Proxy: {proxy_label} — Đang mở Chrome mới...",
                        )
                        chrome_proc = subprocess.Popen(cmd)
                        run_kwargs = {"profile": profile}

                    outcome = run_complete_registration(
                        email=account.email,
                        password=account.password,
                        registration_line=account.raw_line,
                        on_progress=lambda msg, em=account.email, idx=total_done + 1: self._emit_ui(
                            "progress", f"[{idx}] {em}: {msg}"
                        ),
                        close_browser_on_finish=close_after,
                        fast_mode=True,
                        verification_timeout=captcha_wait,
                        on_stage=on_stage,
                        **run_kwargs,
                    )

                current_stage["key"] = S_DONE
                ok_count += 1
                total_done += 1
                bday_str = f"{outcome.birthday:%d/%m/%Y}"
                append_line_atomic(
                    registered_log,
                    f"{account.email}|{tiktok_pass}|{outcome.username}|{bday_str}|{proxy_label}|{record['id']}",
                )
                remove_first_registration_line(reg_path, account.raw_line)
                self._emit_ui(
                    "account_finished",
                    {
                        "id": record["id"],
                        "email": account.email,
                        "status": STATUSES[1],
                        "tiktok_password": tiktok_pass,
                        "username": outcome.username,
                        "birthday": bday_str,
                        "proxy": proxy_label,
                        "reg_result": "Thành công",
                        "live_status": LIVE_NEW,
                        "checked_at": now_text(),
                        "note": outcome.note,
                        "reg_line": account.raw_line,
                        **stage_payload(False),
                    },
                )
            except MailVerificationError as err:
                fail_count += 1
                total_done += 1
                err_note = str(err)
                if current_stage["key"] in (S_ENTER_CODE, S_CLICK_NEXT):
                    # OTP was read fine; only typing it / pressing Next failed — keep the profile.
                    append_unique_line_atomic(failed_log, account.raw_line)
                    remove_first_registration_line(reg_path, account.raw_line)
                    self._emit_ui(
                        "account_finished",
                        {
                            "id": record["id"],
                            "email": account.email,
                            "status": STATUSES[2],
                            "tiktok_password": tiktok_pass,
                            "username": "",
                            "birthday": "",
                            "proxy": proxy_label,
                            "reg_result": "Thất bại",
                            "live_status": STATUS_REG_FAILED,
                            "checked_at": now_text(),
                            "note": err_note,
                            "reg_line": account.raw_line,
                            **stage_payload(True, err_note),
                        },
                    )
                else:
                    append_line_atomic(error_log, account.raw_line)
                    remove_first_registration_line(reg_path, account.raw_line)
                    if managed_session is not None:
                        managed_session.close()
                    else:
                        close_profile_chrome(profile, process=chrome_proc)
                    self.store.delete_account(record["id"])
                    # Keep the Excel row so the failure reason stays visible.
                    self._record_stage(
                        account, tiktok_pass, record["id"], proxy_label, current_stage["key"], failed=True, error=err_note
                    )
                    self._emit_ui("progress", f"[{total_done}] {account.email}: Quá thời gian lấy OTP Server V2; đã hủy email/profile và ghi vào error.txt.")
                    self._emit_ui("refresh")
            except (MuMuError, BrowserEngineError, ChromeConnectionError, SendCodeError, SignupCompletionError) as err:
                fail_count += 1
                total_done += 1
                err_note = str(err)
                append_unique_line_atomic(failed_log, account.raw_line)
                remove_first_registration_line(reg_path, account.raw_line)
                self._emit_ui(
                    "account_finished",
                    {
                        "id": record["id"],
                        "email": account.email,
                        "status": STATUSES[2],
                        "tiktok_password": tiktok_pass,
                        "username": "",
                        "birthday": "",
                        "proxy": proxy_label,
                        "reg_result": "Thất bại",
                        "live_status": STATUS_REG_FAILED,
                        "checked_at": now_text(),
                        "note": err_note,
                        "reg_line": account.raw_line,
                        **stage_payload(
                            True,
                            err_note,
                            S_CHROME if isinstance(err, (BrowserEngineError, ChromeConnectionError)) else None,
                        ),
                    },
                )
            except Exception as err:
                fail_count += 1
                total_done += 1
                err_note = f"Lỗi không xác định ({type(err).__name__})."
                append_unique_line_atomic(failed_log, account.raw_line)
                remove_first_registration_line(reg_path, account.raw_line)
                self._emit_ui(
                    "account_finished",
                    {
                        "id": record["id"],
                        "email": account.email,
                        "status": STATUSES[2],
                        "tiktok_password": tiktok_pass,
                        "username": "",
                        "birthday": "",
                        "proxy": proxy_label,
                        "reg_result": "Thất bại",
                        "live_status": STATUS_REG_FAILED,
                        "checked_at": now_text(),
                        "note": err_note,
                        "reg_line": account.raw_line,
                        **stage_payload(True, err_note),
                    },
                )
            finally:
                if managed_session is not None:
                    if close_after:
                        managed_session.close()
                else:
                    if close_after:
                        close_profile_chrome(profile, process=chrome_proc)
                    if relay is not None:
                        relay.close()

            if not batch:
                break

            if not self.stop_batch_requested and count_registration_rows(reg_path) > 0:
                for remaining_s in range(delay_sec, 0, -1):
                    if self.stop_batch_requested:
                        break
                    self._emit_ui(
                        "progress",
                        f"Đã xong {total_done} acc (Thành công: {ok_count}, Lỗi: {fail_count}). "
                        f"Chuyển sang acc tiếp theo sau {remaining_s}s...",
                    )
                    time.sleep(1)

        summary = (
            f"Hoàn tất đợt chạy! Đã xử lý {total_done} tài khoản — "
            f"Thành công: {ok_count}, Lỗi: {fail_count}. Đã cập nhật vào Excel ({self.tracker.excel_path.name})."
        )
        self._emit_ui("batch_done", summary)

    # ---------------- Live / Die Checker & Excel Opener ----------------

    def open_excel_tracker(self):
        excel_ok = self.tracker.export_excel()
        if not excel_ok and not self.tracker.excel_path.exists():
            messagebox.showwarning(
                "Không thể ghi Excel",
                "Không thể tạo tệp Excel ngay lúc này. Kiểm tra quyền thư mục.",
                parent=self.root,
            )
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(self.tracker.excel_path))
            else:
                subprocess.Popen(["xdg-open", str(self.tracker.excel_path)])
        except OSError as err:
            messagebox.showerror("Không mở được Excel", str(err), parent=self.root)

    def start_live_check(self, only_selected: bool = False):
        if getattr(self, "automation_running", False):
            self.notice.set("Chờ tiến trình hiện tại hoàn tất trước khi kiểm tra Live/Die.")
            return
        targets = []
        if only_selected:
            rec = self.selected()
            if not rec:
                return
            targets.append(rec)
        else:
            targets = list(self.store.records)
            if not targets:
                messagebox.showinfo("Danh sách trống", "Chưa có tài khoản nào để kiểm tra.", parent=self.root)
                return

        self._set_controls_busy(True, is_batch=False)
        threading.Thread(target=self._live_check_worker, args=(targets,), daemon=True).start()

    def _live_check_worker(self, records: list[dict]):
        checked = 0
        live_cnt = 0
        dead_cnt = 0
        total = len(records)
        for idx, rec in enumerate(records, start=1):
            email = rec["email"]
            info = self.tracker.get(email) or {}
            uname = info.get("username", "")
            self._emit_ui("progress", f"Đang kiểm tra Live/Die ({idx}/{total}): {email} ({uname or 'chưa có @id'})...")
            if not uname:
                if info.get("reg_result") == "Thất bại":
                    live_label = STATUS_REG_FAILED
                    detail = info.get("note") or "Đăng ký chưa thành công."
                else:
                    live_label = STATUS_UNKNOWN
                    detail = "Tài khoản chưa lưu @username."
            else:
                live_label, detail = check_tiktok_live_status(uname)
                if live_label in (LIVE_NEW, LIVE_STABLE):
                    live_cnt += 1
                elif live_label == STATUS_DEAD:
                    dead_cnt += 1
            checked += 1
            self._emit_ui(
                "live_updated",
                {
                    "email": email,
                    "profile_id": rec["id"],
                    "live_status": live_label,
                    "checked_at": now_text(),
                    "note": detail,
                },
            )
        self._emit_ui(
            "batch_done",
            f"Đã kiểm tra Live/Die {checked} tài khoản — Ổn định (Live): {live_cnt}, Đã Die: {dead_cnt}. "
            f"Đã lưu kết quả vào {self.tracker.excel_path.name}.",
        )

    def poll_ui_events(self):
        while True:
            try:
                kind, payload = self.ui_events.get_nowait()
            except queue.Empty:
                break

            if kind == "progress":
                self.notice.set(payload)
            elif kind == "ensure_account":
                try:
                    self.store.import_text(payload)
                    self.refresh()
                except Exception:
                    pass
            elif kind == "account_finished":
                try:
                    self.store.set_status(payload["id"], payload["status"])
                except Exception:
                    pass
                _, excel_ok = self.tracker.upsert(
                    payload["email"],
                    tiktok_password=payload["tiktok_password"],
                    username=payload["username"],
                    birthday=payload["birthday"],
                    proxy=payload["proxy"],
                    profile_id=payload["id"],
                    reg_result=payload["reg_result"],
                    live_status=payload["live_status"],
                    checked_at=payload["checked_at"],
                    note=payload["note"],
                    reg_line=payload.get("reg_line"),
                    stage=payload.get("stage"),
                    reusable=payload.get("reusable"),
                )
                self.load_registration_file()
                self.load_proxy_file()
                self.refresh()
                if self.tree.exists(payload["id"]):
                    self.tree.selection_set(payload["id"])
                    self.tree.see(payload["id"])
                if not excel_ok:
                    self.notice.set(
                        f"Đã lưu dữ liệu {payload['email']} (hãy đóng tệp Excel đang mở để cập nhật bảng tính .xlsx)."
                    )
            elif kind == "live_updated":
                self.tracker.upsert(
                    payload["email"],
                    profile_id=payload["profile_id"],
                    live_status=payload["live_status"],
                    checked_at=payload["checked_at"],
                    note=payload["note"],
                )
                self.refresh()
            elif kind == "refresh":
                self.refresh()
            elif kind == "reg_updated":
                self.load_registration_file()
            elif kind == "mumu_vms_loaded":
                vms, err_msg = payload
                self._apply_mumu_vms(vms, err_msg)
            elif kind == "mumu_chrome_done":
                self._set_controls_busy(False)
                self.load_registration_file()
                self.refresh()
                self.notice.set(payload)
                self.refresh_mumu_vms(async_load=True)
            elif kind == "batch_error":
                self._set_controls_busy(False)
                self.load_registration_file()
                self.refresh()
                self.notice.set(payload)
                messagebox.showerror("Dừng chạy hàng loạt", payload, parent=self.root)
            elif kind == "batch_done":
                self._set_controls_busy(False)
                self.load_registration_file()
                self.load_proxy_file()
                self.refresh()
                self.notice.set(payload)

        self.root.after(150, self.poll_ui_events)


def main():
    parser = argparse.ArgumentParser(description="Quản lý email, proxy và tự động đăng ký TikTok hàng loạt.")
    parser.add_argument("--data-dir", type=Path, default=BASE / "data")
    args = parser.parse_args()
    root = tk.Tk()
    try:
        App(root, args.data_dir.resolve())
    except (ValueError, OSError) as error:
        root.withdraw()
        messagebox.showerror("Không đọc được dữ liệu", f"{error}\n\nDữ liệu cũ không bị ghi đè.", parent=root)
        root.destroy()
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
