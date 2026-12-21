"""Terminal command.

    sauti "Text to say"              speak it in your voice and play it
    sauti "Text" --style calm        use a specific recorded style
    sauti "Text" --out intro.m4a     save to a file you choose (.wav or .m4a)
    echo "Text" | sauti -            read the text from a pipe
    sauti app                        open Sauti in its own window
    sauti add normal take.wav        add a recording you already have
    sauti styles                     list your recorded styles
"""

import argparse
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from . import engine, server, store


def _play(path: Path):
    player = shutil.which("afplay")
    if player:
        subprocess.run([player, str(path)], check=False)


def _open_app():
    port = int(os.environ.get("SAUTI_PORT", server.PORT))
    url = f"http://127.0.0.1:{port}"
    if server.already_running(port):
        webbrowser.open(url)
        return
    threading.Timer(0.8, webbrowser.open, args=(url,)).start()   # once the app is up
    server.serve(port)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    if argv[0] == "app":
        if "--browser" in argv[1:]:          # old way, kept for troubleshooting
            _open_app()
            return 0
        from . import window
        return window.run()

    if argv[0] == "styles":
        voices = store.list_voices()
        if not voices:
            print('No recordings yet. Run "sauti app" and record one.')
        for voice in voices:
            print(f"{voice['id']:<20} {voice['seconds']}s  {voice['name']}")
        return 0

    if argv[0] == "add":
        if len(argv) != 3:
            print("Usage: sauti add <style name> <recording.wav>")
            return 2
        try:
            saved = store.save_voice(argv[1], Path(argv[2]).read_bytes())
        except (OSError, ValueError) as err:
            print(f"Could not add it: {err}")
            return 1
        print(f"Added style \"{saved['id']}\" ({saved['seconds']}s).")
        return 0

    parser = argparse.ArgumentParser(prog="sauti", add_help=False)
    parser.add_argument("text")
    parser.add_argument("--style", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--no-play", action="store_true")
    parser.add_argument("--expressiveness", type=float, default=None)
    parser.add_argument("--pacing", type=float, default=None)
    parser.add_argument("--variation", type=float, default=None)
    args = parser.parse_args(argv)

    text = sys.stdin.read() if args.text == "-" else args.text
    voices = store.list_voices()
    if not voices:
        print('No recordings of your voice yet. Run "sauti app" and record one first.')
        return 1
    style = args.style or voices[-1]["id"]
    overrides = {"expressiveness": args.expressiveness, "pacing": args.pacing,
                 "variation": args.variation}
    try:
        path = engine.speak(text, style, overrides, out_path=args.out)
    except (ValueError, RuntimeError) as err:
        print(f"Could not speak it: {err}")
        return 1
    print(path)
    if not args.no_play:
        _play(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
