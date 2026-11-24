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
import subprocess
import tempfile
import threading
import time
from urllib.parse import unquote, urlsplit
from xml.sax.saxutils import escape as _xml_escape

import requests


HOST_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$|^\[[0-9a-fA-F:]+\]$")
PROXY_BYPASS_DEFAULT = "127.0.0.1;localhost;socialautopro.com;*.socialautopro.com"
DEFAULT_MUMU_RELAY_PORT = 18888
DEFAULT_MUMU_PROXIFIER_APPS = (
    "MuMuVMMHeadless.exe",
    "MuMuNxHeadless.exe",
    "MuMuVMMNetNAT.exe",
)
PROXIFIER_SEARCH_CANDIDATES = (
    Path(r"C:\Users\Lenovo\Downloads\FakeProxyVip\FakeProxyVip\ProxifierPE\Proxifier.exe"),
    Path(r"C:\Program Files (x86)\Proxifier\Proxifier.exe"),
    Path(r"C:\Program Files\Proxifier\Proxifier.exe"),
)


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
    """Local 127.0.0.1 HTTP proxy forwarding to an HTTP/HTTPS/SOCKS5 upstream (with hot-swap support)."""

    def __init__(
        self,
        proxy: ProxyConfig | None = None,
        *,
        listen_port: int = 0,
        always_relay: bool = False,
    ):
        self._lock = threading.Lock()
        self._proxy: ProxyConfig | None = proxy
        self._listen_port = int(listen_port)
        self._always_relay = bool(always_relay)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: asyncio.AbstractServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None
        self._ready = threading.Event()
        self._start_error: BaseException | None = None

    @property
    def proxy(self) -> ProxyConfig | None:
        with self._lock:
            return self._proxy

    @proxy.setter
    def proxy(self, value: ProxyConfig | None) -> None:
        self.set_upstream(value)

    @property
    def port(self) -> int | None:
        return self._port

    def get_upstream(self) -> ProxyConfig | None:
        with self._lock:
            return self._proxy

    def set_upstream(self, proxy: ProxyConfig | None) -> None:
        """Atomically switch the upstream proxy used for all new connections."""
        with self._lock:
            self._proxy = proxy

    @property
    def chrome_proxy_server(self) -> str | None:
        current = self.get_upstream()
        if self._always_relay:
            if self._port is None:
                raise RuntimeError("LocalProxyRelay chưa được khởi động.")
            return f"http://127.0.0.1:{self._port}"
        if current is None:
            return None
        if not current.requires_relay:
            return f"{current.scheme}://{current.host}:{current.port}"
        if self._port is None:
            raise RuntimeError("LocalProxyRelay chưa được khởi động.")
        return f"http://127.0.0.1:{self._port}"

    def start(self) -> "LocalProxyRelay":
        current = self.get_upstream()
        if self._thread is not None:
            return self
        if not self._always_relay and (current is None or not current.requires_relay):
            return self
        self._ready.clear()
        self._start_error = None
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
                asyncio.start_server(self._handle_client, host="127.0.0.1", port=self._listen_port)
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
                if self._server is not None:
                    self._server.close()
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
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

            upstream = self.get_upstream()
            if upstream is None:
                client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                await client_writer.drain()
                return

            if upstream.scheme in ("http", "https"):
                upstream_reader, upstream_writer = await self._open_http_upstream(upstream)
                filtered = [
                    line for line in lines[1:]
                    if line and not line.lower().startswith("proxy-authorization:")
                ]
                auth_header = ""
                if upstream.username is not None:
                    token = base64.b64encode(
                        f"{upstream.username}:{upstream.password or ''}".encode("utf-8")
                    ).decode("ascii")
                    auth_header = f"Proxy-Authorization: Basic {token}\r\n"
                rebuilt = (
                    f"{request_line}\r\n"
                    f"{auth_header}"
                    + ("\r\n".join(filtered) + "\r\n" if filtered else "")
                    + "\r\n"
                )
                upstream_writer.write(rebuilt.encode("latin-1"))
                await upstream_writer.drain()
                await asyncio.gather(
                    _pipe_stream(client_reader, upstream_writer),
                    _pipe_stream(upstream_reader, client_writer),
                )
            elif upstream.scheme == "socks5":
                target_host, target_port, rewritten_header = _extract_socks_target(method, target, version, lines[1:])
                upstream_reader, upstream_writer = await self._open_socks5_upstream(upstream, target_host, target_port)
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

    async def _open_http_upstream(self, upstream: ProxyConfig):
        host = upstream.host.strip("[]")
        ssl_ctx = ssl.create_default_context() if upstream.scheme == "https" else None
        return await asyncio.wait_for(
            asyncio.open_connection(host, upstream.port, ssl=ssl_ctx),
            timeout=20,
        )

    async def _open_socks5_upstream(self, upstream: ProxyConfig, target_host: str, target_port: int):
        host = upstream.host.strip("[]")
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, upstream.port), timeout=20)
        try:
            writer.write(b"\x05\x02\x00\x02" if upstream.username is not None else b"\x05\x01\x00")
            await writer.drain()
            ver, chosen = await asyncio.wait_for(reader.readexactly(2), timeout=15)
            if ver != 5 or chosen not in (0, 2):
                raise RuntimeError("SOCKS5 handshake rejected")
            if chosen == 2:
                user_b = (upstream.username or "").encode("utf-8")
                pass_b = (upstream.password or "").encode("utf-8")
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


def find_proxifier_exe(override: Path | str | None = None) -> Path | None:
    """Locate Proxifier.exe (Portable Edition bundled with FakeProxyVip or standard Windows install)."""
    candidates: list[Path] = []
    if override is not None and str(override).strip():
        candidates.append(Path(str(override).strip()))
    env_path = os.environ.get("PROXIFIER_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend(PROXIFIER_SEARCH_CANDIDATES)
    for path in candidates:
        if path.is_file():
            return path
    return None


def build_proxifier_mumu_profile_xml(
    relay_port: int,
    *,
    relay_host: str = "127.0.0.1",
    applications: tuple[str, ...] = DEFAULT_MUMU_PROXIFIER_APPS,
    direct_only: bool = False,
) -> str:
    """Build a Proxifier v4 (.ppx) XML profile routing ONLY MuMuPlayer VM processes to a local relay."""
    apps_attr = "; ".join(f'"{_xml_escape(app)}"' for app in applications if app.strip())
    if direct_only:
        proxy_list_xml = "\t<ProxyList />\n"
        mumu_rule_xml = ""
    else:
        proxy_list_xml = (
            "\t<ProxyList>\n"
            "\t\t<Proxy id=\"100\" type=\"HTTPS\">\n"
            "\t\t\t<Authentication enabled=\"false\" />\n"
            "\t\t\t<Options>0</Options>\n"
            f"\t\t\t<Port>{int(relay_port)}</Port>\n"
            f"\t\t\t<Address>{_xml_escape(relay_host)}</Address>\n"
            "\t\t</Proxy>\n"
            "\t</ProxyList>\n"
        )
        mumu_rule_xml = (
            "\t\t<Rule enabled=\"true\">\n"
            "\t\t\t<Action type=\"Proxy\">100</Action>\n"
            f"\t\t\t<Applications>{apps_attr}</Applications>\n"
            "\t\t\t<Name>MuMuRelay</Name>\n"
            "\t\t</Rule>\n"
        )

    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<ProxifierProfile version=\"102\" platform=\"Windows\" product_id=\"1\" product_minver=\"400\">\n"
        "\t<Options>\n"
        "\t\t<Resolve>\n"
        "\t\t\t<AutoModeDetection enabled=\"true\" />\n"
        "\t\t\t<ViaProxy enabled=\"false\" />\n"
        "\t\t\t<ExclusionList OnlyFromListMode=\"false\">%ComputerName%; localhost; *.local</ExclusionList>\n"
        "\t\t\t<DnsUdpMode>0</DnsUdpMode>\n"
        "\t\t</Resolve>\n"
        "\t\t<Encryption mode=\"disabled\" />\n"
        "\t\t<ConnectionLoopDetection enabled=\"true\" resolve=\"false\" />\n"
        "\t\t<ProcessOtherUsers enabled=\"false\" />\n"
        "\t\t<ProcessServices enabled=\"false\" />\n"
        "\t\t<HandleDirectConnections enabled=\"false\" />\n"
        "\t\t<HttpProxiesSupport enabled=\"false\" />\n"
        "\t\t<ProxificationPortableEngine subsystem=\"32\">\n"
        "\t\t\t<Type hotpatch=\"true\">Prologue</Type>\n"
        "\t\t\t<Location>Winsock</Location>\n"
        "\t\t</ProxificationPortableEngine>\n"
        "\t\t<ProxificationPortableEngine subsystem=\"64\">\n"
        "\t\t\t<Type hotpatch=\"true\">Prologue</Type>\n"
        "\t\t\t<Location>Winsock</Location>\n"
        "\t\t</ProxificationPortableEngine>\n"
        "\t</Options>\n"
        f"{proxy_list_xml}"
        "\t<ChainList />\n"
        "\t<RuleList>\n"
        "\t\t<Rule enabled=\"true\">\n"
        "\t\t\t<Action type=\"Direct\" />\n"
        "\t\t\t<Targets>localhost; 127.0.0.1; %ComputerName%; ::1; 10.0.0.0-10.255.255.255; 192.168.0.0-192.168.255.255</Targets>\n"
        "\t\t\t<Name>Localhost</Name>\n"
        "\t\t</Rule>\n"
        f"{mumu_rule_xml}"
        "\t\t<Rule enabled=\"true\">\n"
        "\t\t\t<Action type=\"Direct\" />\n"
        "\t\t\t<Name>Default</Name>\n"
        "\t\t</Rule>\n"
        "\t</RuleList>\n"
        "</ProxifierProfile>\n"
    )


def _is_proxifier_running() -> bool:
    if os.name != "nt":
        return False
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Proxifier.exe", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=creationflags,
        )
        return "proxifier.exe" in (res.stdout or "").lower()
    except Exception:
        return False


class ProxifierRelaySession:
    """Manages one fixed LocalProxyRelay + ProxifierPE profile so MuMuPlayer rotates static proxies seamlessly."""

    def __init__(
        self,
        *,
        proxifier_exe: Path | str | None = None,
        profile_dir: Path | None = None,
        listen_port: int = DEFAULT_MUMU_RELAY_PORT,
        applications: tuple[str, ...] = DEFAULT_MUMU_PROXIFIER_APPS,
        initial_proxy: ProxyConfig | None = None,
    ):
        self.proxifier_exe = find_proxifier_exe(proxifier_exe)
        self.profile_dir = Path(profile_dir) if profile_dir is not None else Path.cwd() / "data"
        self.listen_port = int(listen_port)
        self.applications = tuple(applications)
        self.relay = LocalProxyRelay(initial_proxy, listen_port=self.listen_port, always_relay=True)
        self.profile_path = self.profile_dir / "mumu_relay.ppx"
        self.direct_profile_path = self.profile_dir / "mumu_direct.ppx"
        self._started_proxifier = False
        self._active = False

    @property
    def relay_port(self) -> int | None:
        return self.relay.port

    def start(self, on_progress=None) -> "ProxifierRelaySession":
        if self._active:
            return self
        if self.proxifier_exe is None or not self.proxifier_exe.is_file():
            raise RuntimeError(
                "Không tìm thấy Proxifier.exe (cần ProxifierPE trong FakeProxyVip hoặc Proxifier đã cài)."
            )

        self.relay.start()
        assert self.relay.port is not None

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        xml = build_proxifier_mumu_profile_xml(self.relay.port, applications=self.applications)
        self.profile_path.write_text(xml, encoding="utf-8")

        was_running = _is_proxifier_running()
        self._load_profile(self.profile_path)
        self._started_proxifier = not was_running
        self._active = True

        # Wait briefly for ProxifierPE to initialize and activate the profile.
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if _is_proxifier_running():
                break
            time.sleep(0.4)
        time.sleep(1.5)

        if on_progress:
            on_progress(
                f"Đã bật Local Proxy Relay 127.0.0.1:{self.relay.port} và nạp profile ProxifierPE cho MuMuPlayer."
            )
        return self

    def set_proxy(self, proxy: ProxyConfig, on_progress=None) -> None:
        """Hot-swap the active upstream proxy for all MuMu VM connections without restarting Proxifier."""
        self.relay.set_upstream(proxy)
        if on_progress:
            on_progress(f"Đã chuyển proxy relay 127.0.0.1:{self.relay.port} -> {proxy.display_label}")

    def _load_profile(self, ppx_path: Path) -> None:
        assert self.proxifier_exe is not None
        subprocess.Popen(
            [str(self.proxifier_exe), str(ppx_path), "silent-load"],
            cwd=str(self.proxifier_exe.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def close(self, *, stop_proxifier_if_started: bool = True, on_progress=None) -> None:
        try:
            if self._active and self.proxifier_exe is not None and self.proxifier_exe.is_file():
                try:
                    self.direct_profile_path.write_text(
                        build_proxifier_mumu_profile_xml(self.listen_port, direct_only=True),
                        encoding="utf-8",
                    )
                    self._load_profile(self.direct_profile_path)
                    time.sleep(0.8)
                except Exception:
                    pass
                if stop_proxifier_if_started and self._started_proxifier and os.name == "nt":
                    try:
                        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                        subprocess.run(
                            ["taskkill", "/IM", "Proxifier.exe", "/T", "/F"],
                            capture_output=True,
                            timeout=10,
                            creationflags=creationflags,
                        )
                    except Exception:
                        pass
        finally:
            self.relay.close()
            self._active = False
            self._started_proxifier = False
            if on_progress:
                on_progress("Đã tắt Local Proxy Relay & khôi phục cấu hình ProxifierPE.")

    def __enter__(self) -> "ProxifierRelaySession":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
