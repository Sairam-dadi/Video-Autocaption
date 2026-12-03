from __future__ import annotations

import gc
import json
import logging
import os
import re
import subprocess
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from typing import Any, Callable

import numpy as np
from fastapi import HTTPException

from app.config import settings
from app.credits import calculate_credits_for_duration, charge_credits, refund_credits
from app.database import Database, db as default_db, utc_now_iso
from app.security import safe_join
from app.transliteration import contains_telugu_script, transliterate_telugu_to_roman

logger = logging.getLogger("studio.asr")

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="asr-worker")
_model_cache: dict[tuple[str, str, str, int], Any] = {}
_model_cache_lock = Lock()


def _is_low_memory_mode() -> bool:
    flag = os.environ.get("WHISPER_LOW_MEMORY", "").strip().lower()
    if flag in {"1", "true", "yes"}:
        return True
    if flag in {"0", "false", "no"}:
        return False
    try:
        import psutil  # type: ignore

        return psutil.virtual_memory().total <= 1_600_000_000
    except Exception:
        return False


def _resolve_cpu_threads() -> int:
    raw = os.environ.get("WHISPER_CPU_THREADS", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return 1 if _is_low_memory_mode() else min(4, os.cpu_count() or 2)


def _resolve_device_and_compute() -> tuple[str, str]:
    device = settings.whisper_device
    compute_type = settings.whisper_compute_type
    if device == "auto":
        try:
            import ctranslate2  # type: ignore

            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:
            device = "cpu"
    if compute_type == "auto":
        compute_type = "float16" if device == "cuda" else "int8"
    return device, compute_type


def _get_whisper_model(model_name: str, language: str) -> tuple[Any, str, str, str]:
    target_model = model_name or settings.default_whisper_model
    if language == "te" and settings.telugu_specialist_model:
        target_model = settings.telugu_specialist_model

    device, compute_type = _resolve_device_and_compute()
    cpu_threads = _resolve_cpu_threads() if device == "cpu" else 0
    cache_key = (target_model, device, compute_type, cpu_threads)
    with _model_cache_lock:
        if cache_key in _model_cache:
            return _model_cache[cache_key], target_model, device, compute_type
        from faster_whisper import WhisperModel  # type: ignore

        try:
            model = WhisperModel(
                target_model,
                device=device,
                compute_type=compute_type,
                cpu_threads=cpu_threads,
            )
        except Exception:
            if device == "cuda":
                device = "cpu"
                compute_type = "int8"
                cpu_threads = _resolve_cpu_threads()
                model = WhisperModel(
                    target_model,
                    device=device,
                    compute_type=compute_type,
                    cpu_threads=cpu_threads,
                )
            else:
                raise
        if not _is_low_memory_mode():
            _model_cache[(target_model, device, compute_type, cpu_threads)] = model
        return model, target_model, device, compute_type


def extract_audio_wav(video_path: Path, wav_path: Path) -> None:
    ffmpeg_exe = settings.ffmpeg_path
    if not ffmpeg_exe:
        raise RuntimeError("FFmpeg is not available for audio extraction.")
    cmd = [
        ffmpeg_exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(wav_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, shell=False)
    if proc.returncode != 0 or not wav_path.exists() or wav_path.stat().st_size < 100:
        err = (proc.stderr or "").strip()
        raise RuntimeError(
            f"Could not extract audio from video. {err or 'Ensure the video has an audio track.'}"
        )


def segment_words_into_captions(
    words: list[dict[str, Any]],
    words_per_line: int = 4,
    romanize_telugu: bool = True,
    max_pause_gap: float = 0.75,
) -> tuple[list[dict[str, Any]], str, str, bool]:
    """
    Group word-level tokens into synchronized caption lines and separate raw vs Romanized text.
    Returns (lines, raw_full_text, romanized_full_text, transliteration_applied).
    """
    if not words:
        return [], "", "", False

    processed_words: list[dict[str, Any]] = []
    any_translit = False

    for w in words:
        raw_token = str(w.get("word", "")).strip()
        if not raw_token:
            continue
        start = max(0.0, float(w.get("start", 0.0)))
        end = max(start + 0.05, float(w.get("end", start + 0.2)))
        if romanize_telugu and contains_telugu_script(raw_token):
            tr = transliterate_telugu_to_roman(raw_token)
            disp_token = tr.romanized_text or raw_token
            any_translit = any_translit or tr.transliteration_applied
        else:
            disp_token = raw_token
        processed_words.append(
            {
                "word": disp_token,
                "raw_word": raw_token,
                "start": round(start, 3),
                "end": round(end, 3),
            }
        )

    if not processed_words:
        return [], "", "", False

    lines: list[dict[str, Any]] = []
    bucket: list[dict[str, Any]] = []
    limit = max(1, min(12, int(words_per_line)))

    for idx, w in enumerate(processed_words):
        if bucket:
            prev_end = bucket[-1]["end"]
            gap = w["start"] - prev_end
            ends_sentence = bool(re.search(r"[.!?।]$", bucket[-1]["word"]))
            if len(bucket) >= limit or gap > max_pause_gap or ends_sentence:
                lines.append(_build_line(bucket))
                bucket = []
        bucket.append(w)
        if idx == len(processed_words) - 1 and bucket:
            lines.append(_build_line(bucket))

    raw_full = " ".join(w["raw_word"] for w in processed_words)
    roman_full = " ".join(w["word"] for w in processed_words)
    return lines, raw_full, roman_full, any_translit


def _build_line(bucket: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex,
        "start_time": round(bucket[0]["start"], 3),
        "end_time": round(max(bucket[-1]["end"], bucket[0]["start"] + 0.15), 3),
        "text": " ".join(w["word"] for w in bucket).strip(),
        "raw_text": " ".join(w["raw_word"] for w in bucket).strip(),
        "words": bucket,
    }


def _load_pcm16_wav_float32(audio_path: Path) -> np.ndarray:
    """Read 16kHz mono PCM16 WAV into float32 numpy array (bypasses PyAV version mismatches)."""
    with wave.open(str(audio_path), "rb") as wf:
        channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    if sample_rate != 16000 and len(pcm) > 0:
        # Linear resample to 16kHz if needed
        target_len = int(round(len(pcm) * 16000.0 / sample_rate))
        if target_len > 0:
            pcm = np.interp(
                np.linspace(0, len(pcm) - 1, target_len),
                np.arange(len(pcm)),
                pcm,
            ).astype(np.float32)
    return pcm


def transcribe_audio_with_whisper(
    audio_path: Path,
    model_name: str,
    language: str,
    romanize_telugu: bool,
    words_per_line: int,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    low_mem = _is_low_memory_mode()
    if progress_cb:
        progress_cb("loading_model", 35.0)
    model, resolved_model, device, compute_type = _get_whisper_model(model_name, language)

    if progress_cb:
        progress_cb("transcribing", 60.0)

    audio_input: str | np.ndarray
    audio_duration_s = 1.0
    if audio_path.suffix.lower() == ".wav":
        audio_input = _load_pcm16_wav_float32(audio_path)
        audio_duration_s = max(1.0, len(audio_input) / 16000.0)
    else:
        audio_input = str(audio_path)

    lang_arg = None if language == "auto" else language
    transcribe_kwargs: dict[str, Any] = {
        "language": lang_arg,
        "word_timestamps": True,
        "beam_size": 1 if (low_mem or device == "cpu") else 5,
        "best_of": 1 if (low_mem or device == "cpu") else 5,
        "temperature": 0.0 if (low_mem or device == "cpu") else [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        "condition_on_previous_text": False if low_mem else True,
        "vad_filter": not low_mem,
    }
    if not low_mem:
        transcribe_kwargs["vad_parameters"] = {"min_silence_duration_ms": 300}

    segments_gen, info = model.transcribe(audio_input, **transcribe_kwargs)

    detected_lang = str(getattr(info, "language", "") or (language if language != "auto" else "en"))
    collected_words: list[dict[str, Any]] = []
    segment_texts: list[str] = []

    for seg in segments_gen:
        seg_text = (getattr(seg, "text", "") or "").strip()
        if seg_text:
            segment_texts.append(seg_text)
        seg_words = getattr(seg, "words", None) or []
        if seg_words:
            for sw in seg_words:
                token = (getattr(sw, "word", "") or "").strip()
                if not token:
                    continue
                collected_words.append(
                    {
                        "word": token,
                        "start": float(getattr(sw, "start", seg.start)),
                        "end": float(getattr(sw, "end", seg.end)),
                    }
                )
        elif seg_text:
            # Synthesize proportional word timestamps if segment lacked word-level details
            tokens = seg_text.split()
            span = max(0.2, float(seg.end) - float(seg.start))
            step = span / max(1, len(tokens))
            for i, tok in enumerate(tokens):
                collected_words.append(
                    {
                        "word": tok,
                        "start": float(seg.start) + i * step,
                        "end": float(seg.start) + (i + 1) * step,
                    }
                )
        if progress_cb:
            seg_pct = 60.0 + min(24.0, (float(getattr(seg, "end", 0.0)) / audio_duration_s) * 24.0)
            progress_cb("transcribing", round(seg_pct, 1))

    if low_mem:
        del model
        gc.collect()

    if progress_cb:
        progress_cb("transliterating", 85.0)

    lines, raw_full, roman_full, translit_applied = segment_words_into_captions(
        collected_words,
        words_per_line=words_per_line,
        romanize_telugu=romanize_telugu,
    )
    if not raw_full and segment_texts:
        raw_full = " ".join(segment_texts)
        if romanize_telugu and contains_telugu_script(raw_full):
            tr = transliterate_telugu_to_roman(raw_full)
            roman_full = tr.romanized_text
            translit_applied = tr.transliteration_applied
        else:
            roman_full = raw_full

    return {
        "detected_language": detected_lang,
        "raw_text": raw_full,
        "romanized_text": roman_full,
        "transliteration_applied": translit_applied,
        "lines": lines,
        "engine_info": {
            "engine": "faster-whisper",
            "model": resolved_model,
            "device": device,
            "compute_type": compute_type,
            "specialist_telugu_model": bool(
                language == "te" and settings.telugu_specialist_model
            ),
        },
    }


# Pluggable hook for testing or custom ASR backends
ASR_BACKEND_CALLABLE = transcribe_audio_with_whisper


def _update_job(
    job_id: str,
    status: str,
    stage: str,
    progress: float,
    error_message: str = "",
    result_data: dict[str, Any] | None = None,
    database: Database = default_db,
) -> None:
    now = utc_now_iso()
    with database.transaction() as conn:
        conn.execute(
            """
            UPDATE processing_jobs
            SET status = ?, stage = ?, progress = ?, error_message = ?,
                result_json = COALESCE(?, result_json), updated_at = ?
            WHERE id = ?
            """,
            (
                status,
                stage,
                progress,
                error_message,
                json.dumps(result_data) if result_data is not None else None,
                now,
                job_id,
            ),
        )


def start_transcription_job(
    user_id: int,
    video: dict[str, Any],
    model_name: str,
    language: str,
    romanize_telugu: bool,
    words_per_line: int,
    idempotency_key: str | None = None,
    database: Database = default_db,
    run_async: bool = True,
) -> dict[str, Any]:
    if not video.get("has_audio", True):
        raise HTTPException(
            status_code=400,
            detail="This video does not contain an audio track to transcribe.",
        )

    idem_key = (idempotency_key or "").strip() or uuid.uuid4().hex
    credit_cost = calculate_credits_for_duration(float(video["duration"]))

    # Check if an identical idempotency key already created a job for this user
    with database.readonly() as conn:
        existing_job = conn.execute(
            """
            SELECT * FROM processing_jobs
            WHERE user_id = ? AND job_type = 'transcription' AND idempotency_key = ?
            """,
            (user_id, idem_key),
        ).fetchone()
    if existing_job:
        job_dict = dict(existing_job)
        job_dict["result"] = json.loads(job_dict.get("result_json") or "{}")
        return job_dict

    job_id = uuid.uuid4().hex
    transcription_id = uuid.uuid4().hex
    now = utc_now_iso()

    # Deduct credits once atomically using job_id as reference_id (or idempotency key)
    charge_ref = f"gen_{video['id']}_{idem_key}"
    new_balance, _ = charge_credits(
        user_id=user_id,
        amount=credit_cost,
        tx_type="generate_charge",
        description=f"Caption generation ({video['original_name']}, {video['duration']:.1f}s)",
        reference_id=charge_ref,
        database=database,
    )

    try:
        with database.transaction() as conn:
            conn.execute(
                """
                INSERT INTO transcriptions (
                    id, video_id, user_id, model_name, requested_language,
                    romanize_telugu, status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'processing', ?, ?)
                """,
                (
                    transcription_id,
                    video["id"],
                    user_id,
                    model_name,
                    language,
                    1 if romanize_telugu else 0,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO processing_jobs (
                    id, user_id, video_id, job_type, idempotency_key,
                    status, stage, progress, credits_charged, credits_refunded,
                    result_json, created_at, updated_at
                )
                VALUES (?, ?, ?, 'transcription', ?, 'queued', 'queued', 5.0, ?, 0, ?, ?, ?)
                """,
                (
                    job_id,
                    user_id,
                    video["id"],
                    idem_key,
                    credit_cost,
                    json.dumps({"transcription_id": transcription_id, "balance": new_balance}),
                    now,
                    now,
                ),
            )
    except Exception:
        refund_credits(
            user_id=user_id,
            amount=credit_cost,
            description=f"Refund: failed to queue transcription ({video['original_name']})",
            reference_id=charge_ref,
            database=database,
        )
        raise

    def _run_job() -> None:
        wav_path = safe_join(settings.temp_dir, f"asr_{job_id}.wav")
        try:
            _update_job(job_id, "processing", "extracting_audio", 15.0, database=database)
            video_path = safe_join(settings.upload_dir, video["stored_filename"])
            extract_audio_wav(video_path, wav_path)

            def _progress(stage: str, pct: float) -> None:
                _update_job(job_id, "processing", stage, pct, database=database)

            result = ASR_BACKEND_CALLABLE(
                wav_path,
                model_name,
                language,
                romanize_telugu,
                words_per_line,
                _progress,
            )

            lines = result.get("lines", [])
            done_now = utc_now_iso()
            with database.transaction() as conn:
                conn.execute(
                    """
                    UPDATE transcriptions
                    SET detected_language = ?, raw_text = ?, romanized_text = ?,
                        transliteration_applied = ?, engine_info_json = ?,
                        status = 'completed', updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        result.get("detected_language", ""),
                        result.get("raw_text", ""),
                        result.get("romanized_text", ""),
                        1 if result.get("transliteration_applied") else 0,
                        json.dumps(result.get("engine_info", {})),
                        done_now,
                        transcription_id,
                    ),
                )
                conn.execute("DELETE FROM captions WHERE video_id = ?", (video["id"],))
                for idx, line in enumerate(lines):
                    conn.execute(
                        """
                        INSERT INTO captions (
                            id, video_id, transcription_id, line_index,
                            start_time, end_time, text, raw_text, words_json, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            line.get("id") or uuid.uuid4().hex,
                            video["id"],
                            transcription_id,
                            idx,
                            float(line["start_time"]),
                            float(line["end_time"]),
                            line["text"],
                            line.get("raw_text", ""),
                            json.dumps(line.get("words", [])),
                            done_now,
                        ),
                    )
                conn.execute(
                    "UPDATE videos SET status = 'captioned' WHERE id = ?",
                    (video["id"],),
                )

            _update_job(
                job_id,
                "completed",
                "completed",
                100.0,
                result_data={
                    "transcription_id": transcription_id,
                    "detected_language": result.get("detected_language", ""),
                    "caption_count": len(lines),
                    "transliteration_applied": bool(result.get("transliteration_applied")),
                    "engine_info": result.get("engine_info", {}),
                },
                database=database,
            )
        except Exception as exc:
            err_msg = str(exc) or "Transcription failed."
            fail_now = utc_now_iso()
            refunded_bal, refunded_now = refund_credits(
                user_id=user_id,
                amount=credit_cost,
                description=f"Auto-refund: transcription failed ({video['original_name']})",
                reference_id=charge_ref,
                database=database,
            )
            with database.transaction() as conn:
                conn.execute(
                    """
                    UPDATE transcriptions
                    SET status = 'failed', error_message = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (err_msg, fail_now, transcription_id),
                )
                conn.execute(
                    """
                    UPDATE processing_jobs
                    SET status = 'failed', stage = 'failed', progress = 100.0,
                        credits_refunded = ?, error_message = ?,
                        result_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        credit_cost if refunded_now else 0,
                        err_msg,
                        json.dumps(
                            {
                                "transcription_id": transcription_id,
                                "refunded": refunded_now,
                                "balance": refunded_bal,
                            }
                        ),
                        fail_now,
                        job_id,
                    ),
                )
        finally:
            if wav_path.exists():
                wav_path.unlink(missing_ok=True)

    if run_async:
        _executor.submit(_run_job)
    else:
        _run_job()

    with database.readonly() as conn:
        job_row = conn.execute(
            "SELECT * FROM processing_jobs WHERE id = ?", (job_id,)
        ).fetchone()
    job_out = dict(job_row)
    job_out["result"] = json.loads(job_out.get("result_json") or "{}")
    job_out["balance"] = new_balance
    return job_out


def get_job_status(
    job_id: str, user_id: int, database: Database = default_db
) -> dict[str, Any]:
    with database.readonly() as conn:
        row = conn.execute(
            "SELECT * FROM processing_jobs WHERE id = ?", (job_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Processing job not found.")
    if int(row["user_id"]) != int(user_id):
        raise HTTPException(status_code=403, detail="Access denied for this job.")
    data = dict(row)
    data["result"] = json.loads(data.get("result_json") or "{}")
    return data


def get_latest_transcription(
    video_id: str, user_id: int, database: Database = default_db
) -> dict[str, Any] | None:
    with database.readonly() as conn:
        row = conn.execute(
            """
            SELECT * FROM transcriptions
            WHERE video_id = ? AND user_id = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (video_id, user_id),
        ).fetchone()
    if not row:
        return None
    data = dict(row)
    data["romanize_telugu"] = bool(data["romanize_telugu"])
    data["transliteration_applied"] = bool(data["transliteration_applied"])
    data["engine_info"] = json.loads(data.get("engine_info_json") or "{}")
    return data
