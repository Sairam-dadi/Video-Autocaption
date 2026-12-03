from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.config import settings


def _hex_to_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    cleaned = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(c * 2 for c in cleaned)
    if len(cleaned) != 6:
        return (255, 255, 255, alpha)
    try:
        r = int(cleaned[0:2], 16)
        g = int(cleaned[2:4], 16)
        b = int(cleaned[4:6], 16)
        return (r, g, b, max(0, min(255, alpha)))
    except ValueError:
        return (255, 255, 255, alpha)


def _load_font(font_path: Path | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if font_path and font_path.exists():
        try:
            return ImageFont.truetype(str(font_path), size=max(10, int(size)))
        except Exception:
            pass
    return ImageFont.load_default()


def _measure_word(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    letter_spacing: float,
    stroke_width: int,
) -> tuple[float, float]:
    if not text:
        return 0.0, float(getattr(font, "size", 24))
    if abs(letter_spacing) < 0.05:
        bbox = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
        w = max(1.0, float(bbox[2] - bbox[0]))
        h = max(1.0, float(bbox[3] - bbox[1]))
        return w, h
    total_w = 0.0
    max_h = 1.0
    for idx, ch in enumerate(text):
        bbox = draw.textbbox((0, 0), ch, font=font, stroke_width=stroke_width)
        cw = max(1.0, float(bbox[2] - bbox[0]))
        ch_h = max(1.0, float(bbox[3] - bbox[1]))
        total_w += cw + (letter_spacing if idx < len(text) - 1 else 0.0)
        max_h = max(max_h, ch_h)
    return total_w, max_h


def _draw_text_with_spacing(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    letter_spacing: float,
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int, int] = (0, 0, 0, 255),
) -> None:
    x, y = xy
    if abs(letter_spacing) < 0.05:
        draw.text(
            (x, y),
            text,
            font=font,
            fill=fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill if stroke_width > 0 else None,
        )
        return
    cursor_x = x
    for ch in text:
        draw.text(
            (cursor_x, y),
            ch,
            font=font,
            fill=fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill if stroke_width > 0 else None,
        )
        bbox = draw.textbbox((0, 0), ch, font=font, stroke_width=stroke_width)
        cw = max(1.0, float(bbox[2] - bbox[0]))
        cursor_x += cw + letter_spacing


def _wrap_caption_words(
    words_meta: list[dict[str, Any]],
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    words_per_line: int,
    max_line_width: float,
    letter_spacing: float,
    stroke_width: int,
    uppercase: bool,
) -> list[list[dict[str, Any]]]:
    space_w = max(6.0, float(getattr(font, "size", 24)) * 0.28)
    lines: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    cur_w = 0.0
    limit = max(1, int(words_per_line))

    for item in words_meta:
        disp = item["word"].upper() if uppercase else item["word"]
        ww, wh = _measure_word(draw, disp, font, letter_spacing, stroke_width)
        item_copy = dict(item)
        item_copy["disp"] = disp
        item_copy["w"] = ww
        item_copy["h"] = wh

        projected_w = cur_w + (space_w if cur else 0.0) + ww
        if cur and (len(cur) >= limit or projected_w > max_line_width):
            lines.append(cur)
            cur = [item_copy]
            cur_w = ww
        else:
            cur.append(item_copy)
            cur_w = projected_w
    if cur:
        lines.append(cur)
    return lines


def _find_active_caption_state(
    captions: list[dict[str, Any]], t: float
) -> tuple[dict[str, Any] | None, int, float]:
    for cap in captions:
        start = float(cap["start_time"])
        end = float(cap["end_time"])
        if start <= t <= end:
            words = cap.get("words") or []
            active_word_idx = -1
            for idx, w in enumerate(words):
                if float(w["start"]) <= t <= float(w["end"]):
                    active_word_idx = idx
                    break
            if active_word_idx == -1 and words:
                # Highlight the most recently started word if inside a tiny gap
                for idx, w in enumerate(words):
                    if float(w["start"]) <= t:
                        active_word_idx = idx
            elapsed = max(0.0, t - start)
            return cap, active_word_idx, elapsed
    return None, -1, 0.0


def render_caption_overlay_rgba(
    width: int,
    height: int,
    caption: dict[str, Any],
    active_word_idx: int,
    elapsed: float,
    style: dict[str, Any],
    font_path: Path | None,
) -> Image.Image:
    """Render a single transparent RGBA frame containing ONLY the styled caption."""
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    text_raw = str(caption.get("text", "")).strip()
    if not text_raw:
        return canvas

    scale_factor = height / 720.0
    base_font_px = max(14, int(round(float(style.get("font_size", 44)) * scale_factor)))
    font = _load_font(font_path, base_font_px)
    word_hl_mode = style.get("word_highlight", "color")
    pop_font = _load_font(font_path, int(round(base_font_px * 1.13))) if word_hl_mode == "pop" else font

    stroke_w = int(round(float(style.get("outline_width", 3)) * scale_factor))
    letter_spacing = float(style.get("letter_spacing", 0.5)) * scale_factor
    line_spacing = float(style.get("line_spacing", 1.15))
    uppercase = bool(style.get("uppercase", False))
    words_per_line = int(style.get("words_per_line", 4))
    max_width_pct = float(style.get("max_width_pct", 84))
    max_box_w = max(120.0, width * (max_width_pct / 100.0))

    raw_words = caption.get("words") or []
    if not raw_words:
        tokens = text_raw.split()
        raw_words = [{"word": tok, "start": caption["start_time"], "end": caption["end_time"]} for tok in tokens]
    indexed_words = [
        {"idx": i, "word": str(w.get("word", "")).strip()}
        for i, w in enumerate(raw_words)
        if str(w.get("word", "")).strip()
    ]
    if not indexed_words:
        return canvas

    dummy_draw = ImageDraw.Draw(canvas)
    wrapped_lines = _wrap_caption_words(
        indexed_words,
        dummy_draw,
        font,
        words_per_line,
        max_box_w,
        letter_spacing,
        stroke_w,
        uppercase,
    )

    space_w = max(6.0, base_font_px * 0.28)
    line_metrics: list[tuple[float, float, list[dict[str, Any]]]] = []
    block_w = 0.0
    block_h = 0.0
    line_gap = max(2.0, base_font_px * (line_spacing - 1.0))

    for li, line_words in enumerate(wrapped_lines):
        lw = 0.0
        lh = float(base_font_px)
        for wi, w in enumerate(line_words):
            is_active = w["idx"] == active_word_idx
            w_font = pop_font if (is_active and word_hl_mode == "pop") else font
            ww, wh = _measure_word(dummy_draw, w["disp"], w_font, letter_spacing, stroke_w)
            w["draw_w"] = ww
            w["draw_h"] = wh
            w["draw_font"] = w_font
            lw += ww + (space_w if wi < len(line_words) - 1 else 0.0)
            lh = max(lh, wh)
        block_w = max(block_w, lw)
        block_h += lh + (line_gap if li < len(wrapped_lines) - 1 else 0.0)
        line_metrics.append((lw, lh, line_words))

    pad_x = max(10, int(round(base_font_px * 0.45))) if style.get("background_box") else max(6, int(round(stroke_w + 6)))
    pad_y = max(8, int(round(base_font_px * 0.28))) if style.get("background_box") else max(6, int(round(stroke_w + 6)))
    box_w = int(math.ceil(block_w + pad_x * 2))
    box_h = int(math.ceil(block_h + pad_y * 2))

    # Animation progress
    anim = style.get("animation", "none")
    anim_dur = 0.18
    p = min(1.0, elapsed / anim_dur) if anim_dur > 0 else 1.0
    ease_out = 1.0 - (1.0 - p) ** 3

    alpha_mult = 1.0
    slide_offset_y = 0.0
    scale_anim = 1.0
    if anim == "fade":
        alpha_mult = ease_out
    elif anim == "pop":
        alpha_mult = min(1.0, p * 1.4)
        scale_anim = 0.86 + 0.14 * ease_out
    elif anim == "slide":
        alpha_mult = ease_out
        slide_offset_y = (1.0 - ease_out) * (18.0 * scale_factor)

    # Render caption card on tight surface for crisp glow/shadow/box/scaling
    margin = int(round(20 * scale_factor))
    card_w = box_w + margin * 2
    card_h = box_h + margin * 2
    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    card_draw = ImageDraw.Draw(card)

    if style.get("background_box") and float(style.get("background_opacity", 0.0)) > 0:
        bg_alpha = int(round(float(style.get("background_opacity", 0.6)) * 255))
        bg_rgba = _hex_to_rgba(style.get("background_color", "#000000"), bg_alpha)
        radius = int(round(float(style.get("border_radius", 10)) * scale_factor))
        card_draw.rounded_rectangle(
            [margin, margin, margin + box_w, margin + box_h],
            radius=radius,
            fill=bg_rgba,
        )

    shadow_intensity = float(style.get("shadow_intensity", 0.0))
    shadow_layer = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0)) if shadow_intensity > 0 else None
    shadow_draw = ImageDraw.Draw(shadow_layer) if shadow_layer is not None else None

    glow_layer = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0)) if word_hl_mode == "glow" else None
    glow_draw = ImageDraw.Draw(glow_layer) if glow_layer is not None else None

    text_rgba = _hex_to_rgba(style.get("text_color", "#FFFFFF"), 255)
    hl_rgba = _hex_to_rgba(style.get("highlight_color", "#FFE600"), 255)
    outline_rgba = _hex_to_rgba(style.get("outline_color", "#000000"), 255)
    shadow_rgba = _hex_to_rgba(
        style.get("shadow_color", "#000000"), int(round(min(1.0, shadow_intensity) * 210))
    )
    align = style.get("text_align", "center")

    text_layer = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    text_draw = ImageDraw.Draw(text_layer)

    cur_y = float(margin + pad_y)
    shadow_off = max(2.0, 3.0 * scale_factor)
    for lw, lh, line_words in line_metrics:
        if align == "left":
            cur_x = float(margin + pad_x)
        elif align == "right":
            cur_x = float(margin + pad_x + (block_w - lw))
        else:
            cur_x = float(margin + pad_x + (block_w - lw) / 2.0)

        for w in line_words:
            is_active = w["idx"] == active_word_idx
            fill = hl_rgba if (is_active and word_hl_mode in {"color", "pop", "glow"}) else text_rgba
            w_font = w["draw_font"]
            y_adj = cur_y + (lh - w["draw_h"]) * 0.45

            if shadow_draw is not None:
                _draw_text_with_spacing(
                    shadow_draw,
                    (cur_x + shadow_off, y_adj + shadow_off),
                    w["disp"],
                    w_font,
                    shadow_rgba,
                    letter_spacing,
                    stroke_width=stroke_w,
                    stroke_fill=shadow_rgba,
                )

            if is_active and word_hl_mode == "glow" and glow_draw is not None:
                _draw_text_with_spacing(
                    glow_draw,
                    (cur_x, y_adj),
                    w["disp"],
                    w_font,
                    hl_rgba,
                    letter_spacing,
                    stroke_width=max(2, stroke_w + 2),
                    stroke_fill=hl_rgba,
                )

            _draw_text_with_spacing(
                text_draw,
                (cur_x, y_adj),
                w["disp"],
                w_font,
                fill,
                letter_spacing,
                stroke_width=stroke_w,
                stroke_fill=outline_rgba,
            )
            cur_x += w["draw_w"] + space_w
        cur_y += lh + line_gap

    if shadow_layer is not None:
        blur_r = max(1.0, 2.5 * shadow_intensity * scale_factor)
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=blur_r))
        card = Image.alpha_composite(card, shadow_layer)
    if glow_layer is not None:
        glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=max(4.0, 7.0 * scale_factor)))
        card = Image.alpha_composite(card, glow_layer)
    card = Image.alpha_composite(card, text_layer)

    if abs(scale_anim - 1.0) > 0.01:
        new_w = max(2, int(round(card.width * scale_anim)))
        new_h = max(2, int(round(card.height * scale_anim)))
        card = card.resize((new_w, new_h), Image.Resampling.BILINEAR)

    if alpha_mult < 0.99:
        arr = np.array(card, dtype=np.uint8)
        arr[:, :, 3] = (arr[:, :, 3].astype(np.float32) * alpha_mult).astype(np.uint8)
        card = Image.fromarray(arr, mode="RGBA")

    # Anchor positioning using normalized X, Y and 3x3 anchor grid
    x_norm = float(style.get("x", 0.5))
    y_norm = float(style.get("y", 0.82))
    anchor = str(style.get("anchor", "bottom-center"))
    v_anchor, _, h_anchor = anchor.partition("-")
    if not h_anchor:
        v_anchor, h_anchor = "bottom", "center"

    px = int(round(x_norm * width))
    py = int(round(y_norm * height + slide_offset_y))

    visible_w = card.width - margin * 2
    visible_h = card.height - margin * 2

    if h_anchor == "left":
        paste_x = px - margin
    elif h_anchor == "right":
        paste_x = px - visible_w - margin
    else:
        paste_x = px - card.width // 2

    if v_anchor == "top":
        paste_y = py - margin
    elif v_anchor == "middle":
        paste_y = py - card.height // 2
    else:
        paste_y = py - visible_h - margin

    # Clamp inside video frame with safe margin
    safe_edge = 8
    paste_x = max(safe_edge - margin, min(width - visible_w - safe_edge - margin, paste_x))
    paste_y = max(safe_edge - margin, min(height - visible_h - safe_edge - margin, paste_y))

    canvas.paste(card, (paste_x, paste_y), card)
    return canvas


def _build_codec_args(encoder: str, quality: str, container: str) -> list[str]:
    q = (quality or "balanced").lower()
    if encoder == "h264_nvenc":
        preset_map = {"fast": "p2", "balanced": "p4", "high": "p6"}
        cq_map = {"fast": "26", "balanced": "21", "high": "17"}
        args = [
            "-c:v",
            "h264_nvenc",
            "-preset",
            preset_map.get(q, "p4"),
            "-cq",
            cq_map.get(q, "21"),
            "-pix_fmt",
            "yuv420p",
        ]
    elif encoder == "h264_qsv":
        q_map = {"fast": "26", "balanced": "21", "high": "17"}
        args = [
            "-c:v",
            "h264_qsv",
            "-global_quality",
            q_map.get(q, "21"),
            "-pix_fmt",
            "yuv420p",
        ]
    elif encoder == "h264_amf":
        q_map = {"fast": "speed", "balanced": "balanced", "high": "quality"}
        args = [
            "-c:v",
            "h264_amf",
            "-quality",
            q_map.get(q, "balanced"),
            "-pix_fmt",
            "yuv420p",
        ]
    else:
        # CPU software encoding (libx264)
        preset_map = {"fast": "ultrafast", "balanced": "medium", "high": "slow"}
        crf_map = {"fast": "24", "balanced": "20", "high": "16"}
        args = [
            "-c:v",
            encoder or "libx264",
            "-preset",
            preset_map.get(q, "medium"),
            "-crf",
            crf_map.get(q, "20"),
            "-pix_fmt",
            "yuv420p",
        ]

    if container == "mov":
        args.extend(["-f", "mov", "-movflags", "+faststart"])
    else:
        args.extend(["-f", "mp4", "-movflags", "+faststart"])
    return args


def render_captioned_video(
    input_path: Path,
    output_path: Path,
    video_meta: dict[str, Any],
    captions: list[dict[str, Any]],
    style: dict[str, Any],
    output_format: str,
    quality: str,
    encoder: str,
    progress_cb: Callable[[float], None] | None = None,
) -> dict[str, Any]:
    """
    Burn synchronized styled captions onto the video via streaming RGBA pipe to FFmpeg.
    Never includes preview watermark.
    """
    ffmpeg_exe = settings.ffmpeg_path
    if not ffmpeg_exe:
        raise RuntimeError("FFmpeg is not installed or unavailable.")

    width = int(video_meta["width"])
    height = int(video_meta["height"])
    fps = float(video_meta.get("fps") or 30.0)
    duration = float(video_meta.get("duration") or 1.0)
    has_audio = bool(video_meta.get("has_audio", True))

    # Ensure even dimensions for YUV420p compatibility across H.264 encoders
    out_w = width if width % 2 == 0 else width - 1
    out_h = height if height % 2 == 0 else height - 1
    out_w = max(2, out_w)
    out_h = max(2, out_h)

    font_path = settings.resolve_font_path(str(style.get("font_family", "")))
    total_frames = max(1, int(math.ceil(duration * fps)))
    blank_bytes = bytes(out_w * out_h * 4)

    codec_args = _build_codec_args(encoder, quality, output_format)
    filter_complex = (
        f"[0:v]scale={out_w}:{out_h},setsar=1[base];"
        f"[base][1:v]overlay=0:0:eof_action=pass:shortest=0,format=yuv420p[vout]"
    )

    cmd = [
        ffmpeg_exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{out_w}x{out_h}",
        "-r",
        f"{fps}",
        "-i",
        "pipe:0",
        "-filter_complex",
        filter_complex,
        "-map",
        "[vout]",
    ]
    if has_audio:
        cmd.extend(["-map", "0:a?", "-c:a", "aac", "-b:a", "192k", "-shortest"])
    else:
        cmd.extend(["-an"])
    cmd.extend(codec_args)
    cmd.append(str(output_path))

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
    )

    last_cache_key: tuple[Any, ...] | None = None
    last_frame_bytes: bytes = blank_bytes
    anim = style.get("animation", "none")

    try:
        assert proc.stdin is not None
        for frame_idx in range(total_frames):
            t = frame_idx / fps
            cap, word_idx, elapsed = _find_active_caption_state(captions, t)
            if cap is None:
                cache_key: tuple[Any, ...] = ("blank",)
                frame_bytes = blank_bytes
            else:
                anim_bucket = int(min(18, round(elapsed * 30))) if (anim != "none" and elapsed < 0.22) else 999
                cache_key = (cap["id"], word_idx, anim_bucket, cap["text"])
                if cache_key == last_cache_key:
                    frame_bytes = last_frame_bytes
                else:
                    overlay_img = render_caption_overlay_rgba(
                        out_w, out_h, cap, word_idx, elapsed, style, font_path
                    )
                    frame_bytes = overlay_img.tobytes()

            last_cache_key = cache_key
            last_frame_bytes = frame_bytes
            proc.stdin.write(frame_bytes)

            if progress_cb and (frame_idx % max(1, int(fps)) == 0 or frame_idx == total_frames - 1):
                pct = 10.0 + (85.0 * (frame_idx + 1) / total_frames)
                progress_cb(round(pct, 1))

        proc.stdin.close()
        stderr_bytes = proc.stderr.read() if proc.stderr else b""
        rc = proc.wait(timeout=180)
        if rc != 0 or not output_path.exists() or output_path.stat().st_size == 0:
            err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"FFmpeg export failed ({encoder}): {err_text or f'exit code {rc}'}")
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        if output_path.exists():
            output_path.unlink(missing_ok=True)
        raise

    return {
        "encoder": encoder,
        "format": output_format,
        "width": out_w,
        "height": out_h,
        "frames": total_frames,
        "file_size": output_path.stat().st_size,
    }
