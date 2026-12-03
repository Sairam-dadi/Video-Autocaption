from __future__ import annotations

import time
from pathlib import Path
import app.transcription as transcription_mod
from app.transliteration import transliterate_telugu_to_roman
from tests.conftest import create_sample_video, register_and_login


def test_telugu_to_roman_transliteration():
    res1 = transliterate_telugu_to_roman("నేను కాలేజీకి వెళ్తున్నాను")
    assert res1.transliteration_applied is True
    assert "nenu" in res1.romanized_text.lower()
    assert "velthunnanu" in res1.romanized_text.lower()

    res2 = transliterate_telugu_to_roman("నమస్కారం welcome to my channel")
    assert res2.transliteration_applied is True
    assert "namaskaram" in res2.romanized_text.lower()
    assert "welcome to my channel" in res2.romanized_text.lower()

    res3 = transliterate_telugu_to_roman("Welcome to my channel.")
    assert res3.transliteration_applied is False
    assert res3.romanized_text == "Welcome to my channel."


def _wait_for_job(client, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(f"/api/jobs/{job_id}").json()
        job = data["job"]
        if job["status"] in {"completed", "failed"}:
            return data
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for background job")


def test_transcription_deduction_idempotency_and_refund_on_failure(isolated_env, monkeypatch):
    client = isolated_env["client"]
    tmp_path: Path = isolated_env["tmp_path"]
    _, csrf = register_and_login(client, "asr@example.com", "asr_user")

    vid_path = create_sample_video(tmp_path / "speech.mp4", duration=3.0)
    with vid_path.open("rb") as fh:
        up = client.post(
            "/api/videos/upload",
            files={"file": ("speech.mp4", fh, "video/mp4")},
            headers={"X-CSRF-Token": csrf},
        )
    video_id = up.json()["video"]["id"]

    # 1. Mock Telugu ASR output to test Telugu -> Romanized separation & word timestamps
    def fake_telugu_asr(audio_path, model_name, language, romanize_telugu, words_per_line, progress_cb=None):
        words = [
            {"word": "నేను", "start": 0.1, "end": 0.6},
            {"word": "వెళ్తున్నాను", "start": 0.7, "end": 1.4},
            {"word": "ఇంటికి", "start": 1.5, "end": 2.2},
        ]
        lines, raw_full, roman_full, applied = transcription_mod.segment_words_into_captions(
            words, words_per_line=words_per_line, romanize_telugu=romanize_telugu
        )
        return {
            "detected_language": "te",
            "raw_text": raw_full,
            "romanized_text": roman_full,
            "transliteration_applied": applied,
            "lines": lines,
            "engine_info": {"engine": "faster-whisper", "model": model_name, "device": "cpu"},
        }

    monkeypatch.setattr(transcription_mod, "ASR_BACKEND_CALLABLE", fake_telugu_asr)

    idem = "req-key-001"
    gen1 = client.post(
        f"/api/videos/{video_id}/generate",
        json={"model_name": "base", "language": "te", "romanize_telugu": True, "words_per_line": 4, "idempotency_key": idem},
        headers={"X-CSRF-Token": csrf},
    )
    assert gen1.status_code == 200
    assert gen1.json()["balance"] == 44  # 50 - 6

    # Retry with same idempotency key does NOT double deduct
    gen_retry = client.post(
        f"/api/videos/{video_id}/generate",
        json={"model_name": "base", "language": "te", "romanize_telugu": True, "words_per_line": 4, "idempotency_key": idem},
        headers={"X-CSRF-Token": csrf},
    )
    assert gen_retry.status_code == 200
    assert gen_retry.json()["balance"] == 44

    done = _wait_for_job(client, gen1.json()["job"]["id"])
    assert done["job"]["status"] == "completed"

    vid_detail = client.get(f"/api/videos/{video_id}").json()
    assert vid_detail["transcription"]["detected_language"] == "te"
    assert vid_detail["transcription"]["transliteration_applied"] is True
    assert "నేను" in vid_detail["transcription"]["raw_text"]
    assert "nenu" in vid_detail["transcription"]["romanized_text"].lower()
    assert len(vid_detail["captions"]) == 1
    assert len(vid_detail["captions"][0]["words"]) == 3

    # 2. Failed generation automatically refunds credits
    def fake_failing_asr(*args, **kwargs):
        raise RuntimeError("Simulated ASR engine crash")

    monkeypatch.setattr(transcription_mod, "ASR_BACKEND_CALLABLE", fake_failing_asr)
    gen_fail = client.post(
        f"/api/videos/{video_id}/generate",
        json={"model_name": "base", "language": "en", "idempotency_key": "req-fail-002"},
        headers={"X-CSRF-Token": csrf},
    )
    assert gen_fail.status_code == 200
    assert gen_fail.json()["balance"] == 38
    fail_done = _wait_for_job(client, gen_fail.json()["job"]["id"])
    assert fail_done["job"]["status"] == "failed"
    assert fail_done["balance"] == 44  # Automatically refunded!


def test_caption_editor_operations_templates_and_fonts(isolated_env):
    client = isolated_env["client"]
    tmp_path: Path = isolated_env["tmp_path"]
    _, csrf = register_and_login(client, "editor@example.com", "editor1")

    # Templates (20 across 7 categories) & dynamic fonts
    tpl_res = client.get("/api/templates").json()
    assert len(tpl_res["templates"]) == 20
    assert len(tpl_res["categories"]) == 7

    fonts_res = client.get("/api/fonts").json()
    assert len(fonts_res["fonts"]) >= 15

    vid_path = create_sample_video(tmp_path / "edit.mp4", duration=4.0)
    with vid_path.open("rb") as fh:
        video_id = client.post(
            "/api/videos/upload",
            files={"file": ("edit.mp4", fh, "video/mp4")},
            headers={"X-CSRF-Token": csrf},
        ).json()["video"]["id"]

    # Save captions
    save = client.put(
        f"/api/videos/{video_id}/captions",
        json={
            "captions": [
                {"start_time": 0.2, "end_time": 1.8, "text": "Hello world from studio"},
                {"start_time": 2.0, "end_time": 3.5, "text": "Testing captions here"},
            ]
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert save.status_code == 200
    caps = save.json()["captions"]
    assert len(caps) == 2

    # Split first caption
    split_res = client.post(
        f"/api/videos/{video_id}/captions/{caps[0]['id']}/split",
        json={"split_word_index": 2},
        headers={"X-CSRF-Token": csrf},
    )
    assert split_res.status_code == 200
    assert len(split_res.json()["captions"]) == 3

    # Search and replace
    sr_res = client.post(
        f"/api/videos/{video_id}/captions/search-replace",
        json={"find_text": "studio", "replace_text": "workspace", "case_sensitive": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert sr_res.status_code == 200
    assert sr_res.json()["replacements"] == 1
    assert "workspace" in sr_res.json()["captions"][1]["text"]

    # Merge two lines
    cur_caps = sr_res.json()["captions"]
    merge_res = client.post(
        f"/api/videos/{video_id}/captions/merge",
        json={"caption_ids": [cur_caps[0]["id"], cur_caps[1]["id"]]},
        headers={"X-CSRF-Token": csrf},
    )
    assert merge_res.status_code == 200
    assert len(merge_res.json()["captions"]) == 2
