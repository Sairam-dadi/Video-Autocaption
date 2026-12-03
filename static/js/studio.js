import { StudioApp, syncSliderProgress } from "/static/js/app.js";

const state = {
  video: null,
  captions: [],
  templates: [],
  categories: [],
  selectedCategory: "All",
  style: null,
  hardware: null,
  transcription: null,
  history: [],
  historyIdx: -1,
  isInlineEditing: false,
  inlineEditingId: null,
  searchQuery: "",
  activeAnimId: null,
  autosaveTimer: null,
  styleSaveTimer: null,
  activeExportPoll: null,
  activeGenPoll: null,
};

const ANCHOR_COORDS = {
  "top-left": [0.08, 0.12],
  "top-center": [0.5, 0.12],
  "top-right": [0.92, 0.12],
  "middle-left": [0.08, 0.5],
  "middle-center": [0.5, 0.5],
  "middle-right": [0.92, 0.5],
  "bottom-left": [0.08, 0.85],
  "bottom-center": [0.5, 0.82],
  "bottom-right": [0.92, 0.85],
};

function cloneCaptions(caps) {
  return JSON.parse(JSON.stringify(caps || []));
}

function pushUndoSnapshot() {
  const snap = cloneCaptions(state.captions);
  if (state.historyIdx < state.history.length - 1) {
    state.history = state.history.slice(0, state.historyIdx + 1);
  }
  state.history.push(snap);
  if (state.history.length > 50) state.history.shift();
  state.historyIdx = state.history.length - 1;
  updateUndoRedoButtons();
}

function updateUndoRedoButtons() {
  const undoBtn = document.getElementById("btn-undo");
  const redoBtn = document.getElementById("btn-redo");
  if (undoBtn) undoBtn.disabled = state.historyIdx <= 0;
  if (redoBtn) redoBtn.disabled = state.historyIdx >= state.history.length - 1;
}

function performUndo() {
  if (state.historyIdx <= 0) return;
  state.historyIdx -= 1;
  state.captions = cloneCaptions(state.history[state.historyIdx]);
  updateUndoRedoButtons();
  renderCaptionList();
  renderTimelineSegments();
  scheduleAutosaveCaptions();
}

function performRedo() {
  if (state.historyIdx >= state.history.length - 1) return;
  state.historyIdx += 1;
  state.captions = cloneCaptions(state.history[state.historyIdx]);
  updateUndoRedoButtons();
  renderCaptionList();
  renderTimelineSegments();
  scheduleAutosaveCaptions();
}

function setAutosaveState(label, cls = "chip-success") {
  const pill = document.getElementById("autosave-pill");
  if (!pill) return;
  pill.className = `chip ${cls}`;
  pill.textContent = label;
}

function scheduleAutosaveCaptions() {
  if (!state.video) return;
  setAutosaveState("Saving...", "chip-warning");
  clearTimeout(state.autosaveTimer);
  state.autosaveTimer = setTimeout(async () => {
    try {
      const payload = state.captions.map((c) => ({
        id: c.id,
        start_time: Number(c.start_time) || 0,
        end_time: Math.max((Number(c.start_time) || 0) + 0.1, Number(c.end_time) || 0.2),
        text: String(c.text || ""),
        raw_text: String(c.raw_text || ""),
        words: (c.words || []).map((w) => ({
          word: String(w.word || ""),
          raw_word: String(w.raw_word || ""),
          start: Number(w.start) || 0,
          end: Number(w.end) || 0,
        })),
      }));
      const res = await StudioApp.apiFetch(`/api/videos/${state.video.id}/captions`, {
        method: "PUT",
        body: JSON.stringify({ captions: payload }),
      });
      state.captions = res.captions || [];
      setAutosaveState("Saved", "chip-success");
      renderCaptionList();
      renderTimelineSegments();
    } catch (err) {
      setAutosaveState("Save Error", "chip-warning");
      StudioApp.toast(err.message, "error");
    }
  }, 550);
}

function scheduleSaveStyle() {
  if (!state.video || !state.style) return;
  setAutosaveState("Saving style...", "chip-warning");
  clearTimeout(state.styleSaveTimer);
  state.styleSaveTimer = setTimeout(async () => {
    try {
      await StudioApp.apiFetch(`/api/videos/${state.video.id}/style`, {
        method: "PUT",
        body: JSON.stringify(state.style),
      });
      setAutosaveState("Saved", "chip-success");
    } catch (err) {
      StudioApp.toast(err.message, "error");
    }
  }, 350);
}

function findActiveCaption(t) {
  for (const cap of state.captions) {
    if (t >= cap.start_time && t <= cap.end_time) {
      const words = cap.words || [];
      let activeWord = -1;
      for (let i = 0; i < words.length; i++) {
        if (t >= words[i].start && t <= words[i].end) {
          activeWord = i;
          break;
        }
      }
      if (activeWord === -1 && words.length) {
        for (let i = 0; i < words.length; i++) {
          if (words[i].start <= t) activeWord = i;
        }
      }
      return { cap, activeWord };
    }
  }
  return { cap: null, activeWord: -1 };
}

function hexToRgba(hex, alpha) {
  const clean = (hex || "#000000").replace("#", "");
  if (clean.length !== 6) return `rgba(0,0,0,${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function applyOverlayPosition(box) {
  const st = state.style;
  if (!st) return;
  const anchor = st.anchor || "bottom-center";
  const [vA, hA] = anchor.split("-");
  let tx = "-50%";
  if (hA === "left") tx = "0%";
  else if (hA === "right") tx = "-100%";
  let ty = "-100%";
  if (vA === "top") ty = "0%";
  else if (vA === "middle") ty = "-50%";
  box.style.left = `${(st.x ?? 0.5) * 100}%`;
  box.style.top = `${(st.y ?? 0.82) * 100}%`;
  box.style.transform = `translate(${tx}, ${ty})`;
}

function renderCaptionOverlay(currentTime) {
  const box = document.getElementById("caption-box-draggable");
  const canvasBox = document.getElementById("video-canvas-box");
  if (!box || !canvasBox || !state.style) return;

  if (state.isInlineEditing) return;

  const { cap, activeWord } = findActiveCaption(currentTime);
  if (!cap || !cap.text.trim()) {
    box.style.display = "none";
    state.activeAnimId = null;
    return;
  }

  box.style.display = "inline-flex";
  box.dataset.captionId = cap.id;
  applyOverlayPosition(box);

  const st = state.style;
  const rect = canvasBox.getBoundingClientRect();
  const canvasH = Math.max(180, rect.height || 360);
  const scale = canvasH / 720;
  const fontSizePx = Math.max(11, Math.round((st.font_size || 44) * scale));
  const strokePx = (st.outline_width || 0) * scale;
  const shadowInt = st.shadow_intensity || 0;

  box.style.fontFamily = `"${st.font_family}", sans-serif`;
  box.style.fontSize = `${fontSizePx}px`;
  box.style.lineHeight = String(st.line_spacing || 1.15);
  box.style.letterSpacing = `${(st.letter_spacing || 0) * scale}px`;
  box.style.textAlign = st.text_align || "center";
  box.style.maxWidth = `${st.max_width_pct || 84}%`;
  box.style.textTransform = st.uppercase ? "uppercase" : "none";
  box.style.webkitTextStroke = strokePx > 0 ? `${Math.max(0.5, strokePx)}px ${st.outline_color || "#000"}` : "0px";
  box.style.paintOrder = "stroke fill";
  box.style.textShadow = shadowInt > 0
    ? `0 ${Math.max(1, Math.round(3 * scale))}px ${Math.max(2, Math.round(6 * shadowInt * scale))}px ${hexToRgba(st.shadow_color || "#000000", Math.min(0.95, shadowInt))}`
    : "none";

  if (st.background_box && (st.background_opacity || 0) > 0) {
    box.style.backgroundColor = hexToRgba(st.background_color || "#000000", st.background_opacity);
    box.style.padding = `${Math.max(4, Math.round(fontSizePx * 0.24))}px ${Math.max(8, Math.round(fontSizePx * 0.42))}px`;
    box.style.borderRadius = `${Math.round((st.border_radius || 8) * scale)}px`;
  } else {
    box.style.backgroundColor = "transparent";
    box.style.padding = "4px 6px";
    box.style.borderRadius = "6px";
  }

  // Trigger entrance animation when entering a new caption line
  if (state.activeAnimId !== cap.id) {
    state.activeAnimId = cap.id;
    const anim = st.animation || "none";
    box.style.animation = "none";
    if (anim !== "none" && !StudioApp.prefs.reduce_motion) {
      void box.offsetWidth;
      const animName = anim === "fade" ? "capAnimFade" : anim === "pop" ? "capAnimPop" : "capAnimSlide";
      box.style.animation = `${animName} 0.18s ease-out`;
    }
  }

  // Wrap words into lines matching words_per_line
  const words = cap.words && cap.words.length
    ? cap.words
    : cap.text.split(/\s+/).filter(Boolean).map((w) => ({ word: w }));
  const wpl = Math.max(1, Number(st.words_per_line || 4));
  const hlMode = st.word_highlight || "color";
  const lineHtml = [];
  for (let i = 0; i < words.length; i += wpl) {
    const chunk = words.slice(i, i + wpl);
    const spans = chunk.map((w, offset) => {
      const globalIdx = i + offset;
      const isAct = globalIdx === activeWord && hlMode !== "none";
      const color = isAct ? (st.highlight_color || "#FFE600") : (st.text_color || "#FFFFFF");
      const cls = isAct && hlMode === "pop" ? "cap-word active-pop" : "cap-word";
      const glow = isAct && hlMode === "glow"
        ? `text-shadow: 0 0 ${Math.round(14 * scale)}px ${st.highlight_color}, 0 0 ${Math.round(28 * scale)}px ${st.highlight_color};`
        : "";
      return `<span class="${cls}" style="color:${color};${glow}">${StudioApp.escapeHtml(w.word)}</span>`;
    }).join(" ");
    lineHtml.push(`<div>${spans}</div>`);
  }
  box.innerHTML = lineHtml.join("");
}

function startInlineVideoEdit() {
  const box = document.getElementById("caption-box-draggable");
  const video = document.getElementById("studio-video");
  if (!box || !video || !state.captions.length) return;
  const { cap } = findActiveCaption(video.currentTime);
  if (!cap) return;

  video.pause();
  state.isInlineEditing = true;
  state.inlineEditingId = cap.id;

  const input = document.createElement("input");
  input.type = "text";
  input.className = "caption-inline-editor";
  input.value = cap.text;
  box.innerHTML = "";
  box.appendChild(input);
  input.focus();
  input.select();

  const finish = (commit) => {
    if (!state.isInlineEditing) return;
    state.isInlineEditing = false;
    state.inlineEditingId = null;
    if (commit) {
      const nextText = input.value.trim();
      if (nextText && nextText !== cap.text) {
        pushUndoSnapshot();
        cap.text = nextText;
        cap.words = []; // Server & reconciler recompute word timings proportionally
        renderCaptionList();
        renderTimelineSegments();
        scheduleAutosaveCaptions();
      }
    }
    renderCaptionOverlay(video.currentTime);
  };

  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") {
      e.preventDefault();
      finish(true);
    } else if (e.key === "Escape") {
      e.preventDefault();
      finish(false);
    }
  });
  input.addEventListener("blur", () => finish(true), { once: true });
}

function setupDragPositioning() {
  const box = document.getElementById("caption-box-draggable");
  const canvasBox = document.getElementById("video-canvas-box");
  const snapV = document.getElementById("snap-line-v");
  const snapH = document.getElementById("snap-line-h");
  if (!box || !canvasBox) return;

  let dragging = false;

  box.addEventListener("pointerdown", (e) => {
    if (state.isInlineEditing || e.detail >= 2) return;
    dragging = true;
    box.classList.add("dragging");
    box.setPointerCapture(e.pointerId);
    e.preventDefault();
  });

  box.addEventListener("pointermove", (e) => {
    if (!dragging || !state.style) return;
    const rect = canvasBox.getBoundingClientRect();
    let nx = (e.clientX - rect.left) / rect.width;
    let ny = (e.clientY - rect.top) / rect.height;
    nx = Math.max(0.05, Math.min(0.95, nx));
    ny = Math.max(0.05, Math.min(0.95, ny));

    const snapEnabled = document.getElementById("style-snap-toggle")?.checked ?? true;
    let snappedX = false;
    let snappedY = false;
    if (snapEnabled) {
      if (Math.abs(nx - 0.5) < 0.028) {
        nx = 0.5;
        snappedX = true;
      }
      if (Math.abs(ny - 0.5) < 0.028) {
        ny = 0.5;
        snappedY = true;
      }
    }
    snapV?.classList.toggle("active", snappedX);
    snapH?.classList.toggle("active", snappedY);

    state.style.x = Number(nx.toFixed(3));
    state.style.y = Number(ny.toFixed(3));
    syncStyleControlsFromState();
    applyOverlayPosition(box);
  });

  const endDrag = () => {
    if (!dragging) return;
    dragging = false;
    box.classList.remove("dragging");
    snapV?.classList.remove("active");
    snapH?.classList.remove("active");
    scheduleSaveStyle();
  };
  box.addEventListener("pointerup", endDrag);
  box.addEventListener("pointercancel", endDrag);
  box.addEventListener("dblclick", (e) => {
    e.stopPropagation();
    startInlineVideoEdit();
  });
}

function renderTimelineSegments() {
  const segWrap = document.getElementById("timeline-segments");
  if (!segWrap || !state.video) return;
  const dur = Math.max(0.1, Number(state.video.duration) || 1);
  const video = document.getElementById("studio-video");
  const cur = video ? video.currentTime : 0;

  segWrap.innerHTML = state.captions.map((c) => {
    const left = Math.max(0, Math.min(100, (c.start_time / dur) * 100));
    const width = Math.max(0.8, Math.min(100 - left, ((c.end_time - c.start_time) / dur) * 100));
    const active = cur >= c.start_time && cur <= c.end_time ? "active" : "";
    return `<div class="timeline-segment ${active}" style="left:${left}%;width:${width}%;">${StudioApp.escapeHtml(c.text)}</div>`;
  }).join("");
}

function renderCaptionList() {
  const listEl = document.getElementById("captions-list");
  if (!listEl) return;
  const q = state.searchQuery.trim().toLowerCase();
  const filtered = q
    ? state.captions.filter((c) => c.text.toLowerCase().includes(q) || (c.raw_text || "").toLowerCase().includes(q))
    : state.captions;

  if (!filtered.length) {
    listEl.innerHTML = `<p style="color:var(--text-muted);font-size:12.5px;margin:8px 0;">${q ? "No captions match your search." : "No captions yet. Click Generate or + Add."}</p>`;
    return;
  }

  const video = document.getElementById("studio-video");
  const curTime = video ? video.currentTime : 0;

  listEl.innerHTML = filtered.map((c, idx) => {
    const isCur = curTime >= c.start_time && curTime <= c.end_time;
    const hasRawDiff = c.raw_text && c.raw_text !== c.text;
    return `
      <div class="caption-card ${isCur ? "current" : ""}" data-cap-id="${c.id}">
        <div class="caption-time-row">
          <button type="button" class="btn btn-sm btn-ghost" data-jump-cap="${c.id}" title="Jump to caption" style="padding:2px 6px;">▶</button>
          <input type="number" step="0.1" min="0" class="time-input" data-cap-start="${c.id}" value="${Number(c.start_time).toFixed(2)}" aria-label="Start time" />
          <span style="color:var(--text-muted);">→</span>
          <input type="number" step="0.1" min="0.1" class="time-input" data-cap-end="${c.id}" value="${Number(c.end_time).toFixed(2)}" aria-label="End time" />
          <div style="margin-left:auto;display:flex;gap:4px;">
            <button type="button" class="btn btn-sm btn-ghost" data-split-cap="${c.id}" title="Split caption" style="padding:3px 6px;font-size:11px;">Split</button>
            ${idx < filtered.length - 1 ? `<button type="button" class="btn btn-sm btn-ghost" data-merge-cap="${c.id}" title="Merge with next" style="padding:3px 6px;font-size:11px;">Merge</button>` : ""}
            <button type="button" class="btn btn-sm btn-danger" data-del-cap="${c.id}" title="Delete caption" style="padding:3px 7px;font-size:11px;">✕</button>
          </div>
        </div>
        <textarea class="textarea" rows="2" data-cap-text="${c.id}" style="padding:7px 9px;font-size:13px;">${StudioApp.escapeHtml(c.text)}</textarea>
        ${hasRawDiff ? `<div style="font-size:11px;color:var(--text-muted);">Raw ASR: ${StudioApp.escapeHtml(c.raw_text)}</div>` : ""}
      </div>
    `;
  }).join("");

  listEl.querySelectorAll("[data-jump-cap]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cap = state.captions.find((x) => x.id === btn.dataset.jumpCap);
      if (cap && video) {
        video.currentTime = cap.start_time + 0.02;
      }
    });
  });

  listEl.querySelectorAll("[data-cap-start]").forEach((inp) => {
    inp.addEventListener("change", () => {
      const cap = state.captions.find((x) => x.id === inp.dataset.capStart);
      if (!cap) return;
      pushUndoSnapshot();
      cap.start_time = Math.max(0, parseFloat(inp.value) || 0);
      if (cap.end_time <= cap.start_time) cap.end_time = cap.start_time + 0.3;
      scheduleAutosaveCaptions();
    });
  });

  listEl.querySelectorAll("[data-cap-end]").forEach((inp) => {
    inp.addEventListener("change", () => {
      const cap = state.captions.find((x) => x.id === inp.dataset.capEnd);
      if (!cap) return;
      pushUndoSnapshot();
      cap.end_time = Math.max(cap.start_time + 0.1, parseFloat(inp.value) || cap.start_time + 0.5);
      scheduleAutosaveCaptions();
    });
  });

  listEl.querySelectorAll("[data-cap-text]").forEach((ta) => {
    let before = ta.value;
    ta.addEventListener("focus", () => { before = ta.value; });
    ta.addEventListener("input", () => {
      const cap = state.captions.find((x) => x.id === ta.dataset.capText);
      if (!cap) return;
      cap.text = ta.value;
      cap.words = [];
      if (video) renderCaptionOverlay(video.currentTime);
      scheduleAutosaveCaptions();
    });
    ta.addEventListener("blur", () => {
      if (ta.value !== before) {
        // Save undo point for completed text edit
        const snap = cloneCaptions(state.captions);
        state.history.push(snap);
        state.historyIdx = state.history.length - 1;
        updateUndoRedoButtons();
      }
    });
  });

  listEl.querySelectorAll("[data-del-cap]").forEach((btn) => {
    btn.addEventListener("click", () => {
      pushUndoSnapshot();
      state.captions = state.captions.filter((x) => x.id !== btn.dataset.delCap);
      renderCaptionList();
      renderTimelineSegments();
      scheduleAutosaveCaptions();
    });
  });

  listEl.querySelectorAll("[data-split-cap]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        pushUndoSnapshot();
        const res = await StudioApp.apiFetch(`/api/videos/${state.video.id}/captions/${btn.dataset.splitCap}/split`, {
          method: "POST",
          body: JSON.stringify({}),
        });
        state.captions = res.captions || [];
        renderCaptionList();
        renderTimelineSegments();
        StudioApp.toast("Caption split.", "success");
      } catch (err) {
        StudioApp.toast(err.message, "error");
      }
    });
  });

  listEl.querySelectorAll("[data-merge-cap]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const idx = state.captions.findIndex((x) => x.id === btn.dataset.mergeCap);
      if (idx < 0 || idx >= state.captions.length - 1) return;
      const nextCap = state.captions[idx + 1];
      try {
        pushUndoSnapshot();
        const res = await StudioApp.apiFetch(`/api/videos/${state.video.id}/captions/merge`, {
          method: "POST",
          body: JSON.stringify({ caption_ids: [state.captions[idx].id, nextCap.id] }),
        });
        state.captions = res.captions || [];
        renderCaptionList();
        renderTimelineSegments();
        StudioApp.toast("Captions merged.", "success");
      } catch (err) {
        StudioApp.toast(err.message, "error");
      }
    });
  });
}

function renderTemplatesPanel() {
  const catWrap = document.getElementById("template-cat-pills");
  const grid = document.getElementById("template-grid");
  if (!catWrap || !grid) return;

  const cats = ["All", ...state.categories];
  catWrap.innerHTML = cats.map((c) => `
    <button type="button" class="cat-pill ${state.selectedCategory === c ? "active" : ""}" data-cat="${StudioApp.escapeHtml(c)}">${StudioApp.escapeHtml(c)}</button>
  `).join("");

  catWrap.querySelectorAll("[data-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedCategory = btn.dataset.cat;
      renderTemplatesPanel();
    });
  });

  const visible = state.selectedCategory === "All"
    ? state.templates
    : state.templates.filter((t) => t.category === state.selectedCategory);

  grid.innerHTML = visible.map((t) => {
    const selected = state.style?.template_id === t.id ? "selected" : "";
    const bgStyle = t.background_box
      ? `background:${hexToRgba(t.background_color, t.background_opacity || 0.7)};padding:3px 8px;border-radius:${Math.min(10, t.border_radius || 6)}px;`
      : "";
    const strokeStyle = t.outline_width > 0 ? `-webkit-text-stroke:1px ${t.outline_color};paint-order:stroke fill;` : "";
    return `
      <button type="button" class="template-card ${selected}" data-tpl-id="${StudioApp.escapeHtml(t.id)}">
        <div class="template-preview-box">
          <span style="font-family:'${StudioApp.escapeHtml(t.font_family)}',sans-serif;font-size:15px;font-weight:700;color:${t.text_color};text-transform:${t.uppercase ? "uppercase" : "none"};${bgStyle}${strokeStyle}">
            Sample <span style="color:${t.highlight_color};">Caption</span>
          </span>
        </div>
        <div>
          <div style="font-weight:700;font-size:12.5px;color:var(--text-primary);">${StudioApp.escapeHtml(t.name)}</div>
          <div style="font-size:11px;color:var(--text-muted);">${StudioApp.escapeHtml(t.category)} · ${StudioApp.escapeHtml(t.animation)}</div>
        </div>
      </button>
    `;
  }).join("");

  grid.querySelectorAll("[data-tpl-id]").forEach((card) => {
    card.addEventListener("click", () => {
      const tpl = state.templates.find((x) => x.id === card.dataset.tplId);
      if (!tpl) return;
      state.style = { ...tpl, template_id: tpl.id };
      syncStyleControlsFromState();
      renderTemplatesPanel();
      const video = document.getElementById("studio-video");
      if (video) renderCaptionOverlay(video.currentTime);
      scheduleSaveStyle();
      StudioApp.toast(`Applied "${tpl.name}" template.`, "success", 2400);
    });
  });
}

function populateFontDropdown(filter = "") {
  const select = document.getElementById("style-font-family");
  if (!select) return;
  const q = filter.trim().toLowerCase();
  const fonts = (StudioApp.fonts || []).filter(
    (f) => !q || f.name.toLowerCase().includes(q) || f.id.toLowerCase().includes(q)
  );
  select.innerHTML = fonts.map((f) => `<option value="${StudioApp.escapeHtml(f.id)}">${StudioApp.escapeHtml(f.name)}</option>`).join("");
  if (state.style?.font_family) {
    const match = fonts.find((f) => f.id.toLowerCase() === state.style.font_family.toLowerCase());
    if (match) select.value = match.id;
  }
}

function syncStyleControlsFromState() {
  const st = state.style;
  if (!st) return;

  const setRange = (id, val, labelId, suffix = "") => {
    const el = document.getElementById(id);
    if (el) {
      el.value = String(val);
      syncSliderProgress(el);
    }
    const lbl = document.getElementById(labelId);
    if (lbl) lbl.textContent = `${val}${suffix}`;
  };

  const setColor = (id, val, hexId) => {
    const el = document.getElementById(id);
    if (el) el.value = val;
    const h = document.getElementById(hexId);
    if (h) h.textContent = String(val).toUpperCase();
  };

  populateFontDropdown(document.getElementById("style-font-search")?.value || "");
  setRange("style-font-size", st.font_size, "val-font-size", "px");
  setColor("style-text-color", st.text_color, "hex-text-color");
  setColor("style-highlight-color", st.highlight_color, "hex-highlight-color");
  setColor("style-outline-color", st.outline_color, "hex-outline-color");
  setColor("style-shadow-color", st.shadow_color, "hex-shadow-color");
  setRange("style-outline-width", st.outline_width, "val-outline-width");
  setRange("style-shadow-intensity", st.shadow_intensity, "val-shadow-intensity");
  setRange("style-letter-spacing", st.letter_spacing, "val-letter-spacing");
  setRange("style-line-spacing", st.line_spacing, "val-line-spacing");
  setRange("style-max-width", st.max_width_pct, "val-max-width", "%");
  document.getElementById("style-animation").value = st.animation || "none";
  document.getElementById("style-word-highlight").value = st.word_highlight || "color";
  document.getElementById("style-text-align").value = st.text_align || "center";
  document.getElementById("style-wpl").value = String(st.words_per_line || 4);
  document.getElementById("style-uppercase").checked = Boolean(st.uppercase);
  document.getElementById("style-bg-box").checked = Boolean(st.background_box);
  document.getElementById("style-bg-controls").style.display = st.background_box ? "flex" : "none";
  setColor("style-bg-color", st.background_color || "#000000", "hex-bg-color");
  setRange("style-bg-opacity", st.background_opacity ?? 0.6, "val-bg-opacity");
  setRange("style-border-radius", st.border_radius ?? 10, "val-border-radius", "px");

  document.getElementById("style-pos-x").value = String(Math.round((st.x ?? 0.5) * 100));
  document.getElementById("style-pos-y").value = String(Math.round((st.y ?? 0.82) * 100));
  document.querySelectorAll("#anchor-grid .anchor-cell").forEach((cell) => {
    cell.classList.toggle("active", cell.dataset.anchor === (st.anchor || "bottom-center"));
  });
}

function bindStyleControls() {
  const video = document.getElementById("studio-video");
  const refreshOverlay = () => {
    if (video) renderCaptionOverlay(video.currentTime);
    scheduleSaveStyle();
  };

  document.getElementById("style-font-search")?.addEventListener("input", (e) => {
    populateFontDropdown(e.target.value);
  });
  document.getElementById("style-font-family")?.addEventListener("change", (e) => {
    state.style.font_family = e.target.value;
    refreshOverlay();
  });

  const bindRange = (id, key, labelId, suffix = "", asInt = false) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("input", () => {
      const val = asInt ? parseInt(el.value, 10) : parseFloat(el.value);
      state.style[key] = val;
      syncSliderProgress(el);
      const lbl = document.getElementById(labelId);
      if (lbl) lbl.textContent = `${val}${suffix}`;
      refreshOverlay();
    });
  };
  bindRange("style-font-size", "font_size", "val-font-size", "px", true);
  bindRange("style-outline-width", "outline_width", "val-outline-width", "");
  bindRange("style-shadow-intensity", "shadow_intensity", "val-shadow-intensity", "");
  bindRange("style-letter-spacing", "letter_spacing", "val-letter-spacing", "");
  bindRange("style-line-spacing", "line_spacing", "val-line-spacing", "");
  bindRange("style-max-width", "max_width_pct", "val-max-width", "%", true);
  bindRange("style-bg-opacity", "background_opacity", "val-bg-opacity", "");
  bindRange("style-border-radius", "border_radius", "val-border-radius", "px", true);

  const bindColor = (id, key, hexId) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("input", () => {
      state.style[key] = el.value;
      const h = document.getElementById(hexId);
      if (h) h.textContent = el.value.toUpperCase();
      refreshOverlay();
    });
  };
  bindColor("style-text-color", "text_color", "hex-text-color");
  bindColor("style-highlight-color", "highlight_color", "hex-highlight-color");
  bindColor("style-outline-color", "outline_color", "hex-outline-color");
  bindColor("style-shadow-color", "shadow_color", "hex-shadow-color");
  bindColor("style-bg-color", "background_color", "hex-bg-color");

  const bindSelect = (id, key, asInt = false) => {
    document.getElementById(id)?.addEventListener("change", (e) => {
      state.style[key] = asInt ? Math.max(1, Math.min(12, parseInt(e.target.value, 10) || 4)) : e.target.value;
      refreshOverlay();
    });
  };
  bindSelect("style-animation", "animation");
  bindSelect("style-word-highlight", "word_highlight");
  bindSelect("style-text-align", "text_align");
  bindSelect("style-wpl", "words_per_line", true);

  document.getElementById("style-uppercase")?.addEventListener("change", (e) => {
    state.style.uppercase = e.target.checked;
    refreshOverlay();
  });
  document.getElementById("style-bg-box")?.addEventListener("change", (e) => {
    state.style.background_box = e.target.checked;
    if (e.target.checked && (!state.style.background_opacity || state.style.background_opacity <= 0)) {
      state.style.background_opacity = 0.65;
    }
    syncStyleControlsFromState();
    refreshOverlay();
  });

  document.querySelectorAll("#anchor-grid .anchor-cell").forEach((cell) => {
    cell.addEventListener("click", () => {
      const anchor = cell.dataset.anchor;
      const coords = ANCHOR_COORDS[anchor] || [0.5, 0.82];
      state.style.anchor = anchor;
      state.style.x = coords[0];
      state.style.y = coords[1];
      syncStyleControlsFromState();
      refreshOverlay();
    });
  });

  document.getElementById("style-pos-x")?.addEventListener("change", (e) => {
    const pct = Math.max(5, Math.min(95, Number(e.target.value) || 50));
    state.style.x = Number((pct / 100).toFixed(3));
    refreshOverlay();
  });
  document.getElementById("style-pos-y")?.addEventListener("change", (e) => {
    const pct = Math.max(5, Math.min(95, Number(e.target.value) || 82));
    state.style.y = Number((pct / 100).toFixed(3));
    refreshOverlay();
  });

  document.getElementById("style-snap-toggle")?.addEventListener("change", (e) => {
    StudioApp.savePrefs({ snap_to_center: e.target.checked });
  });
  document.getElementById("style-safe-toggle")?.addEventListener("change", (e) => {
    StudioApp.savePrefs({ show_safe_area: e.target.checked });
    document.getElementById("safe-area-guide")?.classList.toggle("visible", e.target.checked);
  });
}

function renderTranscriptionReview() {
  const card = document.getElementById("transcription-review-card");
  if (!card || !state.transcription || state.transcription.status !== "completed") {
    if (card) card.style.display = "none";
    return;
  }
  card.style.display = "flex";
  document.getElementById("review-lang-chip").textContent =
    `${(state.transcription.detected_language || "en").toUpperCase()}${state.transcription.transliteration_applied ? " → Romanized" : ""}`;
  document.getElementById("review-raw-text").textContent = state.transcription.raw_text || "(empty)";
  document.getElementById("review-roman-text").textContent = state.transcription.romanized_text || "(empty)";
}

async function generateCaptionsFlow() {
  if (!state.video) return;
  const btn = document.getElementById("btn-generate-captions");
  const progCard = document.getElementById("gen-progress-card");
  const errCard = document.getElementById("gen-error-card");
  const progBar = document.getElementById("gen-progress-bar");
  const stageLbl = document.getElementById("gen-stage-label");
  const pctLbl = document.getElementById("gen-pct-label");

  errCard.style.display = "none";
  progCard.style.display = "block";
  progBar.value = 5;
  stageLbl.textContent = "Starting generation...";
  pctLbl.textContent = "5%";
  btn.disabled = true;

  const model_name = document.getElementById("gen-model").value;
  const language = document.getElementById("gen-language").value;
  const romanize_telugu = document.getElementById("gen-romanize").checked;
  const words_per_line = Math.max(1, Math.min(12, parseInt(document.getElementById("gen-wpl").value, 10) || 4));
  const idempotency_key = crypto.randomUUID ? crypto.randomUUID() : String(Date.now());

  try {
    const startRes = await StudioApp.apiFetch(`/api/videos/${state.video.id}/generate`, {
      method: "POST",
      body: JSON.stringify({ model_name, language, romanize_telugu, words_per_line, idempotency_key }),
    });
    if (startRes.balance != null) StudioApp.updateCreditsDisplay(startRes.balance);
    const jobId = startRes.job.id;

    clearInterval(state.activeGenPoll);
    state.activeGenPoll = setInterval(async () => {
      try {
        const poll = await StudioApp.apiFetch(`/api/jobs/${jobId}`);
        const job = poll.job;
        if (poll.balance != null) StudioApp.updateCreditsDisplay(poll.balance);
        progBar.value = job.progress || 0;
        pctLbl.textContent = `${Math.round(job.progress || 0)}%`;
        stageLbl.textContent = String(job.stage || "processing").replace(/_/g, " ");

        if (job.status === "completed") {
          clearInterval(state.activeGenPoll);
          btn.disabled = false;
          btn.textContent = "Regenerate Captions";
          const refreshed = await StudioApp.apiFetch(`/api/videos/${state.video.id}`);
          state.captions = refreshed.captions || [];
          state.transcription = refreshed.transcription || null;
          pushUndoSnapshot();
          renderCaptionList();
          renderTimelineSegments();
          renderTranscriptionReview();
          StudioApp.toast("Captions generated and synchronized!", "success");
        } else if (job.status === "failed") {
          clearInterval(state.activeGenPoll);
          btn.disabled = false;
          progCard.style.display = "none";
          errCard.style.display = "block";
          errCard.textContent = `${job.error_message || "Generation failed."} Credits were refunded automatically.`;
          StudioApp.toast("Generation failed. Credits refunded.", "error");
        }
      } catch (pollErr) {
        clearInterval(state.activeGenPoll);
        btn.disabled = false;
        progCard.style.display = "none";
        errCard.style.display = "block";
        errCard.textContent = pollErr.status === 401
          ? "Session expired or server restarted. Please sign in again and retry."
          : pollErr.message;
      }
    }, 1000);
  } catch (err) {
    btn.disabled = false;
    progCard.style.display = "none";
    errCard.style.display = "block";
    errCard.textContent = err.message;
    StudioApp.toast(err.message, "error");
  }
}

async function startExportFlow() {
  if (!state.video) return;
  const fmt = document.getElementById("export-format").value;
  const quality = document.getElementById("export-quality").value;
  const encoder_mode = document.getElementById("export-encoder").value;
  const btn = document.getElementById("btn-export-start");
  const dlBtn = document.getElementById("btn-export-download");
  const progWrap = document.getElementById("export-progress-wrap");
  const progBar = document.getElementById("export-progress-bar");
  const statusTxt = document.getElementById("export-status-text");
  const estChip = document.getElementById("dock-est-chip");

  dlBtn.style.display = "none";
  progWrap.style.display = "flex";
  progBar.value = 5;
  statusTxt.textContent = "Starting...";
  btn.disabled = true;

  try {
    const startRes = await StudioApp.apiFetch(`/api/videos/${state.video.id}/export`, {
      method: "POST",
      body: JSON.stringify({ format: fmt, quality, encoder_mode, allow_cpu_fallback: true }),
    });
    if (startRes.fallback_used && startRes.encoder_notice) {
      StudioApp.toast(startRes.encoder_notice, "warning");
    }
    if (startRes.estimated_size_bytes) {
      estChip.style.display = "inline-flex";
      estChip.textContent = `Est: ${StudioApp.formatBytes(startRes.estimated_size_bytes)}`;
    }

    const jobId = startRes.job.id;
    const exportId = startRes.export.id;

    clearInterval(state.activeExportPoll);
    state.activeExportPoll = setInterval(async () => {
      try {
        const poll = await StudioApp.apiFetch(`/api/jobs/${jobId}`);
        const job = poll.job;
        const pct = Math.round(job.progress || 0);
        progBar.value = pct;
        statusTxt.textContent = `${pct}% · ${job.result?.encoder_used || encoder_mode}`;

        if (job.status === "completed") {
          clearInterval(state.activeExportPoll);
          btn.disabled = false;
          statusTxt.textContent = `Ready (${StudioApp.formatBytes(job.result?.file_size || 0)})`;
          dlBtn.href = `/api/exports/${exportId}/download`;
          dlBtn.style.display = "inline-flex";
          dlBtn.textContent = `Download .${fmt.toUpperCase()}`;
          StudioApp.toast(`${fmt.toUpperCase()} export complete!`, "success");
        } else if (job.status === "failed") {
          clearInterval(state.activeExportPoll);
          btn.disabled = false;
          statusTxt.textContent = "Export failed";
          StudioApp.toast(job.error_message || "Export failed.", "error");
        }
      } catch (e) {
        clearInterval(state.activeExportPoll);
        btn.disabled = false;
        StudioApp.toast(e.message, "error");
      }
    }, 700);
  } catch (err) {
    btn.disabled = false;
    progWrap.style.display = "none";
    StudioApp.toast(err.message, "error");
  }
}

function setupPlaybackAndShortcuts() {
  const video = document.getElementById("studio-video");
  const playBtn = document.getElementById("btn-play-pause");
  const timeEl = document.getElementById("time-readout");
  const track = document.getElementById("timeline-track");
  const playhead = document.getElementById("timeline-playhead");
  const viewport = document.getElementById("preview-viewport-wrap");

  if (!video) return;

  const togglePlay = () => {
    if (video.paused) video.play().catch(() => {});
    else video.pause();
  };

  playBtn?.addEventListener("click", togglePlay);
  document.getElementById("btn-seek-back")?.addEventListener("click", () => {
    video.currentTime = Math.max(0, video.currentTime - 5);
  });
  document.getElementById("btn-seek-fwd")?.addEventListener("click", () => {
    video.currentTime = Math.min(video.duration || 120, video.currentTime + 5);
  });
  document.getElementById("playback-speed")?.addEventListener("change", (e) => {
    video.playbackRate = parseFloat(e.target.value) || 1;
  });
  document.getElementById("btn-fullscreen")?.addEventListener("click", () => {
    if (!document.fullscreenElement) viewport?.requestFullscreen?.();
    else document.exitFullscreen?.();
  });

  video.addEventListener("play", () => { if (playBtn) playBtn.textContent = "⏸ Pause"; });
  video.addEventListener("pause", () => { if (playBtn) playBtn.textContent = "▶ Play"; });

  track?.addEventListener("click", (e) => {
    const rect = track.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    if (video.duration) video.currentTime = ratio * video.duration;
  });

  // 60fps overlay sync loop
  const tick = () => {
    const dur = video.duration || state.video?.duration || 0;
    const cur = video.currentTime || 0;
    if (timeEl) timeEl.textContent = `${StudioApp.formatDuration(cur)} / ${StudioApp.formatDuration(dur)}`;
    if (playhead && dur > 0) playhead.style.left = `${(cur / dur) * 100}%`;
    renderCaptionOverlay(cur);
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);

  // Keyboard shortcuts (never hijack text inputs)
  document.addEventListener("keydown", (e) => {
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    const isTyping = tag === "input" || tag === "textarea" || tag === "select" || state.isInlineEditing;
    if (isTyping) return;

    if (e.code === "Space") {
      e.preventDefault();
      togglePlay();
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      video.currentTime = Math.max(0, video.currentTime - (e.shiftKey ? 5 : 1));
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      video.currentTime = Math.min(video.duration || 120, video.currentTime + (e.shiftKey ? 5 : 1));
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      if (e.shiftKey) performRedo();
      else performUndo();
    } else if (e.key.toLowerCase() === "f") {
      e.preventDefault();
      if (!document.fullscreenElement) viewport?.requestFullscreen?.();
      else document.exitFullscreen?.();
    }
  });
}

function setupTabsAndCaptionsToolbar() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-panel-${target}`));
    });
  });

  document.getElementById("btn-undo")?.addEventListener("click", performUndo);
  document.getElementById("btn-redo")?.addEventListener("click", performRedo);

  document.getElementById("captions-search")?.addEventListener("input", (e) => {
    state.searchQuery = e.target.value;
    renderCaptionList();
  });

  document.getElementById("btn-toggle-find-replace")?.addEventListener("click", () => {
    const bar = document.getElementById("find-replace-bar");
    bar.style.display = bar.style.display === "none" ? "flex" : "none";
  });

  document.getElementById("btn-run-replace")?.addEventListener("click", async () => {
    const find_text = document.getElementById("fr-find").value;
    const replace_text = document.getElementById("fr-replace").value;
    const case_sensitive = document.getElementById("fr-case").checked;
    if (!find_text) return;
    try {
      pushUndoSnapshot();
      const res = await StudioApp.apiFetch(`/api/videos/${state.video.id}/captions/search-replace`, {
        method: "POST",
        body: JSON.stringify({ find_text, replace_text, case_sensitive }),
      });
      state.captions = res.captions || [];
      renderCaptionList();
      renderTimelineSegments();
      StudioApp.toast(`Replaced ${res.replacements} match(es).`, "success");
    } catch (err) {
      StudioApp.toast(err.message, "error");
    }
  });

  document.getElementById("btn-add-caption")?.addEventListener("click", () => {
    const video = document.getElementById("studio-video");
    const cur = video ? video.currentTime : 0;
    const dur = state.video?.duration || 10;
    const start = Math.min(Math.max(0, cur), Math.max(0, dur - 0.5));
    const end = Math.min(dur, start + 2.0);
    pushUndoSnapshot();
    state.captions.push({
      id: (crypto.randomUUID && crypto.randomUUID()) || String(Date.now()),
      start_time: Number(start.toFixed(2)),
      end_time: Number(end.toFixed(2)),
      text: "New caption line",
      raw_text: "",
      words: [],
    });
    renderCaptionList();
    renderTimelineSegments();
    scheduleAutosaveCaptions();
  });
}

async function loadStudioVideo(videoId) {
  const [vidData, tplData] = await Promise.all([
    StudioApp.apiFetch(`/api/videos/${videoId}`),
    StudioApp.apiFetch("/api/templates"),
  ]);
  state.video = vidData.video;
  state.captions = vidData.captions || [];
  state.transcription = vidData.transcription || null;
  state.hardware = vidData.hardware || {};
  state.style = vidData.video.style;
  state.templates = tplData.templates || [];
  state.categories = tplData.categories || [];

  pushUndoSnapshot();

  document.getElementById("studio-empty-state").style.display = "none";
  document.getElementById("studio-main").style.display = "flex";

  document.getElementById("studio-video-title").textContent = state.video.original_name;
  document.getElementById("studio-video-specs").textContent = `${state.video.width}×${state.video.height} · ${Number(state.video.duration).toFixed(1)}s`;
  document.getElementById("gen-cost-chip").textContent = `${state.video.estimated_credits} credits`;

  const canvasBox = document.getElementById("video-canvas-box");
  canvasBox.style.aspectRatio = `${state.video.width} / ${state.video.height}`;

  const videoEl = document.getElementById("studio-video");
  videoEl.src = `/api/videos/${state.video.id}/stream`;

  const gpuChip = document.getElementById("dock-gpu-chip");
  gpuChip.textContent = `GPU: ${state.hardware.detected_gpu || "None (CPU mode)"}`;
  gpuChip.className = `chip ${state.hardware.gpu_available ? "chip-success" : "chip-warning"}`;

  // Sync prefs into Generate & Export controls
  document.getElementById("gen-model").value = StudioApp.prefs.speech_model || "base";
  document.getElementById("gen-language").value = StudioApp.prefs.language || "auto";
  document.getElementById("gen-romanize").checked = Boolean(StudioApp.prefs.romanize_telugu);
  document.getElementById("gen-wpl").value = String(StudioApp.prefs.words_per_line || 4);
  document.getElementById("export-quality").value = StudioApp.prefs.export_quality || "balanced";
  document.getElementById("export-encoder").value = StudioApp.prefs.encoder_mode || "auto";
  document.getElementById("style-snap-toggle").checked = Boolean(StudioApp.prefs.snap_to_center);
  document.getElementById("style-safe-toggle").checked = Boolean(StudioApp.prefs.show_safe_area);
  document.getElementById("safe-area-guide")?.classList.toggle("visible", Boolean(StudioApp.prefs.show_safe_area));

  if (state.captions.length) {
    document.getElementById("btn-generate-captions").textContent = "Regenerate Captions";
  }

  renderTemplatesPanel();
  syncStyleControlsFromState();
  renderCaptionList();
  renderTimelineSegments();
  renderTranscriptionReview();
}

(async () => {
  await StudioApp.init("studio");
  setupTabsAndCaptionsToolbar();
  bindStyleControls();
  setupDragPositioning();
  setupPlaybackAndShortcuts();

  document.getElementById("btn-generate-captions")?.addEventListener("click", generateCaptionsFlow);
  document.getElementById("btn-export-start")?.addEventListener("click", startExportFlow);

  StudioApp.onPrefsChange((prefs) => {
    document.getElementById("safe-area-guide")?.classList.toggle("visible", Boolean(prefs.show_safe_area));
    const snapToggle = document.getElementById("style-snap-toggle");
    if (snapToggle) snapToggle.checked = Boolean(prefs.snap_to_center);
    const safeToggle = document.getElementById("style-safe-toggle");
    if (safeToggle) safeToggle.checked = Boolean(prefs.show_safe_area);
  });

  if (!StudioApp.user) {
    document.getElementById("studio-empty-state").style.display = "block";
    document.getElementById("studio-empty-msg").textContent = "Please sign in to access the Video Studio.";
    document.getElementById("studio-signin-cta").style.display = "inline-flex";
    return;
  }

  const params = new URLSearchParams(window.location.search);
  let videoId = params.get("video");
  if (!videoId) {
    const res = await StudioApp.apiFetch("/api/videos");
    const videos = res.videos || [];
    if (videos.length === 1) {
      videoId = videos[0].id;
    } else if (videos.length > 1) {
      document.getElementById("studio-empty-state").style.display = "block";
      const picker = document.getElementById("studio-video-picker");
      picker.innerHTML = videos.slice(0, 6).map((v) => `
        <a class="btn" href="/studio?video=${encodeURIComponent(v.id)}" style="justify-content:space-between;">
          <span>${StudioApp.escapeHtml(v.original_name)}</span>
          <span style="color:var(--text-muted);font-size:12px;">${Number(v.duration).toFixed(1)}s · ${v.width}×${v.height}</span>
        </a>
      `).join("");
      return;
    } else {
      document.getElementById("studio-empty-state").style.display = "block";
      return;
    }
  }

  try {
    await loadStudioVideo(videoId);
  } catch (err) {
    document.getElementById("studio-empty-state").style.display = "block";
    document.getElementById("studio-empty-msg").textContent = err.message;
  }
})();
