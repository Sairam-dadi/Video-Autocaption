from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import settings
from app.database import Database, db as default_db, utc_now_iso
from app.security import safe_join

logger = logging.getLogger("studio.cleanup")


def cleanup_expired_resources(database: Database = default_db) -> dict[str, int]:
    """
    Remove expired uploads (>7 days), expired/failed exports, stale temp files,
    expired sessions, and abandoned jobs without ever deleting files for active jobs.
    """
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    counts = {
        "expired_videos": 0,
        "expired_exports": 0,
        "temp_files_removed": 0,
        "expired_sessions": 0,
        "abandoned_jobs": 0,
    }

    with database.readonly() as conn:
        active_rows = conn.execute(
            "SELECT id, video_id FROM processing_jobs WHERE status IN ('queued', 'processing')"
        ).fetchall()
    active_video_ids = {r["video_id"] for r in active_rows}
    active_job_ids = {r["id"] for r in active_rows}

    # 1. Mark abandoned processing jobs older than 2 hours as failed
    abandoned_cutoff = (now_dt - timedelta(hours=2)).isoformat()
    with database.transaction() as conn:
        cur = conn.execute(
            """
            UPDATE processing_jobs
            SET status = 'failed', stage = 'abandoned',
                error_message = 'Job timed out or server restarted before completion.',
                updated_at = ?
            WHERE status IN ('queued', 'processing') AND updated_at < ?
            """,
            (now_iso, abandoned_cutoff),
        )
        counts["abandoned_jobs"] = cur.rowcount

        # 2. Clean expired sessions
        cur_sess = conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_iso,))
        counts["expired_sessions"] = cur_sess.rowcount

        # 3. Collect expired or failed exports
        exp_rows = conn.execute(
            """
            SELECT id, video_id, stored_filename, status, expires_at
            FROM exports
            WHERE expires_at <= ? OR status = 'failed'
            """,
            (now_iso,),
        ).fetchall()

    for exp in exp_rows:
        if exp["video_id"] in active_video_ids:
            continue
        if exp["stored_filename"]:
            try:
                p = safe_join(settings.export_dir, exp["stored_filename"])
                if p.exists():
                    p.unlink(missing_ok=True)
            except Exception:
                pass
        with database.transaction() as conn:
            conn.execute("DELETE FROM exports WHERE id = ?", (exp["id"],))
        counts["expired_exports"] += 1

    # 4. Collect expired videos (older than retention_days, e.g., 7 days)
    with database.readonly() as conn:
        vid_rows = conn.execute(
            "SELECT id, stored_filename FROM videos WHERE expires_at <= ?", (now_iso,)
        ).fetchall()

    for vid in vid_rows:
        if vid["id"] in active_video_ids:
            continue
        try:
            vp = safe_join(settings.upload_dir, vid["stored_filename"])
            if vp.exists():
                vp.unlink(missing_ok=True)
        except Exception:
            pass
        with database.transaction() as conn:
            conn.execute("DELETE FROM videos WHERE id = ?", (vid["id"],))
        counts["expired_videos"] += 1

    # 5. Clean orphaned temp files not tied to an active job
    if settings.temp_dir.exists():
        for item in settings.temp_dir.iterdir():
            if not item.is_file():
                continue
            tied_to_active = any(jid in item.name for jid in active_job_ids)
            if tied_to_active:
                continue
            age_secs = now_dt.timestamp() - item.stat().st_mtime
            if age_secs > 3600:
                try:
                    item.unlink(missing_ok=True)
                    counts["temp_files_removed"] += 1
                except Exception:
                    pass

    return counts
