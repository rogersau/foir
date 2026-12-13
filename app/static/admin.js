/* FOIR Admin Console — standalone script for /admin */

let _lastGeneratedPairUrl = "";

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(msg, isError = false) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.className = `toast ${isError ? "toast-error" : ""}`;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 3400);
}

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function getSystemTheme() {
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

function getThemePreference() {
  try {
    const saved = localStorage.getItem("foir-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {}
  return "device";
}

function applyTheme(pref, { persist = true } = {}) {
  const normalized = pref === "light" || pref === "dark" ? pref : "device";
  if (persist) {
    try {
      localStorage.setItem("foir-theme", normalized);
    } catch {}
  }
  const effective = normalized === "device" ? getSystemTheme() : normalized;
  document.documentElement.setAttribute("data-theme", effective);
  const meta = document.getElementById("theme-color-meta");
  if (meta) meta.setAttribute("content", effective === "dark" ? "#151514" : "#f3f0e8");
  const icon = document.getElementById("theme-toggle-icon");
  const label = document.getElementById("theme-toggle-label");
  if (icon) icon.textContent = effective === "dark" ? "☀" : "☾";
  if (label) label.textContent = effective === "dark" ? "Paper" : "Night";
}

function initThemeToggle() {
  applyTheme(getThemePreference(), { persist: false });
  const btn = document.getElementById("theme-toggle-btn");
  if (btn) {
    btn.addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      applyTheme(next);
    });
  }
  if (window.matchMedia) {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onSystemChange = () => {
      if (getThemePreference() === "device") {
        applyTheme("device", { persist: false });
      }
    };
    if (typeof mq.addEventListener === "function") {
      mq.addEventListener("change", onSystemChange);
    } else if (typeof mq.addListener === "function") {
      mq.addListener(onSystemChange);
    }
  }
}

function showAuthBanner(msg, isError = true) {
  const el = document.getElementById("admin-auth-banner");
  if (!el) return;
  el.className = `banner ${isError ? "banner-error" : "banner-success"}`;
  el.textContent = msg;
  el.classList.remove("hidden");
}

function showAdminBanner(msg, isError = false) {
  const el = document.getElementById("admin-banner");
  if (!el) return;
  el.className = `banner ${isError ? "banner-error" : "banner-success"}`;
  el.textContent = msg;
  el.classList.remove("hidden");
}

async function checkAdminAuth() {
  const authSection = document.getElementById("admin-auth-section");
  const dashboard = document.getElementById("admin-dashboard");
  const loginForm = document.getElementById("admin-login-form");
  const setupForm = document.getElementById("admin-setup-form");
  const logoutBtn = document.getElementById("admin-logout-btn");

  const status = await api("/api/admin/status");
  if (status.authenticated) {
    authSection.classList.add("hidden");
    dashboard.classList.remove("hidden");
    logoutBtn.classList.remove("hidden");
    configurePasswordCard(status.password_source);
    await loadAdminDashboard();
    return;
  }

  dashboard.classList.add("hidden");
  logoutBtn.classList.add("hidden");
  authSection.classList.remove("hidden");

  if (!status.password_configured) {
    document.getElementById("admin-auth-eyebrow").textContent = "First-Time Setup";
    document.getElementById("admin-auth-heading").textContent = "Create Admin Password";
    document.getElementById("admin-auth-desc").textContent =
      "Set a password for /admin so technical settings stay hidden from the main FOIR app. You can also override it anytime via ADMIN_PASSWORD in .env.";
    setupForm.classList.remove("hidden");
    loginForm.classList.add("hidden");
  } else {
    document.getElementById("admin-auth-eyebrow").textContent = "Admin Access";
    document.getElementById("admin-auth-heading").textContent = "Sign in to FOIR Admin";
    document.getElementById("admin-auth-desc").textContent =
      "Enter your admin password to manage API keys, book sources, SMTP, T3 Code, and paired devices.";
    loginForm.classList.remove("hidden");
    setupForm.classList.add("hidden");
  }
}

function configurePasswordCard(source) {
  const note = document.getElementById("admin-password-source-note");
  const form = document.getElementById("admin-change-password-form");
  if (!note || !form) return;
  if (source === "env") {
    note.textContent = "Admin password is set via ADMIN_PASSWORD in .env. Update it there to change it.";
    form.classList.add("hidden");
  } else {
    note.textContent = "Change your /admin password below. Changing it signs out other admin sessions.";
    form.classList.remove("hidden");
  }
}

async function loadZlibCliStatus() {
  const el = document.getElementById("zlib-cli-status");
  if (!el) return;
  try {
    const st = await api("/api/sources/zlib-cli/status");
    if (!st.enabled) {
      el.textContent = "Disabled.";
    } else if (!st.available) {
      el.textContent = `Binary not found (${st.binary}).`;
    } else {
      el.textContent = `✓ Ready (${st.binary}${st.version ? ` · ${st.version}` : ""})`;
    }
  } catch (err) {
    el.textContent = `Could not check zlib CLI: ${err.message}`;
  }
}

async function loadAdminChangeRequests() {
  const listEl = document.getElementById("admin-change-requests-list");
  if (!listEl) return;
  try {
    const items = await api("/api/change-requests?refresh=true&limit=15");
    if (!items.length) {
      listEl.innerHTML = `<p class="small muted">No change requests yet.</p>`;
      return;
    }
    listEl.innerHTML = items
      .map((item) => {
        const when = item.created_at ? new Date(item.created_at).toLocaleString() : "";
        const link = item.thread_link
          ? `<a href="${escapeHtml(item.thread_link)}" target="_blank" rel="noopener" class="small">Open in T3 Code ↗</a>`
          : "";
        const reply = item.last_reply
          ? `<div class="change-req-reply">${escapeHtml(item.last_reply)}</div>`
          : "";
        const err = item.error
          ? `<p class="small" style="color: #9e3b2e;">${escapeHtml(item.error)}</p>`
          : "";
        return `
          <div class="change-req-item">
            <div class="change-req-header">
              <div>
                <div class="change-req-title">${escapeHtml(item.title || "Change request")}</div>
                <div class="change-req-meta">${escapeHtml(when)}${item.requested_by ? ` · ${escapeHtml(item.requested_by)}` : ""}${item.page_context ? ` · ${escapeHtml(item.page_context)}` : ""}</div>
              </div>
              <span class="change-req-status">${escapeHtml(item.status || "starting")}</span>
            </div>
            <div class="change-req-desc">${escapeHtml(item.description)}</div>
            ${reply}
            ${err}
            ${link ? `<div>${link}</div>` : ""}
          </div>
        `;
      })
      .join("");
  } catch (err) {
    listEl.innerHTML = `<p class="small muted">Could not load requests: ${escapeHtml(err.message)}</p>`;
  }
}

async function loadPairedDevices() {
  const statusEl = document.getElementById("device-auth-status-text");
  const pillEl = document.getElementById("device-auth-pill");
  const listEl = document.getElementById("paired-devices-list");
  if (!statusEl || !listEl) return;

  try {
    const data = await api("/api/auth/devices");
    if (data.auth_enabled) {
      pillEl.textContent = "Protected";
      pillEl.className = "source-status on";
      statusEl.textContent = `Device pairing is ON. Paired devices stay signed in for ${data.session_days} days.`;
    } else {
      pillEl.textContent = "Open (Local)";
      pillEl.className = "source-status off";
      statusEl.textContent = "Device pairing is OFF (set DEVICE_AUTH_ENABLED=true in .env for remote access).";
    }

    const devices = data.devices || [];
    if (!devices.length) {
      listEl.innerHTML = `<p class="small muted">No paired devices yet.</p>`;
      return;
    }

    listEl.innerHTML = devices
      .map((d) => {
        const lastSeen = d.last_seen_at ? new Date(d.last_seen_at).toLocaleDateString() : "";
        return `
          <div class="source-tile row-between">
            <div>
              <strong>${escapeHtml(d.name)}</strong>
              <p class="small muted" style="margin-top: 0.2rem;">Last active: ${escapeHtml(lastSeen || "just now")}</p>
            </div>
            <button type="button" class="btn btn-sm revoke-device-btn" data-device-id="${d.id}">Revoke</button>
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll(".revoke-device-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-device-id");
        try {
          await api(`/api/auth/devices/${id}`, { method: "DELETE" });
          showToast("Device revoked.");
          loadPairedDevices();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });
  } catch (err) {
    statusEl.textContent = `Could not load paired devices: ${err.message}`;
  }
}

async function loadAdminDashboard() {
  const [s, sources] = await Promise.all([api("/api/admin/settings"), api("/api/sources")]);

  document.getElementById("set-llm-provider").value = s.llm_provider || "auto";
  document.getElementById("set-openai-url").value = s.openai_base_url || "";
  document.getElementById("set-openai-model").value = s.openai_model || "";
  document.getElementById("set-anthropic-model").value = s.anthropic_model || "";
  document.getElementById("set-gemini-model").value = s.gemini_model || "";
  document.getElementById("set-ollama-url").value = s.ollama_base_url || "";
  document.getElementById("set-ollama-model").value = s.ollama_model || "";

  document.getElementById("set-opds-url").value = s.opds_url || "";
  document.getElementById("set-opds-user").value = s.opds_username || "";

  document.getElementById("set-zlib-cli-enabled").checked = s.zlib_cli_enabled !== false;
  document.getElementById("set-zlib-cli-path").value = s.zlib_cli_path || "";
  document.getElementById("set-zlib-cli-language").value = s.zlib_cli_language || "";

  document.getElementById("set-kindle-email").value = s.kindle_email || "";
  document.getElementById("set-smtp-host").value = s.smtp_host || "";
  document.getElementById("set-smtp-port").value = s.smtp_port || 587;
  document.getElementById("set-smtp-user").value = s.smtp_username || "";
  document.getElementById("set-smtp-from").value = s.smtp_from_email || "";

  document.getElementById("set-t3-bridge-url").value = s.t3_bridge_url || "";
  document.getElementById("set-t3-provider").value = s.t3_provider || "";
  document.getElementById("set-t3-model").value = s.t3_model || "";

  [
    "openai_api_key",
    "anthropic_api_key",
    "gemini_api_key",
    "hardcover_api_key",
    "opds_password",
    "smtp_password",
    "t3_bridge_token",
  ].forEach((k) => {
    const badge = document.getElementById(`badge-${k}`);
    if (badge) badge.textContent = s[`${k}_set`] ? "✓ configured" : "";
  });

  document.getElementById("sources-status-list").innerHTML = sources
    .map(
      (src) => `
        <div class="source-tile">
          <div class="row-between">
            <strong>${escapeHtml(src.display_name)}</strong>
            <span class="source-status ${src.configured ? "on" : "off"}">${src.configured ? "Active" : "Not configured"}</span>
          </div>
          <p class="small muted" style="margin-top: 0.35rem;">${escapeHtml(src.description)}</p>
        </div>
      `
    )
    .join("");

  loadZlibCliStatus();
  loadPairedDevices();
  loadAdminChangeRequests();

  const t3StatusEl = document.getElementById("t3-bridge-status-text");
  try {
    const st = await api("/api/change-requests/status");
    t3StatusEl.textContent = st.reachable
      ? `✓ ${st.detail || "Connected to T3 Code"}`
      : `✗ ${st.detail || "Not reachable"}`;
  } catch (err) {
    t3StatusEl.textContent = `✗ ${err.message}`;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  initThemeToggle();

  document.getElementById("admin-login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pw = document.getElementById("admin-login-password").value;
    try {
      await api("/api/admin/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: pw }),
      });
      document.getElementById("admin-login-password").value = "";
      document.getElementById("admin-auth-banner").classList.add("hidden");
      await checkAdminAuth();
    } catch (err) {
      showAuthBanner(err.message, true);
    }
  });

  document.getElementById("admin-setup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pw = document.getElementById("admin-setup-password").value;
    const confirm = document.getElementById("admin-setup-confirm").value;
    if (pw !== confirm) {
      showAuthBanner("Passwords do not match.", true);
      return;
    }
    try {
      await api("/api/admin/setup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: pw }),
      });
      document.getElementById("admin-setup-password").value = "";
      document.getElementById("admin-setup-confirm").value = "";
      document.getElementById("admin-auth-banner").classList.add("hidden");
      showToast("Admin password created!");
      await checkAdminAuth();
    } catch (err) {
      showAuthBanner(err.message, true);
    }
  });

  document.getElementById("admin-logout-btn").addEventListener("click", async () => {
    try {
      await api("/api/admin/logout", { method: "POST" });
    } catch {
      // ignore
    }
    await checkAdminAuth();
  });

  document.getElementById("admin-settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      llm_provider: document.getElementById("set-llm-provider").value,
      openai_api_key: document.getElementById("set-openai-key").value,
      openai_base_url: document.getElementById("set-openai-url").value.trim(),
      openai_model: document.getElementById("set-openai-model").value.trim(),
      anthropic_api_key: document.getElementById("set-anthropic-key").value,
      anthropic_model: document.getElementById("set-anthropic-model").value.trim(),
      gemini_api_key: document.getElementById("set-gemini-key").value,
      gemini_model: document.getElementById("set-gemini-model").value.trim(),
      ollama_base_url: document.getElementById("set-ollama-url").value.trim(),
      ollama_model: document.getElementById("set-ollama-model").value.trim(),
      hardcover_api_key: document.getElementById("set-hardcover-key").value,
      opds_url: document.getElementById("set-opds-url").value.trim(),
      opds_username: document.getElementById("set-opds-user").value.trim(),
      opds_password: document.getElementById("set-opds-pass").value,
      zlib_cli_enabled: document.getElementById("set-zlib-cli-enabled").checked,
      zlib_cli_path: document.getElementById("set-zlib-cli-path").value.trim(),
      zlib_cli_language: document.getElementById("set-zlib-cli-language").value.trim(),
      kindle_email: document.getElementById("set-kindle-email").value.trim(),
      smtp_host: document.getElementById("set-smtp-host").value.trim(),
      smtp_port: parseInt(document.getElementById("set-smtp-port").value, 10) || 587,
      smtp_username: document.getElementById("set-smtp-user").value.trim(),
      smtp_password: document.getElementById("set-smtp-pass").value,
      smtp_from_email: document.getElementById("set-smtp-from").value.trim(),
      t3_bridge_url: document.getElementById("set-t3-bridge-url").value.trim(),
      t3_bridge_token: document.getElementById("set-t3-bridge-token").value,
      t3_provider: document.getElementById("set-t3-provider").value.trim(),
      t3_model: document.getElementById("set-t3-model").value.trim(),
    };
    try {
      await api("/api/admin/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      [
        "set-openai-key",
        "set-anthropic-key",
        "set-gemini-key",
        "set-hardcover-key",
        "set-opds-pass",
        "set-smtp-pass",
        "set-t3-bridge-token",
      ].forEach((id) => (document.getElementById(id).value = ""));
      showAdminBanner("Admin settings saved!", false);
      await loadAdminDashboard();
    } catch (err) {
      showAdminBanner(err.message, true);
    }
  });

  document.getElementById("test-hardcover-btn").addEventListener("click", async () => {
    const statusEl = document.getElementById("hardcover-status-text");
    const btn = document.getElementById("test-hardcover-btn");
    btn.disabled = true;
    try {
      const res = await api("/api/hardcover/status");
      statusEl.textContent = res.ok
        ? `✓ Connected as @${res.username || res.name} (${res.books_count} books)`
        : `✗ ${res.error || "Not connected"}`;
    } catch (err) {
      statusEl.textContent = `✗ ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("test-t3-bridge-btn").addEventListener("click", async () => {
    const statusEl = document.getElementById("t3-bridge-status-text");
    const btn = document.getElementById("test-t3-bridge-btn");
    btn.disabled = true;
    try {
      const res = await api("/api/change-requests/status");
      statusEl.textContent = res.reachable
        ? `✓ ${res.detail || "Connected to T3 Code"}`
        : `✗ ${res.detail || "Not reachable"}`;
    } catch (err) {
      statusEl.textContent = `✗ ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("admin-refresh-requests-btn").addEventListener("click", loadAdminChangeRequests);

  document.getElementById("generate-pair-code-btn").addEventListener("click", async () => {
    const labelInput = document.getElementById("new-pair-label");
    const box = document.getElementById("generated-pair-box");
    const btn = document.getElementById("generate-pair-code-btn");
    btn.disabled = true;
    try {
      const created = await api("/api/auth/pair-codes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ label: labelInput.value.trim() }),
      });
      _lastGeneratedPairUrl = created.pair_url || "";
      document.getElementById("generated-pair-code").textContent = created.code;
      document.getElementById("generated-pair-ttl").textContent = String(created.ttl_minutes || 15);
      document.getElementById("generated-pair-url").textContent = _lastGeneratedPairUrl;
      box.classList.remove("hidden");
      labelInput.value = "";
      showToast("Pairing code generated!");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("copy-pair-link-btn").addEventListener("click", async () => {
    if (!_lastGeneratedPairUrl) return;
    try {
      await navigator.clipboard.writeText(_lastGeneratedPairUrl);
      showToast("Pairing link copied!");
    } catch {
      showToast("Could not copy automatically — select the link below.", true);
    }
  });

  document.getElementById("admin-change-password-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const cur = document.getElementById("admin-cur-pw").value;
    const next = document.getElementById("admin-new-pw").value;
    try {
      await api("/api/admin/password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_password: cur, new_password: next }),
      });
      document.getElementById("admin-cur-pw").value = "";
      document.getElementById("admin-new-pw").value = "";
      showToast("Admin password updated!");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  checkAdminAuth();
});
