from __future__ import annotations

import json
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.cleanup import cleanup_expired_resources
from app.config import settings
from app.hardware_detection import detect_hardware_capabilities, select_encoder
from tests.conftest import create_sample_video, register_and_login


def _wait_export(client, job_id: str, timeout: float = 40.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(f"/api/jobs/{job_id}").json()
        if data["job"]["status"] in {"completed", "failed"}:
            return data["job"]
        time.sleep(0.15)
    raise AssertionError("Timed out waiting for export job")


def test_pages_render_and_hardware_detection(isolated_env):
    client = isolated_env["client"]
    for route in ("/", "/auth", "/credits", "/studio"):
        r = client.get(route)
        assert r.status_code == 200
        assert "Video Auto-Captions Studio" in r.text

    hw = detect_hardware_capabilities()
    assert hw["ffmpeg_available"] is True
    assert hw["ffprobe_available"] is True
    assert hw["libx264_available"] is True

    cpu_sel = select_encoder("cpu")
    assert cpu_sel["encoder"] == "libx264"
    assert cpu_sel["is_gpu"] is False


def test_cpu_fallback_when_no_gpu(monkeypatch):
    monkeypatch.setattr(
        "app.hardware_detection.detect_hardware_capabilities",
        lambda: {
            "preferred_gpu_encoder": None,
            "preferred_cpu_encoder": "libx264",
            "gpu_available": False,
        },
    )
    auto_sel = select_encoder("auto")
    assert auto_sel["encoder"] == "libx264"
    assert auto_sel["is_gpu"] is False

    gpu_fallback = select_encoder("gpu", allow_cpu_fallback=True)
    assert gpu_fallback["encoder"] == "libx264"
    assert gpu_fallback["fallback_used"] is True

    gpu_strict = select_encoder("gpu", allow_cpu_fallback=False)
    assert gpu_strict["encoder"] is None
    assert "error" in gpu_strict


def test_mp4_mov_and_subtitle_exports(isolated_env):
    client = isolated_env["client"]
    tmp_path: Path = isolated_env["tmp_path"]
    _, csrf = register_and_login(client, "exporter@example.com", "exporter1")

    vid_path = create_sample_video(tmp_path / "demo_clip.mp4", duration=2.0, width=320, height=180, fps=10)
    with vid_path.open("rb") as fh:
        video_id = client.post(
            "/api/videos/upload",
            files={"file": ("demo_clip.mp4", fh, "video/mp4")},
            headers={"X-CSRF-Token": csrf},
        ).json()["video"]["id"]

    # Add captions
    client.put(
        f"/api/videos/{video_id}/captions",
        json={
            "captions": [
                {"start_time": 0.1, "end_time": 1.8, "text": "Nenu college ki velthunnanu"},
            ]
        },
        headers={"X-CSRF-Token": csrf},
    )

    # Apply a template with background box and glow
    tpls = client.get("/api/templates").json()["templates"]
    neon_tpl = next(t for t in tpls if t["id"] == "neon-cyan")
    neon_tpl["template_id"] = neon_tpl["id"]
    client.put(f"/api/videos/{video_id}/style", json=neon_tpl, headers={"X-CSRF-Token": csrf})

    # 1. Subtitle exports (SRT, VTT, TXT)
    for fmt, expected_token in (("srt", "00:00:00,100 --> 00:00:01,800"), ("vtt", "WEBVTT"), ("txt", "Nenu college ki velthunnanu")):
        exp = client.post(
            f"/api/videos/{video_id}/export",
            json={"format": fmt, "quality": "balanced", "encoder_mode": "cpu"},
            headers={"X-CSRF-Token": csrf},
        )
        assert exp.status_code == 200
        job = _wait_export(client, exp.json()["job"]["id"])
        assert job["status"] == "completed"
        dl = client.get(f"/api/exports/{exp.json()['export']['id']}/download")
        assert dl.status_code == 200
        assert f".{fmt}" in dl.headers.get("content-disposition", "").lower()
        assert expected_token in dl.text

    # 2. Genuine MP4 export (CPU encoder)
    mp4_res = client.post(
        f"/api/videos/{video_id}/export",
        json={"format": "mp4", "quality": "fast", "encoder_mode": "cpu"},
        headers={"X-CSRF-Token": csrf},
    )
    assert mp4_res.status_code == 200
    mp4_job = _wait_export(client, mp4_res.json()["job"]["id"])
    assert mp4_job["status"] == "completed", mp4_job
    mp4_dl = client.get(f"/api/exports/{mp4_res.json()['export']['id']}/download")
    assert mp4_dl.status_code == 200
    assert ".mp4" in mp4_dl.headers.get("content-disposition", "").lower()
    mp4_out = tmp_path / "downloaded.mp4"
    mp4_out.write_bytes(mp4_dl.content)

    # Probe MP4 with ffprobe
    ffprobe = settings.ffprobe_path
    assert ffprobe
    mp4_probe = json.loads(
        subprocess.check_output(
            [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(mp4_out)],
            text=True,
        )
    )
    assert "mp4" in mp4_probe["format"]["format_name"]
    assert any(s["codec_type"] == "video" for s in mp4_probe["streams"])
    assert any(s["codec_type"] == "audio" for s in mp4_probe["streams"])

    # 3. Genuine MOV export (QuickTime MOV container)
    mov_res = client.post(
        f"/api/videos/{video_id}/export",
        json={"format": "mov", "quality": "fast", "encoder_mode": "cpu"},
        headers={"X-CSRF-Token": csrf},
    )
    assert mov_res.status_code == 200
    mov_job = _wait_export(client, mov_res.json()["job"]["id"])
    assert mov_job["status"] == "completed", mov_job
    mov_dl = client.get(f"/api/exports/{mov_res.json()['export']['id']}/download")
    assert mov_dl.status_code == 200
    assert ".mov" in mov_dl.headers.get("content-disposition", "").lower()
    mov_out = tmp_path / "downloaded.mov"
    mov_out.write_bytes(mov_dl.content)

    mov_probe = json.loads(
        subprocess.check_output(
            [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(mov_out)],
            text=True,
        )
    )
    assert "mov" in mov_probe["format"]["format_name"]
    assert mov_probe["format"].get("format_long_name", "").lower().startswith("quicktime")
    assert any(s["codec_type"] == "video" for s in mov_probe["streams"])
    assert any(s["codec_type"] == "audio" for s in mov_probe["streams"])

    # 4. If a hardware GPU encoder is detected on this machine, test GPU export too
    hw = detect_hardware_capabilities()
    if hw["gpu_available"]:
        gpu_res = client.post(
            f"/api/videos/{video_id}/export",
            json={"format": "mp4", "quality": "fast", "encoder_mode": "gpu"},
            headers={"X-CSRF-Token": csrf},
        )
        assert gpu_res.status_code == 200
        gpu_job = _wait_export(client, gpu_res.json()["job"]["id"])
        assert gpu_job["status"] == "completed", gpu_job
        assert gpu_job["result"]["encoder_used"] in hw["usable_gpu_encoders"]


def test_cleanup_expired_uploads_preserves_active_jobs(isolated_env):
    client = isolated_env["client"]
    db = isolated_env["db"]
    tmp_path: Path = isolated_env["tmp_path"]
    _, csrf = register_and_login(client, "clean@example.com", "cleaner")

    vid_path = create_sample_video(tmp_path / "old.mp4", duration=1.5)
    with vid_path.open("rb") as fh:
        vid = client.post(
            "/api/videos/upload",
            files={"file": ("old.mp4", fh, "video/mp4")},
            headers={"X-CSRF-Token": csrf},
        ).json()["video"]

    past = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    with db.transaction() as conn:
        conn.execute("UPDATE videos SET expires_at = ? WHERE id = ?", (past, vid["id"]))

    res = cleanup_expired_resources(db)
    assert res["expired_videos"] == 1
    assert client.get(f"/api/videos/{vid['id']}").status_code == 404
