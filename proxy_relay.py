"""Proxy parsing, rotation, and local authenticated proxy relay for Chrome."""

import asyncio
import base64
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import socket
import ssl
import struct
import tempfile
import threading
from urllib.parse import unquote, urlsplit

import requests


HOST_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$|^\[[0-9a-fA-F:]+\]$")
PROXY_BYPASS_DEFAULT = "127.0.0.1;localhost;socialautopro.com;*.socialautopro.com"
PROXYXOAY_API_URL = "https://proxyxoay.shop/api/get.php"


class ProxyProviderError(RuntimeError):
    """Safe error returned by an external proxy provider."""


@dataclass(frozen=True)
class ProxyConfig:
    scheme: str
    host: str
    port: int
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)
    raw: str = field(default="", repr=False)

    @property
    def display_label(self) -> str:
        auth_tag = " (auth)" if self.username is not None else ""
        return f"{self.scheme}://{self.host}:{self.port}{auth_tag}"

    @property
    def requires_relay(self) -> bool:
        return self.username is not None


def parse_proxy_line(line: str, line_number: int = 1) -> ProxyConfig:
    """Parse common proxy formats without leaking credentials on error."""
    cleaned = line.strip()
    if not cleaned:
        raise ValueError(f"Dòng proxy {line_number} đang trống.")

    scheme = "http"
    host = ""
    port_str = ""
    username = None
    password = None

    if "://" in cleaned:
        parsed = urlsplit(cleaned)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https", "socks5"):
            raise ValueError(
                f"Dòng proxy {line_number}: giao thức không hỗ trợ (chỉ nhận http, https, socks5)."
            )
        try:
            port_val = parsed.port
        except ValueError as err:
            raise ValueError(f"Dòng proxy {line_number}: cổng proxy không hợp lệ.") from err
        host = parsed.hostname or ""
        if f"[{host}]" in parsed.netloc and ":" in host:
            host = f"[{host}]"
        port_str = str(port_val) if port_val is not None else ""
        if parsed.username is not None:
            username = unquote(parsed.username)
            password = unquote(parsed.password or "")
    else:
        working = cleaned
        lower = working.lower()
        if lower.startswith(("socks5:", "http:", "https:")):
            prefix, working = working.split(":", 1)
            scheme = prefix.lower()
        parts = working.split(":", 3)
        if len(parts) == 2:
            host, port_str = parts
        elif len(parts) == 4:
            host, port_str, username, password = parts
        else:
            raise ValueError(
                f"Dòng proxy {line_number} sai định dạng. Dùng ip:port, ip:port:user:pass hoặc socks5://..."
            )

    host = host.strip()
    if not host or not HOST_PATTERN.fullmatch(host):
        raise ValueError(f"Dòng proxy {line_number}: địa chỉ máy chủ proxy không hợp lệ.")
    try:
        port = int(port_str.strip())
    except ValueError as err:
        raise ValueError(f"Dòng proxy {line_number}: cổng proxy phải là số từ 1 đến 65535.") from err
    if not 1 <= port <= 65535:
        raise ValueError(f"Dòng proxy {line_number}: cổng proxy phải từ 1 đến 65535.")
    if username is not None and username == "":
        raise ValueError(f"Dòng proxy {line_number}: tài khoản proxy không được để trống.")

    return ProxyConfig(
        scheme=scheme,
        host=host,
        port=port,
        username=username,
        password=password,
        raw=cleaned,
    )


def parse_proxies_text(text: str) -> list[ProxyConfig]:
    """Parse multiline proxy list. Empty text returns an empty list (no proxy)."""
    proxies = []
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip():
            proxies.append(parse_proxy_line(line, number))
    return proxies


def atomic_write_lines(path: Path, lines: list[str]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp", delete=False
        ) as handle:
            temp_path = Path(handle.name)
            if lines:
                handle.write("\n".join(lines) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()


def rotate_next_proxy(path: Path) -> ProxyConfig | None:
    """Return the first proxy in proxies.txt and rotate it to the end of the file."""
    path = Path(path)
    if not path.exists():
        return None
    raw_text = path.read_text(encoding="utf-8-sig")
    nonblank = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if not nonblank:
        return None
    proxies = [parse_proxy_line(line, idx + 1) for idx, line in enumerate(nonblank)]
    selected = proxies[0]
    if len(nonblank) > 1:
        rotated = nonblank[1:] + [nonblank[0]]
        atomic_write_lines(path, rotated)
    return selected


def fetch_proxyxoay_proxy(
    key: str,
    province: str = "0",
    whitelist: str = "",
    retries: int = 0,
    sleep=None,
) -> tuple[ProxyConfig, str]:
    """Fetch one HTTP proxy (new IP) from proxyxoay.shop without exposing the API key.

    When ``retries`` > 0, non-100 responses (e.g. 101/102 while the IP is still
    rotating) are retried after waiting the number of seconds the API mentions
    (capped at 60s, default 10s).
    """
    import time as _time

    sleep = sleep or _time.sleep
    if not key.strip():
        raise ProxyProviderError("Chưa nhập key ProxyXoay.")
    params = {
        "key": key.strip(),
        "nhamang": "random",
        "tinhthanh": province.strip() or "0",
        "whitelist": whitelist.strip(),
    }

    last_error = None
    for attempt in range(retries + 1):
        try:
            response = requests.get(PROXYXOAY_API_URL, params=params, timeout=20)
            data = response.json()
        except (requests.RequestException, ValueError) as err:
            last_error = ProxyProviderError(f"Không lấy được proxy từ ProxyXoay ({type(err).__name__}).")
            last_error.__cause__ = err
            wait_s = 10
        else:
            status = data.get("status") if isinstance(data, dict) else None
            if status == 100:
                raw_proxy = re.sub(r":+\s*$", "", str(data.get("proxyhttp", "")).strip())
                try:
                    proxy = parse_proxy_line(raw_proxy)
                except ValueError as err:
                    raise ProxyProviderError("ProxyXoay trả về proxy HTTP không hợp lệ.") from err
                carrier = str(data.get("Nha Mang", "Không rõ")).strip().upper() or "Không rõ"
                location = str(data.get("Vi Tri", "Không rõ")).strip() or "Không rõ"
                return proxy, f"{proxy.display_label} | {carrier} | {location}"

            message = data.get("message", "Không có mô tả.") if isinstance(data, dict) else "Phản hồi không hợp lệ."
            message = str(message).replace(key.strip(), "***")
            last_error = ProxyProviderError(f"ProxyXoay trả status={status}: {message}")
            match = re.search(r"(\d+)\s*s", message)
            wait_s = int(match.group(1)) + 1 if match else 10
        if attempt < retries:
            sleep(min(max(wait_s, 3), 60))
    raise last_error


async def _pipe_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (OSError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.close()
        except OSError:
            pass


class LocalProxyRelay:
    """Local 127.0.0.1 HTTP proxy forwarding to an authenticated HTTP/HTTPS/SOCKS5 upstream."""

    def __init__(self, proxy: ProxyConfig | None):
        self.proxy = proxy
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: asyncio.AbstractServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None
        self._ready = threading.Event()
        self._start_error: BaseException | None = None

    @property
    def chrome_proxy_server(self) -> str | None:
        if self.proxy is None:
            return None
        if not self.proxy.requires_relay:
            return f"{self.proxy.scheme}://{self.proxy.host}:{self.proxy.port}"
        if self._port is None:
            raise RuntimeError("LocalProxyRelay chưa được khởi động.")
        return f"http://127.0.0.1:{self._port}"

    def start(self) -> "LocalProxyRelay":
        if self.proxy is None or not self.proxy.requires_relay or self._thread is not None:
            return self
        self._thread = threading.Thread(target=self._run_loop, name="LocalProxyRelay", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=10):
            raise RuntimeError("Không khởi động được cổng trung chuyển proxy cục bộ.")
        if self._start_error is not None:
            raise RuntimeError("Không thể mở cổng proxy cục bộ.") from self._start_error
        return self

    def close(self) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            def _shutdown():
                if self._server is not None:
                    self._server.close()
                for task in asyncio.all_tasks(loop):
                    task.cancel()
                loop.stop()

            loop.call_soon_threadsafe(_shutdown)
        if self._thread is not None:
            self._thread.join(timeout=3)
        self._thread = None
        self._loop = None
        self._server = None
        self._port = None

    def __enter__(self) -> "LocalProxyRelay":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            server = loop.run_until_complete(
                asyncio.start_server(self._handle_client, host="127.0.0.1", port=0)
            )
            self._server = server
            sock = server.sockets[0]
            self._port = sock.getsockname()[1]
            self._ready.set()
            loop.run_forever()
        except BaseException as err:
            self._start_error = err
            self._ready.set()
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()

    async def _handle_client(self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
        upstream_writer = None
        try:
            header_bytes = await asyncio.wait_for(client_reader.readuntil(b"\r\n\r\n"), timeout=20)
            header_text = header_bytes.decode("latin-1")
            lines = header_text.split("\r\n")
            request_line = lines[0]
            parts = request_line.split(" ")
            if len(parts) < 3:
                return
            method, target, version = parts[0], parts[1], parts[2]

            assert self.proxy is not None
            if self.proxy.scheme in ("http", "https"):
                upstream_reader, upstream_writer = await self._open_http_upstream()
                token = base64.b64encode(
                    f"{self.proxy.username}:{self.proxy.password or ''}".encode("utf-8")
                ).decode("ascii")
                filtered = [
                    line for line in lines[1:]
                    if line and not line.lower().startswith("proxy-authorization:")
                ]
                rebuilt = (
                    f"{request_line}\r\n"
                    f"Proxy-Authorization: Basic {token}\r\n"
                    + ("\r\n".join(filtered) + "\r\n" if filtered else "")
                    + "\r\n"
                )
                upstream_writer.write(rebuilt.encode("latin-1"))
                await upstream_writer.drain()
                await asyncio.gather(
                    _pipe_stream(client_reader, upstream_writer),
                    _pipe_stream(upstream_reader, client_writer),
                )
            elif self.proxy.scheme == "socks5":
                target_host, target_port, rewritten_header = _extract_socks_target(method, target, version, lines[1:])
                upstream_reader, upstream_writer = await self._open_socks5_upstream(target_host, target_port)
                if method.upper() == "CONNECT":
                    client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    await client_writer.drain()
                elif rewritten_header is not None:
                    upstream_writer.write(rewritten_header)
                    await upstream_writer.drain()
                await asyncio.gather(
                    _pipe_stream(client_reader, upstream_writer),
                    _pipe_stream(upstream_reader, client_writer),
                )
        except Exception:
            pass
        finally:
            for writer in (upstream_writer, client_writer):
                if writer is not None:
                    try:
                        writer.close()
                    except OSError:
                        pass

    async def _open_http_upstream(self):
        assert self.proxy is not None
        host = self.proxy.host.strip("[]")
        ssl_ctx = ssl.create_default_context() if self.proxy.scheme == "https" else None
        return await asyncio.wait_for(
            asyncio.open_connection(host, self.proxy.port, ssl=ssl_ctx),
            timeout=20,
        )

    async def _open_socks5_upstream(self, target_host: str, target_port: int):
        assert self.proxy is not None
        host = self.proxy.host.strip("[]")
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, self.proxy.port), timeout=20)
        try:
            writer.write(b"\x05\x02\x00\x02")
            await writer.drain()
            ver, chosen = await asyncio.wait_for(reader.readexactly(2), timeout=15)
            if ver != 5 or chosen not in (0, 2):
                raise RuntimeError("SOCKS5 handshake rejected")
            if chosen == 2:
                user_b = (self.proxy.username or "").encode("utf-8")
                pass_b = (self.proxy.password or "").encode("utf-8")
                writer.write(bytes([1, len(user_b)]) + user_b + bytes([len(pass_b)]) + pass_b)
                await writer.drain()
                auth_ver, status = await asyncio.wait_for(reader.readexactly(2), timeout=15)
                if auth_ver != 1 or status != 0:
                    raise RuntimeError("SOCKS5 authentication failed")

            clean_target = target_host.strip("[]")
            addr_payload = _socks5_address_bytes(clean_target)
            writer.write(b"\x05\x01\x00" + addr_payload + struct.pack("!H", target_port))
            await writer.drain()

            reply = await asyncio.wait_for(reader.readexactly(4), timeout=20)
            if reply[0] != 5 or reply[1] != 0:
                raise RuntimeError("SOCKS5 connect failed")
            atyp = reply[3]
            if atyp == 1:
                await asyncio.wait_for(reader.readexactly(6), timeout=10)
            elif atyp == 3:
                length = (await asyncio.wait_for(reader.readexactly(1), timeout=10))[0]
                await asyncio.wait_for(reader.readexactly(length + 2), timeout=10)
            elif atyp == 4:
                await asyncio.wait_for(reader.readexactly(18), timeout=10)
            return reader, writer
        except Exception:
            writer.close()
            raise


def _socks5_address_bytes(host: str) -> bytes:
    try:
        return b"\x01" + socket.inet_pton(socket.AF_INET, host)
    except OSError:
        pass
    try:
        return b"\x04" + socket.inet_pton(socket.AF_INET6, host)
    except OSError:
        pass
    encoded = host.encode("idna")
    return bytes([3, len(encoded)]) + encoded


def _extract_socks_target(method: str, target: str, version: str, header_lines: list[str]):
    if method.upper() == "CONNECT":
        if target.startswith("["):
            end = target.index("]")
            host = target[1:end]
            port = int(target[end + 2:])
        else:
            host, port_s = target.rsplit(":", 1)
            port = int(port_s)
        return host, port, None

    parsed = urlsplit(target)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    filtered = [
        line for line in header_lines
        if line and not line.lower().startswith(("proxy-authorization:", "proxy-connection:"))
    ]
    rebuilt = (
        f"{method} {path} {version}\r\n"
        + ("\r\n".join(filtered) + "\r\n" if filtered else "")
        + "\r\n"
    ).encode("latin-1")
    return host, port, rebuilt
