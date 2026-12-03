from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from fastapi import HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse

from app.config import settings
from app.credits import calculate_credits_for_duration
from app.database import Database, db as default_db, utc_now_iso
from app.security import generate_stored_filename, safe_join
from app.video_validation import probe_video_metadata, validate_extension

CHUNK_SIZE = 1024 * 1024  # 1 MB streaming chunks


def default_style_payload() -> dict[str, Any]:
    templates_path = settings.base_dir / "templates.json"
    if templates_path.exists():
        data = json.loads(templates_path.read_text(encoding="utf-8"))
        templates = data.get("templates", [])
        if templates:
            t = dict(templates[0])
            t["template_id"] = t.get("id")
            return t
    return {
        "template_id": "viral-punch",
        "font_family": "Impact",
        "font_size": 52,
        "text_color": "#FFFFFF",
        "highlight_color": "#FFE600",
        "outline_color": "#09090B",
        "shadow_color": "#000000",
        "outline_width": 5,
        "shadow_intensity": 0.75,
        "letter_spacing": 0.5,
        "line_spacing": 1.15,
        "uppercase": True,
        "background_box": False,
        "background_color": "#000000",
        "background_opacity": 0.0,
        "border_radius": 8,
        "max_width_pct": 84,
        "words_per_line": 3,
        "text_align": "center",
        "animation": "pop",
        "word_highlight": "pop",
        "anchor": "bottom-center",
        "x": 0.5,
        "y": 0.82,
    }


def default_video_settings_payload() -> dict[str, Any]:
    speech = settings.raw_config.get("speech", {})
    exp = settings.raw_config.get("export", {})
    ui = settings.raw_config.get("ui", {})
    return {
        "speech_model": speech.get("default_model", "base"),
        "language": speech.get("default_language", "auto"),
        "romanize_telugu": speech.get("romanize_telugu", True),
        "words_per_line": speech.get("default_words_per_line", 4),
        "snap_to_center": ui.get("snap_to_center", True),
        "show_safe_area": ui.get("show_safe_area", False),
        "export_quality": exp.get("default_quality", "balanced"),
        "encoder_mode": exp.get("default_encoder", "auto"),
        "reduce_motion": ui.get("reduce_motion", False),
        "background_glow": ui.get("background_glow", True),
    }


async def handle_video_upload(
    file: UploadFile,
    user_id: int,
    database: Database = default_db,
) -> dict[str, Any]:
    original_name = Path(file.filename or "video.mp4").name
    ext = validate_extension(original_name)
    stored_filename = generate_stored_filename(ext)
    dest_path = safe_join(settings.upload_dir, stored_filename)

    total_bytes = 0
    try:
        with dest_path.open("wb") as out_fh:
            while True:
                chunk = await file.read(CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > settings.max_file_size_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds the {settings.max_file_size_mb} MB upload limit.",
                    )
                out_fh.write(chunk)

        meta = probe_video_metadata(dest_path)
    except Exception:
        if dest_path.exists():
            dest_path.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    video_id = uuid.uuid4().hex
    now = utc_now_iso()
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=settings.upload_retention_days)
    ).isoformat()
    style_json = json.dumps(default_style_payload())
    settings_json = json.dumps(default_video_settings_payload())

    with database.transaction() as conn:
        conn.execute(
            """
            INSERT INTO videos (
                id, user_id, stored_filename, original_name, mime_type,
                file_size, duration, width, height, fps, has_audio, codec,
                style_json, settings_json, status, created_at, expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'uploaded', ?, ?)
            """,
            (
                video_id,
                user_id,
                stored_filename,
                original_name,
                file.content_type or "video/mp4",
                meta.file_size,
                meta.duration,
                meta.width,
                meta.height,
                meta.fps,
                1 if meta.has_audio else 0,
                meta.codec,
                style_json,
                settings_json,
                now,
                expires_at,
            ),
        )

    return {
        "id": video_id,
        "original_name": original_name,
        "file_size": meta.file_size,
        "duration": meta.duration,
        "width": meta.width,
        "height": meta.height,
        "fps": meta.fps,
        "has_audio": meta.has_audio,
        "codec": meta.codec,
        "estimated_credits": calculate_credits_for_duration(meta.duration),
        "expires_at": expires_at,
        "style": json.loads(style_json),
        "settings": json.loads(settings_json),
    }


def get_owned_video(
    video_id: str,
    user_id: int,
    database: Database = default_db,
) -> dict[str, Any]:
    with database.readonly() as conn:
        row = conn.execute(
            "SELECT * FROM videos WHERE id = ?", (video_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Video not found.")
    if int(row["user_id"]) != int(user_id):
        raise HTTPException(status_code=403, detail="Access denied for this video.")
    data = dict(row)
    data["has_audio"] = bool(data["has_audio"])
    data["style"] = json.loads(data["style_json"])
    data["settings"] = json.loads(data["settings_json"])
    data["estimated_credits"] = calculate_credits_for_duration(float(data["duration"]))
    return data


def list_user_videos(user_id: int, database: Database = default_db) -> list[dict[str, Any]]:
    with database.readonly() as conn:
        rows = conn.execute(
            """
            SELECT id, original_name, file_size, duration, width, height, fps,
                   has_audio, codec, status, created_at, expires_at
            FROM videos
            WHERE user_id = ?
            ORDER BY created_at DESC
            LIMIT 25
            """,
            (user_id,),
        ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["has_audio"] = bool(item["has_audio"])
        item["estimated_credits"] = calculate_credits_for_duration(float(item["duration"]))
        result.append(item)
    return result


def stream_video_file(video: dict[str, Any], request: Request):
    path = safe_join(settings.upload_dir, video["stored_filename"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Video file no longer exists on disk.")

    file_size = path.stat().st_size
    ext = path.suffix.lower()
    media_types = {
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
        ".avi": "video/x-msvideo",
    }
    media_type = media_types.get(ext, "application/octet-stream")
    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(path=str(path), media_type=media_type)

    # Parse Range: bytes=start-end
    try:
        unit, _, rng = range_header.partition("=")
        if unit.strip().lower() != "bytes":
            raise ValueError()
        start_s, _, end_s = rng.partition("-")
        start = int(start_s) if start_s.strip() else 0
        end = int(end_s) if end_s.strip() else file_size - 1
        end = min(end, file_size - 1)
        if start < 0 or start > end or start >= file_size:
            raise HTTPException(
                status_code=416,
                headers={"Content-Range": f"bytes */{file_size}"},
                detail="Requested range not satisfiable.",
            )
    except HTTPException:
        raise
    except Exception:
        return FileResponse(path=str(path), media_type=media_type)

    content_length = end - start + 1

    def iter_bytes():
        with path.open("rb") as fh:
            fh.seek(start)
            remaining = content_length
            while remaining > 0:
                chunk = fh.read(min(262_144, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
    }
    return StreamingResponse(
        iter_bytes(),
        status_code=206,
        media_type=media_type,
        headers=headers,
    )
