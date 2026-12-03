from __future__ import annotations

import subprocess
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import Database
import app.main as main_mod
import app.auth as auth_mod
import app.credits as credits_mod
import app.video_upload as upload_mod
import app.transcription as transcription_mod
import app.caption_editor as editor_mod
import app.export_manager as export_mod
import app.cleanup as cleanup_mod
from app.security import rate_limiter


def create_sample_video(
    dest: Path,
    duration: float = 3.0,
    width: int = 320,
    height: int = 180,
    fps: int = 10,
    fmt: str = "mp4",
    with_audio: bool = True,
) -> Path:
    ffmpeg = settings.ffmpeg_path
    assert ffmpeg, "FFmpeg must be available for tests"
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x1E1B4B:s={width}x{height}:r={fps}:d={duration}",
    ]
    if with_audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=16000:duration={duration}"])
    if fmt == "mkv":
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
        if with_audio:
            cmd.extend(["-c:a", "aac"])
        cmd.extend(["-f", "matroska", str(dest)])
    elif fmt == "mov":
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
        if with_audio:
            cmd.extend(["-c:a", "aac"])
        cmd.extend(["-f", "mov", str(dest)])
    else:
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
        if with_audio:
            cmd.extend(["-c:a", "aac"])
        cmd.extend(["-f", "mp4", str(dest)])

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, shell=False)
    assert proc.returncode == 0, f"FFmpeg fixture failed: {proc.stderr}"
    return dest


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch):
    rate_limiter.reset()
    test_db_path = tmp_path / "data" / "test_studio.db"
    upload_dir = tmp_path / "storage" / "uploads"
    temp_dir = tmp_path / "storage" / "temp"
    export_dir = tmp_path / "storage" / "exports"
    for d in (test_db_path.parent, upload_dir, temp_dir, export_dir):
        d.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(settings, "db_path", test_db_path)
    monkeypatch.setattr(settings, "upload_dir", upload_dir)
    monkeypatch.setattr(settings, "temp_dir", temp_dir)
    monkeypatch.setattr(settings, "export_dir", export_dir)

    test_db = Database(test_db_path)
    test_db.init_schema()

    for mod in (main_mod, auth_mod, credits_mod, upload_mod, transcription_mod, editor_mod, export_mod, cleanup_mod):
        if hasattr(mod, "db"):
            monkeypatch.setattr(mod, "db", test_db)
        if hasattr(mod, "default_db"):
            monkeypatch.setattr(mod, "default_db", test_db)

    with TestClient(main_mod.app) as client:
        yield {
            "client": client,
            "db": test_db,
            "tmp_path": tmp_path,
            "upload_dir": upload_dir,
            "temp_dir": temp_dir,
            "export_dir": export_dir,
        }


def register_and_login(client: TestClient, email: str, username: str, password: str = "StrongPass123!"):
    resp = client.post(
        "/api/auth/register",
        json={"email": email, "username": username, "password": password},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return data["user"], data["csrf_token"]
