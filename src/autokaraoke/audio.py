"""ffmpeg helpers."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise RuntimeError(f"{tool} not found in PATH")


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


@dataclass(frozen=True)
class MediaStream:
    index: int
    start: float | None


def probe_streams(path: Path) -> tuple[MediaStream | None, MediaStream | None]:
    """Return the first moving-picture stream and the audio stream used for import."""
    if not path.is_file():
        raise ValueError(f"Media file is missing or inaccessible: {path}")
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        raise ValueError(f"Cannot read media file {path}: {result.stderr.strip()}")
    streams = json.loads(result.stdout)["streams"]
    audio = max((s for s in streams if s["codec_type"] == "audio"),
                key=lambda s: (s["disposition"]["default"], s["channels"]), default=None)
    for stream in streams:
        if (stream["codec_type"] != "video" or not stream["width"] or not stream["height"]
            or stream["disposition"]["attached_pic"] or stream["disposition"].get("still_image", 0)):
            continue
        frames = _frame_starts(path, stream["index"], 2)
        if len(frames) == 2:
            video = MediaStream(stream["index"], frames[0])
            if audio is None:
                return video, None
            starts = _frame_starts(path, audio["index"], 1)
            return video, MediaStream(audio["index"], starts[0] if starts else None)
    return None, None


def _frame_starts(path: Path, index: int, limit: int) -> list[float | None]:
    """Read the first decoded timestamps, after container edits and audio priming."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", str(index), "-show_frames",
           "-show_entries", "frame=media_type,best_effort_timestamp_time",
           "-of", "compact=p=0:nk=0", str(path)]
    starts = []
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          encoding="utf-8", errors="replace") as proc:
        assert proc.stdout is not None
        for line in proc.stdout:
            if not line.startswith("media_type="):
                continue
            cells = dict(cell.split("=", 1) for cell in line.strip().split("|") if "=" in cell)
            stamp = cells.get("best_effort_timestamp_time")
            starts.append(float(stamp) if stamp not in (None, "N/A") else None)
            if len(starts) == limit:
                if proc.poll() is None:
                    proc.terminate()
                break
    return starts


def to_wav(src: Path, dst: Path, sample_rate: int = 44100, audio_stream: int | None = None) -> Path:
    """Decode any audio/video file to stereo 16-bit WAV."""
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src)]
    if audio_stream is not None:
        cmd += ["-map", f"0:{audio_stream}"]
    subprocess.run(cmd + ["-vn", "-ac", "2", "-ar", str(sample_rate),
                          "-c:a", "pcm_s16le", str(dst)], check=True)
    return dst
