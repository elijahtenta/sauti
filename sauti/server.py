"""The local app: a small web page served only to this Mac (127.0.0.1)."""

import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import engine, recorder, store

PORT = 47860
WEB_DIR = Path(__file__).parent / "web"
MAX_UPLOAD = 40 * 1024 * 1024      # a one-minute WAV is far below this
MAX_TEXT = 20000

_last_used = time.time()
WINDOW_MODE = False         # True when the page is shown in Sauti's own window
QUIT_HOOK = None            # set by the window so Quit closes it
_pending_take = {"wav": None}
_progress = {"busy": False, "done": 0, "total": 0}


class Handler(BaseHTTPRequestHandler):
    server_version = "Sauti"

    def log_message(self, *args):       # keep the terminal quiet
        pass

    # ----- safety: only this Mac's own browser may talk to the app -----
    def _local_only(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            self._json({"error": "Not allowed."}, 403)
            return False
        return True

    def _own_page_only(self) -> bool:
        """Changes must come from the app's own page, not another website."""
        if self.headers.get("X-Sauti") != "1":
            self._json({"error": "Not allowed."}, 403)
            return False
        return True

    # ----- helpers -----
    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path, content_type: str):
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _bytes(self, data: bytes, content_type: str):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            raise ValueError("That file is too large.")
        return self.rfile.read(length)

    def _state(self):
        return {
            "voices": store.list_voices(),
            "outputs": store.list_outputs(),
            "settings": store.load_settings(),
            "progress": _progress,
            "window": WINDOW_MODE,
            "recording": recorder.get_recorder().active,
            "folder": str(store.data_dir()),
            "clips_folder": str(store.data_dir() / "outputs"),
            "icloud_ready": store.icloud_dir().is_dir(),
        }

    # ----- routes -----
    def do_GET(self):
        global _last_used
        if not self._local_only():
            return
        _last_used = time.time()
        url = urlparse(self.path)
        try:
            if url.path == "/":
                self._file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            elif url.path == "/logo.svg":
                self._file(WEB_DIR / "logo.svg", "image/svg+xml")
            elif url.path == "/api/state":
                self._json(self._state())
            elif url.path == "/api/record/preview":
                if not _pending_take["wav"]:
                    raise ValueError("No take to play yet.")
                self._bytes(_pending_take["wav"], "audio/wav")
            elif url.path.startswith("/outputs/"):
                path = store.output_path(url.path.split("/", 2)[2])
                self._file(path, "audio/mp4" if path.suffix == ".m4a" else "audio/wav")
            elif url.path.startswith("/voices/"):
                self._file(store.voice_path(url.path.split("/", 2)[2]), "audio/wav")
            else:
                self._json({"error": "Not found."}, 404)
        except ValueError as err:
            self._json({"error": str(err)}, 404)

    def do_POST(self):
        global _last_used
        if not self._local_only() or not self._own_page_only():
            return
        _last_used = time.time()
        url = urlparse(self.path)
        query = parse_qs(url.query)
        try:
            if url.path == "/api/voices":
                name = (query.get("name") or ["Normal"])[0]
                transcript = (query.get("transcript") or [""])[0]
                store.save_voice(name, self._body(), transcript)
                self._json(self._state())
            elif url.path == "/api/record/start":
                _pending_take["wav"] = None
                recorder.get_recorder().start()
                self._json({"recording": True})
            elif url.path == "/api/record/stop":
                wav = recorder.get_recorder().stop()
                _pending_take["wav"] = wav
                self._json({"recording": False, "seconds": round(store.wav_info(wav)["seconds"], 1)})
            elif url.path == "/api/voices/from-recording":
                if not _pending_take["wav"]:
                    raise ValueError("Record a take first.")
                name = (query.get("name") or ["Normal"])[0]
                transcript = (query.get("transcript") or [""])[0]
                store.save_voice(name, _pending_take["wav"], transcript)
                _pending_take["wav"] = None
                self._json(self._state())
            elif url.path == "/api/voices/delete":
                store.delete_voice(json.loads(self._body())["id"])
                self._json(self._state())
            elif url.path == "/api/settings":
                store.save_settings(json.loads(self._body()))
                self._json(self._state())
            elif url.path == "/api/speak":
                self._speak(json.loads(self._body()))
            elif url.path == "/api/reveal":
                path = store.output_path(json.loads(self._body())["file"])
                opener = shutil.which("open")
                if not opener:
                    raise RuntimeError("Showing files in Finder only works on a Mac.")
                subprocess.run([opener, "-R", str(path)], check=False)
                self._json({"ok": True})
            elif url.path == "/api/quit":
                self._json({"ok": True})
                closer = QUIT_HOOK or self.server.shutdown
                threading.Thread(target=closer, daemon=True).start()
            else:
                self._json({"error": "Not found."}, 404)
        except (ValueError, KeyError) as err:
            self._json({"error": str(err) or "Bad request."}, 400)
        except recorder.RecorderError as err:
            self._json({"error": str(err)}, 400)
        except RuntimeError as err:
            self._json({"error": str(err)}, 500)
        except Exception as err:      # a model failure should reach the page, not vanish
            self._json({"error": f"Something went wrong: {err}"}, 500)

    def _speak(self, request: dict):
        text = str(request.get("text", ""))[:MAX_TEXT]
        if _progress["busy"]:
            raise ValueError("Still working on the last one. Give it a moment.")

        def on_progress(done, total):
            _progress.update(done=done, total=total)

        _progress.update(busy=True, done=0, total=0)
        try:
            path = engine.speak(text, str(request.get("voice", "")),
                                request.get("settings"), on_progress=on_progress)
        finally:
            _progress.update(busy=False)
        self._json({"file": path.name, "saved": dict(engine.last_saved), **self._state()})


def _idle_watch(server):
    while True:
        time.sleep(30)
        minutes = store.load_settings()["idle_minutes"]
        if not _progress["busy"] and time.time() - _last_used > minutes * 60:
            server.shutdown()
            return


def already_running(port: int = PORT) -> bool:
    import socket

    with socket.socket() as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def serve(port: int = PORT, idle_exit: bool = True):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if idle_exit:
        threading.Thread(target=_idle_watch, args=(server,), daemon=True).start()
    print(f"Sauti is running at http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    serve(int(os.environ.get("SAUTI_PORT", PORT)))
