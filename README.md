# Video Auto-Captions Studio

A local-first, production-quality video auto-captioning and styling studio built with **FastAPI**, **SQLite**, **Faster-Whisper**, **Pillow**, **NumPy**, and **FFmpeg** for Windows.

## Key Features

- **Premium Dark Glassmorphism UI**: Home Upload Workspace, Authentication, Credits & Plans Dashboard, and Video Studio Editor at `http://127.0.0.1:8000`.
- **Upload & Validation**: Drag-and-drop upload for `MP4`, `MOV`, `MKV`, `AVI`, `WEBM`, and `M4V` up to **200 MB** and **120 seconds (2 minutes)** with both browser-side and server-side FFprobe validation. Automatic cleanup removes expired uploads after 7 days.
- **Telugu & English Speech Recognition**: Powered by `faster-whisper` with automatic language detection, word-level timestamps, and clean **Telugu script → Romanized Telugu** transliteration (`app/transliteration.py`). Raw ASR transcripts and Romanized output are stored separately for easy review and editing.
- **Interactive Video Studio**:
  - 60fps word-level synchronized caption preview with a subtle preview-only holographic watermark (never present in exported videos).
  - Double-click directly on video captions to edit inline, or drag captions anywhere with center snap lines, 3×3 anchor grid, and optional safe-area guide.
  - Full caption editor with start/end timestamps, split, merge, add/delete, search, find & replace, undo/redo (`Ctrl+Z` / `Ctrl+Shift+Z`), and autosave.
  - 20 distinct templates across 7 categories (`Viral`, `Cinematic`, `Minimal`, `Neon`, `Elegant`, `Bold`, `Broadcast`).
  - Dynamic font loading from `fonts/` — drop new `.ttf` or `.otf` files into `fonts/` without changing source code.
- **Genuine MP4, MOV & Subtitle Exports**:
  - Export `MP4`, genuine QuickTime `MOV`, `SRT`, `VTT`, and `TXT`.
  - Intelligent GPU encoder detection (`NVIDIA NVENC`, `Intel QSV`, `AMD AMF`) with automatic `CPU (libx264)` fallback.
- **Credits & Authentication**:
  - PBKDF2-SHA256 password hashing, session management, CSRF protection, and rate limiting.
  - 50 free credits on registration with a welcome credits modal.
  - Transparent billing formula: 6 credits per 10 seconds, auto-refunded on failed generation, with demo checkout mode clearly labeled.

## Quick Start (Windows)

1. Ensure **Python 3.10+** is installed.
2. Double-click **`run.bat`** (or run `run.bat` from Command Prompt / PowerShell).
   - `run.bat` verifies Python and FFmpeg, creates `.venv`, installs dependencies on first run, initializes SQLite, starts the server at `http://127.0.0.1:8000`, and opens your browser.
3. Optional: Copy `.env.example` to `.env` to customize model defaults or specify a specialist Telugu Whisper model (`TELUGU_WHISPER_MODEL`).

## Configuration

- `config.json`: Upload limits, credit pricing formula, editable plan prices, speech model defaults, export & UI defaults.
- `templates.json`: 20 caption style templates across 7 categories.
- `fonts/`: Custom `.ttf`/`.otf` font files loaded automatically by both the web UI and video renderer.
- `static/assets/logo.png`: Studio brand icon.

## Running Automated Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests -v
```
