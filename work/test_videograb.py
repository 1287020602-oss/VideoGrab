import importlib.util
import json
import os
import queue
import sys
import threading
import tempfile
from pathlib import Path
from unittest.mock import patch


APP_PATH = Path(__file__).parents[1] / "outputs" / "VideoGrab" / "app.py"
sys.path.insert(0, str(APP_PATH.parent))
spec = importlib.util.spec_from_file_location("videograb_app", APP_PATH)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)


def make_app():
    app = object.__new__(module.VideoGrabApp)
    app.language = "zh"
    app.settings_data = {"filename_format": "title_id", "keep_history": True}
    app.events = queue.Queue()
    app.cancel_event = threading.Event()
    return app


def test_helpers():
    assert module.format_selector(2160) == "bv*[height<=2160]+ba/b[height<=2160]"
    assert module.format_selector(None) == "bv*+ba/b"
    app = make_app()
    options = app._base_options(None)
    assert Path(options["ffmpeg_location"]).name == "ffmpeg.exe"
    assert Path(options["js_runtimes"]["node"]["path"]).name == "node.exe"
    assert app.t("download") == "下载"
    app.language = "en"
    assert app.t("download") == "Download"
    assert module.VideoGrabApp.default_settings()["font_scale"] == 100


def test_firefox_session_source():
    app = make_app()
    app.settings_data["browser"] = "firefox"
    assert app._selected_browser() == "firefox"
    assert app._base_options(app._selected_browser())["cookiesfrombrowser"] == ("firefox",)
    assert app._browser_labels()["firefox"] == "Mozilla Firefox"
    assert app._base_options("edge")["cookiesfrombrowser"] == ("edge",)
    assert app._base_options("chrome")["cookiesfrombrowser"] == ("chrome",)
    for unsupported in ("youtube", "unknown", ""):
        app.settings_data["browser"] = unsupported
        assert app._selected_browser() is None
        assert "cookiesfrombrowser" not in app._base_options(app._selected_browser())


def test_edge_login_file_used_for_analysis_and_all_download_jobs():
    app = make_app()
    app.settings_data['browser'] = 'youtube_file'
    assert app._selected_browser() == 'youtube_file'
    assert 'cookiesfrombrowser' not in app._base_options(app._selected_browser())
    import http.cookiejar
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'session.txt'
        path.write_text('# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t2147483647\tLOGIN_INFO\ttest\n.youtube.com\tTRUE\t/\tTRUE\t2147483647\tSAPISID\ttest\n', encoding='utf-8')
        app.settings_data['youtube_login_file'] = str(path)
        calls = []

        class FakeYDL:
            def __init__(self, options):
                assert 'cookiesfrombrowser' not in options
                assert 'cookiefile' not in options
                self.cookiejar = http.cookiejar.CookieJar()

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, url, download):
                assert {cookie.name for cookie in self.cookiejar} == {'LOGIN_INFO', 'SAPISID'}
                calls.append(download)
                return {'title': 'QA', 'formats': []}

        original = module.yt_dlp.YoutubeDL
        module.yt_dlp.YoutubeDL = FakeYDL
        try:
            url = 'https://www.youtube.com/watch?v=test'
            app._analyze_worker(url, 'youtube_file')
            app._download_worker(url, Path(directory), 1080, True, True, True, 'youtube_file')
            app._download_worker(url, Path(directory), 1080, False, True, False, 'youtube_file')
        finally:
            module.yt_dlp.YoutubeDL = original
        events = list(app.events.queue)
        assert not any(kind == 'error' for kind, _ in events), events
        assert calls == [False, True, True, True]


def test_broken_login_file_does_not_block_guest_analysis_or_download():
    class GuestYDL:
        def __init__(self, options):
            from http.cookiejar import CookieJar
            assert 'cookiesfrombrowser' not in options and 'cookiefile' not in options
            self.cookiejar = CookieJar()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, _url, download):
            assert not self.cookiejar
            return {'title': 'Guest video' if download else 'Guest preview', 'formats': []}

    with tempfile.TemporaryDirectory() as directory, patch.object(module.yt_dlp, 'YoutubeDL', GuestYDL):
        for file_content in (None, '# invalid login file'):
            path = Path(directory) / 'export.txt'
            if file_content is not None:
                path.write_text(file_content, encoding='utf-8')
            app = make_app()
            app.settings_data['youtube_login_file'] = str(path)
            url = 'https://www.youtube.com/watch?v=test'
            app._analyze_worker(url, 'youtube_file')
            app._download_worker(url, Path(directory), 720, True, False, False, 'youtube_file')
            events = list(app.events.queue)
            results = {kind: value for kind, value in events}
            assert 'error' not in results, results.get('error')
            assert results['analysis'][0]['title'] == 'Guest preview'
            assert results['success']['title'] == 'Guest video'
            assert app.settings_data['youtube_login_file'] == str(path)

        class UnavailableYDL(GuestYDL):
            def extract_info(self, _url, _download=None, **_kwargs):
                raise module.yt_dlp.utils.DownloadError('This video is unavailable')

        with patch.object(module.yt_dlp, 'YoutubeDL', UnavailableYDL):
            app = make_app()
            app.settings_data['youtube_login_file'] = str(Path(directory) / 'missing.txt')
            app._analyze_worker(url, 'youtube_file')
            kind, message = app.events.get_nowait()
            assert kind == 'error'
            assert '找不到' in message and 'This video is unavailable' in message, message
            assert str(Path(directory)) not in message


def test_cookie_database_error_has_edge_specific_guidance():
    app = make_app()
    for language, expected in (('zh', '导入'), ('en', 'import')):
        app.language = language
        message = app._friendly_error(RuntimeError('Could not copy Chrome cookie database. See https://github.com/yt-dlp/yt-dlp/issues/7271 for more info'))
        assert 'Edge' in message and expected in message.lower(), message


def test_icon_system():
    icon_module_path = APP_PATH.with_name("iconset.py")
    icon_spec = importlib.util.spec_from_file_location("videograb_icons", icon_module_path)
    icon_module = importlib.util.module_from_spec(icon_spec)
    assert icon_spec.loader is not None
    icon_spec.loader.exec_module(icon_module)
    names = [
        "download", "browser", "history", "settings", "video", "cover", "audio", "mp3",
        "folder", "link", "clipboard", "location", "analyze", "play", "pause", "cancel",
        "retry", "queue", "open_file", "more", "success", "info", "warning", "error",
        "session", "lock", "downloading", "completed", "type",
    ]
    for name in names:
        image = icon_module.render_icon(name)
        assert image.size == (96, 96)
        assert image.getbbox() is not None, name


def test_download_pipeline():
    app = make_app()
    calls = []

    class FakeYDL:
        def __init__(self, options):
            self.options = options
            calls.append(options)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, _url, download):
            assert download is True
            hook = self.options["progress_hooks"][0]
            hook({"status": "downloading", "total_bytes": 100, "downloaded_bytes": 50, "_speed_str": "1 MiB/s", "_eta_str": "1"})
            hook({"status": "finished"})
            return {"title": "QA media"}

    original = module.yt_dlp.YoutubeDL
    module.yt_dlp.YoutubeDL = FakeYDL
    try:
        app._download_worker("https://example.com/video", Path("C:/VideoGrab-QA"), 1080, True, True, True, None)
    finally:
        module.yt_dlp.YoutubeDL = original

    events = []
    while not app.events.empty():
        events.append(app.events.get_nowait())
    kinds = [kind for kind, _value in events]
    assert kinds.count("progress") >= 2
    assert "success" in kinds
    assert kinds[-1] == "done"
    assert len(calls) == 2
    assert calls[0]["writethumbnail"] is True
    assert any(item["key"] == "FFmpegExtractAudio" for item in calls[1]["postprocessors"])


def test_page_import_finds_only_declared_mp4_resources():
    from page_media import page_videos

    html = """<meta property="og:video:secure_url" content="https://media.example.org/clip.mp4">
    <video><source src="https://cdn.example.net/another.mp4" type="video/mp4">
    <source src="https://media.example.org/clip.mp4"></video>
    <script type="application/json">{"video_url":"https://secret.example.net/hidden.mp4"}</script>
    <iframe src="https://media.example.org/frame.mp4"></iframe>
    <video src="https://media.example.org/signed.mp4?token=secret"></video>
    <video src="https://127.0.0.1/local.mp4"></video>
    <video src="https://user:secret@media.example.org/auth.mp4"></video>
    <video src="blob:https://example.org/blob.mp4"></video>"""
    assert page_videos(html) == [
        'https://media.example.org/clip.mp4', 'https://cdn.example.net/another.mp4',
    ]
    assert page_videos('https://media.example.org/clip.mp4') == []


def test_page_import_saves_complete_video_and_rejects_incomplete_output():
    from io import BytesIO
    from page_media import save_page_video

    class Response(BytesIO):
        status = 200
        def __init__(self, data, length):
            super().__init__(data)
            self.headers = {'Content-Type': 'video/mp4', 'Content-Length': str(length)}

    sample = b'\x00\x00\x00\x18ftypmp42' + bytes(20)
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder)
        url = 'https://media.example.org/sample.mp4'
        with patch('page_media._media_response', return_value=Response(sample, len(sample))):
            path = save_page_video(url, output, lambda: False)
        assert path.suffix == '.mp4' and path.read_bytes() == sample
        for response in (Response(sample, len(sample) + 1), Response(b'<html>no video</html>', 21)):
            with patch('page_media._media_response', return_value=response):
                try:
                    save_page_video(url, output, lambda: False)
                except ValueError:
                    pass
                else:
                    raise AssertionError('Invalid media was saved')
        assert list(output.iterdir()) == [path]


def test_reel_import_uses_only_matching_records_and_meta_media_hosts():
    from page_media import page_videos

    target = 'https://www.instagram.com/reels/FixtureR001/'
    match = 'https://scontent.cdninstagram.com/v/clip.mp4?oe=123&oh=opaque%2Bsignature'
    other = 'https://scontent.cdninstagram.com/v/other.mp4?oe=123'
    records = [
        {'shortcode': 'DemoReel002', 'video_url': other},
        {'code': 'FixtureR001', 'video_versions': [
            {'url': match},
            {'url': 'https://cdninstagram.com.evil.example/clip.mp4?oe=123'},
            {'url': 'https://scontent.cdninstagram.com/clip.mp4?access_token=private'},
            {'url': 'https://scontent.cdninstagram.com/clip.mp4?%63ookie=private'},
        ]},
        {'session': {'shortcode': 'FixtureR001', 'video_url': other}},
    ]
    raw = json.dumps({'data': records})
    html = '<script type="application/json">' + raw + '</script>'
    assert page_videos(raw, reel_url=target) == [match]
    assert page_videos(html, reel_url=target) == [match]
    assert page_videos(html) == []
    assert page_videos(html, reel_url='https://www.instagram.com/reel/NotThisReel/') == []
    assert page_videos('<script>' + raw + '</script>', reel_url=target) == []
    opengraph = (
        '<meta property="og:url" content="https://www.instagram.com/reel/FixtureR001/">'
        '<meta property="og:video" content="' + match.replace('&', '&amp;') + '">'
    )
    assert page_videos(opengraph, reel_url=target) == [match]


def test_reel_download_does_not_use_signed_urls_outside_explicit_mode():
    from io import BytesIO
    from page_media import save_page_video
    import unittest

    url = 'https://scontent.cdninstagram.com/v/clip.mp4?oe=123&oh=opaque%2Bsignature'
    sample = b'\x00\x00\x00\x18ftypmp42' + bytes(20)

    class Response(BytesIO):
        status = 200
        headers = {'Content-Type': 'video/mp4', 'Content-Length': str(len(sample))}

    check = unittest.TestCase()
    with tempfile.TemporaryDirectory() as folder, patch('page_media._media_response', return_value=Response(sample)) as fetch:
        with check.assertRaises(ValueError):
            save_page_video(url, Path(folder), lambda: False)
        fetch.assert_not_called()
        path = save_page_video(url, Path(folder), lambda: False, reel_media=True)
        assert path.read_bytes() == sample
        assert fetch.call_args.args[0].query == 'oe=123&oh=opaque%2Bsignature'


def test_page_import_window_has_a_working_scan_button():
    def children(widget):
        for child in widget.winfo_children():
            yield child
            yield from children(child)

    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'VIDEOGRAB_DATA_DIR': folder}):
        root = module.ctk.CTk()
        root.withdraw()
        try:
            app = module.VideoGrabApp(root)
            app.language = 'en'
            app.open_page_import()
            popup = next(child for child in root.winfo_children() if isinstance(child, module.ctk.CTkToplevel))
            editor = next(child for child in children(popup) if isinstance(child, module.ctk.CTkTextbox))
            scan = next(child for child in children(popup) if isinstance(child, module.ctk.CTkButton) and child.cget('text') == 'Find videos')
            download = next(child for child in children(popup) if isinstance(child, module.ctk.CTkButton) and child.cget('text') == 'Download selection')
            assert download.cget('state') == 'disabled'
            editor.insert('1.0', '<video src="https://media.example.org/clip.mp4"></video>')
            scan.invoke()
            assert download.cget('state') == 'normal'
            assert editor.get('1.0', 'end-1c') == ''
            reel_entry = next(child for child in children(popup) if isinstance(child, module.ctk.CTkEntry))
            selector = next(child for child in children(popup) if isinstance(child, module.ctk.CTkOptionMenu))
            reel_entry.insert(0, 'https://www.instagram.com/reel/FixtureR001/')
            data = {'shortcode': 'FixtureR001', 'video_url': 'https://v.cdninstagram.com/clip.mp4?oe=123&oh=opaque'}
            editor.insert('1.0', json.dumps(data))
            scan.invoke()
            assert download.cget('state') == 'normal'
            assert 'clip.mp4' in selector.get() and 'opaque' not in selector.get()
            assert editor.get('1.0', 'end-1c') == ''
            paste = next(child for child in children(popup) if isinstance(child, module.ctk.CTkButton) and child.cget('text') == 'Paste page data')
            large_page = json.dumps({'padding': 'x' * 3_500_000, **data})
            with patch.object(popup, 'clipboard_get', return_value=large_page):
                paste.invoke()
            visible = editor.get('1.0', 'end-1c')
            assert 0 < len(visible) <= 2_000 and 'clip.mp4' not in visible
            assert download.cget('state') == 'disabled'
            scan.invoke()
            assert download.cget('state') == 'normal' and 'clip.mp4' in selector.get()
            assert editor.get('1.0', 'end-1c') == '' and editor.cget('state') == 'normal'
            with patch.object(popup, 'clipboard_get', return_value='x' * 4_194_305):
                paste.invoke()
            assert download.cget('state') == 'disabled' and editor.get('1.0', 'end-1c') == ''
            with patch.object(popup, 'clipboard_get', return_value=large_page):
                paste.invoke()
            root.tk.call(popup.protocol('WM_DELETE_WINDOW'))
            app.open_page_import()
            assert app.page_import_popup is popup and popup.winfo_exists()
            assert editor.get('1.0', 'end-1c') == ''
            scan.invoke()
            assert download.cget('state') == 'disabled' and selector.get() == '—'
            reel_entry.insert(0, 'https://www.instagram.com/reel/FixtureR001/')
            with patch.object(popup, 'clipboard_get', return_value=large_page):
                paste.invoke()
            scan.invoke()
            with patch.object(app, '_start_worker') as start_worker:
                download.invoke()
            assert start_worker.call_args.args[2] == data['video_url']
            assert start_worker.call_args.args[-1] is True
        finally:
            root.update_idletasks()
            for timer in root.tk.splitlist(root.tk.call('after', 'info')):
                root.tk.call('after', 'cancel', timer)
            root.destroy()


def test_font_scale_persistence():
    data_dir = Path(__file__).parent / "font-scale-persistence"
    os.environ["VIDEOGRAB_DATA_DIR"] = str(data_dir)
    root = module.ctk.CTk()
    root.withdraw()
    app = module.VideoGrabApp(root)
    app.change_font_scale(115)
    root.update_idletasks()
    saved = json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))
    assert saved["font_scale"] == 115
    assert app.settings_data["font_scale"] == 115
    root.destroy()


if __name__ == "__main__":
    test_helpers()
    test_firefox_session_source()
    test_edge_login_file_used_for_analysis_and_all_download_jobs()
    test_broken_login_file_does_not_block_guest_analysis_or_download()
    test_cookie_database_error_has_edge_specific_guidance()
    test_icon_system()
    test_download_pipeline()
    test_page_import_finds_only_declared_mp4_resources()
    test_page_import_saves_complete_video_and_rejects_incomplete_output()
    test_reel_import_uses_only_matching_records_and_meta_media_hosts()
    test_reel_download_does_not_use_signed_urls_outside_explicit_mode()
    test_page_import_window_has_a_working_scan_button()
    test_font_scale_persistence()
    print("VideoGrab core tests passed")
