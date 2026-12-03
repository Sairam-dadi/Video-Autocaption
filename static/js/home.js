import { StudioApp } from "/static/js/app.js";

const ALLOWED_EXTS = new Set([".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"]);
const MAX_BYTES = 200 * 1024 * 1024;
const MAX_DURATION = 120;

let selectedFile = null;
let selectedMeta = null;

function getExt(name) {
  const idx = (name || "").lastIndexOf(".");
  return idx >= 0 ? name.slice(idx).toLowerCase() : "";
}

function estimateCredits(duration) {
  const blocks = Math.max(1, Math.ceil(Math.max(0.01, duration) / 10));
  return blocks * 6;
}

function showError(msg) {
  const box = document.getElementById("upload-error-box");
  if (!box) return;
  if (!msg) {
    box.style.display = "none";
    box.textContent = "";
    return;
  }
  box.style.display = "block";
  box.textContent = msg;
}

function probeVideoInBrowser(file) {
  return new Promise((resolve, reject) => {
    const ext = getExt(file.name);
    if (!ALLOWED_EXTS.has(ext)) {
      reject(new Error(`Unsupported format "${ext || "unknown"}". Use MP4, MOV, MKV, AVI, WEBM, or M4V.`));
      return;
    }
    if (file.size <= 0) {
      reject(new Error("The selected file is empty."));
      return;
    }
    if (file.size > MAX_BYTES) {
      reject(new Error(`File is ${StudioApp.formatBytes(file.size)}, which exceeds the 200 MB limit.`));
      return;
    }

    const url = URL.createObjectURL(file);
    const v = document.createElement("video");
    v.preload = "metadata";
    const timer = setTimeout(() => {
      URL.revokeObjectURL(url);
      // Some MKV/AVI containers aren't decoded natively by Chrome metadata probe; allow server FFprobe to validate.
      resolve({ duration: null, width: null, height: null, browserProbed: false });
    }, 4000);

    v.onloadedmetadata = () => {
      clearTimeout(timer);
      const duration = Number(v.duration);
      const width = Number(v.videoWidth);
      const height = Number(v.videoHeight);
      URL.revokeObjectURL(url);
      if (Number.isFinite(duration) && duration > MAX_DURATION) {
        reject(new Error(`Video duration (${duration.toFixed(1)}s) exceeds the 2-minute (120s) limit.`));
        return;
      }
      resolve({
        duration: Number.isFinite(duration) ? duration : null,
        width: width || null,
        height: height || null,
        browserProbed: true,
      });
    };
    v.onerror = () => {
      clearTimeout(timer);
      URL.revokeObjectURL(url);
      if (ext === ".mkv" || ext === ".avi") {
        // Container may still be valid for FFprobe on server
        resolve({ duration: null, width: null, height: null, browserProbed: false });
      } else {
        reject(new Error("This file could not be read as a valid video."));
      }
    };
    v.src = url;
  });
}

async function handleFileSelected(file) {
  showError("");
  if (!file) return;
  try {
    const meta = await probeVideoInBrowser(file);
    selectedFile = file;
    selectedMeta = meta;

    const card = document.getElementById("upload-meta-card");
    const nameEl = document.getElementById("meta-filename");
    const detailsEl = document.getElementById("meta-details");
    const estEl = document.getElementById("meta-credits-est");
    const bar = document.getElementById("upload-progress-bar");
    const pct = document.getElementById("upload-pct-label");
    const statusLbl = document.getElementById("upload-status-label");

    nameEl.textContent = file.name;
    const parts = [StudioApp.formatBytes(file.size)];
    if (meta.duration != null) parts.push(`Duration: ${meta.duration.toFixed(1)}s`);
    else parts.push("Duration: inspected on upload");
    if (meta.width && meta.height) parts.push(`Resolution: ${meta.width}×${meta.height}`);
    detailsEl.textContent = parts.join(" · ");

    estEl.textContent = meta.duration != null
      ? `${estimateCredits(meta.duration)} credits est.`
      : "6 credits / 10s";

    bar.value = 0;
    pct.textContent = "0%";
    statusLbl.textContent = StudioApp.user
      ? "Validated locally · Ready to upload"
      : "Sign in required to upload & open Studio";
    card.style.display = "block";
  } catch (err) {
    selectedFile = null;
    selectedMeta = null;
    document.getElementById("upload-meta-card").style.display = "none";
    showError(err.message);
  }
}

function uploadWithProgress() {
  if (!selectedFile) return;
  if (!StudioApp.user) {
    StudioApp.toast("Please sign in or create a free account (50 credits) to upload.", "warning");
    window.location.href = "/auth?next=/";
    return;
  }

  const startBtn = document.getElementById("start-upload-btn");
  const resetBtn = document.getElementById("upload-reset-btn");
  const bar = document.getElementById("upload-progress-bar");
  const pct = document.getElementById("upload-pct-label");
  const statusLbl = document.getElementById("upload-status-label");

  showError("");
  startBtn.disabled = true;
  resetBtn.disabled = true;
  statusLbl.textContent = "Uploading video...";

  const formData = new FormData();
  formData.append("file", selectedFile);

  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/videos/upload", true);
  xhr.withCredentials = true;
  if (StudioApp.csrfToken) {
    xhr.setRequestHeader("X-CSRF-Token", StudioApp.csrfToken);
  }

  xhr.upload.onprogress = (ev) => {
    if (ev.lengthComputable) {
      const percent = Math.round((ev.loaded / ev.total) * 100);
      bar.value = percent;
      pct.textContent = `${percent}%`;
      if (percent >= 100) {
        statusLbl.textContent = "Inspecting media streams with FFprobe...";
      }
    }
  };

  xhr.onload = () => {
    startBtn.disabled = false;
    resetBtn.disabled = false;
    let data = {};
    try {
      data = JSON.parse(xhr.responseText || "{}");
    } catch {
      // ignore
    }
    if (xhr.status >= 200 && xhr.status < 300 && data.video) {
      bar.value = 100;
      pct.textContent = "100%";
      statusLbl.textContent = "Upload complete! Redirecting to Studio...";
      StudioApp.toast("Video uploaded and validated.", "success");
      window.location.href = `/studio?video=${encodeURIComponent(data.video.id)}`;
    } else {
      const errMsg = data.detail || `Upload failed (${xhr.status}).`;
      statusLbl.textContent = "Upload failed";
      showError(errMsg);
      StudioApp.toast(errMsg, "error");
    }
  };

  xhr.onerror = () => {
    startBtn.disabled = false;
    resetBtn.disabled = false;
    statusLbl.textContent = "Network error";
    showError("Network error while uploading video.");
  };

  xhr.send(formData);
}

function renderPricingTable(rows) {
  const tbody = document.getElementById("home-pricing-tbody");
  if (!tbody || !rows?.length) return;
  const half = Math.ceil(rows.length / 2);
  const html = [];
  for (let i = 0; i < half; i++) {
    const left = rows[i];
    const right = rows[i + half];
    html.push(`
      <tr>
        <td>${left.range}</td>
        <td><strong>${left.credits}</strong></td>
        <td>${right ? right.range : ""}</td>
        <td>${right ? `<strong>${right.credits}</strong>` : ""}</td>
      </tr>
    `);
  }
  tbody.innerHTML = html.join("");
}

async function loadRecentVideos() {
  if (!StudioApp.user) return;
  try {
    const res = await StudioApp.apiFetch("/api/videos");
    const videos = res.videos || [];
    if (!videos.length) return;
    const section = document.getElementById("recent-videos-section");
    const list = document.getElementById("recent-videos-list");
    section.style.display = "block";
    list.innerHTML = videos.slice(0, 5).map((v) => `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 12px;border-radius:10px;background:rgba(255,255,255,0.03);border:1px solid var(--border-subtle);">
        <div>
          <div style="font-weight:600;font-size:13px;">${StudioApp.escapeHtml(v.original_name)}</div>
          <div style="color:var(--text-muted);font-size:11.5px;">
            ${Number(v.duration).toFixed(1)}s · ${v.width}×${v.height} · ${StudioApp.formatBytes(v.file_size)} · ${v.estimated_credits} credits
          </div>
        </div>
        <a class="btn btn-sm btn-primary" href="/studio?video=${encodeURIComponent(v.id)}">Open Studio</a>
      </div>
    `).join("");
  } catch {
    // ignore
  }
}

(async () => {
  await StudioApp.init("home");
  renderPricingTable(StudioApp.config?.credits?.pricing_table || []);
  await loadRecentVideos();

  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("video-file-input");
  const browseBtn = document.getElementById("browse-files-btn");

  browseBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  dropzone?.addEventListener("click", () => fileInput.click());
  dropzone?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput?.addEventListener("change", () => {
    if (fileInput.files?.[0]) handleFileSelected(fileInput.files[0]);
  });

  dropzone?.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("drag-over");
  });
  dropzone?.addEventListener("dragleave", () => {
    dropzone.classList.remove("drag-over");
  });
  dropzone?.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("drag-over");
    const file = e.dataTransfer?.files?.[0];
    if (file) handleFileSelected(file);
  });

  document.getElementById("upload-reset-btn")?.addEventListener("click", () => {
    selectedFile = null;
    selectedMeta = null;
    fileInput.value = "";
    document.getElementById("upload-meta-card").style.display = "none";
    showError("");
  });

  document.getElementById("start-upload-btn")?.addEventListener("click", uploadWithProgress);
})();
