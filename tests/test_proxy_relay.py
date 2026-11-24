import asyncio
import base64
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from proxy_relay import (
    LocalProxyRelay,
    parse_proxies_text,
    parse_proxy_line,
    rotate_next_proxy,
)


class ProxyRelayTests(unittest.TestCase):
    def test_parses_standard_proxy_formats_without_exposing_secrets_in_repr(self):
        p1 = parse_proxy_line("103.1.2.3:8080")
        self.assertEqual((p1.scheme, p1.host, p1.port, p1.username), ("http", "103.1.2.3", 8080, None))
        self.assertFalse(p1.requires_relay)

        p2 = parse_proxy_line("103.1.2.3:8080:myuser:pa:ss:word")
        self.assertEqual((p2.scheme, p2.host, p2.port, p2.username, p2.password),
                         ("http", "103.1.2.3", 8080, "myuser", "pa:ss:word"))
        self.assertTrue(p2.requires_relay)
        self.assertNotIn("pa:ss:word", repr(p2))
        self.assertNotIn("myuser", p2.display_label)

        p3 = parse_proxy_line("socks5://u1:secret9@192.168.1.5:1080")
        self.assertEqual((p3.scheme, p3.host, p3.port, p3.username, p3.password),
                         ("socks5", "192.168.1.5", 1080, "u1", "secret9"))

        p4 = parse_proxy_line("socks5:10.0.0.2:9050:user2:pass2")
        self.assertEqual((p4.scheme, p4.host, p4.port, p4.username), ("socks5", "10.0.0.2", 9050, "user2"))

    def test_invalid_proxy_line_raises_clean_error_without_secret(self):
        for bad in ("bad-line", "1.2.3.4:99999:user:TopSecret", "ftp://user:TopSecret@1.2.3.4:21"):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as ctx:
                parse_proxy_line(bad)
            self.assertNotIn("TopSecret", str(ctx.exception))

    def test_empty_proxies_text_returns_empty_list(self):
        self.assertEqual(parse_proxies_text("\n  \n"), [])

    def test_rotate_next_proxy_cycles_through_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "proxies.txt"
            self.assertIsNone(rotate_next_proxy(path))

            path.write_text("1.1.1.1:8001:u1:p1\n2.2.2.2:8002:u2:p2\n", encoding="utf-8")
            first = rotate_next_proxy(path)
            second = rotate_next_proxy(path)
            third = rotate_next_proxy(path)
            self.assertEqual(first.host, "1.1.1.1")
            self.assertEqual(second.host, "2.2.2.2")
            self.assertEqual(third.host, "1.1.1.1")

    def test_local_http_proxy_relay_injects_proxy_authorization_header(self):
        captured_headers = []
        ready = threading.Event()

        def fake_upstream():
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
                srv.bind(("127.0.0.1", 0))
                srv.listen(1)
                fake_upstream.port = srv.getsockname()[1]
                ready.set()
                conn, _ = srv.accept()
                with conn:
                    data = conn.recv(4096).decode("latin-1")
                    captured_headers.append(data)
                    conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")

        t = threading.Thread(target=fake_upstream, daemon=True)
        t.start()
        ready.wait(timeout=5)

        cfg = parse_proxy_line(f"127.0.0.1:{fake_upstream.port}:alice:wonderland")
        with LocalProxyRelay(cfg) as relay:
            endpoint = relay.chrome_proxy_server
            self.assertTrue(endpoint.startswith("http://127.0.0.1:"))
            relay_port = int(endpoint.rsplit(":", 1)[1])
            with socket.create_connection(("127.0.0.1", relay_port), timeout=5) as client:
                client.sendall(b"CONNECT www.tiktok.com:443 HTTP/1.1\r\nHost: www.tiktok.com:443\r\n\r\n")
                resp = client.recv(1024)
                self.assertIn(b"200", resp)

        t.join(timeout=3)
        expected_token = base64.b64encode(b"alice:wonderland").decode("ascii")
        self.assertEqual(len(captured_headers), 1)
        self.assertIn(f"Proxy-Authorization: Basic {expected_token}", captured_headers[0])

    def test_local_relay_hot_swaps_upstream_proxy_without_restarting(self):
        from proxy_relay import build_proxifier_mumu_profile_xml

        captured: list[tuple[str, str]] = []

        def _make_fake_upstream(tag: str):
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            srv.listen(2)
            port = srv.getsockname()[1]

            def _serve():
                try:
                    conn, _ = srv.accept()
                    with conn:
                        data = conn.recv(4096).decode("latin-1")
                        captured.append((tag, data))
                        conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                finally:
                    srv.close()

            th = threading.Thread(target=_serve, daemon=True)
            th.start()
            return port, th

        p1, t1 = _make_fake_upstream("P1")
        p2, t2 = _make_fake_upstream("P2")
        cfg1 = parse_proxy_line(f"127.0.0.1:{p1}:u1:pass1")
        cfg2 = parse_proxy_line(f"127.0.0.1:{p2}")  # unauthenticated HTTP proxy

        with LocalProxyRelay(cfg1, listen_port=0, always_relay=True) as relay:
            relay_port = relay.port
            self.assertIsNotNone(relay_port)
            with socket.create_connection(("127.0.0.1", relay_port), timeout=5) as c1:
                c1.sendall(b"CONNECT api.ipify.org:443 HTTP/1.1\r\nHost: api.ipify.org:443\r\n\r\n")
                self.assertIn(b"200", c1.recv(1024))

            relay.set_upstream(cfg2)
            with socket.create_connection(("127.0.0.1", relay_port), timeout=5) as c2:
                c2.sendall(b"CONNECT api.ipify.org:443 HTTP/1.1\r\nHost: api.ipify.org:443\r\n\r\n")
                self.assertIn(b"200", c2.recv(1024))

        t1.join(timeout=3)
        t2.join(timeout=3)
        self.assertEqual([tag for tag, _ in captured], ["P1", "P2"])
        self.assertIn(base64.b64encode(b"u1:pass1").decode("ascii"), captured[0][1])
        self.assertNotIn("Proxy-Authorization:", captured[1][1])

        xml = build_proxifier_mumu_profile_xml(18888)
        self.assertIn("<Port>18888</Port>", xml)
        self.assertIn("MuMuVMMHeadless.exe", xml)
        self.assertIn('<Action type="Direct" />', xml)


if __name__ == "__main__":
    unittest.main()
