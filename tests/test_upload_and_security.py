from __future__ import annotations

from pathlib import Path
from app.config import settings
from tests.conftest import create_sample_video, register_and_login


def test_upload_formats_and_validation(isolated_env):
    client = isolated_env["client"]
    tmp_path: Path = isolated_env["tmp_path"]
    _, csrf = register_and_login(client, "uploader@example.com", "uploader1")

    for fmt in ("mp4", "mov", "mkv"):
        fpath = create_sample_video(tmp_path / f"clip.{fmt}", duration=2.5, fmt=fmt)
        with fpath.open("rb") as fh:
            resp = client.post(
                "/api/videos/upload",
                files={"file": (f"clip.{fmt}", fh, "video/mp4")},
                headers={"X-CSRF-Token": csrf},
            )
        assert resp.status_code == 201, f"{fmt} upload failed: {resp.text}"
        v = resp.json()["video"]
        assert v["width"] == 320
        assert v["height"] == 180
        assert v["duration"] >= 2.0
        assert v["estimated_credits"] == 6

    # Invalid corrupt mp4
    bad_file = tmp_path / "corrupt.mp4"
    bad_file.write_bytes(b"not a real video file at all 1234567890")
    with bad_file.open("rb") as fh:
        bad_resp = client.post(
            "/api/videos/upload",
            files={"file": ("corrupt.mp4", fh, "video/mp4")},
            headers={"X-CSRF-Token": csrf},
        )
    assert bad_resp.status_code == 400

    # Unsupported extension
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("hello", encoding="utf-8")
    with txt_file.open("rb") as fh:
        ext_resp = client.post(
            "/api/videos/upload",
            files={"file": ("notes.txt", fh, "text/plain")},
            headers={"X-CSRF-Token": csrf},
        )
    assert ext_resp.status_code == 400


def test_reject_over_120s_and_oversized_upload(isolated_env, monkeypatch):
    client = isolated_env["client"]
    tmp_path: Path = isolated_env["tmp_path"]
    _, csrf = register_and_login(client, "limits@example.com", "limits1")

    # Duration > 120s (122s tiny 1fps video)
    long_vid = create_sample_video(tmp_path / "too_long.mp4", duration=122.0, width=64, height=64, fps=1, with_audio=False)
    with long_vid.open("rb") as fh:
        long_resp = client.post(
            "/api/videos/upload",
            files={"file": ("too_long.mp4", fh, "video/mp4")},
            headers={"X-CSRF-Token": csrf},
        )
    assert long_resp.status_code == 400
    assert "120" in long_resp.json()["detail"]

    # Oversized upload check (patch max_file_size_bytes to 5 KB for fast deterministic test)
    monkeypatch.setattr(settings, "max_file_size_bytes", 5000)
    monkeypatch.setattr(settings, "max_file_size_mb", 0)
    small_vid = create_sample_video(tmp_path / "over_limit.mp4", duration=2.0)
    assert small_vid.stat().st_size > 5000
    with small_vid.open("rb") as fh:
        over_resp = client.post(
            "/api/videos/upload",
            files={"file": ("over_limit.mp4", fh, "video/mp4")},
            headers={"X-CSRF-Token": csrf},
        )
    assert over_resp.status_code == 413


def test_security_csrf_ownership_and_path_traversal(isolated_env):
    client = isolated_env["client"]
    tmp_path: Path = isolated_env["tmp_path"]

    # User A uploads video
    _, csrf_a = register_and_login(client, "usera@example.com", "user_a")
    vid_path = create_sample_video(tmp_path / "a.mp4", duration=2.0)

    # Missing CSRF rejected
    with vid_path.open("rb") as fh:
        no_csrf = client.post("/api/videos/upload", files={"file": ("a.mp4", fh, "video/mp4")})
    assert no_csrf.status_code == 403

    with vid_path.open("rb") as fh:
        up = client.post(
            "/api/videos/upload",
            files={"file": ("a.mp4", fh, "video/mp4")},
            headers={"X-CSRF-Token": csrf_a},
        )
    assert up.status_code == 201
    video_id = up.json()["video"]["id"]

    # Logout A, login User B
    client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_a})
    _, csrf_b = register_and_login(client, "userb@example.com", "user_b")

    # Unauthorized video access blocked
    assert client.get(f"/api/videos/{video_id}").status_code == 403
    assert client.get(f"/api/videos/{video_id}/stream").status_code == 403
    assert client.delete(f"/api/videos/{video_id}", headers={"X-CSRF-Token": csrf_b}).status_code == 403

    # Path traversal safety
    from app.security import safe_join
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        safe_join(settings.upload_dir, "../secret.txt")
    with pytest.raises(HTTPException):
        safe_join(settings.upload_dir, "..\\secret.txt")
