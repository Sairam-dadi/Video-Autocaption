from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@", 1)[-1]:
            raise ValueError("Please enter a valid email address.")
        return v

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        v = v.strip()
        if not all(c.isalnum() or c in "_-" for c in v):
            raise ValueError("Username can only contain letters, numbers, underscores, and hyphens.")
        return v


class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=2, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)


class DemoPurchaseRequest(BaseModel):
    plan_id: str = Field(..., min_length=2, max_length=64)


class GenerateCaptionsRequest(BaseModel):
    model_name: str = Field(default="base", max_length=64)
    language: Literal["auto", "en", "te"] = "auto"
    romanize_telugu: bool = True
    words_per_line: int = Field(default=4, ge=1, le=12)
    idempotency_key: str | None = Field(default=None, max_length=128)


class WordItem(BaseModel):
    word: str
    raw_word: str = ""
    start: float = Field(..., ge=0.0)
    end: float = Field(..., ge=0.0)


class CaptionLinePayload(BaseModel):
    id: str | None = None
    start_time: float = Field(..., ge=0.0)
    end_time: float = Field(..., ge=0.0)
    text: str = Field(..., max_length=500)
    raw_text: str = Field(default="", max_length=500)
    words: list[WordItem] = Field(default_factory=list)


class SaveCaptionsRequest(BaseModel):
    captions: list[CaptionLinePayload]


class CaptionStylePayload(BaseModel):
    template_id: str | None = None
    font_family: str = "Impact"
    font_size: int = Field(default=44, ge=16, le=120)
    text_color: str = "#FFFFFF"
    highlight_color: str = "#FFE600"
    outline_color: str = "#09090B"
    shadow_color: str = "#000000"
    outline_width: float = Field(default=4.0, ge=0.0, le=16.0)
    shadow_intensity: float = Field(default=0.7, ge=0.0, le=1.0)
    letter_spacing: float = Field(default=0.5, ge=-4.0, le=20.0)
    line_spacing: float = Field(default=1.15, ge=0.9, le=2.2)
    uppercase: bool = False
    background_box: bool = False
    background_color: str = "#000000"
    background_opacity: float = Field(default=0.6, ge=0.0, le=1.0)
    border_radius: int = Field(default=10, ge=0, le=48)
    max_width_pct: int = Field(default=84, ge=30, le=96)
    words_per_line: int = Field(default=4, ge=1, le=12)
    text_align: Literal["left", "center", "right"] = "center"
    animation: Literal["none", "fade", "pop", "slide"] = "pop"
    word_highlight: Literal["none", "color", "pop", "glow"] = "color"
    anchor: str = "bottom-center"
    x: float = Field(default=0.5, ge=0.02, le=0.98)
    y: float = Field(default=0.82, ge=0.02, le=0.98)


class VideoSettingsPayload(BaseModel):
    speech_model: str = "base"
    language: Literal["auto", "en", "te"] = "auto"
    romanize_telugu: bool = True
    words_per_line: int = Field(default=4, ge=1, le=12)
    snap_to_center: bool = True
    show_safe_area: bool = False
    export_quality: Literal["fast", "balanced", "high"] = "balanced"
    encoder_mode: Literal["auto", "gpu", "cpu"] = "auto"
    reduce_motion: bool = False
    background_glow: bool = True


class ExportRequest(BaseModel):
    format: Literal["mp4", "mov", "srt", "vtt", "txt"]
    quality: Literal["fast", "balanced", "high"] = "balanced"
    encoder_mode: Literal["auto", "gpu", "cpu"] = "auto"
    allow_cpu_fallback: bool = True


class SearchReplaceRequest(BaseModel):
    find_text: str = Field(..., min_length=1, max_length=200)
    replace_text: str = Field(default="", max_length=200)
    case_sensitive: bool = False


class SplitCaptionRequest(BaseModel):
    split_word_index: int | None = None
    split_time: float | None = None


class MergeCaptionsRequest(BaseModel):
    caption_ids: list[str] = Field(..., min_length=2, max_length=10)


class ApiStatusResponse(BaseModel):
    ok: bool = True
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
