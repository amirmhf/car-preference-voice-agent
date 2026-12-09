from __future__ import annotations

import shutil
import subprocess
import tempfile
import uuid
import wave
from pathlib import Path
from typing import Any, Optional

from app.config import get_settings
from app.gateway import get_gateway


def _wrap_pcm_as_wav(
    pcm_bytes: bytes,
    out_path: Path,
    channels: int = 1,
    rate: int = 24000,
    sample_width: int = 2,
) -> None:
    if pcm_bytes[:4] == b"RIFF":
        out_path.write_bytes(pcm_bytes)
        return
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(rate)
        wf.writeframes(pcm_bytes)


def normalize_audio_for_stt(audio_bytes: bytes, filename: str) -> tuple[bytes, str]:
    """
    تبدیل فایل‌های webm/ogg ضبط‌شده در مرورگر به wav استاندارد ۱۶ کیلوهرتز (در صورت وجود ffmpeg).
    """
    ext = Path(filename).suffix.lower()
    if ext in {".wav", ".mp3", ".m4a", ".flac"}:
        return audio_bytes, filename

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return audio_bytes, filename or "caller.webm"

    with tempfile.TemporaryDirectory() as tmpdir:
        in_path = Path(tmpdir) / f"input{ext or '.webm'}"
        out_path = Path(tmpdir) / "normalized.wav"
        in_path.write_bytes(audio_bytes)
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(in_path),
                "-af",
                "adelay=150:all=1,apad=pad_dur=0.25,highpass=f=80",
                "-ar",
                "16000",
                "-ac",
                "1",
                str(out_path),
            ],
            capture_output=True,
            timeout=20,
        )
        if proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0:
            return out_path.read_bytes(), "caller.wav"

    return audio_bytes, filename or "caller.webm"


def save_caller_audio(audio_bytes: bytes, filename: str, file_stem: str) -> tuple[str, Path]:
    settings = get_settings()
    settings.audio_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(filename).suffix.lower() or ".webm"
    out_path = settings.audio_dir / f"{file_stem}{ext}"
    out_path.write_bytes(audio_bytes)
    return f"/audio/{out_path.name}", out_path


def transcribe_caller_audio(audio_bytes: bytes, filename: str = "caller.webm") -> tuple[str, dict[str, Any]]:
    norm_bytes, norm_name = normalize_audio_for_stt(audio_bytes, filename)
    return get_gateway().transcribe_audio(norm_bytes, filename=norm_name)


def synthesize_agent_reply(
    text: str,
    prefix_hint: str = "",
    target_dir: Optional[Path] = None,
    file_stem: Optional[str] = None,
    prefer_wav: bool = False,
) -> tuple[Optional[str], Optional[Path], dict[str, Any]]:
    settings = get_settings()
    out_dir = target_dir or settings.audio_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = file_stem or uuid.uuid4().hex

    try:
        raw_bytes, ext, telemetry = get_gateway().synthesize_speech(text, voice_style_prefix=prefix_hint)
        if ext == "pcm":
            out_path = out_dir / f"{stem}.wav"
            _wrap_pcm_as_wav(raw_bytes, out_path)
        else:
            out_path = out_dir / f"{stem}.{ext}"
            out_path.write_bytes(raw_bytes)

            if prefer_wav and ext != "wav":
                ffmpeg_bin = shutil.which("ffmpeg")
                if ffmpeg_bin:
                    wav_path = out_dir / f"{stem}.wav"
                    proc = subprocess.run(
                        [ffmpeg_bin, "-y", "-i", str(out_path), "-ar", "16000", "-ac", "1", str(wav_path)],
                        capture_output=True,
                        timeout=20,
                    )
                    if proc.returncode == 0 and wav_path.exists() and wav_path.stat().st_size > 0:
                        out_path.unlink(missing_ok=True)
                        out_path = wav_path

        audio_url = f"/audio/{out_path.name}" if out_dir == settings.audio_dir else None
        return audio_url, out_path, telemetry
    except Exception as exc:
        return None, None, {"error": str(exc), "latency_ms": 0}
