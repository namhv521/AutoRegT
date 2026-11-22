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
    ProxyProviderError,
    fetch_proxyxoay_proxy,
    parse_proxies_text,
    parse_proxy_line,
    rotate_next_proxy,
)


class ProxyRelayTests(unittest.TestCase):
    def test_fetches_proxyxoay_http_proxy_and_location_label(self):
        response = Mock()
        response.json.return_value = {
            "status": 100,
            "proxyhttp": "42.117.243.215:10836::",
            "Nha Mang": "fpt",
            "Vi Tri": "HaNoi1",
        }
        with patch("proxy_relay.requests.get", return_value=response) as get:
            proxy, label = fetch_proxyxoay_proxy("private-key", province="0", whitelist="1.2.3.4")

        self.assertEqual((proxy.host, proxy.port), ("42.117.243.215", 10836))
        self.assertEqual(label, "http://42.117.243.215:10836 | FPT | HaNoi1")
        self.assertEqual(get.call_args.kwargs["params"], {
            "key": "private-key", "nhamang": "random", "tinhthanh": "0", "whitelist": "1.2.3.4",
        })

    def test_proxyxoay_api_error_does_not_expose_key(self):
        response = Mock()
        response.json.return_value = {"status": 102, "message": "key invalid"}
        with patch("proxy_relay.requests.get", return_value=response), \
                self.assertRaises(ProxyProviderError) as error:
            fetch_proxyxoay_proxy("private-key")
        self.assertNotIn("private-key", str(error.exception))
        self.assertIn("102", str(error.exception))

    def test_proxyxoay_retries_until_new_ip_is_ready(self):
        waiting = Mock()
        waiting.json.return_value = {"status": 101, "message": "vui long doi 5s"}
        ready = Mock()
        ready.json.return_value = {"status": 100, "proxyhttp": "1.2.3.4:10000::", "Nha Mang": "vnpt", "Vi Tri": "LangSon"}
        sleeps = []
        with patch("proxy_relay.requests.get", side_effect=[waiting, ready]):
            proxy, label = fetch_proxyxoay_proxy("k", "20", retries=3, sleep=sleeps.append)
        self.assertEqual((proxy.host, proxy.port), ("1.2.3.4", 10000))
        self.assertEqual(sleeps, [6])
        self.assertIn("LangSon", label)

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


if __name__ == "__main__":
    unittest.main()
