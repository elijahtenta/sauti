"""Where recordings, outputs and settings live on disk."""

import json
import os
import re
import shutil
import struct
import subprocess
import time
import wave
from pathlib import Path

DEFAULT_SETTINGS = {
    # English model. For Swahili and other languages, set a multilingual
    # Chatterbox checkpoint here and change "language".
    "model": "mlx-community/Chatterbox-TTS-fp16",
    "language": "en",
    "expressiveness": 0.4,   # 0 = flat, 1 = very animated
    "pacing": 0.5,           # lower = slower, more deliberate
    "variation": 0.8,        # higher = more varied takes
    "idle_minutes": 30,      # the app shuts itself down after this long unused
    "phone_copy": False,     # also save each clip to iCloud Drive (shows in Files on iPhone)
}

MIN_SECONDS = 4.0
MAX_SECONDS = 60.0


def data_dir() -> Path:
    custom = os.environ.get("SAUTI_HOME")
    base = Path(custom) if custom else Path.home() / "Documents" / "Sauti"
    for sub in ("voices", "outputs"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return base


def slug(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", name.strip().lower()).strip("-")
    return cleaned[:40] or "voice"


# ---------- settings ----------

def load_settings() -> dict:
    settings = dict(DEFAULT_SETTINGS)
    path = data_dir() / "settings.json"
    if path.exists():
        try:
            saved = json.loads(path.read_text())
            settings.update({k: v for k, v in saved.items() if k in DEFAULT_SETTINGS})
        except (ValueError, OSError):
            pass
    return settings


def save_settings(changes: dict) -> dict:
    settings = load_settings()
    for key, value in changes.items():
        if key not in DEFAULT_SETTINGS:
            continue
        default = DEFAULT_SETTINGS[key]
        if isinstance(default, bool):
            value = bool(value)
        elif isinstance(default, float):
            value = max(0.0, min(1.5, float(value)))
        elif isinstance(default, int):
            value = max(1, int(value))
        else:
            value = str(value).strip() or default
        settings[key] = value
    (data_dir() / "settings.json").write_text(json.dumps(settings, indent=2))
    return settings


# ---------- wav helpers ----------

def wav_info(data: bytes) -> dict:
    """Read a WAV's basic facts. Raises ValueError if it is not a usable WAV."""
    import io

    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            frames = wav.getnframes()
            rate = wav.getframerate()
            channels = wav.getnchannels()
            width = wav.getsampwidth()
    except (wave.Error, EOFError, struct.error) as err:
        raise ValueError("That file is not a WAV recording.") from err
    if rate <= 0 or frames <= 0:
        raise ValueError("That recording is empty.")
    return {"seconds": frames / rate, "rate": rate, "channels": channels, "width": width}


def write_wav(path: Path, pcm16: bytes, sample_rate: int) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm16)


# ---------- voice styles (reference recordings) ----------

def save_voice(name: str, wav_bytes: bytes, transcript: str = "") -> dict:
    info = wav_info(wav_bytes)
    if info["seconds"] < MIN_SECONDS:
        raise ValueError(
            f"That recording is {info['seconds']:.1f} seconds. Record at least "
            f"{MIN_SECONDS:.0f} seconds; 10 to 15 works best."
        )
    if info["seconds"] > MAX_SECONDS:
        raise ValueError("Keep the recording under a minute; 10 to 15 seconds works best.")
    key = slug(name)
    folder = data_dir() / "voices"
    (folder / f"{key}.wav").write_bytes(wav_bytes)
    meta = {"name": name.strip() or key, "transcript": transcript.strip(),
            "seconds": round(info["seconds"], 1), "saved": int(time.time())}
    (folder / f"{key}.json").write_text(json.dumps(meta, indent=2))
    return {"id": key, **meta}


def list_voices() -> list:
    voices = []
    folder = data_dir() / "voices"
    for wav_path in sorted(folder.glob("*.wav")):
        meta_path = wav_path.with_suffix(".json")
        meta = {"name": wav_path.stem, "transcript": "", "seconds": None, "saved": 0}
        if meta_path.exists():
            try:
                meta.update(json.loads(meta_path.read_text()))
            except (ValueError, OSError):
                pass
        voices.append({"id": wav_path.stem, **meta})
    voices.sort(key=lambda v: v["saved"])
    return voices


def voice_path(voice_id: str) -> Path:
    path = data_dir() / "voices" / f"{slug(voice_id)}.wav"
    if not path.exists():
        raise ValueError(f'No voice recording called "{voice_id}" yet. Record one first.')
    return path


def delete_voice(voice_id: str) -> None:
    key = slug(voice_id)
    for suffix in (".wav", ".json"):
        path = data_dir() / "voices" / f"{key}{suffix}"
        if path.exists():
            path.unlink()


# ---------- outputs ----------

def icloud_dir() -> Path:
    """iCloud Drive's folder on this Mac (only there when iCloud Drive is on)."""
    custom = os.environ.get("SAUTI_ICLOUD")
    return Path(custom) if custom else Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs"


def make_m4a(wav_path: Path):
    """Make a small M4A copy next to the WAV with macOS's own converter. None if it can't."""
    tool = os.environ.get("SAUTI_AFCONVERT") or shutil.which("afconvert")
    if not tool:
        return None
    m4a_path = wav_path.with_suffix(".m4a")
    try:
        subprocess.run([tool, "-f", "m4af", "-d", "aac", "-b", "128000", str(wav_path), str(m4a_path)],
                       check=True, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return m4a_path if m4a_path.exists() else None


def copy_for_phone(clip_path: Path):
    """Copy a clip into iCloud Drive/Sauti so it shows up in Files on an iPhone."""
    root = icloud_dir()
    if not root.is_dir():
        raise RuntimeError("iCloud Drive is not turned on for this Mac, so the phone copy was skipped.")
    folder = root / "Sauti"
    folder.mkdir(exist_ok=True)
    target = folder / clip_path.name
    shutil.copyfile(clip_path, target)
    return target


def finish_output(wav_path: Path, settings: dict) -> dict:
    """After a clip is saved: add the M4A copy and, if switched on, the phone copy."""
    result = {"m4a": None, "phone": None, "note": ""}
    m4a = make_m4a(wav_path)
    result["m4a"] = m4a.name if m4a else None
    if settings.get("phone_copy"):
        try:
            result["phone"] = str(copy_for_phone(m4a or wav_path))
        except (RuntimeError, OSError) as err:
            result["note"] = str(err)
    return result


def new_output_path(text: str) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    words = slug(" ".join(text.split()[:5]))[:30]
    return data_dir() / "outputs" / f"{stamp}-{words}.wav"


def list_outputs(limit: int = 20) -> list:
    files = sorted((data_dir() / "outputs").glob("*.wav"), reverse=True)[:limit]
    return [{"file": f.name, "text": _read_text_note(f),
             "m4a": f.with_suffix(".m4a").name if f.with_suffix(".m4a").exists() else None}
            for f in files]


def save_text_note(wav_path: Path, text: str) -> None:
    wav_path.with_suffix(".txt").write_text(text)


def _read_text_note(wav_path: Path) -> str:
    note = wav_path.with_suffix(".txt")
    try:
        return note.read_text()[:200] if note.exists() else ""
    except OSError:
        return ""


def output_path(file_name: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]*\.(wav|m4a)", file_name):
        raise ValueError("Bad file name.")
    path = data_dir() / "outputs" / file_name
    if not path.exists():
        raise ValueError("That recording is gone.")
    return path
