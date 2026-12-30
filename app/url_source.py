"""利用者が選んだ公開 HTTPS ページを一度だけ読み、テキストにする。"""
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPSConnection
import io
import ipaddress
import json
import logging
import multiprocessing
import re
import socket
import threading
from urllib.parse import quote, urljoin, urlsplit


MAX_BYTES = 8 * 1024 * 1024
MAX_TEXT = 1_000_000
TIMEOUT = 20
_slot = threading.Lock()
_BAD_URL = "公開された HTTPS の URL を指定してください。認証情報・ローカル宛て・443以外のポートは使えません。"
_FAILED = "本文を取得できませんでした。接続先・アクセス権・資料の形式を確認してください。"
_TOO_LONG = "抽出した本文が100万文字を超えたため、取り込みを中止しました。"


class _Rejected(ValueError):
    """Only these fixed messages may leave the worker."""


def _public(address):
    ip = ipaddress.ip_address(address)
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback:
        return False
    if ip.version == 4:
        # Include platform services and special ranges classified differently across Python versions.
        return (ip not in ipaddress.ip_network("192.0.0.0/24")
                and ip not in ipaddress.ip_network("192.88.99.0/24") and str(ip) != "168.63.129.16")
    return (ip in ipaddress.ip_network("2000::/3") and not ip.sixtofour
            and ip not in ipaddress.ip_network("2001::/23") and ip not in ipaddress.ip_network("3fff::/20"))


def _target(url):
    if (not isinstance(url, str) or len(url) > 4096 or not url.isprintable()
            or " " in url or "\\" in url):
        raise _Rejected(_BAD_URL)
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").encode("idna").decode("ascii").lower()
        if (parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443)
                or "%" in host or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa"))):
            raise _Rejected(_BAD_URL)
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if ("." not in host or len(host) > 253 or "[" in parts.netloc
                    or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                           for label in host.split("."))):
                raise _Rejected(_BAD_URL)
        else:
            if (not _public(address) or (address.version == 6 and
                    not re.fullmatch(r"\[[\da-fA-F:.]+\](?::443)?", parts.netloc))):
                raise _Rejected(_BAD_URL)
        path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
        if parts.query:
            path += "?" + quote(parts.query, safe="/?%:@!$&'()*+,;=-._~")
        return host, path
    except ValueError:
        raise _Rejected(_BAD_URL) from None


def _connect(address, timeout, source_address):
    # Use the very same numeric addresses checked here. No second DNS lookup at connect time.
    host, port = address
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not answers or any(not _public(row[4][0]) or row[4][1] != 443 for row in answers):
        raise _Rejected(_BAD_URL)
    for family, _, _, _, dest in answers:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout)
            sock.connect(dest)
            return sock
        except OSError:
            sock.close()
    raise _Rejected(_FAILED)


def _download(url):
    for _ in range(4):
        host, path = _target(url)
        # Preserve the original hostname for SNI, certificate validation and Host.
        conn = HTTPSConnection(host, timeout=6)
        conn._create_connection = _connect
        try:
            conn.request("GET", path, headers={"Accept": "text/html, application/xhtml+xml, application/pdf",
                                               "User-Agent": "DeepYomi/1.0"})
            with conn.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308) and response.getheader("Location"):
                    url = urljoin(url, response.getheader("Location"))
                    continue
                if response.status != 200 or response.getheader("Content-Range"):
                    raise _Rejected("ページを取得できませんでした。一般公開された資料の URL を確認してください。")
                mime = response.headers.get_content_type()
                if mime not in ("text/html", "application/xhtml+xml", "application/pdf"):
                    raise _Rejected("HTML と PDF に対応しています。")
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise _Rejected("圧縮されたページは取得できません。")
                size = response.length
                if size is not None and size > MAX_BYTES:
                    raise _Rejected("取得できる資料は8 MiBまでです。")
                data = response.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise _Rejected("取得できる資料は8 MiBまでです。")
                if not data or (size is not None and len(data) != size):
                    raise _Rejected(_FAILED)
                return url, mime, response.headers.get_content_charset(), data
        finally:
            conn.close()
    raise _Rejected("転送先が多いため取得を中止しました。資料の URL を直接指定してください。")


class _Article(HTMLParser):
    """Prefer a main/article subtree. Never run scripts or load subresources."""
    _ignore = set("head script style noscript template iframe svg canvas nav footer aside form button object".split())
    _void = set("area base br col embed hr img input link meta param source track wbr".split())
    _blocks = set("article section address main p div blockquote br li pre table tr td th h1 h2 h3 h4 h5 h6".split())

    def __init__(self):
        super().__init__()
        self.stack = [("", 0)]
        self.parts = [[], []]

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.stack = [("", 0)]
        level = self.stack[-1][1]
        attrs = dict(attrs)
        if (level < 0 or tag in self._ignore or "hidden" in attrs or attrs.get("aria-hidden") == "true"
                or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attrs.get("style") or "", re.I)):
            level = -1
        elif tag in ("main", "article") or attrs.get("role") == "main":
            level = 1
        if level >= 0 and tag in self._blocks:
            self.parts[level].append("\n")
        if tag not in self._void:
            if len(self.stack) > 512:
                raise _Rejected("HTML の構造が複雑すぎるため取得を中止しました。")
            self.stack.append((tag, level))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index][0] == tag:
                if tag in self._blocks:
                    self.handle_data("\n")
                del self.stack[index:]
                break

    def handle_data(self, data):
        level = self.stack[-1][1]
        if level >= 0:
            self.parts[level].append(data)

    def extract(self, html):
        self.feed(html)
        self.close()
        for parts in reversed(self.parts):
            lines = (" ".join(line.split()) for line in "".join(parts).splitlines())
            text = "\n".join(filter(None, lines))
            if text:
                return text
        raise _Rejected("HTML から本文を抽出できませんでした。JavaScript の実行には対応していません。")


def _html(url, charset, data):
    if not charset:
        meta = re.search(rb"""<meta\b[^>]*?charset\s*=\s*["']?([a-z0-9_-]+)""", data[:4096], re.I)
        charset = meta[1].decode() if meta else "utf-8"
    codecs = {"utf8": "utf-8-sig", "shiftjis": "cp932", "windows31j": "cp932", "cp932": "cp932",
              "sjis": "cp932", "eucjp": "euc_jp", "iso88591": "cp1252", "windows1252": "cp1252", "usascii": "ascii"}
    try:
        codec = codecs[charset.lower().replace("-", "").replace("_", "")]
        text = _Article().extract(data.decode(codec))
    except (KeyError, UnicodeError):
        raise _Rejected("ページの文字コードを読み取れませんでした。") from None
    note = "HTML からの抽出です。抄録のみ・本文の欠落・本文以外の混入がないか確認してください。"
    if re.search(r"/(abs|abstract)(/|$)", urlsplit(url).path, re.I):
        note = "抄録ページの可能性があります。" + note
    return text, note


def _pdf(data):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise _Rejected("暗号化された PDF は取得できません。")
    pages, missing, size = [], [], 0
    if len(reader.pages) > 500:
        raise _Rejected("URL から取得できる PDF は500ページまでです。")
    for number, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text().strip()
        except Exception:
            text = ""
        if not text:
            missing.append(str(number))
            continue
        size += len(text)
        if size > MAX_TEXT:
            raise _Rejected(_TOO_LONG)
        pages.append(f"[p.{number}]\n{text}")
    if not pages:
        raise _Rejected("PDF に抽出できるテキストがありません。画像の OCR には対応していません。")
    note = f"PDF 全{len(reader.pages)}ページ中{len(pages)}ページから文字を抽出。図表・数式などは欠落する場合があります。"
    if missing:
        note += "抽出できなかったページ：" + ", ".join(missing) + "。"
    return "\n\n".join(pages), note


def validate_source(item):
    """Validate local snapshots without visiting either URL or resolving their names."""
    keys = ("url", "finalUrl", "fetchedAt", "kind", "text", "notice")
    error = "取得した本文の形式が正しくありません。"
    if not isinstance(item, dict) or any(not isinstance(item.get(k), str) for k in keys):
        raise ValueError(error)
    _target(item["url"])
    _target(item["finalUrl"])
    try:
        stamp = datetime.fromisoformat(item["fetchedAt"])
        if stamp.utcoffset() != timezone.utc.utcoffset(None):
            raise ValueError
        for k in keys:
            item[k].encode("utf-8")
    except ValueError:
        raise ValueError(error) from None
    if (item["kind"] not in ("pdf", "html") or not item["text"].strip()
            or len(item["text"]) > MAX_TEXT or len(item["notice"]) > 4096 or len(item["fetchedAt"]) > 40):
        raise ValueError(error)
    return {k: item[k] for k in keys}


def _extract(url):
    final, mime, charset, data = _download(url)
    pdf = mime == "application/pdf"
    text, notice = _pdf(data) if pdf else _html(final, charset, data)
    if len(text) > MAX_TEXT:
        raise _Rejected(_TOO_LONG)
    return validate_source(dict(url=url, finalUrl=final, fetchedAt=datetime.now(timezone.utc).isoformat(),
                                kind="pdf" if pdf else "html", text=text, notice=notice))


def _worker(url, pipe):
    logging.disable(logging.CRITICAL)
    with pipe:
        try:
            result = _extract(url)
        except _Rejected as exc:
            result = str(exc)
        except Exception:
            result = _FAILED
        pipe.send_bytes(json.dumps(result, ensure_ascii=False).encode())


def fetch_source(url):
    """Bound even a blocked resolver, slow response or malformed PDF. No AI connection."""
    _target(url)
    if not _slot.acquire(False):
        raise ValueError("別の本文を取得中です。終了後にもう一度お試しください。")
    try:
        context = multiprocessing.get_context("spawn")
        reader, writer = context.Pipe(duplex=False)
        with reader, writer:
            process = context.Process(target=_worker, args=(url, writer), daemon=True)
            process.start()
            writer.close()
            try:
                if not reader.poll(TIMEOUT):
                    raise ValueError("本文の取得に時間がかかりすぎたため中止しました。")
                result = json.loads(reader.recv_bytes())
            finally:
                process.join(.2)
                if process.is_alive():
                    process.kill()
                    process.join()
                process.close()
        if isinstance(result, str):
            raise ValueError(result)
        return validate_source(result)
    except (EOFError, OSError):
        raise ValueError(_FAILED) from None
    finally:
        _slot.release()
