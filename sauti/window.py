"""Sauti's own window on the Mac. No browser is involved."""

import threading
from http.server import ThreadingHTTPServer

from . import server


def run() -> int:
    try:
        import webview
    except ImportError:
        print("Sauti's window part is not installed yet. Run 'bash setup.sh' in the Sauti folder.")
        return 1

    # The page is served only to this window, on a private port on this Mac.
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"

    webview.settings["ALLOW_DOWNLOADS"] = True                  # the WAV and M4A links save a copy
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False  # nothing opens a browser
    window = webview.create_window("Sauti", url, width=860, height=920, min_size=(520, 620),
                                   text_select=True)
    server.WINDOW_MODE = True
    server.QUIT_HOOK = window.destroy
    try:
        webview.start()
    finally:
        server.QUIT_HOOK = None
        httpd.shutdown()
        httpd.server_close()
    return 0
