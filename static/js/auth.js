import { StudioApp } from "/static/js/app.js";

function showAuthError(msg) {
  const box = document.getElementById("auth-error-box");
  if (!box) return;
  if (!msg) {
    box.style.display = "none";
    box.textContent = "";
    return;
  }
  box.style.display = "block";
  box.textContent = msg;
}

function setMode(mode) {
  showAuthError("");
  const signInBtn = document.getElementById("tab-signin");
  const regBtn = document.getElementById("tab-register");
  const signInForm = document.getElementById("form-signin");
  const regForm = document.getElementById("form-register");

  if (mode === "register") {
    signInForm.style.display = "none";
    regForm.style.display = "flex";
    regBtn.style.background = "rgba(139,92,246,0.22)";
    regBtn.style.borderColor = "rgba(167,139,250,0.4)";
    regBtn.classList.remove("btn-ghost");
    signInBtn.style.background = "transparent";
    signInBtn.style.borderColor = "transparent";
    signInBtn.classList.add("btn-ghost");
  } else {
    regForm.style.display = "none";
    signInForm.style.display = "flex";
    signInBtn.style.background = "rgba(139,92,246,0.22)";
    signInBtn.style.borderColor = "rgba(167,139,250,0.4)";
    signInBtn.classList.remove("btn-ghost");
    regBtn.style.background = "transparent";
    regBtn.style.borderColor = "transparent";
    regBtn.classList.add("btn-ghost");
  }
}

(async () => {
  await StudioApp.init("auth");
  const params = new URLSearchParams(window.location.search);
  const nextUrl = params.get("next") || "/";
  if (params.get("mode") === "register") setMode("register");

  document.getElementById("tab-signin").addEventListener("click", () => setMode("signin"));
  document.getElementById("tab-register").addEventListener("click", () => setMode("register"));

  document.getElementById("form-signin").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    if (!form.reportValidity()) return;
    showAuthError("");
    const btn = document.getElementById("signin-submit-btn");
    btn.disabled = true;
    try {
      const identifier = document.getElementById("signin-ident").value.trim();
      const password = document.getElementById("signin-pass").value;
      const res = await StudioApp.apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ identifier, password }),
      });
      StudioApp.user = res.user;
      StudioApp.csrfToken = res.csrf_token;
      StudioApp.renderHeaderState();
      StudioApp.toast("Welcome back!", "success");
      window.location.href = nextUrl;
    } catch (err) {
      showAuthError(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("form-register").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    if (!form.reportValidity()) return;
    showAuthError("");
    const btn = document.getElementById("register-submit-btn");
    btn.disabled = true;
    try {
      const email = document.getElementById("reg-email").value.trim();
      const username = document.getElementById("reg-user").value.trim();
      const password = document.getElementById("reg-pass").value;
      const res = await StudioApp.apiFetch("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({ email, username, password }),
      });
      StudioApp.user = res.user;
      StudioApp.csrfToken = res.csrf_token;
      StudioApp.renderHeaderState();
      StudioApp.showWelcomeModal(res.user.credits);
      const dlg = document.getElementById("dialog-welcome-credits");
      dlg?.addEventListener("close", () => {
        window.location.href = nextUrl;
      }, { once: true });
    } catch (err) {
      showAuthError(err.message);
    } finally {
      btn.disabled = false;
    }
  });
})();
