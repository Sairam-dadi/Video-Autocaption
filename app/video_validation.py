from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from fastapi import HTTPException, status

from app.config import settings


@dataclass
class VideoMetadata:
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    codec: str
    file_size: int


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str:
        return 30.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            n = float(num)
            d = float(den)
            if d > 0 and n > 0:
                val = n / d
                if 1.0 <= val <= 240.0:
                    return round(val, 3)
        except ValueError:
            pass
    try:
        val = float(rate_str)
        if 1.0 <= val <= 240.0:
            return round(val, 3)
    except ValueError:
        pass
    return 30.0


def validate_extension(filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in settings.allowed_extensions:
        allowed_display = ", ".join(e.lstrip(".").upper() for e in settings.allowed_extensions)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file format '{ext or 'unknown'}'. Supported formats: {allowed_display}.",
        )
    return ext


def probe_video_metadata(file_path: Path) -> VideoMetadata:
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=400, detail="Uploaded file could not be read.")
    file_size = file_path.stat().st_size
    if file_size <= 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if file_size > settings.max_file_size_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds the maximum upload size of {settings.max_file_size_mb} MB.",
        )

    ffprobe_exe = settings.ffprobe_path
    if ffprobe_exe and Path(ffprobe_exe).exists():
        return _probe_with_ffprobe(ffprobe_exe, file_path, file_size)

    ffmpeg_exe = settings.ffmpeg_path
    if ffmpeg_exe and Path(ffmpeg_exe).exists():
        return _probe_with_ffmpeg(ffmpeg_exe, file_path, file_size)

    raise HTTPException(
        status_code=500,
        detail="Media inspection tool (FFprobe/FFmpeg) is unavailable on the server.",
    )


def _probe_with_ffprobe(ffprobe_exe: str, file_path: Path, file_size: int) -> VideoMetadata:
    cmd = [
        ffprobe_exe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, shell=False)
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=400, detail="Timed out while inspecting video file.")

    if proc.returncode != 0 or not proc.stdout.strip():
        raise HTTPException(
            status_code=400,
            detail="The uploaded file is not a valid or supported video.",
        )
    try:
        info = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Unable to parse media metadata.")

    streams = info.get("streams", [])
    fmt = info.get("format", {})
    video_stream = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video" and s.get("codec_name") not in {"mjpeg", "png", "bmp"}
        ),
        None,
    )
    if not video_stream:
        raise HTTPException(
            status_code=400,
            detail="No valid video stream found in the uploaded file.",
        )

    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise HTTPException(status_code=400, detail="Video stream has invalid dimensions.")

    duration_raw = video_stream.get("duration") or fmt.get("duration") or 0
    try:
        duration = float(duration_raw)
    except (TypeError, ValueError):
        duration = 0.0

    if duration <= 0:
        raise HTTPException(status_code=400, detail="Could not determine video duration.")
    if duration > settings.max_duration_seconds:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Video duration ({duration:.1f}s) exceeds the maximum limit of "
                f"{int(settings.max_duration_seconds)} seconds (2 minutes)."
            ),
        )

    fps = _parse_fps(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"))
    codec = str(video_stream.get("codec_name") or "")
    return VideoMetadata(
        duration=round(duration, 3),
        width=width,
        height=height,
        fps=fps,
        has_audio=has_audio,
        codec=codec,
        file_size=file_size,
    )


def _probe_with_ffmpeg(ffmpeg_exe: str, file_path: Path, file_size: int) -> VideoMetadata:
    cmd = [ffmpeg_exe, "-hide_banner", "-i", str(file_path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, shell=False)
    stderr = proc.stderr or ""
    dur_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    res_match = re.search(r"Video:\s*([^\s,]+).*?(\d{2,5})x(\d{2,5})", stderr)
    if not dur_match or not res_match:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid video.")
    h, m, s = int(dur_match.group(1)), int(dur_match.group(2)), float(dur_match.group(3))
    duration = h * 3600 + m * 60 + s
    if duration <= 0 or duration > settings.max_duration_seconds:
        raise HTTPException(
            status_code=400,
            detail=f"Video duration must be between 0.1s and {int(settings.max_duration_seconds)}s.",
        )
    fps_match = re.search(r"(\d+(?:\.\d+)?)\s*fps", stderr)
    fps = float(fps_match.group(1)) if fps_match else 30.0
    has_audio = "Audio:" in stderr
    return VideoMetadata(
        duration=round(duration, 3),
        width=int(res_match.group(2)),
        height=int(res_match.group(3)),
        fps=fps,
        has_audio=has_audio,
        codec=res_match.group(1),
        file_size=file_size,
    )
