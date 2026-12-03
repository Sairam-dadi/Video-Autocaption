/* Shared Studio Client Runtime: Auth, CSRF, Fonts, Header, Three-Dot Settings, Modals, Toasts */

export const StudioApp = {
  user: null,
  csrfToken: null,
  config: null,
  fonts: [],
  prefs: {
    speech_model: "base",
    language: "auto",
    romanize_telugu: true,
    words_per_line: 4,
    snap_to_center: true,
    show_safe_area: false,
    export_quality: "balanced",
    encoder_mode: "auto",
    reduce_motion: false,
    background_glow: true,
  },
  _prefsListeners: [],

  loadPrefs() {
    try {
      const saved = JSON.parse(localStorage.getItem("studio_prefs") || "{}");
      this.prefs = { ...this.prefs, ...saved };
    } catch {
      // ignore
    }
    this.applyVisualPrefs();
  },

  savePrefs(patch) {
    this.prefs = { ...this.prefs, ...patch };
    try {
      localStorage.setItem("studio_prefs", JSON.stringify(this.prefs));
    } catch {
      // ignore
    }
    this.applyVisualPrefs();
    for (const cb of this._prefsListeners) {
      try {
        cb(this.prefs, patch);
      } catch {
        // ignore
      }
    }
  },

  onPrefsChange(cb) {
    this._prefsListeners.push(cb);
  },

  applyVisualPrefs() {
    document.body.dataset.reduceMotion = String(Boolean(this.prefs.reduce_motion));
    document.body.dataset.glow = String(Boolean(this.prefs.background_glow));
  },

  async apiFetch(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = new Headers(options.headers || {});
    if (!["GET", "HEAD", "OPTIONS"].includes(method) && this.csrfToken) {
      headers.set("X-CSRF-Token", this.csrfToken);
    }
    if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const resp = await fetch(url, {
      ...options,
      method,
      headers,
      credentials: "same-origin",
    });
    const contentType = resp.headers.get("content-type") || "";
    const data = contentType.includes("application/json") ? await resp.json() : null;
    if (!resp.ok) {
      const msg = (data && (data.detail || data.message)) || `Request failed (${resp.status})`;
      const err = new Error(msg);
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  },

  async init(activeNav = "home") {
    this.loadPrefs();
    this.ensureChrome(activeNav);
    try {
      const [me, cfg] = await Promise.all([
        this.apiFetch("/api/auth/me"),
        this.apiFetch("/api/config"),
      ]);
      this.config = cfg;
      this.fonts = cfg.fonts || [];
      this.injectFontFaces(this.fonts);
      if (me && me.authenticated) {
        this.user = me.user;
        this.csrfToken = me.csrf_token;
      } else {
        this.user = null;
        this.csrfToken = null;
      }
    } catch (err) {
      console.error("Bootstrap error:", err);
    }
    this.renderHeaderState();
    this.syncMenuControls();
    if (this.user && this.user.welcome_credits_pending) {
      this.showWelcomeModal(this.user.credits);
    }
    return this;
  },

  injectFontFaces(fonts) {
    let styleEl = document.getElementById("studio-fonts-style");
    if (!styleEl) {
      styleEl = document.createElement("style");
      styleEl.id = "studio-fonts-style";
      document.head.appendChild(styleEl);
    }
    const rules = (fonts || []).map(
      (f) => `
      @font-face {
        font-family: "${f.id}";
        src: url("${f.url}");
        font-display: swap;
      }`
    );
    styleEl.textContent = rules.join("\n");
  },

  ensureChrome(activeNav) {
    if (!document.querySelector(".ambient-bg")) {
      const bg = document.createElement("div");
      bg.className = "ambient-bg";
      bg.setAttribute("aria-hidden", "true");
      document.body.prepend(bg);
    }

    const headerMount = document.getElementById("site-header-mount");
    if (headerMount) {
      headerMount.innerHTML = `
        <header class="site-header">
          <div class="header-left">
            <nav class="nav-links" aria-label="Main navigation">
              <a class="nav-link ${activeNav === "home" ? "active" : ""}" href="/">Home</a>
              <a class="nav-link ${activeNav === "studio" ? "active" : ""}" href="/studio">Studio</a>
              <a class="nav-link ${activeNav === "credits" ? "active" : ""}" href="/credits">Credits & Plans</a>
            </nav>
          </div>
          <div class="header-right">
            <a class="credits-pill" href="/credits" id="header-credits-pill" title="View credits & plans">
              <span>⚡</span>
              <span id="header-credits-count">--</span>
              <span>Credits</span>
            </a>
            <div id="header-auth-area">
              <a class="btn btn-sm btn-primary" href="/auth">Sign in</a>
            </div>
            <button
              type="button"
              class="btn btn-icon"
              id="three-dot-btn"
              popovertarget="studio-menu-popover"
              aria-label="Advanced settings and menu"
              title="Settings & Menu"
            >⋮</button>
            <a class="brand-link" href="/" title="Video Auto-Captions Studio">
              <span class="brand-title">Video Auto-Captions Studio</span>
              <img class="brand-logo" src="/static/assets/logo.png" alt="Video Auto-Captions Studio logo" />
            </a>
          </div>
        </header>
      `;
    }

    if (!document.getElementById("studio-menu-popover")) {
      const pop = document.createElement("div");
      pop.id = "studio-menu-popover";
      pop.className = "menu-popover scroller";
      pop.setAttribute("popover", "auto");
      pop.innerHTML = `
        <div class="menu-section-title">Speech & Captions</div>
        <div class="menu-row">
          <label for="menu-speech-model">Speech model</label>
          <select id="menu-speech-model" class="select" style="width:140px;padding:5px 8px;font-size:12px;">
            <option value="tiny">Tiny (Fastest)</option>
            <option value="base">Base (Balanced)</option>
            <option value="small">Small (Accurate)</option>
            <option value="medium">Medium (High)</option>
          </select>
        </div>
        <div class="menu-row">
          <label for="menu-language">Language</label>
          <select id="menu-language" class="select" style="width:140px;padding:5px 8px;font-size:12px;">
            <option value="auto">Auto Detect</option>
            <option value="en">English</option>
            <option value="te">Telugu</option>
          </select>
        </div>
        <div class="menu-row">
          <label for="menu-romanize">Romanized text</label>
          <label class="switch"><input type="checkbox" id="menu-romanize" /></label>
        </div>
        <div class="menu-row">
          <label for="menu-wpl">Words per line</label>
          <input id="menu-wpl" type="number" min="1" max="12" class="input" style="width:70px;padding:4px 8px;font-size:12px;" />
        </div>

        <div class="menu-section-title">Canvas & Export</div>
        <div class="menu-row">
          <label for="menu-snap">Snap to center</label>
          <label class="switch"><input type="checkbox" id="menu-snap" /></label>
        </div>
        <div class="menu-row">
          <label for="menu-guides">Safe-area guides</label>
          <label class="switch"><input type="checkbox" id="menu-guides" /></label>
        </div>
        <div class="menu-row">
          <label for="menu-quality">Export quality</label>
          <select id="menu-quality" class="select" style="width:140px;padding:5px 8px;font-size:12px;">
            <option value="fast">Fast</option>
            <option value="balanced">Balanced</option>
            <option value="high">High Quality</option>
          </select>
        </div>
        <div class="menu-row">
          <label for="menu-encoder">Encoder</label>
          <select id="menu-encoder" class="select" style="width:140px;padding:5px 8px;font-size:12px;">
            <option value="auto">Auto Detect</option>
            <option value="gpu">GPU</option>
            <option value="cpu">CPU</option>
          </select>
        </div>

        <div class="menu-section-title">Interface</div>
        <div class="menu-row">
          <label for="menu-reduce-motion">Reduce motion</label>
          <label class="switch"><input type="checkbox" id="menu-reduce-motion" /></label>
        </div>
        <div class="menu-row">
          <label for="menu-bg-glow">Background glow</label>
          <label class="switch"><input type="checkbox" id="menu-bg-glow" /></label>
        </div>

        <div class="menu-section-title">Studio Tools</div>
        <button type="button" class="menu-item-btn" id="menu-btn-status">System status</button>
        <a class="menu-item-btn" href="/credits" style="text-decoration:none;">Credits & plans</a>
        <button type="button" class="menu-item-btn" id="menu-btn-shortcuts">Keyboard shortcuts</button>
        <button type="button" class="menu-item-btn" id="menu-btn-about">About</button>
        <button type="button" class="menu-item-btn" id="menu-btn-signout" style="color:#fda4af;display:none;">Sign out</button>
      `;
      document.body.appendChild(pop);
      this.bindMenuListeners();
    }

    if (!document.getElementById("toast-region")) {
      const tr = document.createElement("div");
      tr.id = "toast-region";
      tr.className = "toast-region";
      tr.setAttribute("role", "region");
      tr.setAttribute("aria-label", "Notifications");
      document.body.appendChild(tr);
    }

    this.ensureGlobalDialogs();
  },

  ensureGlobalDialogs() {
    if (!document.getElementById("dialog-system-status")) {
      const dlg = document.createElement("dialog");
      dlg.id = "dialog-system-status";
      dlg.setAttribute("aria-labelledby", "status-dlg-title");
      dlg.innerHTML = `
        <div class="dialog-head">
          <h1 id="status-dlg-title">System Status</h1>
          <button type="button" class="btn btn-icon btn-ghost" data-close-dialog="dialog-system-status" aria-label="Close">✕</button>
        </div>
        <div class="dialog-body scroller" id="system-status-body">Loading system diagnostics...</div>
        <div class="dialog-foot">
          <button type="button" class="btn" id="refresh-status-btn">Refresh</button>
          <button type="button" class="btn btn-primary" data-close-dialog="dialog-system-status">Done</button>
        </div>
      `;
      document.body.appendChild(dlg);
      dlg.querySelector("#refresh-status-btn").addEventListener("click", () => this.loadSystemStatus());
    }

    if (!document.getElementById("dialog-shortcuts")) {
      const dlg = document.createElement("dialog");
      dlg.id = "dialog-shortcuts";
      dlg.setAttribute("aria-labelledby", "shortcuts-dlg-title");
      dlg.innerHTML = `
        <div class="dialog-head">
          <h1 id="shortcuts-dlg-title">Keyboard Shortcuts</h1>
          <button type="button" class="btn btn-icon btn-ghost" data-close-dialog="dialog-shortcuts" aria-label="Close">✕</button>
        </div>
        <div class="dialog-body scroller">
          <table class="data-table">
            <tbody>
              <tr><td><kbd>Space</kbd></td><td>Play / Pause video preview</td></tr>
              <tr><td><kbd>←</kbd> / <kbd>→</kbd></td><td>Seek backward / forward 1 second</td></tr>
              <tr><td><kbd>Shift + ←</kbd> / <kbd>→</kbd></td><td>Seek backward / forward 5 seconds</td></tr>
              <tr><td><kbd>Ctrl + Z</kbd></td><td>Undo caption edit</td></tr>
              <tr><td><kbd>Ctrl + Shift + Z</kbd></td><td>Redo caption edit</td></tr>
              <tr><td><kbd>F</kbd></td><td>Toggle fullscreen preview</td></tr>
              <tr><td><kbd>Double-click</kbd></td><td>Edit caption directly on video</td></tr>
              <tr><td><kbd>Enter</kbd> / <kbd>Esc</kbd></td><td>Confirm or exit inline caption editing</td></tr>
            </tbody>
          </table>
        </div>
        <div class="dialog-foot">
          <button type="button" class="btn btn-primary" data-close-dialog="dialog-shortcuts">Close</button>
        </div>
      `;
      document.body.appendChild(dlg);
    }

    if (!document.getElementById("dialog-about")) {
      const dlg = document.createElement("dialog");
      dlg.id = "dialog-about";
      dlg.setAttribute("aria-labelledby", "about-dlg-title");
      dlg.innerHTML = `
        <div class="dialog-head">
          <h1 id="about-dlg-title">About Video Auto-Captions Studio</h1>
          <button type="button" class="btn btn-icon btn-ghost" data-close-dialog="dialog-about" aria-label="Close">✕</button>
        </div>
        <div class="dialog-body">
          <div style="display:flex;align-items:center;gap:14px;margin-bottom:14px;">
            <img src="/static/assets/logo.png" alt="Logo" style="width:48px;height:48px;border-radius:12px;" />
            <div>
              <div style="font-weight:700;font-size:15px;">Video Auto-Captions Studio</div>
              <div style="color:var(--text-secondary);font-size:12.5px;">Local-first AI captioning & rendering studio for Windows</div>
            </div>
          </div>
          <p style="color:var(--text-secondary);margin:0 0 10px;">
            Built with FastAPI, SQLite, Faster-Whisper (Telugu & English with Romanized transliteration), Pillow, and FFmpeg with automatic GPU/CPU encoding detection.
          </p>
          <p style="color:var(--text-muted);font-size:12px;margin:0;">
            Uploaded media expires automatically after 7 days. Preview watermarks never appear in exported videos.
          </p>
        </div>
        <div class="dialog-foot">
          <button type="button" class="btn btn-primary" data-close-dialog="dialog-about">Close</button>
        </div>
      `;
      document.body.appendChild(dlg);
    }

    if (!document.getElementById("dialog-welcome-credits")) {
      const dlg = document.createElement("dialog");
      dlg.id = "dialog-welcome-credits";
      dlg.setAttribute("aria-labelledby", "welcome-dlg-title");
      dlg.innerHTML = `
        <div class="dialog-head">
          <h1 id="welcome-dlg-title">Welcome to Studio</h1>
          <button type="button" class="btn btn-icon btn-ghost" id="welcome-close-x" aria-label="Close">✕</button>
        </div>
        <div class="dialog-body">
          <div class="welcome-burst">
            <span class="chip chip-accent">New Account Bonus</span>
            <div class="welcome-counter" id="welcome-credits-num">50</div>
            <div style="font-size:16px;font-weight:700;margin-bottom:6px;">Free Studio Credits Awarded</div>
            <p style="color:var(--text-secondary);margin:0;">
              Use your credits to generate word-synchronized English & Romanized Telugu captions. Failed generations are refunded automatically.
            </p>
          </div>
        </div>
        <div class="dialog-foot" style="justify-content:center;">
          <button type="button" class="btn btn-primary" id="welcome-claim-btn">Start Creating</button>
        </div>
      `;
      document.body.appendChild(dlg);
      const dismiss = async () => {
        dlg.close();
        try {
          await this.apiFetch("/api/auth/welcome-ack", { method: "POST" });
          if (this.user) this.user.welcome_credits_pending = false;
        } catch {
          // ignore
        }
      };
      dlg.querySelector("#welcome-claim-btn").addEventListener("click", dismiss);
      dlg.querySelector("#welcome-close-x").addEventListener("click", dismiss);
    }

    document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
      if (btn.dataset.boundClose) return;
      btn.dataset.boundClose = "1";
      btn.addEventListener("click", () => {
        const target = document.getElementById(btn.dataset.closeDialog);
        if (target && target.open) target.close();
      });
    });
  },

  bindMenuListeners() {
    const bind = (id, key, isBool = false, isInt = false) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.addEventListener("change", () => {
        let val = isBool ? el.checked : el.value;
        if (isInt) val = Math.max(1, Math.min(12, parseInt(val, 10) || 4));
        this.savePrefs({ [key]: val });
      });
    };
    bind("menu-speech-model", "speech_model");
    bind("menu-language", "language");
    bind("menu-romanize", "romanize_telugu", true);
    bind("menu-wpl", "words_per_line", false, true);
    bind("menu-snap", "snap_to_center", true);
    bind("menu-guides", "show_safe_area", true);
    bind("menu-quality", "export_quality");
    bind("menu-encoder", "encoder_mode");
    bind("menu-reduce-motion", "reduce_motion", true);
    bind("menu-bg-glow", "background_glow", true);

    document.getElementById("menu-btn-status")?.addEventListener("click", () => {
      document.getElementById("studio-menu-popover")?.hidePopover?.();
      document.getElementById("dialog-system-status")?.showModal();
      this.loadSystemStatus();
    });
    document.getElementById("menu-btn-shortcuts")?.addEventListener("click", () => {
      document.getElementById("studio-menu-popover")?.hidePopover?.();
      document.getElementById("dialog-shortcuts")?.showModal();
    });
    document.getElementById("menu-btn-about")?.addEventListener("click", () => {
      document.getElementById("studio-menu-popover")?.hidePopover?.();
      document.getElementById("dialog-about")?.showModal();
    });
    document.getElementById("menu-btn-signout")?.addEventListener("click", async () => {
      document.getElementById("studio-menu-popover")?.hidePopover?.();
      await this.logout();
    });
  },

  syncMenuControls() {
    const setVal = (id, val, isBool = false) => {
      const el = document.getElementById(id);
      if (!el) return;
      if (isBool) el.checked = Boolean(val);
      else el.value = String(val);
    };
    setVal("menu-speech-model", this.prefs.speech_model);
    setVal("menu-language", this.prefs.language);
    setVal("menu-romanize", this.prefs.romanize_telugu, true);
    setVal("menu-wpl", this.prefs.words_per_line);
    setVal("menu-snap", this.prefs.snap_to_center, true);
    setVal("menu-guides", this.prefs.show_safe_area, true);
    setVal("menu-quality", this.prefs.export_quality);
    setVal("menu-encoder", this.prefs.encoder_mode);
    setVal("menu-reduce-motion", this.prefs.reduce_motion, true);
    setVal("menu-bg-glow", this.prefs.background_glow, true);
  },

  renderHeaderState() {
    const creditsCount = document.getElementById("header-credits-count");
    const authArea = document.getElementById("header-auth-area");
    const signOutBtn = document.getElementById("menu-btn-signout");

    if (this.user) {
      if (creditsCount) creditsCount.textContent = String(this.user.credits ?? 0);
      if (authArea) {
        const initial = (this.user.username || "U").slice(0, 1).toUpperCase();
        authArea.innerHTML = `
          <div class="user-pill" title="${this.escapeHtml(this.user.email)}">
            <span class="user-avatar">${this.escapeHtml(initial)}</span>
            <span>${this.escapeHtml(this.user.username)}</span>
          </div>
        `;
      }
      if (signOutBtn) signOutBtn.style.display = "flex";
    } else {
      if (creditsCount) creditsCount.textContent = "50 Free";
      if (authArea) {
        authArea.innerHTML = `<a class="btn btn-sm btn-primary" href="/auth">Sign in</a>`;
      }
      if (signOutBtn) signOutBtn.style.display = "none";
    }
  },

  updateCreditsDisplay(balance) {
    if (this.user) this.user.credits = balance;
    const creditsCount = document.getElementById("header-credits-count");
    if (creditsCount) creditsCount.textContent = String(balance);
  },

  async logout() {
    try {
      await this.apiFetch("/api/auth/logout", { method: "POST" });
    } catch {
      // ignore
    }
    this.user = null;
    this.csrfToken = null;
    this.renderHeaderState();
    this.toast("Signed out.", "info");
    window.location.href = "/";
  },

  async loadSystemStatus() {
    const body = document.getElementById("system-status-body");
    if (!body) return;
    body.innerHTML = `<p style="color:var(--text-secondary)">Checking CPU, RAM, GPU encoders, FFmpeg, and speech engine...</p>`;
    try {
      const s = await this.apiFetch("/api/system/status");
      const hw = s.hardware || {};
      const cpu = s.cpu || {};
      const mem = s.memory || {};
      const disk = s.disk || {};
      const speech = s.speech || {};
      const proc = s.processing || {};
      body.innerHTML = `
        <table class="data-table">
          <tbody>
            <tr><td><strong>CPU</strong></td><td>${this.escapeHtml(cpu.processor || cpu.architecture || "Detected")} (${cpu.cores || "-"} cores${cpu.usage_percent != null ? `, ${cpu.usage_percent}% load` : ""})</td></tr>
            <tr><td><strong>RAM Usage</strong></td><td>${mem.total_gb != null ? `${mem.used_gb} GB / ${mem.total_gb} GB (${mem.percent}%)` : "Unavailable"}</td></tr>
            <tr><td><strong>Disk Space</strong></td><td>${disk.free_gb != null ? `${disk.free_gb} GB free / ${disk.total_gb} GB` : "Unavailable"}</td></tr>
            <tr><td><strong>GPU Detection</strong></td><td><span class="chip ${hw.gpu_available ? "chip-success" : "chip-warning"}">${this.escapeHtml(hw.detected_gpu || "CPU mode")}</span></td></tr>
            <tr><td><strong>FFmpeg / FFprobe</strong></td><td>${hw.ffmpeg_available ? '<span class="chip chip-success">Ready</span>' : '<span class="chip chip-warning">Unavailable</span>'} ${hw.ffprobe_available ? "(FFprobe OK)" : ""}</td></tr>
            <tr><td><strong>Speech Engine</strong></td><td>${this.escapeHtml(speech.engine || "unknown")} (default: ${this.escapeHtml(speech.default_model || "base")})</td></tr>
            <tr><td><strong>Processing Queue</strong></td><td>${proc.active_jobs || 0} active job(s) · ${this.escapeHtml(proc.status || "idle")}</td></tr>
          </tbody>
        </table>
      `;
    } catch (err) {
      body.innerHTML = `<p style="color:#fda4af;">Failed to load system status: ${this.escapeHtml(err.message)}</p>`;
    }
  },

  showWelcomeModal(credits) {
    const dlg = document.getElementById("dialog-welcome-credits");
    const numEl = document.getElementById("welcome-credits-num");
    if (!dlg || !numEl) return;
    numEl.textContent = String(credits);
    if (!dlg.open) dlg.showModal();
  },

  toast(message, kind = "info", durationMs = 4500) {
    const region = document.getElementById("toast-region");
    if (!region) return;
    const item = document.createElement("div");
    item.className = `toast-item ${kind}`;
    item.setAttribute("popover", "manual");
    item.innerHTML = `
      <span>${this.escapeHtml(message)}</span>
      <button type="button" class="btn btn-icon btn-ghost btn-sm" aria-label="Dismiss notification">✕</button>
    `;
    const closeBtn = item.querySelector("button");
    const dismiss = () => {
      try {
        item.hidePopover?.();
      } catch {
        // ignore
      }
      item.remove();
    };
    closeBtn.addEventListener("click", dismiss);
    region.appendChild(item);
    try {
      item.showPopover?.();
    } catch {
      // ignore if popover unsupported
    }
    if (durationMs > 0) {
      setTimeout(() => {
        if (item.isConnected) dismiss();
      }, durationMs);
    }
  },

  escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  },

  formatBytes(bytes) {
    const b = Number(bytes) || 0;
    if (b < 1024) return `${b} B`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${(b / (1024 * 1024)).toFixed(2)} MB`;
  },

  formatDuration(seconds) {
    const s = Math.max(0, Number(seconds) || 0);
    const mins = Math.floor(s / 60);
    const secs = Math.floor(s % 60);
    const tenths = Math.floor((s - Math.floor(s)) * 10);
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}.${tenths}`;
  },
};

export function syncSliderProgress(slider) {
  if (!slider) return;
  const min = Number(slider.min || 0);
  const max = Number(slider.max || 100);
  const val = Number(slider.value || 0);
  const pct = max > min ? ((val - min) / (max - min)) * 100 : 0;
  slider.style.setProperty("--slider-progress", `${pct}%`);
}
