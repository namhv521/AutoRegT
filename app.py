"""Desktop helper and automated batch runner for TikTok account registration."""

import argparse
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
from profile_manager import (
    ProfileStore,
    STATUSES,
    append_line_atomic,
    chrome_command,
    close_profile_chrome,
    count_registration_rows,
    find_chrome,
    profile_is_active,
    read_first_registration,
    remove_first_registration_line,
    validate_registration_text,
)
from proxy_relay import (
    LocalProxyRelay,
    PROXY_BYPASS_DEFAULT,
    ProxyProviderError,
    fetch_proxyxoay_proxy,
    parse_proxies_text,
    rotate_next_proxy,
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
        root.geometry("1160x840")
        root.minsize(960, 720)

        frame = ttk.Frame(root, padding=12)
        frame.pack(fill="both", expand=True)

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
            text="Định dạng: email|mật khẩu|refreshToken|client_id|... (tự cắt dòng khi chạy hàng loạt)",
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

        # Right: proxies.txt
        proxy_box = ttk.LabelFrame(top_grid, text="Danh sách Proxy xoay vòng (proxies.txt)", padding=8)
        proxy_box.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ttk.Label(
            proxy_box,
            text="ip:port, ip:port:user:pass hoặc socks5://... (để trống nếu không dùng)",
        ).pack(anchor="w")
        self.proxy_input = tk.Text(proxy_box, height=4, wrap="none", font=("Consolas", 10))
        self.proxy_input.pack(fill="x", pady=(4, 6))
        proxy_actions = ttk.Frame(proxy_box)
        proxy_actions.pack(fill="x")
        ttk.Button(proxy_actions, text="Đọc proxies.txt", command=self.load_proxy_file).pack(side="left")
        ttk.Button(proxy_actions, text="Lưu proxies.txt", command=self.save_proxy_file).pack(side="left", padx=6)
        self.proxy_status = tk.StringVar(value="Chưa cấu hình proxy")
        ttk.Label(proxy_actions, textvariable=self.proxy_status).pack(side="left", padx=4)

        proxyxoay = ttk.Frame(proxy_box)
        proxyxoay.pack(fill="x", pady=(6, 0))
        ttk.Label(proxyxoay, text="ProxyXoay key:").pack(side="left")
        self.proxyxoay_key_var = tk.StringVar()
        ttk.Entry(proxyxoay, textvariable=self.proxyxoay_key_var, show="•", width=20).pack(side="left", padx=(4, 8))
        ttk.Label(proxyxoay, text="Mã tỉnh:").pack(side="left")
        self.proxyxoay_province_var = tk.StringVar(value="0")
        ttk.Entry(proxyxoay, textvariable=self.proxyxoay_province_var, width=5).pack(side="left", padx=(4, 8))
        ttk.Label(proxyxoay, text="Whitelist IPv4:").pack(side="left")
        self.proxyxoay_whitelist_var = tk.StringVar()
        ttk.Entry(proxyxoay, textvariable=self.proxyxoay_whitelist_var, width=14).pack(side="left", padx=(4, 8))
        self.get_proxy_button = ttk.Button(proxyxoay, text="Get proxy", command=self.get_proxyxoay_preview)
        self.get_proxy_button.pack(side="left")

        # Automation & Excel Control Panel
        auto_panel = ttk.LabelFrame(frame, text="Điều khiển Tự động Hàng loạt & Theo dõi Excel", padding=8)
        auto_panel.pack(fill="x", pady=(0, 6))

        row1 = ttk.Frame(auto_panel)
        row1.pack(fill="x", pady=(0, 6))
        self.batch_button = ttk.Button(
            row1, text="▶ Chạy tự động hàng loạt (reg.txt)", command=lambda: self.start_auto_registration(batch=True)
        )
        self.batch_button.pack(side="left")
        self.stop_batch_button = ttk.Button(
            row1, text="⏹ Dừng sau acc hiện tại", command=self.request_stop_batch, state="disabled"
        )
        self.stop_batch_button.pack(side="left", padx=6)
        self.single_auto_button = ttk.Button(
            row1, text="▶ Chạy 1 acc đầu (Full)", command=lambda: self.start_auto_registration(batch=False)
        )
        self.single_auto_button.pack(side="left", padx=(0, 12))

        self.close_after_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row1, text="Đóng Chrome cũ sau mỗi acc", variable=self.close_after_var
        ).pack(side="left", padx=(0, 12))

        ttk.Label(row1, text="Nghỉ giữa 2 acc (s):").pack(side="left")
        self.delay_var = tk.IntVar(value=3)
        ttk.Spinbox(row1, from_=1, to=120, textvariable=self.delay_var, width=5).pack(side="left", padx=(4, 12))

        ttk.Label(row1, text="Chờ CAPTCHA (s):").pack(side="left")
        self.captcha_wait_var = tk.IntVar(value=120)
        ttk.Spinbox(row1, from_=30, to=600, textvariable=self.captcha_wait_var, width=5).pack(side="left", padx=4)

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

        # Accounts Treeview
        table = ttk.Frame(frame)
        table.pack(fill="both", expand=True)
        columns = ("email", "status", "username", "proxy", "live_status", "detail")
        self.tree = ttk.Treeview(table, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("email", text="Email")
        self.tree.heading("status", text="Trạng thái xử lý")
        self.tree.heading("username", text="Username")
        self.tree.heading("proxy", text="Proxy đã gán")
        self.tree.heading("live_status", text="Trạng thái Live/Die")
        self.tree.heading("detail", text="Kiểm tra cuối / Ghi chú")

        self.tree.column("email", width=240)
        self.tree.column("status", width=115)
        self.tree.column("username", width=145)
        self.tree.column("proxy", width=175)
        self.tree.column("live_status", width=145)
        self.tree.column("detail", width=270)

        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.selection_changed)

        # Bottom profile actions
        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=8)
        self.open_button = ttk.Button(actions, text="Mở Chrome / mở lại profile", command=self.open_profile)
        self.open_button.pack(side="left")
        self.reopen_tiktok_button = ttk.Button(
            actions, text="🌐 Mở xem kênh dòng chọn", command=self.reopen_selected_channel
        )
        self.reopen_tiktok_button.pack(side="left", padx=6)
        self.delete_button = ttk.Button(actions, text="Xóa email + profile", command=self.delete_selected)
        self.delete_button.pack(side="left", padx=6)
        ttk.Button(actions, text="Sao chép email", command=self.copy_email).pack(side="left", padx=6)
        self.status = tk.StringVar(value=STATUSES[0])
        ttk.Combobox(actions, textvariable=self.status, values=STATUSES, state="readonly", width=16).pack(side="left")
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

    def _proxyxoay_settings(self) -> tuple[str, str, str]:
        return (
            self.proxyxoay_key_var.get().strip(),
            self.proxyxoay_province_var.get().strip() or "0",
            self.proxyxoay_whitelist_var.get().strip(),
        )

    def get_proxyxoay_preview(self):
        key, province, whitelist = self._proxyxoay_settings()
        try:
            _, label = fetch_proxyxoay_proxy(key, province, whitelist)
        except ProxyProviderError as err:
            messagebox.showerror("Không lấy được ProxyXoay", str(err), parent=self.root)
            return
        self.proxy_status.set(f"Đã lấy proxy mới: {label}")

    # ---------------- Table & Manual Controls ----------------

    def refresh(self):
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        tracker = getattr(self, "tracker", None)
        for record in self.store.records:
            info = tracker.get(record["email"]) if tracker is not None else None
            if info:
                uname = info.get("username", "")
                proxy = info.get("proxy", "")
                live = info.get("live_status", STATUS_UNKNOWN)
                checked = info.get("last_checked", "")
                note = info.get("note", "")
                detail = f"{checked} | {note}".strip(" |")
                values = (record["email"], record["status"], uname, proxy, live, detail)
            else:
                values = (record["email"], record["status"], "", "", "", "")
            self.tree.insert("", "end", iid=record["id"], values=values)

        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
        self.notice.set(f"Có {len(self.store.records)} email. Chọn một dòng để mở profile hoặc chạy tự động hàng loạt.")
        self._update_tracker_summary()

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
            messagebox.showinfo("Chọn email", "Hãy chọn một email trong danh sách.", parent=self.root)
            return None
        return next(record for record in self.store.records if record["id"] == selection[0])

    def selection_changed(self, _event=None):
        selection = self.tree.selection()
        if selection:
            self.status.set(self.tree.item(selection[0], "values")[1])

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
        record = self.selected()
        if not record:
            return
        prompt = (
            f"Xóa {record['email']} khỏi danh sách và xóa toàn bộ dữ liệu profile Chrome của email này? "
            "Không thể hoàn tác. Hãy đóng Chrome của profile này trước."
        )
        if not messagebox.askyesno("Xác nhận xóa email và profile", prompt, parent=self.root):
            return
        try:
            profile = self.store.profile_path(record["id"])
            if profile_is_active(profile):
                messagebox.showerror(
                    "Profile đang được Chrome sử dụng",
                    "Đóng tất cả cửa sổ Chrome đang dùng profile này rồi thử xóa lại.",
                    parent=self.root,
                )
                return
            self.store.delete_account(record["id"])
            if hasattr(self, "tracker"):
                self.tracker.remove(record["email"])
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror("Không xóa được email/profile", str(error), parent=self.root)
            return
        self.refresh()
        self.notice.set("Đã xóa email và dữ liệu profile Chrome tương ứng.")

    def reopen_selected_channel(self):
        """Open Chrome on https://www.tiktok.com for an already-created profile."""
        if getattr(self, "automation_running", False):
            self.notice.set("Đang chạy tự động. Hãy chờ hoàn tất trước khi mở kênh.")
            return
        record = self.selected()
        if not record:
            return
        executable = self._resolve_chrome()
        if not executable:
            return
        profile = self.store.profile_path(record["id"])
        profile.mkdir(parents=True, exist_ok=True)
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
            self.notice.set(f"Đã mở lại Chrome cho {record['email']}.")
        except OSError as err:
            messagebox.showerror("Không mở được Chrome", str(err), parent=self.root)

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
            "batch_button", "single_auto_button", "reopen_tiktok_button", "check_all_button", "check_one_button", "get_proxy_button"
        ):
            if hasattr(self, attr):
                getattr(self, attr).configure(state=btn_state)
        if hasattr(self, "stop_batch_button"):
            self.stop_batch_button.configure(state="normal" if (busy and is_batch) else "disabled")

    def open_profile(self):
        if getattr(self, "automation_running", False):
            self.notice.set("Đang xử lý Chrome. Chờ thao tác hiện tại hoàn tất.")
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

    def fill_birthday(self, profile, email, password=None, registration_line=None):
        self.birthday_results.put((f"{email}: Đang khởi động Playwright và chờ kết nối Chrome...", False))
        failed = False
        try:
            birthday = fill_profile_birthday(
                profile,
                email,
                password,
                registration_line=registration_line,
                on_progress=lambda message: self.birthday_results.put((f"{email}: {message}", False)),
            )
            fields_message = (
                " Đã điền email, mật khẩu từ reg.txt với đuôi @123, bấm Send code và xác nhận đồng hồ giảm đến 1s."
                if password is not None
                else " Đã điền email đã chọn."
            )
            if registration_line is not None:
                fields_message += " Đã đọc mail Server V2, điền mã 6 số và bấm Next."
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

        executable = self._resolve_chrome()
        if not executable:
            return

        self.stop_batch_requested = False
        close_after = bool(self.close_after_var.get())
        delay_sec = max(1, int(self.delay_var.get() or 3))
        captcha_wait = max(30, int(self.captcha_wait_var.get() or 120))

        self._set_controls_busy(True, is_batch=batch)
        proxyxoay_settings = self._proxyxoay_settings()
        threading.Thread(
            target=self._batch_worker,
            args=(executable, batch, close_after, delay_sec, captcha_wait, proxyxoay_settings),
            daemon=True,
        ).start()

    def _emit_ui(self, kind: str, payload=None):
        self.ui_events.put((kind, payload))

    def _batch_worker(self, executable, batch: bool, close_after: bool, delay_sec: int, captcha_wait: int, proxyxoay_settings=None):
        reg_path = BASE / "reg.txt"
        proxy_path = BASE / "proxies.txt"
        registered_log = self.store.root / "registered.txt"
        failed_log = self.store.root / "failed.txt"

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

            key, province, whitelist = proxyxoay_settings or ("", "0", "")
            try:
                if key:
                    proxy_cfg, proxy_label = fetch_proxyxoay_proxy(key, province, whitelist)
                else:
                    proxy_cfg = rotate_next_proxy(proxy_path)
                    proxy_label = proxy_cfg.display_label if proxy_cfg is not None else "Trực tiếp (Không proxy)"
            except (ProxyProviderError, ValueError, OSError) as err:
                source = "ProxyXoay" if key else "proxies.txt"
                self._emit_ui("batch_error", f"Dừng do lỗi lấy proxy {source}: {err}")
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

            relay = LocalProxyRelay(proxy_cfg)
            chrome_proc = None
            try:
                if profile_is_active(profile):
                    close_profile_chrome(profile)
                (profile / "DevToolsActivePort").unlink(missing_ok=True)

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

                outcome = run_complete_registration(
                    profile=profile,
                    email=account.email,
                    password=account.password,
                    registration_line=account.raw_line,
                    on_progress=lambda msg, em=account.email, idx=total_done + 1: self._emit_ui(
                        "progress", f"[{idx}] {em}: {msg}"
                    ),
                    close_browser_on_finish=close_after,
                    fast_mode=True,
                    verification_timeout=captcha_wait,
                )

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
                    },
                )
            except (ChromeConnectionError, SendCodeError, MailVerificationError, SignupCompletionError) as err:
                fail_count += 1
                total_done += 1
                err_note = str(err)
                append_line_atomic(failed_log, account.raw_line)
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
                    },
                )
            except Exception as err:
                fail_count += 1
                total_done += 1
                err_note = f"Lỗi không xác định ({type(err).__name__})."
                append_line_atomic(failed_log, account.raw_line)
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
                    },
                )
            finally:
                if close_after:
                    close_profile_chrome(profile, process=chrome_proc)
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
            elif kind == "batch_error":
                self._set_controls_busy(False)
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
