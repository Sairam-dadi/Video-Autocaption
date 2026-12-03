from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from fastapi import HTTPException

from app.caption_editor import get_captions
from app.config import settings
from app.database import Database, db as default_db, utc_now_iso
from app.hardware_detection import select_encoder
from app.security import generate_stored_filename, safe_join, sanitize_download_basename
from app.subtitle_export import generate_srt, generate_txt, generate_vtt
from app.video_renderer import render_captioned_video

_export_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="export-worker")


def estimate_export_size_bytes(duration: float, quality: str, fmt: str) -> int:
    if fmt in {"srt", "vtt", "txt"}:
        return 4096
    bitrate_mbps = {"fast": 2.2, "balanced": 4.0, "high": 7.5}.get(quality, 4.0)
    return int((bitrate_mbps * 1_000_000 / 8.0) * max(1.0, duration))


def _update_export_state(
    export_id: str,
    job_id: str,
    status: str,
    stage: str,
    progress: float,
    encoder_used: str = "",
    file_size: int = 0,
    error_message: str = "",
    database: Database = default_db,
) -> None:
    now = utc_now_iso()
    with database.transaction() as conn:
        conn.execute(
            """
            UPDATE exports
            SET status = ?, encoder_used = COALESCE(NULLIF(?, ''), encoder_used),
                file_size = CASE WHEN ? > 0 THEN ? ELSE file_size END,
                error_message = ?
            WHERE id = ?
            """,
            (status, encoder_used, file_size, file_size, error_message, export_id),
        )
        conn.execute(
            """
            UPDATE processing_jobs
            SET status = ?, stage = ?, progress = ?, error_message = ?,
                result_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                status,
                stage,
                progress,
                error_message,
                json.dumps(
                    {
                        "export_id": export_id,
                        "encoder_used": encoder_used,
                        "file_size": file_size,
                    }
                ),
                now,
                job_id,
            ),
        )


def start_export_job(
    user_id: int,
    video: dict[str, Any],
    fmt: str,
    quality: str,
    encoder_mode: str,
    allow_cpu_fallback: bool = True,
    database: Database = default_db,
    run_async: bool = True,
) -> dict[str, Any]:
    fmt = fmt.lower().strip()
    captions = get_captions(video["id"], database)
    if fmt in {"srt", "vtt", "txt"} and not captions:
        raise HTTPException(
            status_code=400,
            detail="No captions to export yet. Generate or add at least one caption line first.",
        )

    export_id = uuid.uuid4().hex
    job_id = uuid.uuid4().hex
    stored_filename = generate_stored_filename(f".{fmt}")
    base_name = sanitize_download_basename(video["original_name"])
    download_filename = f"{base_name}_captioned.{fmt}"
    now = utc_now_iso()
    expires_at = (
        datetime.now(timezone.utc) + timedelta(hours=settings.export_retention_hours)
    ).isoformat()

    enc_decision = {
        "encoder": "text",
        "is_gpu": False,
        "fallback_used": False,
        "message": "Subtitle text export",
    }
    if fmt in {"mp4", "mov"}:
        enc_decision = select_encoder(encoder_mode, allow_cpu_fallback=allow_cpu_fallback)
        if not enc_decision.get("encoder"):
            raise HTTPException(
                status_code=400,
                detail=enc_decision.get("error") or "No supported encoder available.",
            )

    chosen_encoder = str(enc_decision["encoder"])
    estimated_size = estimate_export_size_bytes(float(video["duration"]), quality, fmt)

    with database.transaction() as conn:
        conn.execute(
            """
            INSERT INTO exports (
                id, video_id, user_id, format, quality, encoder_mode, encoder_used,
                stored_filename, download_filename, file_size, status,
                error_message, created_at, expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'queued', '', ?, ?)
            """,
            (
                export_id,
                video["id"],
                user_id,
                fmt,
                quality,
                encoder_mode,
                chosen_encoder,
                stored_filename,
                download_filename,
                now,
                expires_at,
            ),
        )
        conn.execute(
            """
            INSERT INTO processing_jobs (
                id, user_id, video_id, job_type, idempotency_key,
                status, stage, progress, credits_charged, credits_refunded,
                result_json, created_at, updated_at
            )
            VALUES (?, ?, ?, 'export', NULL, 'queued', 'queued', 5.0, 0, 0, ?, ?, ?)
            """,
            (
                job_id,
                user_id,
                video["id"],
                json.dumps({"export_id": export_id, "encoder_used": chosen_encoder}),
                now,
                now,
            ),
        )

    def _run_export() -> None:
        out_path = safe_join(settings.export_dir, stored_filename)
        try:
            if fmt in {"srt", "vtt", "txt"}:
                _update_export_state(
                    export_id, job_id, "processing", "formatting_subtitles", 45.0, chosen_encoder, database=database
                )
                if fmt == "srt":
                    content = generate_srt(captions)
                elif fmt == "vtt":
                    content = generate_vtt(captions)
                else:
                    content = generate_txt(captions)
                out_path.write_text(content, encoding="utf-8")
                size = out_path.stat().st_size
                _update_export_state(
                    export_id, job_id, "completed", "completed", 100.0, chosen_encoder, file_size=size, database=database
                )
                return

            input_path = safe_join(settings.upload_dir, video["stored_filename"])
            if not input_path.exists():
                raise RuntimeError("Source video file is missing on disk.")

            _update_export_state(
                export_id, job_id, "processing", "rendering_video", 10.0, chosen_encoder, database=database
            )

            active_encoder = chosen_encoder
            try:
                res = render_captioned_video(
                    input_path=input_path,
                    output_path=out_path,
                    video_meta=video,
                    captions=captions,
                    style=video.get("style") or {},
                    output_format=fmt,
                    quality=quality,
                    encoder=active_encoder,
                    progress_cb=lambda pct: _update_export_state(
                        export_id,
                        job_id,
                        "processing",
                        "rendering_video",
                        pct,
                        active_encoder,
                        database=database,
                    ),
                )
            except Exception as gpu_exc:
                # Runtime GPU -> CPU fallback if auto or fallback allowed
                if active_encoder != "libx264" and (encoder_mode == "auto" or allow_cpu_fallback):
                    active_encoder = "libx264"
                    _update_export_state(
                        export_id,
                        job_id,
                        "processing",
                        "cpu_fallback_rendering",
                        15.0,
                        active_encoder,
                        database=database,
                    )
                    res = render_captioned_video(
                        input_path=input_path,
                        output_path=out_path,
                        video_meta=video,
                        captions=captions,
                        style=video.get("style") or {},
                        output_format=fmt,
                        quality=quality,
                        encoder=active_encoder,
                        progress_cb=lambda pct: _update_export_state(
                            export_id,
                            job_id,
                            "processing",
                            "cpu_fallback_rendering",
                            pct,
                            active_encoder,
                            database=database,
                        ),
                    )
                else:
                    raise gpu_exc

            _update_export_state(
                export_id,
                job_id,
                "completed",
                "completed",
                100.0,
                active_encoder,
                file_size=int(res["file_size"]),
                database=database,
            )
        except Exception as exc:
            if out_path.exists():
                out_path.unlink(missing_ok=True)
            _update_export_state(
                export_id,
                job_id,
                "failed",
                "failed",
                100.0,
                chosen_encoder,
                error_message=str(exc) or "Export failed.",
                database=database,
            )

    if run_async:
        _export_executor.submit(_run_export)
    else:
        _run_export()

    with database.readonly() as conn:
        exp_row = conn.execute("SELECT * FROM exports WHERE id = ?", (export_id,)).fetchone()
        job_row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()

    return {
        "export": dict(exp_row),
        "job": dict(job_row),
        "encoder_notice": enc_decision.get("message", ""),
        "fallback_used": bool(enc_decision.get("fallback_used", False)),
        "estimated_size_bytes": estimated_size,
    }


def get_owned_export(
    export_id: str, user_id: int, database: Database = default_db
) -> dict[str, Any]:
    with database.readonly() as conn:
        row = conn.execute("SELECT * FROM exports WHERE id = ?", (export_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Export record not found.")
    if int(row["user_id"]) != int(user_id):
        raise HTTPException(status_code=403, detail="Access denied for this export.")
    return dict(row)


def list_video_exports(
    video_id: str, user_id: int, database: Database = default_db
) -> list[dict[str, Any]]:
    with database.readonly() as conn:
        rows = conn.execute(
            """
            SELECT id, video_id, format, quality, encoder_mode, encoder_used,
                   download_filename, file_size, status, error_message, created_at, expires_at
            FROM exports
            WHERE video_id = ? AND user_id = ?
            ORDER BY created_at DESC
            LIMIT 20
            """,
            (video_id, user_id),
        ).fetchall()
    return [dict(r) for r in rows]
