"""Email metadata, registration-file reading and isolated Chrome profiles."""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import uuid


STATUSES = ("Chưa xử lý", "Đã hoàn tất", "Cần kiểm tra")
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+")
_LEADING_ROW_NUMBER = re.compile(r"^(?:[0-9]+\.[ \t]+|[0-9]+\)[ \t]*|[0-9]+[ \t]+)")


def strip_leading_row_number(text: str) -> str:
    """Remove an optional leading row number (e.g. '1. ', '2) ', '3 ') without altering numeric emails."""
    return _LEADING_ROW_NUMBER.sub("", (text or "").strip())


@dataclass(frozen=True)
class RegistrationAccount:
    email: str
    password: str = field(repr=False)
    raw_line: str = field(default="", repr=False)

    @property
    def clean_line(self) -> str:
        """Full reg.txt row with any leading index removed (for OAuth mail reader)."""
        return strip_leading_row_number(self.raw_line)

    @property
    def exact_email(self) -> str:
        """Email before the first '|' preserving original casing, with any leading index removed."""
        if self.raw_line:
            first = strip_leading_row_number(self.raw_line.split("|", 1)[0])
            if first:
                return first
        return self.email


def read_first_registration(path):
    """Read just the first nonblank row; never persist or report its secrets."""
    with Path(path).open(encoding="utf-8-sig") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            return _parse_registration_line(line, number)
    raise ValueError("reg.txt chưa có dòng tài khoản nào.")


def read_all_registrations(path):
    """Read all nonblank rows from reg.txt in order; never persist or report secrets."""
    accounts = []
    with Path(path).open(encoding="utf-8-sig") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            accounts.append(_parse_registration_line(line, number))
    if not accounts:
        raise ValueError("reg.txt chưa có dòng tài khoản nào.")
    return accounts


def count_registration_rows(path):
    """Return number of nonblank rows in reg.txt (0 if missing)."""
    path = Path(path)
    if not path.exists():
        return 0
    with path.open(encoding="utf-8-sig") as handle:
        return sum(1 for line in handle if line.strip())


def remove_first_registration_line(path, expected_raw_line=None):
    """Atomically remove the processed first nonblank row from reg.txt."""
    path = Path(path)
    if not path.exists():
        return 0
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    remaining = []
    removed = False
    for line in lines:
        stripped = line.rstrip("\r\n")
        if not stripped.strip():
            continue
        if not removed and (expected_raw_line is None or stripped == expected_raw_line.rstrip("\r\n")):
            removed = True
            continue
        remaining.append(stripped)

    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".reg-", suffix=".tmp", delete=False
        ) as handle:
            temp_path = Path(handle.name)
            if remaining:
                handle.write("\n".join(remaining) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()
    return len(remaining)


def append_line_atomic(path, line):
    """Append a single record line to a text log file safely."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line.rstrip("\r\n") + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def append_unique_line_atomic(path, line) -> bool:
    """Append ``line`` to ``path`` only if an identical row (ignoring leading row number) is not already present."""
    path = Path(path)
    cleaned = (line or "").rstrip("\r\n")
    if not cleaned.strip():
        return False
    target_exact = cleaned.strip()
    target_norm = strip_leading_row_number(cleaned).strip()
    if path.exists():
        try:
            existing_lines = path.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            existing_lines = []
        for existing in existing_lines:
            ex_stripped = existing.strip()
            if not ex_stripped:
                continue
            if ex_stripped == target_exact or strip_leading_row_number(ex_stripped) == target_norm:
                return False
    append_line_atomic(path, cleaned)
    return True


def validate_registration_text(text):
    """Validate each nonblank registration row without returning or logging secrets."""
    accounts = []
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip():
            accounts.append(_parse_registration_line(line, number))
    if not accounts:
        raise ValueError("reg.txt chưa có dòng tài khoản nào.")
    return len(accounts)


def _parse_registration_line(line, number):
    parts = line.rstrip("\r\n").split("|", 2)
    email = strip_leading_row_number(parts[0]).lower()
    password = parts[1].strip() if len(parts) > 1 else ""
    if not EMAIL.fullmatch(email) or len(email) > 254 or not password:
        raise ValueError(
            f"Dòng {number} trong reg.txt phải có định dạng email|mật khẩu|... "
            "và tài khoản phải là email hợp lệ."
        )
    return RegistrationAccount(email, password, line.rstrip("\r\n"))


def parse_emails(text):
    """Reject the entire import if any nonempty line isn't a single email."""
    emails = []
    seen = set()
    for number, line in enumerate(text.splitlines(), 1):
        email = line.strip().lower()
        if not email:
            continue
        if not EMAIL.fullmatch(email) or len(email) > 254:
            raise ValueError(
                f"Dòng {number} không phải một địa chỉ email riêng lẻ. "
                "Chỉ nhập email, không kèm mật khẩu hoặc dấu phân cách."
            )
        if email not in seen:
            seen.add(email)
            emails.append(email)
    if not emails:
        raise ValueError("Danh sách chưa có email.")
    return emails


class ProfileStore:
    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / "accounts.json"
        self.records = []
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("Dữ liệu tài khoản phải là danh sách.")
            ids, emails = set(), set()
            for record in data:
                if not isinstance(record, dict) or set(record) != {"id", "email", "status"}:
                    raise ValueError("Cấu trúc dữ liệu tài khoản không hợp lệ.")
                key, email, status = record["id"], record["email"], record["status"]
                if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key):
                    raise ValueError("Mã profile không hợp lệ.")
                if not isinstance(email, str) or parse_emails(email) != [email]:
                    raise ValueError("Email đã lưu không hợp lệ.")
                if status not in STATUSES or key in ids or email in emails:
                    raise ValueError("Trạng thái hoặc tài khoản trùng lặp không hợp lệ.")
                ids.add(key)
                emails.add(email)
            self.records = data

    def _save(self, records):
        self.root.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root,
                                             suffix=".tmp", delete=False) as handle:
                temp_path = Path(handle.name)
                json.dump(records, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()
        self.records = records

    def import_text(self, text):
        emails = parse_emails(text)
        existing = {record["email"] for record in self.records}
        added = [{"id": uuid.uuid4().hex, "email": email, "status": STATUSES[0]}
                 for email in emails if email not in existing]
        if added:
            self._save(self.records + added)
        return len(added)

    def set_status(self, key, status):
        if status not in STATUSES:
            raise ValueError("Trạng thái không hợp lệ.")
        if not any(record["id"] == key for record in self.records):
            raise ValueError("Không tìm thấy profile.")
        self._save([dict(record, status=status) if record["id"] == key else dict(record)
                    for record in self.records])

    def delete_account(self, key):
        record = next((record for record in self.records if record["id"] == key), None)
        if record is None:
            raise ValueError("Không tìm thấy profile.")
        source = self.profile_path(key)
        profile = source.resolve()
        profiles_root = (self.root / "profiles").resolve()
        if (not re.fullmatch(r"[0-9a-f]{32}", key) or profile != profiles_root / key
                or source.is_symlink() or source.is_junction()):
            raise ValueError("Đường dẫn profile không hợp lệ.")
        if profile_is_active(profile):
            raise RuntimeError("Profile đang được Chrome sử dụng. Đóng các cửa sổ Chrome của email này rồi thử lại.")

        trash = None
        if profile.exists():
            trash_root = self.root / ".deleted-profiles"
            if trash_root.is_symlink() or trash_root.is_junction():
                raise ValueError("Đường dẫn lưu tạm profile không hợp lệ.")
            trash_root.mkdir(parents=True, exist_ok=True)
            trash = trash_root / f"{key}-{uuid.uuid4().hex}"
            profile.rename(trash)
        try:
            self._save([dict(item) for item in self.records if item["id"] != key])
        except Exception:
            if trash is not None and trash.exists():
                profile.parent.mkdir(parents=True, exist_ok=True)
                trash.rename(profile)
            raise
        if trash is not None:
            shutil.rmtree(trash)

    def profile_path(self, key):
        if not any(record["id"] == key for record in self.records):
            raise ValueError("Không tìm thấy profile.")
        return self.root / "profiles" / key


def find_chrome():
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            candidate = Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if candidate.is_file():
                return candidate
    executable = shutil.which("chrome")
    return Path(executable) if executable else None


def profile_is_active(profile):
    profile = Path(profile)
    if os.name == "nt":
        script = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                  "$ErrorActionPreference = 'Stop'; "
                  "$commands = @(Get-CimInstance Win32_Process -Filter \"name = 'chrome.exe'\" | "
                  "Select-Object -ExpandProperty CommandLine); "
                  "ConvertTo-Json -InputObject $commands -Compress")
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, encoding="utf-8-sig", check=True,
                timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
            commands = json.loads(result.stdout)
            if not isinstance(commands, list):
                raise ValueError("Invalid process list")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise RuntimeError("Không kiểm tra được Chrome đang chạy. Thử lại sau khi đóng Chrome.") from error
        target = os.path.normcase(str(profile.resolve()))
        for command in commands:
            if not isinstance(command, str):
                # A process whose command line cannot be read cannot safely be ruled out.
                raise RuntimeError("Không đọc được thông tin Chrome đang chạy; hãy đóng Chrome rồi thử lại.")
            match = re.search(
                r'(?i)(?:^|\s)(?:"--user-data-dir=([^"]+)"|--user-data-dir(?:=|\s+)(?:"([^"]+)"|([^\s"]+)))',
                command)
            if match and os.path.normcase(str(Path(next(value for value in match.groups() if value)).resolve())) == target:
                return True
        return False
    return any((profile / marker).exists()
               for marker in ("DevToolsActivePort", "SingletonLock", "SingletonSocket", "SingletonCookie"))


def disable_chrome_password_bubble(profile):
    """Disable Chrome's 'Save password?' prompt in the profile's Preferences file."""
    prefs_path = Path(profile) / "Default" / "Preferences"
    try:
        prefs_path.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if prefs_path.is_file():
            loaded = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        data["credentials_enable_service"] = False
        profile_section = data.get("profile")
        if not isinstance(profile_section, dict):
            profile_section = {}
            data["profile"] = profile_section
        profile_section["password_manager_enabled"] = False
        profile_section["password_manager_leak_detection"] = False
        prefs_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError):
        pass


def chrome_command(executable, profile, automation=False, proxy_server=None, proxy_bypass=None):
    extra_flags = []
    if automation:
        extra_flags.extend([
            "--remote-debugging-port=0",
            "--remote-debugging-address=127.0.0.1",
            "--disable-blink-features=AutomationControlled",
        ])
    if proxy_server:
        extra_flags.append(f"--proxy-server={proxy_server}")
        if proxy_bypass:
            extra_flags.append(f"--proxy-bypass-list={proxy_bypass}")
    cmd = [
        str(executable),
        f"--user-data-dir={Path(profile).resolve()}",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        *extra_flags,
    ]
    if not automation:
        cmd.append("https://www.tiktok.com/signup/phone-or-email/email")
    return cmd


def close_profile_chrome(profile, process=None, timeout=6):
    """Terminate only Chrome processes bound to the given profile directory."""
    target = os.path.normcase(str(Path(profile).resolve()))
    if process is not None and process.poll() is None:
        try:
            process.terminate()
            process.wait(timeout=max(1, timeout / 2))
        except Exception:
            try:
                process.kill()
            except Exception:
                pass

    try:
        import psutil

        matched = []
        for proc in psutil.process_iter(["name", "cmdline"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if name not in ("chrome.exe", "chrome"):
                    continue
                cmdline = proc.info.get("cmdline") or []
                for arg in cmdline:
                    if arg.lower().startswith("--user-data-dir="):
                        val = arg.split("=", 1)[1].strip('"')
                        if os.path.normcase(str(Path(val).resolve())) == target:
                            matched.append(proc)
                            break
            except (psutil.Error, OSError, ValueError):
                continue

        for proc in matched:
            try:
                proc.terminate()
            except psutil.Error:
                pass
        if matched:
            _, alive = psutil.wait_procs(matched, timeout=max(1, timeout / 2))
            for proc in alive:
                try:
                    proc.kill()
                except psutil.Error:
                    pass
    except ImportError:
        pass

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            if not profile_is_active(profile):
                break
        except RuntimeError:
            break
        time.sleep(0.2)
    (Path(profile) / "DevToolsActivePort").unlink(missing_ok=True)
