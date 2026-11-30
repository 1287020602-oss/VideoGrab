import importlib.util
import json
import os
import queue
import sys
import threading
import tempfile
from pathlib import Path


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
    test_cookie_database_error_has_edge_specific_guidance()
    test_icon_system()
    test_download_pipeline()
    test_font_scale_persistence()
    print("VideoGrab core tests passed")
