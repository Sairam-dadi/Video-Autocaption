from __future__ import annotations

import os
import platform
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import settings

try:
    import psutil  # type: ignore
except ImportError:
    psutil = None


def _probe_ffmpeg_encoder(ffmpeg_exe: str, encoder: str) -> bool:
    """Actually test whether an encoder can initialize on this machine's hardware."""
    cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=256x256:r=10",
        "-t",
        "0.2",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        encoder,
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=8,
            shell=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _list_compiled_encoders(ffmpeg_exe: str) -> set[str]:
    try:
        proc = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=6,
            shell=False,
        )
        if proc.returncode != 0:
            return set()
        found: set[str] = set()
        for line in proc.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[0].startswith("V"):
                found.add(parts[1])
        return found
    except Exception:
        return set()


@lru_cache(maxsize=1)
def detect_hardware_capabilities() -> dict[str, Any]:
    ffmpeg_exe = settings.ffmpeg_path
    ffprobe_exe = settings.ffprobe_path

    compiled = _list_compiled_encoders(ffmpeg_exe) if ffmpeg_exe else set()
    nvenc_compiled = "h264_nvenc" in compiled
    qsv_compiled = "h264_qsv" in compiled
    amf_compiled = "h264_amf" in compiled
    libx264_available = "libx264" in compiled

    nvenc_usable = bool(ffmpeg_exe and nvenc_compiled and _probe_ffmpeg_encoder(ffmpeg_exe, "h264_nvenc"))
    qsv_usable = bool(ffmpeg_exe and qsv_compiled and _probe_ffmpeg_encoder(ffmpeg_exe, "h264_qsv"))
    amf_usable = bool(ffmpeg_exe and amf_compiled and _probe_ffmpeg_encoder(ffmpeg_exe, "h264_amf"))

    usable_gpu_encoders: list[str] = []
    if nvenc_usable:
        usable_gpu_encoders.append("h264_nvenc")
    if qsv_usable:
        usable_gpu_encoders.append("h264_qsv")
    if amf_usable:
        usable_gpu_encoders.append("h264_amf")

    detected_gpu_label = "None (CPU mode)"
    if nvenc_usable:
        detected_gpu_label = "NVIDIA NVENC"
    elif qsv_usable:
        detected_gpu_label = "Intel Quick Sync (QSV)"
    elif amf_usable:
        detected_gpu_label = "AMD AMF"

    cuda_devices = 0
    ctranslate2_available = False
    try:
        import ctranslate2  # type: ignore

        ctranslate2_available = True
        cuda_devices = int(ctranslate2.get_cuda_device_count())
    except Exception:
        pass

    faster_whisper_available = False
    try:
        import faster_whisper  # type: ignore  # noqa: F401

        faster_whisper_available = True
    except Exception:
        pass

    return {
        "ffmpeg_available": bool(ffmpeg_exe and Path(ffmpeg_exe).exists()),
        "ffprobe_available": bool(ffprobe_exe and Path(ffprobe_exe).exists()),
        "ffmpeg_path_configured": bool(ffmpeg_exe),
        "libx264_available": libx264_available,
        "gpu_encoders_compiled": {
            "nvenc": nvenc_compiled,
            "qsv": qsv_compiled,
            "amf": amf_compiled,
        },
        "gpu_encoders_usable": {
            "nvenc": nvenc_usable,
            "qsv": qsv_usable,
            "amf": amf_usable,
        },
        "usable_gpu_encoders": usable_gpu_encoders,
        "gpu_available": len(usable_gpu_encoders) > 0,
        "detected_gpu": detected_gpu_label,
        "preferred_gpu_encoder": usable_gpu_encoders[0] if usable_gpu_encoders else None,
        "preferred_cpu_encoder": "libx264" if libx264_available else "mpeg4",
        "cuda_devices": cuda_devices,
        "faster_whisper_available": faster_whisper_available,
        "ctranslate2_available": ctranslate2_available,
    }


def select_encoder(
    encoder_mode: str,
    allow_cpu_fallback: bool = True,
) -> dict[str, Any]:
    """
    Resolve which FFmpeg H.264/video encoder to use for Auto / GPU / CPU modes.
    """
    hw = detect_hardware_capabilities()
    mode = (encoder_mode or "auto").lower()
    gpu_enc = hw.get("preferred_gpu_encoder")
    cpu_enc = hw.get("preferred_cpu_encoder") or "libx264"

    if mode == "cpu":
        return {
            "requested_mode": "cpu",
            "encoder": cpu_enc,
            "is_gpu": False,
            "fallback_used": False,
            "message": f"CPU software encoding selected ({cpu_enc}).",
        }

    if mode == "gpu":
        if gpu_enc:
            return {
                "requested_mode": "gpu",
                "encoder": gpu_enc,
                "is_gpu": True,
                "fallback_used": False,
                "message": f"GPU hardware encoding active ({gpu_enc}).",
            }
        if allow_cpu_fallback:
            return {
                "requested_mode": "gpu",
                "encoder": cpu_enc,
                "is_gpu": False,
                "fallback_used": True,
                "message": (
                    "No compatible hardware GPU encoder was detected on this machine. "
                    f"Automatically switched to CPU fallback ({cpu_enc})."
                ),
            }
        return {
            "requested_mode": "gpu",
            "encoder": None,
            "is_gpu": False,
            "fallback_used": False,
            "error": (
                "No supported GPU encoder (NVENC, Intel QSV, or AMD AMF) is available on this system. "
                "Switch encoder to CPU or Auto Detect to export."
            ),
        }

    # Auto Detect
    if gpu_enc:
        return {
            "requested_mode": "auto",
            "encoder": gpu_enc,
            "is_gpu": True,
            "fallback_used": False,
            "message": f"Auto-detected GPU encoder ({gpu_enc}).",
        }
    return {
        "requested_mode": "auto",
        "encoder": cpu_enc,
        "is_gpu": False,
        "fallback_used": False,
        "message": f"No hardware GPU encoder detected; using CPU encoder ({cpu_enc}).",
    }


def get_system_status(active_jobs: int = 0) -> dict[str, Any]:
    hw = detect_hardware_capabilities()
    cpu_count = os.cpu_count() or 1
    cpu_percent = None
    ram_total_gb = None
    ram_used_gb = None
    ram_percent = None

    if psutil is not None:
        try:
            cpu_percent = psutil.cpu_percent(interval=0.05)
            vm = psutil.virtual_memory()
            ram_total_gb = round(vm.total / (1024**3), 2)
            ram_used_gb = round(vm.used / (1024**3), 2)
            ram_percent = vm.percent
        except Exception:
            pass

    disk_free_gb = None
    disk_total_gb = None
    try:
        du = shutil.disk_usage(settings.storage_dir)
        disk_free_gb = round(du.free / (1024**3), 2)
        disk_total_gb = round(du.total / (1024**3), 2)
    except Exception:
        pass

    return {
        "cpu": {
            "architecture": platform.machine(),
            "processor": platform.processor() or platform.platform(),
            "cores": cpu_count,
            "usage_percent": cpu_percent,
        },
        "memory": {
            "total_gb": ram_total_gb,
            "used_gb": ram_used_gb,
            "percent": ram_percent,
        },
        "disk": {
            "free_gb": disk_free_gb,
            "total_gb": disk_total_gb,
        },
        "hardware": hw,
        "speech": {
            "engine": "faster-whisper" if hw["faster_whisper_available"] else "unavailable",
            "default_model": settings.default_whisper_model,
            "telugu_specialist_configured": bool(settings.telugu_specialist_model),
            "available_models": settings.available_whisper_models,
        },
        "processing": {
            "active_jobs": active_jobs,
            "status": "busy" if active_jobs > 0 else "idle",
        },
    }
