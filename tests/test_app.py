import io
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
import wave
from array import array
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["SAUTI_FAKE"] = "1"
_home = tempfile.TemporaryDirectory()
os.environ["SAUTI_HOME"] = _home.name

_tools = tempfile.TemporaryDirectory()
_fake_converter = Path(_tools.name) / "afconvert"      # stands in for macOS's converter
_fake_converter.write_text('#!/bin/sh\nfor last; do :; done\nprev=""\nfor a; do src="$prev"; prev="$a"; done\ncp "$src" "$last"\n')
_fake_converter.chmod(0o755)
os.environ["SAUTI_AFCONVERT"] = str(_fake_converter)
_icloud = tempfile.TemporaryDirectory()
os.environ["SAUTI_ICLOUD"] = _icloud.name

from sauti import cli, engine, recorder, server, store  # noqa: E402


def make_wav(seconds=6.0, rate=16000):
    samples = array("h", (int(6000 * math.sin(2 * math.pi * 180 * i / rate))
                          for i in range(int(seconds * rate))))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(samples.tobytes())
    return buffer.getvalue()


class SplitText(unittest.TestCase):
    def test_short_text_is_one_chunk(self):
        self.assertEqual(engine.split_text("Hello there.  How are you?"),
                         ["Hello there. How are you?"])

    def test_long_text_splits_on_sentences_and_keeps_every_word(self):
        text = " ".join(f"This is sentence number {i}, and it has some words." for i in range(30))
        chunks = engine.split_text(text)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= engine.MAX_CHUNK_CHARS for c in chunks))
        self.assertEqual(" ".join(chunks), text)

    def test_one_huge_sentence_is_cut_at_spaces(self):
        text = "word " * 400
        chunks = engine.split_text(text)
        self.assertTrue(all(len(c) <= engine.MAX_CHUNK_CHARS for c in chunks))
        self.assertEqual(" ".join(chunks).split(), text.split())

    def test_empty(self):
        self.assertEqual(engine.split_text("   \n "), [])


class Voices(unittest.TestCase):
    def test_save_list_delete(self):
        saved = store.save_voice("Calm Take!", make_wav(), "hello")
        self.assertEqual(saved["id"], "calm-take")
        self.assertIn("calm-take", [v["id"] for v in store.list_voices()])
        store.delete_voice("calm-take")
        self.assertNotIn("calm-take", [v["id"] for v in store.list_voices()])

    def test_too_short_is_refused(self):
        with self.assertRaises(ValueError):
            store.save_voice("short", make_wav(seconds=1.5))

    def test_not_a_wav_is_refused(self):
        with self.assertRaises(ValueError):
            store.save_voice("junk", b"this is not audio")

    def test_names_cannot_escape_the_folder(self):
        saved = store.save_voice("../../etc/evil", make_wav())
        self.assertEqual(saved["id"], "etc-evil")
        self.assertTrue((store.data_dir() / "voices" / "etc-evil.wav").exists())
        store.delete_voice("etc-evil")


class Speak(unittest.TestCase):
    def setUp(self):
        store.save_voice("Normal", make_wav())

    def test_makes_a_playable_wav(self):
        path = engine.speak("Hello. " * 80, "normal")
        with wave.open(str(path), "rb") as wav:
            self.assertEqual(wav.getframerate(), 24000)
            self.assertGreater(wav.getnframes(), 24000)
        self.assertEqual(path.with_suffix(".txt").read_text().split()[0], "Hello.")

    def test_needs_text_and_a_known_voice(self):
        with self.assertRaises(ValueError):
            engine.speak("  ", "normal")
        with self.assertRaises(ValueError):
            engine.speak("Hello", "nobody")

    def test_cli_writes_to_a_chosen_file(self):
        out = Path(_home.name) / "custom.wav"
        code = cli.main(["Hello from the terminal.", "--out", str(out), "--no-play"])
        self.assertEqual(code, 0)
        self.assertTrue(out.exists())
        self.assertFalse(out.with_suffix(".txt").exists())


class Clips(unittest.TestCase):
    def setUp(self):
        store.save_voice("Normal", make_wav())
        store.save_settings({"phone_copy": False})

    def tearDown(self):
        store.save_settings({"phone_copy": False})

    def test_each_clip_is_saved_as_wav_and_m4a_on_the_mac(self):
        path = engine.speak("Keep this one.", "normal")
        self.assertTrue(path.exists())
        self.assertTrue(path.with_suffix(".m4a").exists())
        self.assertEqual(store.list_outputs()[0]["m4a"], path.with_suffix(".m4a").name)
        self.assertIsNone(engine.last_saved["phone"])
        self.assertEqual(list(Path(_icloud.name).iterdir()), [])     # nothing leaves unless switched on

    def test_phone_copy_goes_to_icloud_only_when_switched_on(self):
        store.save_settings({"phone_copy": True})
        path = engine.speak("Send this to my phone.", "normal")
        copy = Path(_icloud.name) / "Sauti" / path.with_suffix(".m4a").name
        self.assertTrue(copy.exists())
        self.assertEqual(engine.last_saved["phone"], str(copy))

    def test_phone_copy_without_icloud_says_so_and_keeps_the_clip(self):
        store.save_settings({"phone_copy": True})
        os.environ["SAUTI_ICLOUD"] = str(Path(_icloud.name) / "missing")
        try:
            path = engine.speak("No iCloud here.", "normal")
        finally:
            os.environ["SAUTI_ICLOUD"] = _icloud.name
        self.assertTrue(path.exists())
        self.assertIn("iCloud Drive is not turned on", engine.last_saved["note"])

    def test_cli_can_save_m4a_to_a_chosen_file(self):
        out = Path(_home.name) / "intro.m4a"
        self.assertEqual(cli.main(["Hello.", "--out", str(out), "--no-play"]), 0)
        self.assertTrue(out.exists())
        self.assertFalse(out.with_suffix(".wav").exists())


class VoiceThread(unittest.TestCase):
    def test_all_voice_work_runs_on_one_thread(self):
        store.save_voice("Normal", make_wav())
        seen = []
        real = engine.FakeEngine.speak_chunk

        def spy(self, text, ref, settings):
            seen.append(threading.current_thread().name)
            return real(self, text, ref, settings)

        engine.FakeEngine.speak_chunk = spy
        try:
            callers = [threading.Thread(target=engine.speak, args=(f"Take {i}.", "normal")) for i in range(4)]
            for t in callers:
                t.start()
            for t in callers:
                t.join()
        finally:
            engine.FakeEngine.speak_chunk = real
        self.assertEqual(set(seen), {"sauti-voice"})
        self.assertEqual(len(seen), 4)

    def test_errors_come_back_to_the_caller(self):
        with self.assertRaises(ValueError):
            engine.speak("Hello", "no-such-voice")


class Window(unittest.TestCase):
    def test_opens_its_own_window_on_the_app_page_and_no_browser(self):
        from sauti import window
        calls = {}

        def create_window(title, url, **options):
            calls["title"], calls["url"], calls["options"] = title, url, options
            return types.SimpleNamespace(destroy=lambda: None)

        def start():
            with urllib.request.urlopen(calls["url"]) as page:       # the window can load the app
                calls["page"] = page.read()
            with urllib.request.urlopen(calls["url"] + "api/state") as state:
                calls["window_flag"] = json.loads(state.read())["window"]
            calls["quit_hook"] = server.QUIT_HOOK

        fake = types.SimpleNamespace(create_window=create_window, start=start,
                                     settings={"ALLOW_DOWNLOADS": False, "OPEN_EXTERNAL_LINKS_IN_BROWSER": True})
        sys.modules["webview"] = fake
        opened = []
        import webbrowser
        real_open = webbrowser.open
        webbrowser.open = lambda *a, **k: opened.append(a)
        try:
            self.assertEqual(cli.main(["app"]), 0)
        finally:
            webbrowser.open = real_open
            del sys.modules["webview"]
            server.WINDOW_MODE = False
        self.assertEqual(calls["title"], "Sauti")
        self.assertTrue(calls["url"].startswith("http://127.0.0.1:"))
        self.assertIn(b"Sauti", calls["page"])
        self.assertIs(calls["window_flag"], True)
        self.assertIsNotNone(calls["quit_hook"])
        self.assertIsNone(server.QUIT_HOOK)
        self.assertEqual(opened, [])
        self.assertIs(fake.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"], False)

    def test_says_what_to_run_when_the_window_part_is_missing(self):
        sys.modules["webview"] = None            # makes "import webview" fail
        try:
            self.assertEqual(cli.main(["app"]), 1)
        finally:
            del sys.modules["webview"]


class App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def call(self, path, body=None, headers=None):
        request = urllib.request.Request(self.base + path, data=body, headers=headers or {})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()

    def test_page_loads(self):
        status, body = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Sauti", body)

    def test_logo_is_served_and_white(self):
        status, body = self.call("/logo.svg")
        self.assertEqual(status, 200)
        self.assertIn(b'fill="#ffffff"', body)

    def test_record_then_speak_then_fetch_audio(self):
        own = {"X-Sauti": "1"}
        status, _ = self.call("/api/voices?name=Web&transcript=hi", make_wav(), own)
        self.assertEqual(status, 200)
        status, body = self.call("/api/speak",
                                 json.dumps({"text": "Hello from the page.", "voice": "web"}).encode(), own)
        self.assertEqual(status, 200)
        result = json.loads(body)
        status, audio = self.call("/outputs/" + result["file"])
        self.assertEqual(status, 200)
        self.assertEqual(audio[:4], b"RIFF")
        self.assertEqual(result["outputs"][0]["text"], "Hello from the page.")
        status, audio = self.call("/outputs/" + result["saved"]["m4a"])
        self.assertEqual(status, 200)

    def test_record_on_the_mac_then_save_without_a_browser(self):
        own = {"X-Sauti": "1"}
        self.assertEqual(self.call("/api/record/start", b"{}", own)[0], 200)
        self.assertTrue(json.loads(self.call("/api/state")[1])["recording"])
        status, body = self.call("/api/record/stop", b"{}", own)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(json.loads(body)["seconds"], 5)
        status, audio = self.call("/api/record/preview")
        self.assertEqual((status, audio[:4]), (200, b"RIFF"))
        status, body = self.call("/api/voices/from-recording?name=Recorded&transcript=hi", b"{}", own)
        self.assertEqual(status, 200)
        self.assertIn("recorded", [v["id"] for v in json.loads(body)["voices"]])
        self.assertEqual(self.call("/api/voices/from-recording?name=Again", b"{}", own)[0], 400)

    def test_a_silent_microphone_gives_a_clear_error(self):
        own = {"X-Sauti": "1"}
        fake = recorder.get_recorder()
        fake.silent = True
        try:
            self.call("/api/record/start", b"{}", own)
            status, body = self.call("/api/record/stop", b"{}", own)
        finally:
            fake.silent = False
        self.assertEqual(status, 400)
        self.assertIn("Microphone", json.loads(body)["error"])

    def test_stop_without_start_is_refused(self):
        status, _ = self.call("/api/record/stop", b"{}", {"X-Sauti": "1"})
        self.assertEqual(status, 400)

    def test_page_has_no_browser_microphone_code(self):
        body = self.call("/")[1]
        self.assertNotIn(b"getUserMedia", body)
        self.assertNotIn(b"MediaRecorder", body)

    def test_bad_recording_gives_a_clear_error(self):
        status, body = self.call("/api/voices?name=Bad", b"nope", {"X-Sauti": "1"})
        self.assertEqual(status, 400)
        self.assertIn("WAV", json.loads(body)["error"])

    def test_other_websites_cannot_drive_the_app(self):
        status, _ = self.call("/api/speak", b"{}")                       # no own-page header
        self.assertEqual(status, 403)
        status, _ = self.call("/api/state", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

    def test_cannot_read_files_outside_outputs(self):
        for path in ("/outputs/../settings.json", "/outputs/..%2Fsettings.json", "/outputs/x.txt"):
            status, _ = self.call(path)
            self.assertEqual(status, 404, path)

    def test_settings_are_clamped_and_unknown_keys_ignored(self):
        status, body = self.call("/api/settings",
                                 json.dumps({"expressiveness": 9, "hack": 1}).encode(), {"X-Sauti": "1"})
        settings = json.loads(body)["settings"]
        self.assertEqual(settings["expressiveness"], 1.5)
        self.assertIs(settings["phone_copy"], False)
        self.assertNotIn("hack", settings)


@unittest.skipUnless(shutil.which("node"), "needs node to run the page's script")
class PageFlow(unittest.TestCase):
    """Runs the page's own script through first use: Speak with no voice, record, save, Speak."""

    def test_first_use_from_an_empty_start(self):
        root = Path(__file__).resolve().parent.parent
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with tempfile.TemporaryDirectory() as fresh_home:
            env = dict(os.environ, SAUTI_HOME=fresh_home, SAUTI_FAKE="1", SAUTI_PORT=str(port))
            app = subprocess.Popen([sys.executable, "-m", "sauti.server"], cwd=root, env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                for _ in range(100):
                    if server.already_running(port):
                        break
                    time.sleep(0.05)
                check = subprocess.run(["node", str(root / "tests" / "page_check.js"), f"http://127.0.0.1:{port}"],
                                       capture_output=True, text=True, timeout=60)
            finally:
                app.terminate()
                app.wait(timeout=10)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn("PAGE CHECK PASSED", check.stdout)


if __name__ == "__main__":
    unittest.main()
