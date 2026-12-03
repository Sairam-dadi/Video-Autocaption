from __future__ import annotations

from typing import Any


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _format_vtt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def generate_srt(captions: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for idx, cap in enumerate(captions, start=1):
        text = str(cap.get("text", "")).strip()
        if not text:
            continue
        start = _format_srt_time(float(cap["start_time"]))
        end = _format_srt_time(float(cap["end_time"]))
        blocks.append(f"{idx}\n{start} --> {end}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def generate_vtt(captions: list[dict[str, Any]]) -> str:
    blocks: list[str] = ["WEBVTT"]
    for idx, cap in enumerate(captions, start=1):
        text = str(cap.get("text", "")).strip()
        if not text:
            continue
        start = _format_vtt_time(float(cap["start_time"]))
        end = _format_vtt_time(float(cap["end_time"]))
        blocks.append(f"{idx}\n{start} --> {end}\n{text}")
    return "\n\n".join(blocks) + "\n"


def generate_txt(captions: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for cap in captions:
        text = str(cap.get("text", "")).strip()
        if not text:
            continue
        start = _format_vtt_time(float(cap["start_time"]))[:-4]
        end = _format_vtt_time(float(cap["end_time"]))[:-4]
        lines.append(f"[{start} - {end}] {text}")
    return "\n".join(lines) + ("\n" if lines else "")
