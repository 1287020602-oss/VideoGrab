"""Read explicit MP4 sources from user-supplied HTML; never execute the page."""
import http.client
import ipaddress
import json
import re
import socket
import ssl
from contextlib import closing, contextmanager
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4


MAX_PAGE_CHARS = 4 * 1024 * 1024
MAX_VIDEO_BYTES = 1024 * 1024 * 1024
_ACCOUNT_KEYS = {
    "access_token", "authorization", "cookie", "cookies", "credentials", "csrf", "csrftoken",
    "headers", "password", "session", "session_id", "sessionid", "signed_request",
}


def instagram_shortcode(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        match = re.fullmatch(r"/(?:reels?|p)/([\w-]{5,20})/?", parts.path, re.ASCII)
        if (parts.scheme == "https" and parts.netloc.lower() in ("instagram.com", "www.instagram.com")
                and match):
            return match.group(1)
    except ValueError:
        pass
    return None


def _mp4_parts(url: str, reel_media: bool = False):
    if not url or len(url) > 4096 or any(not 33 <= ord(c) <= 126 or c in "\\#" for c in url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.netloc.lower() not in (host, f"{host}:443")
                or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
                or not parts.path.lower().endswith(".mp4")):
            return None
        if reel_media:
            if not any(host == domain or host.endswith("." + domain) for domain in ("cdninstagram.com", "fbcdn.net")):
                return None
            if any(key.lower().replace("-", "_") in _ACCOUNT_KEYS
                   for key, _ in parse_qsl(parts.query, keep_blank_values=True, max_num_fields=48)):
                return None
        elif "?" in url:
            return None
        return parts
    except ValueError:
        return None


class _PageVideos(HTMLParser):
    def __init__(self, shortcode: str | None):
        super().__init__(convert_charrefs=True)
        self.urls = {}
        self.video_depth = 0
        self.shortcode = shortcode
        self.meta_urls = []
        self.page_codes = set()
        self.data_block = False

    def add(self, value):
        if isinstance(value, str) and len(self.urls) < 30 and _mp4_parts(value, bool(self.shortcode)):
            self.urls[value] = None

    def read_records(self, text):
        try:
            pending = [json.loads(text)]
        except (ValueError, RecursionError):
            return
        while pending and len(self.urls) < 30:
            node = pending.pop()
            if isinstance(node, list):
                pending.extend(reversed(node))
            elif isinstance(node, dict):
                if any(node.get(key) == self.shortcode for key in ("code", "shortcode")) or any(
                    isinstance(link, str) and instagram_shortcode(link) == self.shortcode
                    for link in (node.get("permalink"), node.get("url"))
                ):
                    for key in ("video_url", "media_url", "contentUrl"):
                        self.add(node.get(key))
                    versions = node.get("video_versions")
                    if isinstance(versions, list):
                        for version in versions:
                            if isinstance(version, dict):
                                self.add(version.get("url"))
                pending.extend(reversed([
                    value for key, value in node.items()
                    if isinstance(value, (dict, list)) and key.lower().replace("-", "_") not in _ACCOUNT_KEYS
                ]))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.shortcode:
            if tag == "script":
                self.data_block = not attrs.get("src") and attrs.get("type") in ("application/json", "application/ld+json")
            elif tag == "meta":
                prop = attrs.get("property")
                value = attrs.get("content") or ""
                if prop == "og:url" and (code := instagram_shortcode(value)):
                    self.page_codes.add(code)
                elif prop in ("og:video", "og:video:url", "og:video:secure_url") and len(self.meta_urls) < 30:
                    self.meta_urls.append(value)
            elif tag == "link" and attrs.get("rel") == "canonical" and (code := instagram_shortcode(attrs.get("href") or "")):
                self.page_codes.add(code)
            return

        value = None
        if tag == "video":
            self.video_depth += 1
            value = attrs.get("src")
        elif tag == "source" and self.video_depth:
            value = attrs.get("src")
        elif tag == "meta" and attrs.get("property") in ("og:video", "og:video:url", "og:video:secure_url"):
            value = attrs.get("content")
        self.add(value)

    def handle_data(self, data):
        if self.data_block:
            self.read_records(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.data_block = False
        elif tag == "video" and self.video_depth:
            self.video_depth -= 1


def page_videos(html: str, *, reel_url: str = "") -> list[str]:
    if len(html) > MAX_PAGE_CHARS:
        raise ValueError("page too large")
    shortcode = instagram_shortcode(reel_url) if reel_url else None
    if reel_url and not shortcode:
        raise ValueError("invalid Reel link")
    parser = _PageVideos(shortcode)
    source = html.lstrip("\ufeff \t\r\n")
    if shortcode and source.startswith(("{", "[")):
        parser.read_records(source)
    else:
        parser.feed(source)
        parser.close()
    if shortcode and parser.page_codes == {shortcode}:
        for url in parser.meta_urls:
            parser.add(url)
    return list(parser.urls)


@contextmanager
def _media_response(parts):
    host = parts.hostname
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = {ipaddress.ip_address(record[4][0]) for record in records}
    if not addresses or any(not addr.is_global or addr.is_multicast for addr in addresses):
        raise ValueError("not a public host")
    address = min(addresses, key=lambda addr: (addr.version, int(addr)))
    # Connect to the exact address just checked, but still verify TLS for the hostname.
    with socket.create_connection((str(address), 443), timeout=15) as raw:
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
            with closing(http.client.HTTPSConnection(host)) as connection:
                connection.sock = tls
                target = parts.path + (f"?{parts.query}" if parts.query else "")
                connection.request("GET", target, headers={"Accept": "video/mp4, application/octet-stream"})
                with connection.getresponse() as response:
                    yield response


def save_page_video(url: str, output: Path, cancelled, *, reel_media: bool = False) -> Path:
    parts = _mp4_parts(url, reel_media)
    if parts is None:
        raise ValueError("invalid video resource")
    with _media_response(parts) as response:
        content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if response.status != 200 or content_type not in ("video/mp4", "application/octet-stream"):
            raise ValueError("video was not offered")
        declared = int(response.headers.get("Content-Length", "0"))
        if declared < 0 or declared > MAX_VIDEO_BYTES:
            raise ValueError("invalid media size")
        head = response.read(12)
        if len(head) != 12 or head[4:8] != b"ftyp":
            raise ValueError("not an MP4 file")
        output.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=output, suffix=".part", delete=False) as writable:
            staging = Path(writable.name)
            try:
                count = writable.write(head)
                while not cancelled():
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    count += len(chunk)
                    if count > MAX_VIDEO_BYTES:
                        raise ValueError("video too large")
                    writable.write(chunk)
                if cancelled():
                    raise InterruptedError("cancelled")
                if declared and count != declared:
                    raise ValueError("incomplete video")
                writable.close()
                path = output / f"VideoGrab-{uuid4().hex[:12]}.mp4"
                return staging.rename(path)
            finally:
                writable.close()
                staging.unlink(missing_ok=True)
