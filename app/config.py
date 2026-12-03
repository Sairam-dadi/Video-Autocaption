from __future__ import annotations

import json
import os
import secrets
import shutil
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(BASE_DIR / ".env")


def load_json_file(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    if not path.exists():
        return dict(default or {})
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


CONFIG_PATH = BASE_DIR / "config.json"
TEMPLATES_PATH = BASE_DIR / "templates.json"


class Settings:
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir or BASE_DIR
        self.raw_config = load_json_file(self.base_dir / "config.json", {})
        self.data_dir = self.base_dir / "data"
        self.storage_dir = self.base_dir / "storage"
        self.upload_dir = self._resolve_path(os.environ.get("UPLOAD_DIR", "storage/uploads"))
        self.temp_dir = self._resolve_path(os.environ.get("TEMP_DIR", "storage/temp"))
        self.export_dir = self._resolve_path(os.environ.get("EXPORT_DIR", "storage/exports"))
        self.fonts_dir = self._resolve_path(os.environ.get("FONTS_DIR", "fonts"))
        self.static_dir = self.base_dir / "static"
        self.db_path = self._resolve_path(os.environ.get("DATABASE_PATH", "data/studio.db"))

        for directory in (
            self.data_dir,
            self.upload_dir,
            self.temp_dir,
            self.export_dir,
            self.fonts_dir,
            self.db_path.parent,
        ):
            directory.mkdir(parents=True, exist_ok=True)

        self.host = os.environ.get(
            "APP_HOST", self.raw_config.get("server", {}).get("host", "127.0.0.1")
        )
        self.port = int(
            os.environ.get(
                "PORT",
                os.environ.get("APP_PORT", self.raw_config.get("server", {}).get("port", 8000)),
            )
        )
        self.secret_key = self._load_or_create_secret_key()

        upload_cfg = self.raw_config.get("upload", {})
        self.max_file_size_mb = int(upload_cfg.get("max_file_size_mb", 200))
        self.max_file_size_bytes = self.max_file_size_mb * 1024 * 1024
        self.max_duration_seconds = float(upload_cfg.get("max_duration_seconds", 120))
        self.allowed_extensions = [
            ext.lower()
            for ext in upload_cfg.get(
                "allowed_extensions", [".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"]
            )
        ]
        self.upload_retention_days = int(
            os.environ.get("UPLOAD_RETENTION_DAYS", upload_cfg.get("retention_days", 7))
        )
        self.export_retention_hours = int(
            os.environ.get(
                "EXPORT_RETENTION_HOURS",
                self.raw_config.get("export", {}).get("retention_hours", 48),
            )
        )

        credits_cfg = self.raw_config.get("credits", {})
        self.signup_bonus_credits = int(credits_cfg.get("signup_bonus", 50))
        self.credits_per_10s = int(credits_cfg.get("credits_per_10_seconds", 6))
        self.plans = credits_cfg.get("plans", [])

        speech_cfg = self.raw_config.get("speech", {})
        self.default_whisper_model = os.environ.get(
            "WHISPER_MODEL", speech_cfg.get("default_model", "base")
        )
        self.available_whisper_models = speech_cfg.get(
            "available_models", ["tiny", "base", "small", "medium"]
        )
        self.telugu_specialist_model = os.environ.get(
            "TELUGU_WHISPER_MODEL", speech_cfg.get("telugu_specialist_model", "")
        )
        self.whisper_device = os.environ.get("WHISPER_DEVICE", "auto")
        self.whisper_compute_type = os.environ.get("WHISPER_COMPUTE_TYPE", "auto")

        self.ffmpeg_path = self._find_ffmpeg()
        self.ffprobe_path = self._find_ffprobe()

    def _resolve_path(self, value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    def _load_or_create_secret_key(self) -> str:
        env_key = os.environ.get("APP_SECRET_KEY", "").strip()
        if env_key:
            return env_key
        key_file = self.data_dir / ".secret_key"
        if key_file.exists():
            stored = key_file.read_text(encoding="utf-8").strip()
            if len(stored) >= 32:
                return stored
        generated = secrets.token_urlsafe(48)
        key_file.write_text(generated, encoding="utf-8")
        return generated

    def _find_ffmpeg(self) -> str | None:
        env_path = os.environ.get("FFMPEG_PATH", "").strip()
        if env_path and Path(env_path).exists():
            return env_path
        which_path = shutil.which("ffmpeg")
        if which_path:
            return which_path
        try:
            import static_ffmpeg.run  # type: ignore

            ffmpeg_exe, _ = static_ffmpeg.run.get_or_fetch_platform_executables_else_raise()
            if ffmpeg_exe and Path(ffmpeg_exe).exists():
                return str(ffmpeg_exe)
        except Exception:
            pass
        try:
            import imageio_ffmpeg  # type: ignore

            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).exists():
                return exe
        except Exception:
            pass
        return None

    def _find_ffprobe(self) -> str | None:
        env_path = os.environ.get("FFPROBE_PATH", "").strip()
        if env_path and Path(env_path).exists():
            return env_path
        which_path = shutil.which("ffprobe")
        if which_path:
            return which_path
        if self.ffmpeg_path:
            sibling = Path(self.ffmpeg_path).with_name(
                "ffprobe.exe" if os.name == "nt" else "ffprobe"
            )
            if sibling.exists():
                return str(sibling)
        try:
            import static_ffmpeg.run  # type: ignore

            _, ffprobe_exe = static_ffmpeg.run.get_or_fetch_platform_executables_else_raise()
            if ffprobe_exe and Path(ffprobe_exe).exists():
                return str(ffprobe_exe)
        except Exception:
            pass
        return None

    def list_fonts(self) -> list[dict[str, str]]:
        fonts: list[dict[str, str]] = []
        if not self.fonts_dir.exists():
            return fonts
        for file_path in sorted(self.fonts_dir.iterdir()):
            if file_path.is_file() and file_path.suffix.lower() in {".ttf", ".otf"}:
                family = file_path.stem
                display_name = family.replace("-", " ").replace("_", " ")
                fonts.append(
                    {
                        "id": family,
                        "name": display_name,
                        "filename": file_path.name,
                        "url": f"/fonts/{file_path.name}",
                        "path": str(file_path),
                    }
                )
        return fonts

    def resolve_font_path(self, font_family: str) -> Path | None:
        if not self.fonts_dir.exists():
            return None
        target = (font_family or "").strip().lower()
        all_fonts = [
            p
            for p in sorted(self.fonts_dir.iterdir())
            if p.is_file() and p.suffix.lower() in {".ttf", ".otf"}
        ]
        if not all_fonts:
            return None
        for p in all_fonts:
            stem_norm = p.stem.lower()
            name_norm = stem_norm.replace("-", " ").replace("_", " ")
            if target in {stem_norm, name_norm, p.name.lower()}:
                return p
        for p in all_fonts:
            if target and target in p.stem.lower().replace("-", " "):
                return p
        # Default fallback font
        for preferred in ("Segoe-UI-Bold.ttf", "Calibri-Bold.ttf", "Arial-Black.ttf"):
            cand = self.fonts_dir / preferred
            if cand.exists():
                return cand
        return all_fonts[0]


settings = Settings()
