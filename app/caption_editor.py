from __future__ import annotations

import json
import uuid
from typing import Any
from fastapi import HTTPException

from app.database import Database, db as default_db, utc_now_iso
from app.models import CaptionLinePayload, CaptionStylePayload, VideoSettingsPayload


def _reconcile_words_for_line(
    text: str,
    raw_text: str,
    start_time: float,
    end_time: float,
    existing_words: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    tokens = [t for t in text.strip().split() if t]
    if not tokens:
        return []
    start = max(0.0, float(start_time))
    end = max(start + 0.1, float(end_time))

    if existing_words and len(existing_words) == len(tokens):
        reconciled = []
        for idx, tok in enumerate(tokens):
            ew = existing_words[idx]
            w_start = max(start, float(ew.get("start", start)))
            w_end = min(end, max(w_start + 0.04, float(ew.get("end", end))))
            reconciled.append(
                {
                    "word": tok,
                    "raw_word": str(ew.get("raw_word") or tok),
                    "start": round(w_start, 3),
                    "end": round(w_end, 3),
                }
            )
        return reconciled

    # Proportionally distribute timestamps across characters if word count changed
    total_chars = sum(len(t) for t in tokens) or len(tokens)
    span = end - start
    cursor = start
    reconciled = []
    raw_tokens = raw_text.strip().split() if raw_text else []
    for idx, tok in enumerate(tokens):
        share = (len(tok) / total_chars) * span
        w_end = end if idx == len(tokens) - 1 else min(end, cursor + share)
        reconciled.append(
            {
                "word": tok,
                "raw_word": raw_tokens[idx] if idx < len(raw_tokens) else tok,
                "start": round(cursor, 3),
                "end": round(max(cursor + 0.04, w_end), 3),
            }
        )
        cursor = w_end
    return reconciled


def get_captions(video_id: str, database: Database = default_db) -> list[dict[str, Any]]:
    with database.readonly() as conn:
        rows = conn.execute(
            """
            SELECT id, video_id, transcription_id, line_index, start_time, end_time,
                   text, raw_text, words_json, updated_at
            FROM captions
            WHERE video_id = ?
            ORDER BY line_index ASC, start_time ASC
            """,
            (video_id,),
        ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["words"] = json.loads(item.pop("words_json") or "[]")
        result.append(item)
    return result


def save_captions(
    video_id: str,
    captions: list[CaptionLinePayload],
    database: Database = default_db,
) -> list[dict[str, Any]]:
    now = utc_now_iso()
    cleaned_rows: list[dict[str, Any]] = []

    sorted_caps = sorted(captions, key=lambda c: (c.start_time, c.end_time))
    for idx, cap in enumerate(sorted_caps):
        start = round(max(0.0, float(cap.start_time)), 3)
        end = round(max(start + 0.1, float(cap.end_time)), 3)
        existing_words = [w.model_dump() for w in cap.words]
        words = _reconcile_words_for_line(
            cap.text, cap.raw_text, start, end, existing_words
        )
        cleaned_rows.append(
            {
                "id": cap.id or uuid.uuid4().hex,
                "line_index": idx,
                "start_time": start,
                "end_time": end,
                "text": cap.text.strip(),
                "raw_text": cap.raw_text.strip(),
                "words": words,
            }
        )

    with database.transaction() as conn:
        conn.execute("DELETE FROM captions WHERE video_id = ?", (video_id,))
        for row in cleaned_rows:
            conn.execute(
                """
                INSERT INTO captions (
                    id, video_id, line_index, start_time, end_time,
                    text, raw_text, words_json, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    video_id,
                    row["line_index"],
                    row["start_time"],
                    row["end_time"],
                    row["text"],
                    row["raw_text"],
                    json.dumps(row["words"]),
                    now,
                ),
            )
    return get_captions(video_id, database)


def split_caption(
    video_id: str,
    caption_id: str,
    split_word_index: int | None = None,
    split_time: float | None = None,
    database: Database = default_db,
) -> list[dict[str, Any]]:
    captions = get_captions(video_id, database)
    target_idx = next((i for i, c in enumerate(captions) if c["id"] == caption_id), None)
    if target_idx is None:
        raise HTTPException(status_code=404, detail="Caption line not found.")
    line = captions[target_idx]
    words = line.get("words") or []
    if len(words) < 2:
        tokens = line["text"].split()
        if len(tokens) < 2:
            raise HTTPException(
                status_code=400, detail="Need at least two words to split a caption line."
            )
        words = _reconcile_words_for_line(
            line["text"], line.get("raw_text", ""), line["start_time"], line["end_time"], []
        )

    idx = split_word_index if split_word_index is not None else len(words) // 2
    idx = max(1, min(len(words) - 1, idx))
    left_words = words[:idx]
    right_words = words[idx:]
    mid_time = (
        split_time
        if split_time is not None and line["start_time"] < split_time < line["end_time"]
        else right_words[0]["start"]
    )
    mid_time = round(max(line["start_time"] + 0.05, min(line["end_time"] - 0.05, mid_time)), 3)

    left_line = CaptionLinePayload(
        id=line["id"],
        start_time=line["start_time"],
        end_time=mid_time,
        text=" ".join(w["word"] for w in left_words),
        raw_text=" ".join(w.get("raw_word", w["word"]) for w in left_words),
        words=left_words,
    )
    right_line = CaptionLinePayload(
        id=uuid.uuid4().hex,
        start_time=mid_time,
        end_time=line["end_time"],
        text=" ".join(w["word"] for w in right_words),
        raw_text=" ".join(w.get("raw_word", w["word"]) for w in right_words),
        words=right_words,
    )

    new_payloads = []
    for i, c in enumerate(captions):
        if i == target_idx:
            new_payloads.extend([left_line, right_line])
        else:
            new_payloads.append(
                CaptionLinePayload(
                    id=c["id"],
                    start_time=c["start_time"],
                    end_time=c["end_time"],
                    text=c["text"],
                    raw_text=c.get("raw_text", ""),
                    words=c.get("words", []),
                )
            )
    return save_captions(video_id, new_payloads, database)


def merge_captions(
    video_id: str,
    caption_ids: list[str],
    database: Database = default_db,
) -> list[dict[str, Any]]:
    captions = get_captions(video_id, database)
    selected = [c for c in captions if c["id"] in set(caption_ids)]
    if len(selected) < 2:
        raise HTTPException(
            status_code=400, detail="Select at least two caption lines to merge."
        )
    selected.sort(key=lambda c: (c["line_index"], c["start_time"]))
    merged_words = []
    for c in selected:
        merged_words.extend(c.get("words") or [])
    merged_line = CaptionLinePayload(
        id=selected[0]["id"],
        start_time=min(c["start_time"] for c in selected),
        end_time=max(c["end_time"] for c in selected),
        text=" ".join(c["text"].strip() for c in selected if c["text"].strip()),
        raw_text=" ".join(c.get("raw_text", "").strip() for c in selected if c.get("raw_text", "").strip()),
        words=merged_words,
    )

    id_set = set(caption_ids)
    inserted = False
    new_payloads: list[CaptionLinePayload] = []
    for c in captions:
        if c["id"] in id_set:
            if not inserted:
                new_payloads.append(merged_line)
                inserted = True
            continue
        new_payloads.append(
            CaptionLinePayload(
                id=c["id"],
                start_time=c["start_time"],
                end_time=c["end_time"],
                text=c["text"],
                raw_text=c.get("raw_text", ""),
                words=c.get("words", []),
            )
        )
    return save_captions(video_id, new_payloads, database)


def search_and_replace_captions(
    video_id: str,
    find_text: str,
    replace_text: str,
    case_sensitive: bool = False,
    database: Database = default_db,
) -> tuple[list[dict[str, Any]], int]:
    import re

    captions = get_captions(video_id, database)
    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = re.compile(re.escape(find_text), flags)
    replacements = 0
    payloads: list[CaptionLinePayload] = []
    for c in captions:
        new_text, count = pattern.subn(replace_text, c["text"])
        replacements += count
        payloads.append(
            CaptionLinePayload(
                id=c["id"],
                start_time=c["start_time"],
                end_time=c["end_time"],
                text=new_text,
                raw_text=c.get("raw_text", ""),
                words=c.get("words", []),
            )
        )
    saved = save_captions(video_id, payloads, database)
    return saved, replacements


def update_video_style(
    video_id: str,
    style: CaptionStylePayload,
    database: Database = default_db,
) -> dict[str, Any]:
    data = style.model_dump()
    with database.transaction() as conn:
        conn.execute(
            "UPDATE videos SET style_json = ? WHERE id = ?",
            (json.dumps(data), video_id),
        )
    return data


def update_video_settings(
    video_id: str,
    settings_payload: VideoSettingsPayload,
    database: Database = default_db,
) -> dict[str, Any]:
    data = settings_payload.model_dump()
    with database.transaction() as conn:
        conn.execute(
            "UPDATE videos SET settings_json = ? WHERE id = ?",
            (json.dumps(data), video_id),
        )
    return data
