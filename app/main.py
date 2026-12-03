from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.auth import (
    SESSION_COOKIE_NAME,
    acknowledge_welcome_credits,
    authenticate_user,
    clear_session_cookie,
    delete_session,
    get_current_user,
    get_optional_user,
    register_user,
    require_csrf,
    set_session_cookie,
)
from app.caption_editor import (
    get_captions,
    merge_captions,
    save_captions,
    search_and_replace_captions,
    split_caption,
    update_video_settings,
    update_video_style,
)
from app.cleanup import cleanup_expired_resources, recover_interrupted_jobs_on_startup
from app.config import settings
from app.credits import (
    calculate_credits_for_duration,
    get_balance,
    get_credit_pricing_table,
    get_transactions,
    purchase_demo_plan,
)
from app.database import db
from app.export_manager import get_owned_export, list_video_exports, start_export_job
from app.hardware_detection import detect_hardware_capabilities, get_system_status
from app.models import (
    CaptionStylePayload,
    DemoPurchaseRequest,
    ExportRequest,
    GenerateCaptionsRequest,
    LoginRequest,
    MergeCaptionsRequest,
    RegisterRequest,
    SaveCaptionsRequest,
    SearchReplaceRequest,
    SplitCaptionRequest,
    VideoSettingsPayload,
)
from app.security import rate_limiter, safe_join
from app.transcription import (
    get_job_status,
    get_latest_transcription,
    start_transcription_job,
)
from app.video_upload import (
    get_owned_video,
    handle_video_upload,
    list_user_videos,
    stream_video_file,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("studio.app")


async def _periodic_cleanup_loop() -> None:
    while True:
        try:
            cleanup_expired_resources(db)
        except Exception as exc:
            logger.warning("Cleanup iteration error: %s", exc)
        await asyncio.sleep(1800)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_schema()
    recover_interrupted_jobs_on_startup(db)
    cleanup_expired_resources(db)
    cleanup_task = asyncio.create_task(_periodic_cleanup_loop())
    logger.info("Video Auto-Captions Studio initialized at http://%s:%s", settings.host, settings.port)
    try:
        yield
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Video Auto-Captions Studio",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.exception_handler(Exception)
async def safe_unhandled_exception_handler(_request: Request, exc: Exception):
    logger.exception("Unhandled error: %s", exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "An unexpected internal error occurred. Please try again."},
    )


# Static mounts
settings.static_dir.mkdir(parents=True, exist_ok=True)
settings.fonts_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")
app.mount("/fonts", StaticFiles(directory=str(settings.fonts_dir)), name="fonts")


def _serve_html(filename: str) -> FileResponse:
    path = settings.static_dir / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="Page not found.")
    return FileResponse(str(path), media_type="text/html")


@app.get("/", include_in_schema=False)
def page_home():
    return _serve_html("index.html")


@app.get("/auth", include_in_schema=False)
def page_auth():
    return _serve_html("auth.html")


@app.get("/credits", include_in_schema=False)
def page_credits():
    return _serve_html("credits.html")


@app.get("/studio", include_in_schema=False)
def page_studio():
    return _serve_html("studio.html")


# ---------------- Public Config & Templates ----------------


@app.get("/api/config")
def api_config():
    return {
        "app_name": settings.raw_config.get("app_name", "Video Auto-Captions Studio"),
        "upload": {
            "max_file_size_mb": settings.max_file_size_mb,
            "max_duration_seconds": settings.max_duration_seconds,
            "allowed_extensions": settings.allowed_extensions,
            "retention_days": settings.upload_retention_days,
        },
        "credits": {
            "signup_bonus": settings.signup_bonus_credits,
            "credits_per_10_seconds": settings.credits_per_10s,
            "pricing_table": get_credit_pricing_table(),
            "plans": settings.plans,
            "demo_mode": True,
        },
        "speech": {
            "default_model": settings.default_whisper_model,
            "available_models": settings.available_whisper_models,
            "telugu_specialist_configured": bool(settings.telugu_specialist_model),
        },
        "fonts": settings.list_fonts(),
    }


@app.get("/api/fonts")
def api_fonts():
    return {"fonts": settings.list_fonts()}


@app.get("/api/templates")
def api_templates():
    with db.readonly() as conn:
        rows = conn.execute(
            "SELECT id, name, category, config_json FROM templates ORDER BY rowid ASC"
        ).fetchall()
    templates = [json.loads(r["config_json"]) for r in rows]
    tpl_json = settings.base_dir / "templates.json"
    categories = []
    if tpl_json.exists():
        categories = json.loads(tpl_json.read_text(encoding="utf-8")).get("categories", [])
    return {"categories": categories, "templates": templates}


@app.get("/api/system/status")
def api_system_status(user: dict[str, Any] | None = Depends(get_optional_user)):
    with db.readonly() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM processing_jobs WHERE status IN ('queued', 'processing')"
        ).fetchone()
    active_jobs = int(row["cnt"]) if row else 0
    status_data = get_system_status(active_jobs=active_jobs)
    if not user:
        # Keep public status concise
        status_data["authenticated"] = False
    else:
        status_data["authenticated"] = True
    return status_data


# ---------------- Authentication ----------------


def _client_key(request: Request, suffix: str) -> str:
    host = request.client.host if request.client else "local"
    return f"{host}:{suffix}"


@app.post("/api/auth/register", status_code=201)
def api_register(payload: RegisterRequest, request: Request, response: Response):
    rate_limiter.check(_client_key(request, "register"), limit=10, window_seconds=60)
    res = register_user(payload.email, payload.username, payload.password, db)
    set_session_cookie(response, res["session"]["raw_token"])
    return {
        "user": res["user"],
        "csrf_token": res["session"]["csrf_token"],
        "message": f"Account created! {res['user']['credits']} free credits awarded.",
    }


@app.post("/api/auth/login")
def api_login(payload: LoginRequest, request: Request, response: Response):
    rate_limiter.check(_client_key(request, "login"), limit=20, window_seconds=60)
    res = authenticate_user(payload.identifier, payload.password, db)
    set_session_cookie(response, res["session"]["raw_token"])
    return {
        "user": res["user"],
        "csrf_token": res["session"]["csrf_token"],
        "message": "Signed in successfully.",
    }


@app.post("/api/auth/logout")
def api_logout(
    request: Request,
    response: Response,
    user: dict[str, Any] = Depends(require_csrf),
):
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    delete_session(raw_token, db)
    clear_session_cookie(response)
    return {"ok": True, "message": "Signed out."}


@app.get("/api/auth/me")
def api_me(user: dict[str, Any] | None = Depends(get_optional_user)):
    if not user:
        return {"authenticated": False, "user": None, "csrf_token": None}
    return {
        "authenticated": True,
        "user": {
            "id": user["id"],
            "email": user["email"],
            "username": user["username"],
            "credits": user["credits"],
            "welcome_credits_pending": user["welcome_credits_pending"],
        },
        "csrf_token": user["csrf_token"],
    }


@app.post("/api/auth/welcome-ack")
def api_welcome_ack(user: dict[str, Any] = Depends(require_csrf)):
    acknowledge_welcome_credits(user["id"], db)
    return {"ok": True}


# ---------------- Credits & Plans ----------------


@app.get("/api/credits")
def api_credits(user: dict[str, Any] = Depends(get_current_user)):
    return {
        "balance": get_balance(user["id"], db),
        "pricing_table": get_credit_pricing_table(),
        "plans": settings.plans,
        "transactions": get_transactions(user["id"], limit=60, database=db),
        "demo_mode": True,
        "real_payment_connected": False,
    }


@app.post("/api/credits/demo-checkout")
def api_demo_checkout(
    payload: DemoPurchaseRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_csrf),
):
    rate_limiter.check(_client_key(request, f"checkout:{user['id']}"), limit=10, window_seconds=60)
    return purchase_demo_plan(user["id"], payload.plan_id, db)


# ---------------- Video Upload & Management ----------------


@app.get("/api/videos")
def api_list_videos(user: dict[str, Any] = Depends(get_current_user)):
    return {"videos": list_user_videos(user["id"], db)}


@app.post("/api/videos/upload", status_code=201)
async def api_upload_video(
    request: Request,
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(require_csrf),
):
    rate_limiter.check(_client_key(request, f"upload:{user['id']}"), limit=12, window_seconds=60)
    video = await handle_video_upload(file, user["id"], db)
    return {"video": video}


@app.get("/api/videos/{video_id}")
def api_get_video(video_id: str, user: dict[str, Any] = Depends(get_current_user)):
    video = get_owned_video(video_id, user["id"], db)
    captions = get_captions(video_id, db)
    transcription = get_latest_transcription(video_id, user["id"], db)
    exports = list_video_exports(video_id, user["id"], db)
    hw = detect_hardware_capabilities()
    return {
        "video": video,
        "captions": captions,
        "transcription": transcription,
        "exports": exports,
        "hardware": hw,
        "balance": get_balance(user["id"], db),
    }


@app.get("/api/videos/{video_id}/stream")
def api_stream_video(
    video_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
):
    video = get_owned_video(video_id, user["id"], db)
    return stream_video_file(video, request)


@app.delete("/api/videos/{video_id}")
def api_delete_video(
    video_id: str,
    user: dict[str, Any] = Depends(require_csrf),
):
    video = get_owned_video(video_id, user["id"], db)
    with db.readonly() as conn:
        active = conn.execute(
            """
            SELECT 1 FROM processing_jobs
            WHERE video_id = ? AND status IN ('queued', 'processing')
            """,
            (video_id,),
        ).fetchone()
    if active:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete this video while a processing job is active.",
        )
    vp = safe_join(settings.upload_dir, video["stored_filename"])
    if vp.exists():
        vp.unlink(missing_ok=True)
    with db.transaction() as conn:
        conn.execute("DELETE FROM videos WHERE id = ? AND user_id = ?", (video_id, user["id"]))
    return {"ok": True}


# ---------------- Transcription & Caption Generation ----------------


@app.post("/api/videos/{video_id}/generate")
def api_generate_captions(
    video_id: str,
    payload: GenerateCaptionsRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_csrf),
):
    rate_limiter.check(_client_key(request, f"generate:{user['id']}"), limit=10, window_seconds=60)
    video = get_owned_video(video_id, user["id"], db)
    job = start_transcription_job(
        user_id=user["id"],
        video=video,
        model_name=payload.model_name,
        language=payload.language,
        romanize_telugu=payload.romanize_telugu,
        words_per_line=payload.words_per_line,
        idempotency_key=payload.idempotency_key,
        database=db,
        run_async=True,
    )
    return {
        "job": job,
        "credits_required": calculate_credits_for_duration(float(video["duration"])),
        "balance": get_balance(user["id"], db),
    }


@app.get("/api/jobs/{job_id}")
def api_job_status(job_id: str, user: dict[str, Any] = Depends(get_current_user)):
    job = get_job_status(job_id, user["id"], db)
    return {"job": job, "balance": get_balance(user["id"], db)}


# ---------------- Caption Editor, Styling & Settings ----------------


@app.get("/api/videos/{video_id}/captions")
def api_get_captions(video_id: str, user: dict[str, Any] = Depends(get_current_user)):
    get_owned_video(video_id, user["id"], db)
    return {"captions": get_captions(video_id, db)}


@app.put("/api/videos/{video_id}/captions")
def api_save_captions(
    video_id: str,
    payload: SaveCaptionsRequest,
    user: dict[str, Any] = Depends(require_csrf),
):
    get_owned_video(video_id, user["id"], db)
    saved = save_captions(video_id, payload.captions, db)
    return {"captions": saved}


@app.post("/api/videos/{video_id}/captions/{caption_id}/split")
def api_split_caption(
    video_id: str,
    caption_id: str,
    payload: SplitCaptionRequest,
    user: dict[str, Any] = Depends(require_csrf),
):
    get_owned_video(video_id, user["id"], db)
    saved = split_caption(
        video_id, caption_id, payload.split_word_index, payload.split_time, db
    )
    return {"captions": saved}


@app.post("/api/videos/{video_id}/captions/merge")
def api_merge_captions(
    video_id: str,
    payload: MergeCaptionsRequest,
    user: dict[str, Any] = Depends(require_csrf),
):
    get_owned_video(video_id, user["id"], db)
    saved = merge_captions(video_id, payload.caption_ids, db)
    return {"captions": saved}


@app.post("/api/videos/{video_id}/captions/search-replace")
def api_search_replace(
    video_id: str,
    payload: SearchReplaceRequest,
    user: dict[str, Any] = Depends(require_csrf),
):
    get_owned_video(video_id, user["id"], db)
    saved, count = search_and_replace_captions(
        video_id, payload.find_text, payload.replace_text, payload.case_sensitive, db
    )
    return {"captions": saved, "replacements": count}


@app.put("/api/videos/{video_id}/style")
def api_update_style(
    video_id: str,
    payload: CaptionStylePayload,
    user: dict[str, Any] = Depends(require_csrf),
):
    get_owned_video(video_id, user["id"], db)
    updated = update_video_style(video_id, payload, db)
    return {"style": updated}


@app.put("/api/videos/{video_id}/settings")
def api_update_settings(
    video_id: str,
    payload: VideoSettingsPayload,
    user: dict[str, Any] = Depends(require_csrf),
):
    get_owned_video(video_id, user["id"], db)
    updated = update_video_settings(video_id, payload, db)
    return {"settings": updated}


# ---------------- Exports & Downloads ----------------


@app.post("/api/videos/{video_id}/export")
def api_start_export(
    video_id: str,
    payload: ExportRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_csrf),
):
    rate_limiter.check(_client_key(request, f"export:{user['id']}"), limit=12, window_seconds=60)
    video = get_owned_video(video_id, user["id"], db)
    return start_export_job(
        user_id=user["id"],
        video=video,
        fmt=payload.format,
        quality=payload.quality,
        encoder_mode=payload.encoder_mode,
        allow_cpu_fallback=payload.allow_cpu_fallback,
        database=db,
        run_async=True,
    )


@app.get("/api/videos/{video_id}/exports")
def api_list_exports(video_id: str, user: dict[str, Any] = Depends(get_current_user)):
    get_owned_video(video_id, user["id"], db)
    return {"exports": list_video_exports(video_id, user["id"], db)}


@app.get("/api/exports/{export_id}/download")
def api_download_export(export_id: str, user: dict[str, Any] = Depends(get_current_user)):
    exp = get_owned_export(export_id, user["id"], db)
    if exp["status"] != "completed":
        raise HTTPException(
            status_code=400, detail="This export is not ready for download yet."
        )
    file_path = safe_join(settings.export_dir, exp["stored_filename"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Exported file has expired or is missing.")
    media_types = {
        "mp4": "video/mp4",
        "mov": "video/quicktime",
        "srt": "application/x-subrip; charset=utf-8",
        "vtt": "text/vtt; charset=utf-8",
        "txt": "text/plain; charset=utf-8",
    }
    return FileResponse(
        path=str(file_path),
        filename=exp["download_filename"],
        media_type=media_types.get(exp["format"], "application/octet-stream"),
    )
