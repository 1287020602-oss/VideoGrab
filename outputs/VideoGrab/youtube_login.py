"""Explicit desktop-only YouTube login import, without browser database access."""
import http.cookiejar
import http.cookies
import io
import warnings
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request


class LoginFileError(ValueError):
    pass


class LoginFileMissingError(LoginFileError):
    pass


def is_youtube(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or '').lower()
        return (parsed.scheme == 'https' and parsed.username is None and parsed.password is None
                and parsed.port in (None, 443)
                and (host in ('youtube.com', 'youtu.be') or host.endswith('.youtube.com')))
    except ValueError:
        return False


def load_login(path: Path) -> http.cookiejar.CookieJar:
    try:
        with path.open('rb') as source:
            content = source.read(2 * 1024 * 1024 + 1)
        if len(content) > 2 * 1024 * 1024:
            raise ValueError('Too large')
        parsed = http.cookiejar.MozillaCookieJar()
        # Parse a bounded memory buffer, suppressing parser warnings that may contain credentials.
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            parsed._really_load(io.StringIO(content.decode('utf-8-sig')), '<local login file>', True, True)
        filtered = http.cookiejar.CookieJar()
        for cookie in parsed:
            host = cookie.domain.lstrip('.').lower()
            if host != 'youtube.com' and not host.endswith('.youtube.com'):
                continue
            if cookie.expires == 0:
                cookie.expires = None
                cookie.discard = True
            if cookie.is_expired():
                continue
            cookie.secure = True
            filtered.set_cookie(cookie)
        request = Request('https://www.youtube.com/')
        filtered.add_cookie_header(request)
        applicable = http.cookies.SimpleCookie()
        applicable.load(request.get_header('Cookie', ''))
        if not (applicable.get('LOGIN_INFO') and applicable['LOGIN_INFO'].value and any(
            applicable.get(name) and applicable[name].value for name in ('SAPISID', '__Secure-1PAPISID', '__Secure-3PAPISID')
        )):
            raise ValueError('No applicable login')
        return filtered
    except FileNotFoundError:
        raise LoginFileMissingError('The YouTube login file is no longer at the selected location.') from None
    except (OSError, ValueError, UnicodeError, http.cookies.CookieError):
        raise LoginFileError('Import a valid, unexpired YouTube Netscape login file.') from None


def attach_login(cookiejar: http.cookiejar.CookieJar, path: Path, url: str) -> int:
    if not is_youtube(url):
        return 0
    cookies = load_login(path)
    for cookie in cookies:
        cookiejar.set_cookie(cookie)
    return len(cookies)
