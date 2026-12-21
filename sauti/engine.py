"""Turns text into speech in the recorded voice.

The real engine runs Chatterbox through mlx-audio on Apple Silicon. Nothing
leaves the Mac: the model is downloaded once, then everything runs offline.
"""

import math
import os
import queue
import re
import threading
from array import array
from pathlib import Path

from . import store

MAX_CHUNK_CHARS = 280      # the model is most stable on a sentence or two at a time
PAUSE_SECONDS = 0.18       # gap between chunks


def split_text(text: str, limit: int = MAX_CHUNK_CHARS) -> list:
    """Split long text into sentence-sized chunks the model handles well."""
    text = " ".join(text.split())
    if not text:
        return []
    sentences = re.split(r"(?<=[.!?;:])\s+", text)
    chunks, current = [], ""
    for sentence in sentences:
        while len(sentence) > limit:            # one very long sentence: cut at a space
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if current:
                chunks.append(current)
                current = ""
            chunks.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if not sentence:
            continue
        if current and len(current) + 1 + len(sentence) > limit:
            chunks.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    return chunks


class FakeEngine:
    """Stands in for the model in tests: makes a short tone per chunk."""

    sample_rate = 24000
    name = "test tone (no model)"

    def speak_chunk(self, text, ref_path, settings):
        seconds = max(0.2, min(2.0, len(text) / 60))
        count = int(self.sample_rate * seconds)
        tone = array("h", (int(8000 * math.sin(2 * math.pi * 220 * i / self.sample_rate))
                           for i in range(count)))
        return tone.tobytes()


class ChatterboxEngine:
    """Chatterbox voice cloning on Apple Silicon through mlx-audio."""

    def __init__(self, model_id: str):
        self.name = model_id
        self._model_id = model_id
        self._model = None

    def _load(self):
        if self._model is None:
            try:
                from mlx_audio.tts.utils import load_model
            except ImportError as err:
                raise RuntimeError(
                    "The speech model library is not installed. Run 'bash setup.sh' in the "
                    "Sauti folder first."
                ) from err
            self._model = load_model(self._model_id)
        return self._model

    @property
    def sample_rate(self):
        return int(self._load().sample_rate)

    def speak_chunk(self, text, ref_path, settings):
        import numpy as np

        model = self._load()
        pieces = []
        for result in model.generate(
            text=text,
            ref_audio=str(ref_path),
            exaggeration=float(settings["expressiveness"]),
            cfg_weight=float(settings["pacing"]),
            temperature=float(settings["variation"]),
            lang_code=settings["language"],
            verbose=False,
        ):
            pieces.append(np.asarray(result.audio, dtype=np.float32).reshape(-1))
        if not pieces:
            return b""
        audio = np.clip(np.concatenate(pieces), -1.0, 1.0)
        return (audio * 32767.0).astype("<i2").tobytes()


_engine = None
last_saved = {}                       # what happened to the newest clip (M4A, phone copy)
_jobs = queue.Queue()
_worker = None
_worker_lock = threading.Lock()


def _work():
    while True:
        job, box, done = _jobs.get()
        try:
            box["value"] = job()
        except BaseException as err:      # hand every failure back to the caller
            box["error"] = err
        finally:
            done.set()


def _on_voice_thread(job):
    """Run `job` on the one thread that owns the model, one job at a time, and return its result."""
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, daemon=True, name="sauti-voice")
            _worker.start()
    box, done = {}, threading.Event()
    _jobs.put((job, box, done))
    done.wait()
    if "error" in box:
        raise box["error"]
    return box["value"]


def get_engine(settings: dict):
    global _engine
    if os.environ.get("SAUTI_FAKE") == "1":
        if not isinstance(_engine, FakeEngine):
            _engine = FakeEngine()
    elif _engine is None or _engine.name != settings["model"]:
        _engine = ChatterboxEngine(settings["model"])
    return _engine


def speak(text: str, voice_id: str, overrides: dict = None, out_path: Path = None,
          on_progress=None) -> Path:
    """Generate speech for `text` in the saved voice `voice_id`. Returns the WAV path."""
    chunks = split_text(text)
    if not chunks:
        raise ValueError("Type some text first.")
    ref_path = store.voice_path(voice_id)
    settings = store.load_settings()
    for key, value in (overrides or {}).items():
        if key in settings and value is not None:
            settings[key] = type(store.DEFAULT_SETTINGS[key])(value)

    def generate():
        engine = get_engine(settings)
        audio = bytearray()
        for index, chunk in enumerate(chunks):
            if on_progress:
                on_progress(index, len(chunks))
            audio += engine.speak_chunk(chunk, ref_path, settings)
            if index < len(chunks) - 1:
                audio += b"\x00\x00" * int(engine.sample_rate * PAUSE_SECONDS)
        return audio, engine.sample_rate

    pcm, rate = _on_voice_thread(generate)
    if not pcm:
        raise RuntimeError("The model returned no audio. Try again or shorten the text.")
    if out_path:
        out_path = Path(out_path).expanduser()
        if out_path.suffix.lower() == ".m4a":          # asked for M4A: convert, keep only that
            wav_path = out_path.with_suffix(".wav")
            store.write_wav(wav_path, bytes(pcm), rate)
            if store.make_m4a(wav_path):
                wav_path.unlink()
            else:
                out_path = wav_path
        else:
            store.write_wav(out_path, bytes(pcm), rate)
    else:
        out_path = store.new_output_path(text)
        store.write_wav(out_path, bytes(pcm), rate)
        store.save_text_note(out_path, text)
        last_saved.clear()
        last_saved.update(store.finish_output(out_path, settings))
    return out_path
