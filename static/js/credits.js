import { StudioApp } from "/static/js/app.js";

let pendingPlan = null;

function renderFormulaTable(rows) {
  const tbody = document.getElementById("credits-formula-tbody");
  if (!tbody || !rows?.length) return;
  const half = Math.ceil(rows.length / 2);
  const out = [];
  for (let i = 0; i < half; i++) {
    const l = rows[i];
    const r = rows[i + half];
    out.push(`
      <tr>
        <td>${l.range}</td>
        <td><strong>${l.credits}</strong></td>
        <td>${r ? r.range : ""}</td>
        <td>${r ? `<strong>${r.credits}</strong>` : ""}</td>
      </tr>
    `);
  }
  tbody.innerHTML = out.join("");
}

function renderPlans(plans) {
  const grid = document.getElementById("plans-grid");
  if (!grid) return;
  grid.innerHTML = (plans || []).map((p) => `
    <div class="glass-card glass-card-hover" style="padding:22px;display:flex;flex-direction:column;gap:12px;${p.popular ? "border-color:rgba(139,92,246,0.55);" : ""}">
      <div style="display:flex;align-items:center;justify-content:space-between;">
        <h3 style="margin:0;font-size:17px;">${StudioApp.escapeHtml(p.name)}</h3>
        ${p.popular ? '<span class="chip chip-accent">Popular</span>' : '<span class="chip">Example Price</span>'}
      </div>
      <div>
        <span style="font-size:32px;font-weight:800;">$${Number(p.price_usd)}</span>
        <span style="color:var(--text-muted);font-size:13px;">/ month (example)</span>
      </div>
      <div style="font-weight:600;color:#ddd6fe;">${p.credits} Studio Credits</div>
      <p style="margin:0;color:var(--text-secondary);font-size:12.5px;">${StudioApp.escapeHtml(p.description)}</p>
      <ul style="margin:4px 0 8px;padding-left:18px;color:var(--text-secondary);font-size:12.5px;display:flex;flex-direction:column;gap:6px;">
        ${(p.features || []).map((f) => `<li>${StudioApp.escapeHtml(f)}</li>`).join("")}
      </ul>
      <button type="button" class="btn ${p.popular ? "btn-primary" : ""}" data-select-plan="${StudioApp.escapeHtml(p.id)}" style="margin-top:auto;">
        Demo Checkout (${p.credits} Credits)
      </button>
    </div>
  `).join("");

  grid.querySelectorAll("[data-select-plan]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!StudioApp.user) {
        StudioApp.toast("Please sign in first to test demo checkout.", "warning");
        window.location.href = "/auth?next=/credits";
        return;
      }
      const plan = (plans || []).find((x) => x.id === btn.dataset.selectPlan);
      if (!plan) return;
      pendingPlan = plan;
      document.getElementById("demo-checkout-summary").innerHTML = `
        <p style="margin:0 0 8px;">Selected plan: <strong>${StudioApp.escapeHtml(plan.name)}</strong></p>
        <p style="margin:0 0 8px;">Example display price: <strong>$${plan.price_usd}/month</strong> (not billed)</p>
        <p style="margin:0;">Simulated credits to add: <strong>+${plan.credits} credits</strong></p>
      `;
      document.getElementById("dialog-demo-checkout").showModal();
    });
  });
}

function renderTransactions(txs) {
  const wrap = document.getElementById("tx-history-wrap");
  if (!wrap) return;
  if (!txs?.length) {
    wrap.innerHTML = `<p style="color:var(--text-secondary);">No credit transactions recorded yet.</p>`;
    return;
  }
  wrap.innerHTML = `
    <table class="data-table">
      <thead>
        <tr><th>Activity</th><th>Amount</th><th>Balance</th><th>Date</th></tr>
      </thead>
      <tbody>
        ${txs.map((t) => {
          const sign = t.amount > 0 ? `+${t.amount}` : String(t.amount);
          const color = t.amount > 0 ? "#6ee7b7" : "#fda4af";
          const dt = new Date(t.created_at).toLocaleString();
          return `
            <tr>
              <td>
                <div style="font-weight:600;">${StudioApp.escapeHtml(t.description)}</div>
                <div style="font-size:11px;color:var(--text-muted);">${StudioApp.escapeHtml(t.tx_type)}</div>
              </td>
              <td style="color:${color};font-weight:700;">${sign}</td>
              <td>${t.balance_after}</td>
              <td style="font-size:11.5px;color:var(--text-muted);">${StudioApp.escapeHtml(dt)}</td>
            </tr>
          `;
        }).join("")}
      </tbody>
    </table>
  `;
}

async function refreshCreditsPage() {
  const balEl = document.getElementById("credits-balance-hero");
  const hintEl = document.getElementById("credits-auth-hint");
  if (!StudioApp.user) {
    balEl.textContent = "Sign In";
    hintEl.innerHTML = `<a href="/auth?next=/credits" style="color:#c4b5fd;">Create a free account</a> to claim 50 free credits.`;
    return;
  }
  try {
    const data = await StudioApp.apiFetch("/api/credits");
    balEl.textContent = `${data.balance} Credits`;
    hintEl.textContent = `Signed in as ${StudioApp.user.username}`;
    StudioApp.updateCreditsDisplay(data.balance);
    renderTransactions(data.transactions || []);
  } catch (err) {
    StudioApp.toast(err.message, "error");
  }
}

(async () => {
  await StudioApp.init("credits");
  renderFormulaTable(StudioApp.config?.credits?.pricing_table || []);
  renderPlans(StudioApp.config?.credits?.plans || []);
  await refreshCreditsPage();

  document.getElementById("confirm-demo-checkout-btn")?.addEventListener("click", async () => {
    if (!pendingPlan) return;
    const btn = document.getElementById("confirm-demo-checkout-btn");
    btn.disabled = true;
    try {
      const res = await StudioApp.apiFetch("/api/credits/demo-checkout", {
        method: "POST",
        body: JSON.stringify({ plan_id: pendingPlan.id }),
      });
      document.getElementById("dialog-demo-checkout").close();
      StudioApp.toast(res.notice || `Simulated +${res.credits_added} demo credits added.`, "success");
      await refreshCreditsPage();
    } catch (err) {
      StudioApp.toast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });
})();
