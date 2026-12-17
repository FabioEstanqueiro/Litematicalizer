"""Litematicalizer.exe: the app in its own desktop window (built by build-exe.bat).

Everything runs on this PC. The window shows the app's page from a small server
inside this program, reachable only from this computer (127.0.0.1); nothing goes
online. If the window can't be opened (no WebView2 on very old Windows), the app
opens in the default browser instead.
"""

import os
import sys
import threading
import traceback
import webbrowser
from pathlib import Path

LOG = Path.home() / ".litematicalizer" / "app.log"


def _log_to_file():
    # No console window: keep messages in a log file instead.
    LOG.parent.mkdir(parents=True, exist_ok=True)
    f = open(LOG, "w", encoding="utf-8", buffering=1)
    if sys.stdout is None or not sys.stdout.isatty():
        sys.stdout = sys.stderr = f


class Api:
    """Functions the page can call (window.pywebview.api...)."""

    def __init__(self):
        self._window = None

    def save_result(self, session_id):
        import webview

        from litematicalizer.web.server import result_name, save_result_as

        picked = self._window.create_file_dialog(
            webview.FileDialog.SAVE, save_filename=result_name(session_id),
            file_types=("Litematica schematic (*.litematic)", "All files (*.*)"))
        if not picked:
            return None
        dest = picked if isinstance(picked, str) else picked[0]
        if not dest.lower().endswith(".litematic"):
            dest += ".litematic"
        return save_result_as(session_id, dest)


def main():
    _log_to_file()
    from litematicalizer import __version__
    from litematicalizer.web.server import start_server

    httpd, url = start_server()
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print(f"Litematicalizer {__version__} at {url}")
    try:
        import webview

        api = Api()
        api._window = webview.create_window(f"Litematicalizer {__version__}", url, js_api=api,
                                           width=1500, height=950, min_size=(900, 600),
                                           text_select=True, background_color="#16181d")
        # On Windows the window takes the exe's own icon; passing a .png there makes the
        # window fail to open (Windows Forms only reads .ico). Other systems need it.
        icon = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "logo.png"
        extra = {} if sys.platform == "win32" or not icon.is_file() else {"icon": str(icon)}
        webview.start(private_mode=False, storage_path=str(LOG.parent / "webview"), **extra)
    except Exception:
        traceback.print_exc()
        # Fall back to the browser; keep serving until the process is ended.
        webbrowser.open(url)
        threading.Event().wait()
    finally:
        httpd.shutdown()
    os._exit(0)


if __name__ == "__main__":
    main()
