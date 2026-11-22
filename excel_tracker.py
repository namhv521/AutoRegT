"""Excel (.xlsx) account tracker and TikTok profile status checker."""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from urllib.parse import quote

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import requests


SHEET_NAME = "TaiKhoanTikTok"
HEADERS = (
    "Thời gian tạo",
    "Email",
    "Mật khẩu TikTok",
    "Username",
    "Link kênh",
    "Ngày sinh",
    "Proxy",
    "Profile ID",
    "Kết quả đăng ký",
    "Trạng thái sống/chết",
    "Lần kiểm tra cuối",
    "Ghi chú",
    "Dòng reg.txt (đầy đủ)",
    "Giai đoạn / Log cuối",
    "Dùng lại được?",
)

LIVE_NEW = "Mới tạo (Live)"
LIVE_STABLE = "Ổn định (Live)"
STATUS_DEAD = "Đã Die"
STATUS_REG_FAILED = "Đăng ký lỗi"
STATUS_UNKNOWN = "Chưa xác định"

HEADER_FILL = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, name="Segoe UI", size=10)

LIVE_FILL = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
LIVE_FONT = Font(color="166534", bold=True, name="Segoe UI", size=10)

DEAD_FILL = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
DEAD_FONT = Font(color="991B1B", bold=True, name="Segoe UI", size=10)

WARN_FILL = PatternFill(start_color="FEF9C3", end_color="FEF9C3", fill_type="solid")
WARN_FONT = Font(color="854D0E", bold=True, name="Segoe UI", size=10)

BODY_FONT = Font(name="Segoe UI", size=10)

COLUMN_WIDTHS = (20, 32, 20, 20, 36, 14, 26, 34, 16, 20, 20, 38, 70, 52, 30)


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize_username(username: str | None) -> str:
    if not username:
        return ""
    cleaned = username.strip().lstrip("@").strip("/")
    return f"@{cleaned}" if cleaned else ""


def channel_url(username: str | None) -> str:
    norm = normalize_username(username)
    if not norm:
        return ""
    return f"https://www.tiktok.com/{norm}"


class AccountTracker:
    """Persist detailed account registration & health records to JSON and Excel (.xlsx)."""

    def __init__(self, data_dir: Path, excel_path: Path | None = None):
        self.data_dir = Path(data_dir)
        self.json_path = self.data_dir / "tracker_records.json"
        self.excel_path = Path(excel_path) if excel_path is not None else (self.data_dir / "accounts_tracker.xlsx")
        self.records: dict[str, dict] = {}
        # Stage updates come from the batch worker thread while the UI thread reads/writes too.
        self._lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        if not self.json_path.exists():
            return
        raw = json.loads(self.json_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict) and isinstance(item.get("email"), str):
                    self.records[item["email"].lower()] = dict(item)

    def get(self, email: str) -> dict | None:
        with self._lock:
            item = self.records.get(email.strip().lower())
            return dict(item) if item is not None else None

    def all_records(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self.records.values()]

    def upsert(
        self,
        email: str,
        *,
        tiktok_password: str | None = None,
        username: str | None = None,
        birthday: str | None = None,
        proxy: str | None = None,
        profile_id: str | None = None,
        reg_result: str | None = None,
        live_status: str | None = None,
        checked_at: str | None = None,
        note: str | None = None,
        reg_line: str | None = None,
        stage: str | None = None,
        reusable: str | None = None,
    ) -> tuple[dict, bool]:
        """Insert or update an account record and sync to Excel.

        Returns (record, excel_synced_ok). If Excel is locked by another program,
        JSON state is still saved safely and excel_synced_ok is False.
        """
        with self._lock:
            return self._upsert_locked(
                email,
                tiktok_password=tiktok_password,
                username=username,
                birthday=birthday,
                proxy=proxy,
                profile_id=profile_id,
                reg_result=reg_result,
                live_status=live_status,
                checked_at=checked_at,
                note=note,
                reg_line=reg_line,
                stage=stage,
                reusable=reusable,
            )

    def _upsert_locked(
        self,
        email: str,
        *,
        tiktok_password,
        username,
        birthday,
        proxy,
        profile_id,
        reg_result,
        live_status,
        checked_at,
        note,
        reg_line,
        stage,
        reusable,
    ) -> tuple[dict, bool]:
        key = email.strip().lower()
        current = dict(
            self.records.get(
                key,
                {
                    "created_at": now_text(),
                    "email": key,
                    "tiktok_password": "",
                    "username": "",
                    "birthday": "",
                    "proxy": "",
                    "profile_id": "",
                    "reg_result": "Chưa xong",
                    "live_status": STATUS_UNKNOWN,
                    "last_checked": "",
                    "note": "",
                    "reg_line": "",
                    "stage": "",
                    "reusable": "",
                },
            )
        )
        if tiktok_password is not None:
            current["tiktok_password"] = tiktok_password
        if username is not None:
            current["username"] = normalize_username(username)
        if birthday is not None:
            current["birthday"] = birthday
        if proxy is not None:
            current["proxy"] = proxy
        if profile_id is not None:
            current["profile_id"] = profile_id
        if reg_result is not None:
            current["reg_result"] = reg_result
        if live_status is not None:
            current["live_status"] = live_status
        if checked_at is not None:
            current["last_checked"] = checked_at
        if note is not None:
            current["note"] = note
        if reg_line is not None:
            current["reg_line"] = reg_line
        if stage is not None:
            current["stage"] = stage
        if reusable is not None:
            current["reusable"] = reusable

        self.records[key] = current
        self._save_json()
        excel_ok = self.export_excel()
        return current, excel_ok

    def remove(self, email: str) -> bool:
        key = email.strip().lower()
        with self._lock:
            if key in self.records:
                del self.records[key]
                self._save_json()
                return self.export_excel()
            return True

    def _save_json(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.data_dir, prefix=".tracker-", suffix=".tmp", delete=False
            ) as handle:
                temp_path = Path(handle.name)
                json.dump(list(self.records.values()), handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.json_path)
            temp_path = None
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()

    def export_excel(self) -> bool:
        """Write formatted .xlsx file atomically. Returns False if locked by Excel."""
        with self._lock:
            return self._export_excel_locked()

    def _export_excel_locked(self) -> bool:
        self.excel_path.parent.mkdir(parents=True, exist_ok=True)
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = SHEET_NAME
        sheet.freeze_panes = "A2"

        sheet.append(list(HEADERS))
        for col_idx, width in enumerate(COLUMN_WIDTHS, start=1):
            cell = sheet.cell(row=1, column=col_idx)
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center")
            sheet.column_dimensions[get_column_letter(col_idx)].width = width
        sheet.row_dimensions[1].height = 24

        for row_idx, item in enumerate(self.records.values(), start=2):
            uname = normalize_username(item.get("username", ""))
            link = channel_url(uname)
            live_text = item.get("live_status", STATUS_UNKNOWN)
            row_values = [
                item.get("created_at", ""),
                item.get("email", ""),
                item.get("tiktok_password", ""),
                uname,
                link,
                item.get("birthday", ""),
                item.get("proxy", ""),
                item.get("profile_id", ""),
                item.get("reg_result", ""),
                live_text,
                item.get("last_checked", ""),
                item.get("note", ""),
                item.get("reg_line", ""),
                item.get("stage", ""),
                item.get("reusable", ""),
            ]
            sheet.append(row_values)
            for col_idx in range(1, len(HEADERS) + 1):
                cell = sheet.cell(row=row_idx, column=col_idx)
                cell.font = BODY_FONT
                cell.alignment = Alignment(vertical="center")

            status_cell = sheet.cell(row=row_idx, column=10)
            if live_text in (LIVE_NEW, LIVE_STABLE):
                status_cell.fill = LIVE_FILL
                status_cell.font = LIVE_FONT
            elif live_text in (STATUS_DEAD, STATUS_REG_FAILED):
                status_cell.fill = DEAD_FILL
                status_cell.font = DEAD_FONT
            else:
                status_cell.fill = WARN_FILL
                status_cell.font = WARN_FONT
            status_cell.alignment = Alignment(horizontal="center", vertical="center")

        last_col = get_column_letter(len(HEADERS))
        last_row = max(2, len(self.records) + 1)
        sheet.auto_filter.ref = f"A1:{last_col}{last_row}"

        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=self.excel_path.parent, prefix=".excel-", suffix=".xlsx", delete=False
            ) as handle:
                temp_path = Path(handle.name)
            workbook.save(temp_path)
            os.replace(temp_path, self.excel_path)
            temp_path = None
            return True
        except PermissionError:
            return False
        finally:
            if temp_path is not None and temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass


def check_tiktok_live_status(username: str, timeout: int = 15, proxies: dict | None = None) -> tuple[str, str]:
    """Check if a TikTok @username is alive or dead/banned.

    Returns (live_status_label, detail_note).
    """
    norm = normalize_username(username)
    if not norm:
        return STATUS_UNKNOWN, "Chưa có username để kiểm tra Live/Die."

    handle = norm.lstrip("@")
    url = f"https://www.tiktok.com/@{quote(handle)}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
    }

    try:
        response = requests.get(url, headers=headers, timeout=timeout, proxies=proxies)
    except requests.RequestException as err:
        return STATUS_UNKNOWN, f"Lỗi mạng khi kiểm tra ({type(err).__name__})."

    if response.status_code == 404:
        return STATUS_DEAD, "Kênh không tồn tại hoặc đã bị khóa (HTTP 404)."

    html = response.text or ""
    match = re.search(
        r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
        html,
        re.DOTALL,
    )
    if match:
        try:
            payload = json.loads(match.group(1))
            detail = payload.get("__DEFAULT_SCOPE__", {}).get("webapp.user-detail", {})
            status_code = detail.get("statusCode")
            user_obj = (detail.get("userInfo") or {}).get("user") or {}
            if status_code == 0 and user_obj.get("uniqueId"):
                followers = ((detail.get("userInfo") or {}).get("stats") or {}).get("followerCount", 0)
                return LIVE_STABLE, f"Tài khoản hoạt động bình thường (Followers: {followers})."
            if status_code in (10202, 10221, 10222, 10223, 10204):
                return STATUS_DEAD, f"Tài khoản không tồn tại hoặc đã bị khóa (mã {status_code})."
        except (ValueError, TypeError, AttributeError):
            pass

    lowered = html.lower()
    if "couldn't find this account" in lowered or "account banned" in lowered:
        return STATUS_DEAD, "TikTok báo không tìm thấy tài khoản hoặc đã bị khóa."

    try:
        oembed = requests.get(
            f"https://www.tiktok.com/oembed?url=https://www.tiktok.com/@{quote(handle)}",
            headers=headers,
            timeout=timeout,
            proxies=proxies,
        )
        if oembed.status_code == 200 and "author_name" in oembed.text:
            return LIVE_STABLE, "Xác nhận kênh hoạt động qua TikTok oEmbed."
    except requests.RequestException:
        pass

    return STATUS_UNKNOWN, f"Chưa xác nhận rõ trạng thái từ TikTok (HTTP {response.status_code})."
