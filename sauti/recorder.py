"""Records the microphone on the Mac itself, so the app needs no browser."""

import io
import math
import os
import threading
import time
import wave
from array import array

MAX_SECONDS = 60
SILENCE_PEAK = 60          # below this the mic gave nothing (usually: not allowed yet)


class RecorderError(RuntimeError):
    pass


class Recorder:
    """Microphone capture through sounddevice (installed with the speech library)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._stream = None
        self._chunks = []
        self._frames = 0
        self._rate = 48000
        self._started = 0.0

    @property
    def active(self) -> bool:
        return self._stream is not None

    @property
    def seconds(self) -> float:
        return time.time() - self._started if self.active else 0.0

    def start(self):
        with self._lock:
            if self._stream is not None:
                return
            try:
                import sounddevice as sd
            except (ImportError, OSError) as err:
                raise RecorderError("Recording is not set up. Run 'bash setup.sh' in the Sauti folder.") from err
            try:
                self._rate = int(sd.query_devices(kind="input")["default_samplerate"])
                self._chunks, self._frames = [], 0

                def on_audio(indata, frames, _time, _status):
                    if self._frames < self._rate * MAX_SECONDS:
                        self._chunks.append(bytes(indata))
                        self._frames += frames

                self._stream = sd.RawInputStream(samplerate=self._rate, channels=1,
                                                 dtype="int16", callback=on_audio)
                self._stream.start()
            except Exception as err:          # no mic, or the system refused it
                self._stream = None
                raise RecorderError(
                    "Sauti could not open the microphone. Check that a microphone is connected and "
                    "that Sauti is allowed under System Settings, Privacy & Security, Microphone."
                ) from err
            self._started = time.time()

    def stop(self) -> bytes:
        """Stop and return the take as WAV bytes."""
        with self._lock:
            if self._stream is None:
                raise RecorderError("Nothing is being recorded.")
            stream, self._stream = self._stream, None
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
            pcm = b"".join(self._chunks)
            self._chunks = []
        return pcm_to_wav(pcm, self._rate)


class FakeRecorder(Recorder):
    """Stands in for the microphone in tests: a steady tone, as long as asked."""

    fake_seconds = 6.0
    silent = False

    def start(self):
        self._stream = object()
        self._started = time.time()

    def stop(self) -> bytes:
        if self._stream is None:
            raise RecorderError("Nothing is being recorded.")
        self._stream = None
        rate = 16000
        count = int(rate * self.fake_seconds)
        level = 0 if self.silent else 6000
        tone = array("h", (int(level * math.sin(2 * math.pi * 180 * i / rate)) for i in range(count)))
        return pcm_to_wav(tone.tobytes(), rate)


def pcm_to_wav(pcm16: bytes, rate: int) -> bytes:
    samples = array("h")
    samples.frombytes(pcm16[: len(pcm16) // 2 * 2])
    peak = max((abs(s) for s in samples), default=0)
    if peak < SILENCE_PEAK:
        raise RecorderError(
            "The microphone gave only silence. Allow Sauti under System Settings, Privacy & Security, "
            "Microphone, then quit Sauti, open it again and record once more."
        )
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(samples.tobytes())
    return buffer.getvalue()


_recorder = None


def get_recorder() -> Recorder:
    global _recorder
    wanted = FakeRecorder if os.environ.get("SAUTI_FAKE") == "1" else Recorder
    if type(_recorder) is not wanted:
        _recorder = wanted()
    return _recorder
