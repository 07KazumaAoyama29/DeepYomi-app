"""Public URL import with synthetic HTTP responses, no network or real reader data."""
import base64
from http.client import HTTPResponse
import io
import json
import socket
import time
import unittest
from unittest.mock import patch

import url_source as source
from test_storage import pdf


URL = "https://example.org/論文?a=1#title"


def response(data=b"article", mime="text/html", *, headers="", status=200):
    raw = f"HTTP/1.1 {status} OK\r\nContent-Type: {mime}\r\n{headers}\r\n".encode() + data
    class FakeSocket:
        def makefile(self, mode):
            return io.BytesIO(raw)
    result = HTTPResponse(FakeSocket())
    result.begin()
    return result


def answer(ip):
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443))


def fixture_worker(url, pipe):
    with patch.object(source, "_download", return_value=(url, "text/html", None, b"<main>fixture</main>")):
        with pipe:
            pipe.send_bytes(json.dumps(source._extract(url)).encode())


def stalled_worker(url, pipe):
    time.sleep(30)


class UrlTests(unittest.TestCase):
    def test_forbidden_urls_checked_before_dns_or_worker(self):
        for url in (None, "", "http://example.com", "file:///home", "https://username:secret@example.com",
                    "https://@example.com", "https://localhost", "https://abc.local/p", "https://example.com:80",
                    "https://example.com:abc", "https://example.com/#\n", "https://example.com\\secret",
                    "https://127.0.0.1", "https://10.0.0.1", "https://[::1]", "https://[::ffff:192.168.0.8]",
                    "https://[64:ff9b::7f00:1]", "https://[2002:7f00:1::]", "https://[fe80::1%25eth0]",
                    "https://168.63.129.16", "https://169.254.169.254", "https://100.64.1.2", "https://224.0.0.1",
                    "https://192.88.99.1", "https://[3fff::1]", "https://[2001:4860:4860::8888].example.org"):
            with self.subTest(url=url), patch("multiprocessing.get_context") as context:
                with self.assertRaisesRegex(ValueError, "公開"):
                    source.fetch_source(url)
                context.assert_not_called()

    def test_check_all_answers_then_pin_verified_ip(self):
        valid = answer("93.184.216.34")
        with patch("socket.getaddrinfo", return_value=[valid, answer("127.0.0.1")]), patch("socket.socket") as sock:
            with self.assertRaises(ValueError):
                source._connect(("example.org", 443), 3, None)
            sock.assert_not_called()
        with patch("socket.getaddrinfo", return_value=[valid]) as lookup, patch("socket.socket") as sock:
            source._connect(("example.org", 443), 3, None)
            lookup.assert_called_once()
            sock.return_value.connect.assert_called_once_with(valid[-1])

    def test_real_transport_invokes_address_check_before_connecting(self):
        with patch("socket.getaddrinfo", return_value=[answer("127.0.0.1")]), patch("socket.socket") as sock:
            with self.assertRaisesRegex(ValueError, "公開"):
                source._download(URL)
            sock.assert_not_called()

    @patch("url_source.HTTPSConnection")
    def test_redirect_target_revalidated_and_loops_bounded(self, https):
        for location in ("http://example.org/", "https://127.0.0.1/", "//[::1]/"):
            https.reset_mock()
            https.return_value.getresponse.return_value = response(status=302, headers=f"Location: {location}\r\n")
            with self.assertRaisesRegex(ValueError, "公開"):
                source._extract(URL)
            https.assert_called_once()
        https.reset_mock()
        https.return_value.getresponse.side_effect = [
            response(status=307, headers="Location: /again\r\n") for _ in range(4)]
        with self.assertRaisesRegex(ValueError, "転送"):
            source._extract(URL)
        self.assertEqual(https.call_count, 4)

    @patch("url_source.HTTPSConnection")
    def test_extracts_only_article_without_scripts_or_subrequests(self, https):
        html = """<head><title>ignore</title></head>other<article><h1>調査</h1><nav>ignore</nav>
             <script>ignore</script><p>研究の<em>目的</em>は？</p><img src="/other">
             <p hidden>ignore</p><span style="display:none">ignore</span><p>4 &lt; 5</p></article>"""
        https.return_value.getresponse.side_effect = [
            response(status=301, headers="Location: //example.net/abs/page\r\nSet-Cookie: session=private\r\n"),
            response(html.encode("cp932"), "text/html; charset=shift_jis")]
        item = source._extract(URL)
        self.assertEqual(item["url"], URL)
        self.assertEqual(item["kind"], "html")
        self.assertEqual(item["finalUrl"], "https://example.net/abs/page")
        self.assertEqual(item["text"], "調査\n研究の目的は？\n4 < 5")
        self.assertIn("抄録ページ", item["notice"])
        self.assertEqual(https.call_count, 2)
        self.assertIs(https.return_value._create_connection, source._connect)
        first, last = https.return_value.request.call_args_list
        self.assertEqual(first.args, ("GET", "/%E8%AB%96%E6%96%87?a=1"))
        self.assertEqual(last.args, ("GET", "/abs/page"))
        self.assertEqual(set(last.kwargs["headers"]), {"Accept", "User-Agent"})

    @patch("url_source.HTTPSConnection")
    def test_bounded_input_no_silent_truncation(self, https):
        with patch.object(source, "MAX_BYTES", 32), patch.object(source, "MAX_TEXT", 12):
            for reply in (response(b"a" * 33), response(b"a" * 13), response(headers="Content-Length: 12345\r\n"),
                          response(headers="Content-Length: 31\r\n"), response(status=401), response(status=206),
                          response(headers="Content-Encoding: gzip\r\n"), response(mime="image/png"),
                          response(b"<script>x</script>"), response(b"\x80")):
                https.return_value.getresponse.return_value = reply
                with self.assertRaises(ValueError):
                    source._extract(URL)

    @patch("url_source.HTTPSConnection")
    def test_pdf_page_ranges_and_no_ocr(self, https):
        https.return_value.getresponse.side_effect = [
            response(base64.b64decode(pdf(blank=blank)["data"]), "application/pdf") for blank in (False, True)]
        item = source._extract(URL)
        self.assertEqual(item["kind"], "pdf")
        self.assertEqual(item["text"], "[p.1]\nCloud-72")
        self.assertIn("ページ：2", item["notice"])
        with self.assertRaisesRegex(ValueError, "OCR"):
            source._extract(URL)

    def test_storage_validation_is_offline_and_strips_permissions(self):
        item = dict(url=URL, finalUrl=URL, kind="pdf", fetchedAt="2026-12-31T00:00:00Z", text="資料", notice="")
        with patch("socket.getaddrinfo") as dns:
            self.assertEqual(source.validate_source(dict(item, enabled=True)), item)
            for error in (dict(url="file:///"), dict(finalUrl="https://127.0.0.1"), dict(fetchedAt="today"),
                          dict(text=" "), dict(kind="png"), dict(text="\ud800"), dict(notice=None)):
                with self.assertRaises(ValueError):
                    source.validate_source(item | error)
            dns.assert_not_called()

    def test_worker_failure_does_not_expose_remote_error(self):
        import multiprocessing
        reader, writer = multiprocessing.Pipe(duplex=False)
        with reader, patch.object(source, "_extract", side_effect=ValueError("private")), patch("logging.disable"):
            source._worker(URL, writer)
            self.assertNotIn("private", json.loads(reader.recv_bytes()))

    def test_terminate_stalled_worker_and_allow_next_fetch(self):
        with patch.object(source, "_worker", stalled_worker), patch.object(source, "TIMEOUT", 0.01):
            with self.assertRaisesRegex(ValueError, "時間"):
                source.fetch_source(URL)
        with patch.object(source, "_worker", fixture_worker):
            self.assertEqual(source.fetch_source(URL)["text"], "fixture")


if __name__ == "__main__":
    unittest.main()
