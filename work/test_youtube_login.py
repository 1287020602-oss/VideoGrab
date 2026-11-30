import http.cookiejar
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'outputs/VideoGrab'))
from youtube_login import LoginFileError, attach_login, load_login


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'session.txt'
        self.path.write_text(
            '# Netscape HTTP Cookie File\n'
            '.youtube.com\tTRUE\t/\tTRUE\t2147483647\tLOGIN_INFO\ttest-login\n'
            '.youtube.com\tTRUE\t/\tTRUE\t2147483647\tSAPISID\ttest-key\n'
            '.google.com\tTRUE\t/\tTRUE\t2147483647\tSECRET\tnot-for-youtube\n'
            '.youtube.com.evil.example\tTRUE\t/\tTRUE\t2147483647\tSECRET\tnot-for-youtube\n', encoding='utf-8')

    def test_only_youtube_cookies_in_memory_without_rewriting_input(self):
        before = self.path.read_bytes()
        jar = http.cookiejar.CookieJar()
        self.assertEqual(attach_login(jar, self.path, 'https://www.youtube.com/watch?v=test'), 2)
        self.assertEqual({item.name for item in jar}, {'LOGIN_INFO', 'SAPISID'})
        self.assertTrue(all(item.secure for item in jar))
        self.assertEqual(self.path.read_bytes(), before)

    def test_other_sites_and_insecure_urls_never_read_file(self):
        for url in ('https://example.com/', 'http://www.youtube.com/', 'https://youtube.com.evil.example/', 'https://user:pass@youtube.com/', 'https://youtube.com:444/'):
            with self.subTest(url=url), patch('youtube_login.load_login', side_effect=AssertionError('must not read')):
                self.assertEqual(attach_login(http.cookiejar.CookieJar(), self.path, url), 0)

    def test_guest_and_expired_files_are_rejected(self):
        for content in ('# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t2147483647\tPREF\tguest\n',
                        '# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1\tLOGIN_INFO\texpired\n'):
            self.path.write_text(content, encoding='utf-8')
            with self.assertRaises(LoginFileError):
                load_login(self.path)

    def test_zero_expiry_session_cookies_are_accepted(self):
        self.path.write_text(self.path.read_text(encoding='utf-8').replace('2147483647', '0'), encoding='utf-8')
        self.assertEqual(len(load_login(self.path)), 2)

    def test_malformed_names_have_safe_error(self):
        self.path.write_text(self.path.read_text(encoding='utf-8') + '.youtube.com\tTRUE\t/\tTRUE\t2147483647\ta/b\tprivate-value\n', encoding='utf-8')
        with self.assertRaises(LoginFileError) as caught:
            load_login(self.path)
        self.assertNotIn('private-value', str(caught.exception))
        self.assertNotIn('a/b', str(caught.exception))

    def test_expired_auth_cookie_cannot_validate_login(self):
        self.path.write_text(self.path.read_text(encoding='utf-8').replace('2147483647\tSAPISID', '1\tSAPISID'), encoding='utf-8')
        with self.assertRaises(LoginFileError):
            load_login(self.path)

    def test_cookiejar_never_sends_login_to_other_sites_or_http(self):
        jar = load_login(self.path)
        for url in ('http://www.youtube.com/', 'https://youtube.com.evil.example/', 'https://notyoutube.com/', 'https://google.com/'):
            request = Request(url)
            jar.add_cookie_header(request)
            self.assertIsNone(request.get_header('Cookie'), url)

    def test_invalid_missing_and_oversized_files_have_safe_errors(self):
        for content in ('not a cookie file', '# Netscape HTTP Cookie File\n' + 'x' * (2 * 1024 * 1024)):
            self.path.write_text(content, encoding='utf-8')
            with self.assertRaises(LoginFileError) as caught:
                load_login(self.path)
            self.assertNotIn(content[:16], str(caught.exception))
        with self.assertRaises(LoginFileError):
            load_login(Path(self.directory.name) / 'missing.txt')


if __name__ == '__main__':
    unittest.main()
