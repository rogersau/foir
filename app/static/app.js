/* FOIR Frontend Application — E-Ink Edition */

const TROPE_GROUPS = [
  {
    label: "Romance",
    items: [
      "Enemies to Lovers",
      "Slow Burn",
      "Grumpy x Sunshine",
      "Forced Proximity",
      "Fake Dating",
      "Friends to Lovers",
      "Second Chance",
      "Only One Bed",
      "Forbidden Love",
      "Morally Grey MMC",
    ],
  },
  {
    label: "Fantasy",
    items: [
      "Found Family",
      "Fae / Court Intrigue",
      "Magic Academy",
      "Dragons",
      "Cozy Fantasy",
      "Romantasy",
      "Strong FMC",
      "Political Intrigue",
      "Heist",
    ],
  },
  {
    label: "Thriller",
    items: [
      "Unreliable Narrator",
      "Locked Room",
      "Small Town Secrets",
      "Dark Academia",
      "Twisty Ending",
      "Dual Timeline",
    ],
  },
  {
    label: "Vibe",
    items: [
      "Witty Banter",
      "Cozy & Comforting",
      "Emotional / Tearjerker",
      "Angsty",
      "Funny / Rom-Com",
      "Atmospheric",
      "Page-Turner",
    ],
  },
];

const CONTENT_WARNINGS = [
  "Cheating",
  "Cliffhanger Ending",
  "Love Triangle",
  "Animal Death",
  "Miscommunication",
  "Pregnancy Trope",
  "Sad Ending",
  "Non-Con / Dub-Con",
];

const state = {
  selectedTropes: new Set(),
  selectedWarnings: new Set(),
  activeTropeTab: "Romance",
  profileWarnings: new Set(),
  currentShelf: "all",
  books: [],
  profile: null,
  settings: null,
  savedMoods: [],
  history: [],
};

// ---------- Helpers ----------

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(msg, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = isError ? `! ${msg}` : msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 4200);
}

function splitCsv(val) {
  return (val || "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

function switchTab(target) {
  document.querySelectorAll(".nav-tab").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === target)
  );
  document.querySelectorAll(".tab-panel").forEach((p) =>
    p.classList.toggle("active", p.id === `tab-${target}`)
  );
  if (window.scrollY > 0) window.scrollTo({ top: 0 });
  if (target === "shelves") loadShelves();
  if (target === "profile") loadProfile();
  if (target === "settings") loadSettings();
}

// ---------- Theme & PWA ----------

function initThemeToggle() {
  const btn = document.getElementById("theme-toggle-btn");
  const icon = document.getElementById("theme-toggle-icon");
  const label = document.getElementById("theme-toggle-label");
  const themeMeta = document.getElementById("theme-color-meta");
  if (!btn) return;

  function syncUi() {
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    icon.textContent = isDark ? "☀" : "☾";
    label.textContent = isDark ? "Paper" : "Night";
    if (themeMeta) themeMeta.setAttribute("content", isDark ? "#151514" : "#f3f0e8");
  }

  btn.addEventListener("click", () => {
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const next = isDark ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("foir-theme", next);
    syncUi();
  });

  syncUi();
}

function registerPwa() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
}

// ---------- E-reader status bar ----------

function initStatusBar() {
  const clock = document.getElementById("status-clock");
  if (!clock) return;
  const tick = () => {
    clock.textContent = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  };
  tick();
  setInterval(tick, 15000);
}

// ---------- Gift Bookplate & Personalization ----------

function applyPersonalization(s) {
  const readerName = (s.reader_name || "").trim();
  const giftNote = (s.gift_note || "").trim();
  const giftFrom = (s.gift_note_from || "").trim();

  // Personalize Ex Libris bookplate & colophon
  const dnaLabel = document.getElementById("dna-label");
  if (dnaLabel) {
    dnaLabel.textContent = readerName
      ? `Ex Libris · ${readerName}'s Reading DNA`
      : "Ex Libris · Your Reading DNA";
  }
  const colophonLeft = document.getElementById("colophon-left");
  if (colophonLeft) {
    colophonLeft.textContent = readerName
      ? `EX LIBRIS ${readerName.toUpperCase()} · FOIR`
      : "FOIR · FUCK OFF, I'M READING";
  }

  // Dedication note card on Discover
  const card = document.getElementById("gift-card");
  const showAgainBtn = document.getElementById("show-gift-again-btn");
  if (!giftNote) {
    card.classList.add("hidden");
    showAgainBtn.classList.add("hidden");
    return;
  }

  showAgainBtn.classList.remove("hidden");
  document.getElementById("gift-eyebrow").textContent = readerName
    ? `Ex Libris · For ${readerName}`
    : "Ex Libris · A Note For You";
  document.getElementById("gift-note-text").textContent = giftNote;
  document.getElementById("gift-signoff").textContent = giftFrom || "";

  const dismissedKey = `foir-gift-dismissed:${giftNote.slice(0, 40)}`;
  if (!localStorage.getItem(dismissedKey)) {
    card.classList.remove("hidden");
  } else {
    card.classList.add("hidden");
  }

  document.getElementById("dismiss-gift-btn").onclick = () => {
    localStorage.setItem(dismissedKey, "1");
    card.classList.add("hidden");
    showToast("Note folded away — you can reopen it anytime from Taste Profile.");
  };

  showAgainBtn.onclick = () => {
    localStorage.removeItem(dismissedKey);
    switchTab("discover");
    card.classList.remove("hidden");
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
}

// ---------- Navigation ----------

function initTabs() {
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
}

// ---------- Saved Moods ----------

async function loadSavedMoods() {
  try {
    state.savedMoods = await api("/api/moods");
    renderSavedMoods();
  } catch (err) {
    console.error(err);
  }
}

function renderSavedMoods() {
  const el = document.getElementById("saved-moods-list");
  if (!state.savedMoods.length) {
    el.innerHTML = `<span class="small muted">No saved moods yet — pick some tropes and click "+ Save Current Mood".</span>`;
    return;
  }

  el.innerHTML = state.savedMoods
    .map(
      (m) => `
        <span class="mood-pill-wrap">
          <button type="button" class="mood-pill-btn" data-mood-id="${m.id}">${escapeHtml(m.name)}</button>
          <button type="button" class="mood-pill-del" data-del-mood="${m.id}" title="Delete mood">×</button>
        </span>
      `
    )
    .join("");

  el.querySelectorAll("[data-mood-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const m = state.savedMoods.find((x) => x.id === Number(btn.dataset.moodId));
      if (!m) return;
      state.selectedTropes = new Set(m.tropes || []);
      state.selectedWarnings = new Set(m.avoid_warnings || []);
      document.getElementById("similar-books-input").value = (m.similar_books || []).join(", ");
      document.getElementById("similar-authors-input").value = (m.similar_authors || []).join(", ");
      document.getElementById("mood-prompt-input").value = m.mood_prompt || "";
      document.getElementById("spice-select").value = m.spice_level || "any";
      document.getElementById("length-select").value = m.length_pref || "any";
      document.getElementById("standalone-check").checked = Boolean(m.standalone_only);
      document.getElementById("completed-check").checked = Boolean(m.completed_series_only);
      renderTropeGroups();
      renderSelectedTropesBar();
      renderWarningChips();
      showToast(`Loaded mood: ${m.name}`);
    });
  });

  el.querySelectorAll("[data-del-mood]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/moods/${btn.dataset.delMood}`, { method: "DELETE" });
      showToast("Mood preset removed.");
      loadSavedMoods();
    });
  });
}

function initSaveMoodModal() {
  const modal = document.getElementById("save-mood-modal");
  const openBtn = document.getElementById("save-mood-btn");
  const closeBtn = document.getElementById("close-mood-btn");
  const backdrop = document.getElementById("close-mood-backdrop");
  const input = document.getElementById("mood-name-input");

  const close = () => modal.classList.add("hidden");
  openBtn.addEventListener("click", () => {
    modal.classList.remove("hidden");
    input.value = "";
    input.focus();
  });
  closeBtn.addEventListener("click", close);
  backdrop.addEventListener("click", close);

  document.getElementById("save-mood-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = input.value.trim();
    if (!name) return;
    try {
      await api("/api/moods", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          tropes: Array.from(state.selectedTropes),
          similar_books: splitCsv(document.getElementById("similar-books-input").value),
          similar_authors: splitCsv(document.getElementById("similar-authors-input").value),
          mood_prompt: document.getElementById("mood-prompt-input").value.trim(),
          spice_level: document.getElementById("spice-select").value,
          length_pref: document.getElementById("length-select").value,
          avoid_warnings: Array.from(state.selectedWarnings),
          standalone_only: document.getElementById("standalone-check").checked,
          completed_series_only: document.getElementById("completed-check").checked,
        }),
      });
      close();
      showToast(`Saved mood "${name}"!`);
      loadSavedMoods();
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

// ---------- Tropes, Warnings & Discover ----------

function renderTropeGroups() {
  const tabsEl = document.getElementById("trope-tabs");
  const container = document.getElementById("trope-groups");
  if (!TROPE_GROUPS.some((g) => g.label === state.activeTropeTab)) {
    state.activeTropeTab = TROPE_GROUPS[0].label;
  }

  tabsEl.innerHTML = TROPE_GROUPS.map((g) => {
    const picked = g.items.filter((t) => state.selectedTropes.has(t)).length;
    const active = g.label === state.activeTropeTab;
    return `<button type="button" role="tab" aria-selected="${active}" class="trope-tab ${active ? "active" : ""}" data-tab-label="${escapeHtml(g.label)}">${escapeHtml(g.label)}${
      picked ? `<span class="trope-tab-count">${picked}</span>` : ""
    }</button>`;
  }).join("");

  const group = TROPE_GROUPS.find((g) => g.label === state.activeTropeTab);
  container.innerHTML = `
    <div class="trope-group-row" role="tabpanel">
      ${group.items
        .map(
          (t) =>
            `<button type="button" class="chip ${
              state.selectedTropes.has(t) ? "selected" : ""
            }" aria-pressed="${state.selectedTropes.has(t)}" data-trope="${escapeHtml(t)}">${escapeHtml(t)}</button>`
        )
        .join("")}
    </div>
  `;

  tabsEl.querySelectorAll("[data-tab-label]").forEach((tab) => {
    tab.addEventListener("click", () => {
      state.activeTropeTab = tab.dataset.tabLabel;
      renderTropeGroups();
    });
  });

  container.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const t = chip.dataset.trope;
      if (state.selectedTropes.has(t)) state.selectedTropes.delete(t);
      else state.selectedTropes.add(t);
      renderTropeGroups();
      renderSelectedTropesBar();
    });
  });

  document
    .getElementById("clear-tropes-btn")
    .classList.toggle("hidden", state.selectedTropes.size === 0);
}

function renderSelectedTropesBar() {
  const bar = document.getElementById("selected-tropes-bar");
  const all = Array.from(state.selectedTropes);
  if (!all.length) {
    bar.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  bar.innerHTML =
    `<span class="selected-bar-label">Your picks</span>` +
    all
      .map(
        (t) =>
          `<button type="button" class="picked" data-remove="${escapeHtml(t)}" title="Remove">${escapeHtml(t)}<span aria-hidden="true">×</span></button>`
      )
      .join("");
  bar.querySelectorAll("[data-remove]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedTropes.delete(btn.dataset.remove);
      renderTropeGroups();
      renderSelectedTropesBar();
    });
  });
}

function updateRefineSummary() {
  const el = document.getElementById("refine-summary");
  if (!el) return;
  const optText = (id) => {
    const sel = document.getElementById(id);
    return sel.options[sel.selectedIndex]?.text.split(/\s[/(]/)[0].trim() || "";
  };
  const spice = document.getElementById("spice-select").value;
  const length = document.getElementById("length-select").value;
  const parts = [
    spice === "any" ? "Any spice" : optText("spice-select"),
    length === "any" ? "any length" : optText("length-select").toLowerCase(),
    optText("count-select"),
  ];
  if (document.getElementById("standalone-check").checked) parts.push("standalones");
  if (document.getElementById("completed-check").checked) parts.push("finished series");
  if (document.getElementById("new-releases-check").checked) parts.push("new releases");
  if (state.selectedWarnings.size) parts.push(`${state.selectedWarnings.size} hard no${state.selectedWarnings.size > 1 ? "'s" : ""}`);
  const likes = splitCsv(document.getElementById("similar-books-input").value).length +
    splitCsv(document.getElementById("similar-authors-input").value).length;
  if (likes) parts.push(`${likes} reference${likes > 1 ? "s" : ""}`);
  el.textContent = parts.join(" · ");
}

function renderWarningChips() {
  const el = document.getElementById("warning-chips");
  el.innerHTML = CONTENT_WARNINGS.map(
    (w) =>
      `<button type="button" class="chip ${
        state.selectedWarnings.has(w) ? "avoid-selected" : ""
      }" aria-pressed="${state.selectedWarnings.has(w)}" data-warning="${escapeHtml(w)}">${escapeHtml(w)}</button>`
  ).join("");

  el.querySelectorAll("[data-warning]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const w = chip.dataset.warning;
      if (state.selectedWarnings.has(w)) state.selectedWarnings.delete(w);
      else state.selectedWarnings.add(w);
      renderWarningChips();
    });
  });
  updateRefineSummary();
}

function renderProfileWarningChips() {
  const el = document.getElementById("pref-warning-chips");
  if (!el) return;
  el.innerHTML = CONTENT_WARNINGS.map(
    (w) =>
      `<button type="button" class="chip ${
        state.profileWarnings.has(w) ? "avoid-selected" : ""
      }" data-pref-warning="${escapeHtml(w)}">${escapeHtml(w)}</button>`
  ).join("");

  el.querySelectorAll("[data-pref-warning]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const w = chip.dataset.prefWarning;
      if (state.profileWarnings.has(w)) state.profileWarnings.delete(w);
      else state.profileWarnings.add(w);
      renderProfileWarningChips();
    });
  });
}

function addCustomTrope() {
  const input = document.getElementById("custom-trope-input");
  const raw = input.value.trim();
  if (!raw) return;
  splitCsv(raw).forEach((t) => state.selectedTropes.add(t));
  input.value = "";
  renderTropeGroups();
  renderSelectedTropesBar();
}

function appendToInput(inputId, value) {
  const el = document.getElementById(inputId);
  const existing = splitCsv(el.value);
  if (!existing.includes(value)) {
    existing.push(value);
    el.value = existing.join(", ");
  }
  updateRefineSummary();
}

function renderQuickPicksFromProfile(profile) {
  const booksEl = document.getElementById("quick-loved-books");
  const authorsEl = document.getElementById("quick-fav-authors");

  const books = (profile.loved_books || []).slice(0, 5);
  booksEl.innerHTML = books.length
    ? books
        .map(
          (b) =>
            `<button type="button" class="quick-pick" data-book="${escapeHtml(b.title)}">+ ${escapeHtml(b.title)}</button>`
        )
        .join("")
    : "";
  booksEl.querySelectorAll("[data-book]").forEach((btn) =>
    btn.addEventListener("click", () => appendToInput("similar-books-input", btn.dataset.book))
  );

  const authors = (profile.top_authors || []).slice(0, 5);
  authorsEl.innerHTML = authors.length
    ? authors
        .map(
          (a) =>
            `<button type="button" class="quick-pick" data-author="${escapeHtml(a.author)}">+ ${escapeHtml(a.author)}</button>`
        )
        .join("")
    : "";
  authorsEl.querySelectorAll("[data-author]").forEach((btn) =>
    btn.addEventListener("click", () => appendToInput("similar-authors-input", btn.dataset.author))
  );
}

// ---------- Recent Recommendation History ----------

async function loadRecommendationHistory() {
  try {
    state.history = await api("/api/recommendations/history");
    const drawer = document.getElementById("history-drawer");
    const list = document.getElementById("history-list");
    const countEl = document.getElementById("history-count");

    if (!state.history.length) {
      drawer.classList.add("hidden");
      return;
    }

    drawer.classList.remove("hidden");
    countEl.textContent = state.history.length;
    list.innerHTML = state.history
      .map((item, idx) => {
        const req = item.request || {};
        const recs = (item.response && item.response.recommendations) || [];
        const labelBits = [
          ...(req.tropes || []).slice(0, 3),
          ...(req.similar_authors || []).slice(0, 2),
          req.mood_prompt ? `"${req.mood_prompt.slice(0, 40)}"` : "",
        ].filter(Boolean);
        const label = labelBits.length ? labelBits.join(" · ") : "General recommendation";
        const dateStr = (item.created_at || "").slice(0, 10);
        return `
          <button type="button" class="history-item" data-hist-idx="${idx}">
            <span><strong>${escapeHtml(label)}</strong></span>
            <span class="small muted" style="white-space:nowrap;">${recs.length} books · ${escapeHtml(dateStr)}</span>
          </button>
        `;
      })
      .join("");

    list.querySelectorAll("[data-hist-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = state.history[Number(btn.dataset.histIdx)];
        if (!item) return;
        const recs = (item.response && item.response.recommendations) || [];
        renderRecommendationCards(recs);
        showToast(`Restored ${recs.length} recommendations from ${(item.created_at || "").slice(0, 10)}.`);
        document.getElementById("rec-results").scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
  } catch (err) {
    console.error(err);
  }
}

// ---------- Recommendations & TBR Roulette ----------

async function runRecommendations() {
  const btn = document.getElementById("recommend-btn");
  const loading = document.getElementById("rec-loading");
  const resultsEl = document.getElementById("rec-results");
  const warnEl = document.getElementById("rec-warning");

  const payload = {
    tropes: Array.from(state.selectedTropes),
    similar_books: splitCsv(document.getElementById("similar-books-input").value),
    similar_authors: splitCsv(document.getElementById("similar-authors-input").value),
    mood_prompt: document.getElementById("mood-prompt-input").value.trim(),
    spice_level: document.getElementById("spice-select").value,
    length_pref: document.getElementById("length-select").value,
    avoid_warnings: Array.from(state.selectedWarnings),
    standalone_only: document.getElementById("standalone-check").checked,
    completed_series_only: document.getElementById("completed-check").checked,
    new_releases_only: document.getElementById("new-releases-check").checked,
    use_taste_profile: document.getElementById("use-profile-check").checked,
    count: parseInt(document.getElementById("count-select").value, 10) || 6,
  };

  btn.disabled = true;
  document.getElementById("rec-loading-text").textContent =
    "Searching published catalogs, verifying editions, and checking sources...";
  loading.classList.remove("hidden");
  warnEl.classList.add("hidden");
  resultsEl.innerHTML = "";

  try {
    const data = await api("/api/recommendations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (data.warning) {
      warnEl.textContent = data.warning;
      warnEl.classList.remove("hidden");
    }

    renderRecommendationCards(data.recommendations || []);
    loadRecommendationHistory();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
    loading.classList.add("hidden");
  }
}

async function runTbrPick(mode = "mood") {
  const loading = document.getElementById("rec-loading");
  const resultsEl = document.getElementById("rec-results");
  const warnEl = document.getElementById("rec-warning");

  switchTab("discover");
  document.getElementById("rec-loading-text").textContent =
    mode === "random"
      ? "Spinning your To Be Read shelf..."
      : "Matching your To Be Read shelf against tonight's vibe...";
  loading.classList.remove("hidden");
  warnEl.classList.add("hidden");
  resultsEl.innerHTML = "";

  try {
    const data = await api("/api/tbr/pick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        tropes: Array.from(state.selectedTropes),
        mood_prompt: document.getElementById("mood-prompt-input").value.trim(),
        spice_level: document.getElementById("spice-select").value,
        length_pref: document.getElementById("length-select").value,
        avoid_warnings: Array.from(state.selectedWarnings),
        mode,
        count: mode === "random" ? 1 : 3,
      }),
    });

    if (data.warning) {
      warnEl.textContent = data.warning;
      warnEl.classList.remove("hidden");
    }

    renderRecommendationCards(data.recommendations || [], { isTbrPick: true });
    if ((data.recommendations || []).length) {
      document.getElementById("rec-results").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  } catch (err) {
    showToast(err.message, true);
  } finally {
    loading.classList.add("hidden");
  }
}

function renderRecommendationCards(recs, opts = {}) {
  const resultsEl = document.getElementById("rec-results");
  if (!recs.length) {
    resultsEl.innerHTML = `<div class="card"><p class="muted">No matches found — try tweaking your tropes or saving a few books to your shelves first!</p></div>`;
    return;
  }

  resultsEl.innerHTML = recs
    .map((book, idx) => {
      const cover = book.cover_url
        ? `<img src="${escapeHtml(book.cover_url)}" alt="${escapeHtml(book.title)}" loading="lazy" />`
        : `<span>${escapeHtml(book.title)}</span>`;

      const submeta = [
        opts.isTbrPick ? `<span class="verified-tag">§ On Your TBR</span>` : "",
        book.published_year ? `${book.published_year}` : "",
        book.page_count ? `${book.page_count} pp` : "",
        book.verified && !opts.isTbrPick ? `<span class="verified-tag">✓ Published</span>` : "",
      ]
        .filter(Boolean)
        .join(" · ");

      const tropes = (book.matched_tropes || [])
        .map((t) => `<span class="mini-pill">${escapeHtml(t)}</span>`)
        .join("");

      const sources = (book.sources || [])
        .map((s) => {
          if (s.can_send_to_kindle) {
            return `<button type="button" class="btn btn-accent btn-sm send-kindle-btn"
              data-idx="${idx}"
              data-source-id="${escapeHtml(s.source_id)}"
              data-file-id="${escapeHtml(s.file_id || "")}"
              data-url="${escapeHtml(s.url || "")}">
              ${escapeHtml(s.label)} →
            </button>`;
          }
          return `<a class="btn btn-secondary btn-sm" href="${escapeHtml(s.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(s.label)} ↗</a>`;
        })
        .join("");

      const descText = (book.description || "").trim();
      const isLongDesc = descText.length > 190;
      const blurbBlock = descText
        ? `
          <div class="rec-blurb-wrap">
            <div class="blurb-label">Blurb</div>
            <p class="rec-desc ${isLongDesc ? "clamped" : ""}" id="rec-blurb-${idx}">${escapeHtml(descText)}</p>
            ${
              isLongDesc
                ? `<button type="button" class="link-btn blurb-toggle-btn" data-target="rec-blurb-${idx}">Read full blurb ▾</button>`
                : ""
            }
          </div>
        `
        : "";

      return `
        <article class="rec-card" data-rec-idx="${idx}">
          <div class="rec-top">
            <div class="cover-wrap">${cover}</div>
            <div class="rec-meta">
              <h3>${escapeHtml(book.title)}</h3>
              <div class="rec-author">${escapeHtml(book.author || "Unknown author")}</div>
              <div class="rec-submeta">${submeta}</div>
              <div class="pill-list" style="margin-top: 0.5rem;">${tropes}</div>
            </div>
          </div>
          ${blurbBlock}
          ${book.reason ? `<div class="rec-reason">${escapeHtml(book.reason)}</div>` : ""}
          <div class="source-actions">${sources}</div>
          <div class="shelf-actions">
            ${
              opts.isTbrPick
                ? `<button type="button" class="btn btn-primary btn-sm save-shelf-btn" data-idx="${idx}" data-shelf="currently-reading">Start Reading</button>`
                : `<button type="button" class="btn btn-primary btn-sm save-shelf-btn" data-idx="${idx}" data-shelf="to-read">+ Save to TBR</button>`
            }
            <button type="button" class="btn btn-ghost btn-sm save-shelf-btn" data-idx="${idx}" data-shelf="read">Already Read</button>
            <button type="button" class="btn btn-ghost btn-sm save-shelf-btn" data-idx="${idx}" data-shelf="dismissed">Not for Me</button>
          </div>
        </article>
      `;
    })
    .join("");

  resultsEl.querySelectorAll(".blurb-toggle-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = document.getElementById(btn.dataset.target);
      if (!target) return;
      const expanded = !target.classList.toggle("clamped");
      btn.textContent = expanded ? "Show less ▴" : "Read full blurb ▾";
    });
  });

  resultsEl.querySelectorAll(".save-shelf-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const book = recs[Number(btn.dataset.idx)];
      const shelf = btn.dataset.shelf;
      try {
        await api("/api/books", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: book.title,
            author: book.author,
            isbn: book.isbn,
            shelf,
            cover_url: book.cover_url,
            description: book.description,
            published_year: book.published_year,
            page_count: book.page_count,
            genres: book.genres,
            tropes: book.matched_tropes,
            source_origin: "recommendation",
          }),
        });
        const label =
          shelf === "currently-reading"
            ? "Moved to Currently Reading — happy reading!"
            : shelf === "to-read"
            ? "Saved to To Be Read!"
            : shelf === "read"
            ? "Marked as Read (won't be suggested again)."
            : "Dismissed (won't be suggested again).";
        showToast(label);
        btn.disabled = true;
        btn.textContent = "✓ Saved";
        refreshHeaderStats();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });

  resultsEl.querySelectorAll(".send-kindle-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const book = recs[Number(btn.dataset.idx)];
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Sending...";
      try {
        const res = await api("/api/kindle/send", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: book.title,
            author: book.author,
            source_id: btn.dataset.sourceId,
            file_id: btn.dataset.fileId,
            url: btn.dataset.url,
          }),
        });
        showToast(res.message || "Sent to Kindle!");
        btn.textContent = "✓ Sent to Kindle";
      } catch (err) {
        showToast(err.message, true);
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  });
}

// ---------- Shelves & Library Enrichment ----------

async function loadShelves() {
  const search = document.getElementById("shelf-search").value.trim();
  const params = new URLSearchParams({ shelf: state.currentShelf });
  if (search) params.set("search", search);

  try {
    state.books = await api(`/api/books?${params.toString()}`);
    renderShelves();
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderShelves() {
  const el = document.getElementById("shelves-list");
  if (!state.books.length) {
    el.innerHTML = `<div class="card"><p class="muted">No books on this shelf yet. Import your Goodreads / Amazon history or click <strong>+ Add a Book</strong>.</p></div>`;
    return;
  }

  el.innerHTML = state.books
    .map((b) => {
      const stars = [1, 2, 3, 4, 5]
        .map(
          (n) =>
            `<button type="button" class="star-btn ${
              (b.rating || 0) >= n ? "filled" : ""
            }" data-book-id="${b.id}" data-rating="${n}" title="Rate ${n} stars">★</button>`
        )
        .join("");

      const thumb = b.cover_url
        ? `<div class="shelf-thumb"><img src="${escapeHtml(b.cover_url)}" alt="${escapeHtml(b.title)}" loading="lazy" /></div>`
        : `<div class="shelf-thumb"><span>${escapeHtml(b.title)}</span></div>`;

      const metaBits = [
        b.source_origin,
        b.page_count ? `${b.page_count}p` : "",
        b.date_read || "",
      ]
        .filter(Boolean)
        .join(" · ");

      return `
        <div class="shelf-card">
          <div class="shelf-card-main">
            ${thumb}
            <div class="shelf-card-info">
              <div class="shelf-card-head">
                <div>
                  <h3 style="font-size: 1.12rem; line-height: 1.25;">${escapeHtml(b.title)}</h3>
                  <div class="rec-author">${escapeHtml(b.author || "Unknown author")}</div>
                </div>
                <button type="button" class="icon-btn delete-book-btn" data-id="${b.id}" title="Remove">×</button>
              </div>
              <div class="row-between" style="margin-top: 0.5rem;">
                <div class="stars">${stars}</div>
                <select class="shelf-select" data-id="${b.id}">
                  <option value="to-read" ${b.shelf === "to-read" ? "selected" : ""}>To Be Read</option>
                  <option value="currently-reading" ${b.shelf === "currently-reading" ? "selected" : ""}>Reading</option>
                  <option value="read" ${b.shelf === "read" ? "selected" : ""}>Read</option>
                  <option value="dnf" ${b.shelf === "dnf" ? "selected" : ""}>DNF</option>
                  <option value="dismissed" ${b.shelf === "dismissed" ? "selected" : ""}>Dismissed</option>
                </select>
              </div>
            </div>
          </div>
          ${
            b.genres && b.genres.length
              ? `<div class="pill-list">${b.genres
                  .slice(0, 4)
                  .map((g) => `<span class="mini-pill">${escapeHtml(g)}</span>`)
                  .join("")}</div>`
              : ""
          }
          ${
            b.description
              ? `<details class="shelf-blurb"><summary>Blurb</summary><p>${escapeHtml(b.description)}</p></details>`
              : ""
          }
          <div class="row-between">
            <span class="small muted">${escapeHtml(metaBits)}</span>
            <button type="button" class="link-btn lookup-sources-btn" data-title="${escapeHtml(b.title)}" data-author="${escapeHtml(b.author)}" data-isbn="${escapeHtml(b.isbn)}">Get / Kindle ↗</button>
          </div>
          <div class="source-actions hidden" id="shelf-sources-${b.id}"></div>
        </div>
      `;
    })
    .join("");

  el.querySelectorAll(".star-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.bookId;
      const rating = Number(btn.dataset.rating);
      await api(`/api/books/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rating }),
      });
      loadShelves();
    });
  });

  el.querySelectorAll(".shelf-select").forEach((sel) => {
    sel.addEventListener("change", async () => {
      await api(`/api/books/${sel.dataset.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ shelf: sel.value }),
      });
      showToast("Shelf updated.");
      refreshHeaderStats();
    });
  });

  el.querySelectorAll(".delete-book-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/books/${btn.dataset.id}`, { method: "DELETE" });
      showToast("Removed from library.");
      loadShelves();
      refreshHeaderStats();
    });
  });

  el.querySelectorAll(".lookup-sources-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const card = btn.closest(".shelf-card");
      const target = card.querySelector(".source-actions");
      target.classList.remove("hidden");
      target.innerHTML = `<span class="small muted">Checking sources...</span>`;
      const q = new URLSearchParams({
        title: btn.dataset.title,
        author: btn.dataset.author,
        isbn: btn.dataset.isbn,
      });
      try {
        const opts = await api(`/api/sources/lookup?${q.toString()}`);
        target.innerHTML = opts
          .map((s) =>
            s.can_send_to_kindle
              ? `<button type="button" class="btn btn-accent btn-sm shelf-kindle-btn"
                  data-title="${escapeHtml(btn.dataset.title)}"
                  data-author="${escapeHtml(btn.dataset.author)}"
                  data-source-id="${escapeHtml(s.source_id)}"
                  data-file-id="${escapeHtml(s.file_id || "")}"
                  data-url="${escapeHtml(s.url || "")}">${escapeHtml(s.label)} →</button>`
              : `<a class="btn btn-secondary btn-sm" href="${escapeHtml(s.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(s.label)} ↗</a>`
          )
          .join("");

        target.querySelectorAll(".shelf-kindle-btn").forEach((kb) => {
          kb.addEventListener("click", async () => {
            kb.disabled = true;
            kb.textContent = "Sending...";
            try {
              const res = await api("/api/kindle/send", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  title: kb.dataset.title,
                  author: kb.dataset.author,
                  source_id: kb.dataset.sourceId,
                  file_id: kb.dataset.fileId,
                  url: kb.dataset.url,
                }),
              });
              showToast(res.message || "Sent to Kindle!");
              kb.textContent = "✓ Sent";
            } catch (err) {
              showToast(err.message, true);
              kb.disabled = false;
              kb.textContent = "Retry Send";
            }
          });
        });
      } catch (err) {
        target.innerHTML = `<span class="small muted">${escapeHtml(err.message)}</span>`;
      }
    });
  });
}

function initEnrichButton() {
  const btn = document.getElementById("enrich-library-btn");
  const banner = document.getElementById("enrich-banner");
  const origLabel = btn.textContent;
  let running = false;
  let stopRequested = false;

  btn.addEventListener("click", async () => {
    if (running) {
      stopRequested = true;
      btn.disabled = true;
      btn.textContent = "Stopping...";
      return;
    }

    running = true;
    stopRequested = false;
    btn.textContent = "■ Stop Enriching";
    banner.classList.remove("hidden");
    banner.textContent = "Fetching covers, page counts, and genres...";

    let totalChecked = 0;
    let totalEnriched = 0;
    let totalTarget = null;
    let lastRemaining = 0;

    try {
      while (!stopRequested) {
        const res = await api("/api/books/enrich?limit=20", { method: "POST" });
        if (totalTarget === null) {
          totalTarget = res.total_needing_before ?? res.checked + res.remaining;
        }
        totalChecked += res.checked;
        totalEnriched += res.enriched;
        lastRemaining = res.remaining;

        if (res.checked === 0) {
          break;
        }

        if (res.remaining > 0 && !stopRequested) {
          banner.textContent = `Enriching library… ${totalChecked} of ${totalTarget} checked (${totalEnriched} enriched, ${res.remaining} remaining).`;
          btn.textContent = `■ Stop (${totalChecked}/${totalTarget})`;
        }

        loadShelves();

        if (res.remaining === 0) {
          break;
        }
      }

      if (totalChecked === 0) {
        banner.textContent = "Every book on your shelves has already been checked for covers, page counts, and genres!";
      } else if (stopRequested && lastRemaining > 0) {
        banner.textContent = `Paused after checking ${totalChecked} books (${totalEnriched} enriched). ${lastRemaining} remaining — click again to resume.`;
      } else {
        banner.textContent = `Done! Enriched ${totalEnriched} of ${totalChecked} checked books with covers, pages, and genres.`;
      }
      loadShelves();
      loadProfile();
    } catch (err) {
      showToast(err.message, true);
      if (totalChecked > 0) {
        banner.textContent = `Enriched ${totalEnriched} of ${totalChecked} checked books before an error occurred. Click again to resume.`;
      }
    } finally {
      running = false;
      stopRequested = false;
      btn.disabled = false;
      btn.textContent = origLabel;
    }
  });
}

// ---------- Add Book Modal ----------

function initAddBookModal() {
  const modal = document.getElementById("add-book-modal");
  const openBtn = document.getElementById("open-add-book-btn");
  const closeBtn = document.getElementById("close-modal-btn");
  const backdrop = document.getElementById("close-modal-backdrop");
  const searchBtn = document.getElementById("catalog-search-btn");
  const input = document.getElementById("catalog-search-input");

  const close = () => modal.classList.add("hidden");
  openBtn.addEventListener("click", () => {
    modal.classList.remove("hidden");
    input.focus();
  });
  closeBtn.addEventListener("click", close);
  backdrop.addEventListener("click", close);

  async function doSearch() {
    const q = input.value.trim();
    if (!q) return;
    const resEl = document.getElementById("catalog-results");
    resEl.innerHTML = `<p class="muted">Searching Open Library &amp; Google Books...</p>`;
    try {
      const hits = await api(`/api/catalog/search?q=${encodeURIComponent(q)}`);
      if (!hits.length) {
        resEl.innerHTML = `<p class="muted">No results found.</p>`;
        return;
      }
      resEl.innerHTML = hits
        .map(
          (h, idx) => `
            <div class="catalog-item">
              <div class="catalog-item-main">
                ${
                  h.cover_url
                    ? `<div class="catalog-thumb"><img src="${escapeHtml(h.cover_url)}" alt="${escapeHtml(h.title)}" loading="lazy" /></div>`
                    : ""
                }
                <div style="min-width: 0; flex: 1;">
                  <strong>${escapeHtml(h.title)}</strong>
                  <div class="small muted">${escapeHtml(h.author || "Unknown")}${h.published_year ? ` · ${h.published_year}` : ""}${h.page_count ? ` · ${h.page_count}p` : ""}</div>
                  ${
                    h.description
                      ? `<p class="catalog-blurb">${escapeHtml(h.description)}</p>`
                      : ""
                  }
                </div>
              </div>
              <div class="source-actions" style="flex-shrink: 0;">
                <button type="button" class="btn btn-primary btn-sm add-hit-btn" data-idx="${idx}" data-shelf="read">+ Read</button>
                <button type="button" class="btn btn-secondary btn-sm add-hit-btn" data-idx="${idx}" data-shelf="to-read">+ TBR</button>
              </div>
            </div>
          `
        )
        .join("");
      resEl.querySelectorAll(".add-hit-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const hit = hits[Number(btn.dataset.idx)];
          await api("/api/books", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ...hit, shelf: btn.dataset.shelf, source_origin: "manual" }),
          });
          showToast(`Added "${hit.title}"!`);
          btn.disabled = true;
          btn.textContent = "✓ Added";
          loadShelves();
          refreshHeaderStats();
        });
      });
    } catch (err) {
      resEl.innerHTML = `<p class="muted">${escapeHtml(err.message)}</p>`;
    }
  }

  searchBtn.addEventListener("click", doSearch);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") doSearch();
  });
}

// ---------- Imports ----------

function initImports() {
  const banner = document.getElementById("import-banner");

  const hcSyncBtn = document.getElementById("hardcover-sync-btn");
  if (hcSyncBtn) {
    hcSyncBtn.addEventListener("click", async () => {
      const orig = hcSyncBtn.textContent;
      hcSyncBtn.disabled = true;
      hcSyncBtn.textContent = "Syncing from Hardcover...";
      try {
        const res = await api("/api/import/hardcover", { method: "POST" });
        banner.className = "banner banner-success";
        banner.innerHTML = `<strong>Hardcover sync complete:</strong> ${res.imported} new books added, ${res.updated} updated${
          res.notes && res.notes.length ? `<br/><span class="small">${escapeHtml(res.notes.join(" "))}</span>` : ""
        }`;
        banner.classList.remove("hidden");
        refreshHeaderStats();
        loadProfile();
      } catch (err) {
        banner.className = "banner banner-error";
        banner.textContent = err.message;
        banner.classList.remove("hidden");
      } finally {
        hcSyncBtn.disabled = false;
        hcSyncBtn.textContent = orig;
      }
    });
  }

  const zlibHistoryBtn = document.getElementById("zlib-history-sync-btn");
  if (zlibHistoryBtn) {
    zlibHistoryBtn.addEventListener("click", async () => {
      const shelf = document.getElementById("zlib-history-shelf").value;
      const orig = zlibHistoryBtn.textContent;
      zlibHistoryBtn.disabled = true;
      zlibHistoryBtn.textContent = "Importing Z-Library history...";
      try {
        const res = await api(`/api/import/zlib-history?shelf=${encodeURIComponent(shelf)}`, { method: "POST" });
        banner.className = "banner banner-success";
        banner.innerHTML = `<strong>Z-Library import complete:</strong> ${res.imported} new books added, ${res.updated} updated${
          res.notes && res.notes.length ? `<br/><span class="small">${escapeHtml(res.notes.join(" "))}</span>` : ""
        }`;
        banner.classList.remove("hidden");
        refreshHeaderStats();
        loadProfile();
      } catch (err) {
        banner.className = "banner banner-error";
        banner.textContent = err.message;
        banner.classList.remove("hidden");
      } finally {
        zlibHistoryBtn.disabled = false;
        zlibHistoryBtn.textContent = orig;
      }
    });
  }

  document.querySelectorAll(".upload-form").forEach((form) => {
    if (form.id === "epub-upload-kindle-form") return;
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fileInput = form.querySelector('input[type="file"]');
      if (!fileInput.files.length) return;
      const fd = new FormData();
      fd.append("file", fileInput.files[0]);
      const btn = form.querySelector('button[type="submit"]');
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Importing...";
      try {
        const res = await api(form.dataset.endpoint, { method: "POST", body: fd });
        banner.className = "banner banner-success";
        banner.innerHTML = `<strong>Import complete (${escapeHtml(res.source)}):</strong> ${res.imported} new books added, ${res.updated} updated${
          res.notes && res.notes.length ? `<br/><span class="small">${escapeHtml(res.notes.join(" "))}</span>` : ""
        }`;
        banner.classList.remove("hidden");
        fileInput.value = "";
        refreshHeaderStats();
        loadProfile();
      } catch (err) {
        banner.className = "banner banner-error";
        banner.textContent = err.message;
        banner.classList.remove("hidden");
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  });

  document.getElementById("quick-list-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = document.getElementById("quick-list-text").value.trim();
    if (!text) return;
    const fd = new FormData();
    fd.append("text", text);
    fd.append("shelf", document.getElementById("quick-list-shelf").value);
    try {
      const res = await api("/api/import/quick-list", { method: "POST", body: fd });
      banner.className = "banner banner-success";
      banner.textContent = `Imported ${res.imported} new books (${res.updated} updated).`;
      banner.classList.remove("hidden");
      document.getElementById("quick-list-text").value = "";
      refreshHeaderStats();
      loadProfile();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("epub-upload-kindle-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const fileInput = form.querySelector('input[type="file"]');
    if (!fileInput.files.length) return;
    const fd = new FormData();
    fd.append("file", fileInput.files[0]);
    const btn = form.querySelector('button[type="submit"]');
    btn.disabled = true;
    btn.textContent = "Sending...";
    try {
      const res = await api("/api/kindle/send-upload", { method: "POST", body: fd });
      showToast(res.message || "Sent to Kindle!");
      fileInput.value = "";
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Send EPUB to Kindle →";
    }
  });
}

// ---------- Taste Profile & Year in Review ----------

function renderYearInReview(yir) {
  if (!yir || !yir.year) return;
  document.getElementById("yir-title").textContent = `${yir.year} Year in Review`;

  const sel = document.getElementById("yir-year-select");
  const years = yir.available_years || [yir.year];
  sel.innerHTML = years
    .map((y) => `<option value="${y}" ${y === yir.year ? "selected" : ""}>${y}</option>`)
    .join("");
  sel.onchange = () => loadProfile(Number(sel.value));

  const topAuthorStr = yir.top_author
    ? `${yir.top_author.author} (${yir.top_author.count})`
    : "—";

  document.getElementById("yir-metrics").innerHTML = `
    <div class="yir-metric"><div class="yir-metric-val">${yir.books_read}</div><div class="yir-metric-lbl">Books in ${yir.year}</div></div>
    <div class="yir-metric"><div class="yir-metric-val">${(yir.pages_read || 0).toLocaleString()}</div><div class="yir-metric-lbl">Pages Logged</div></div>
    <div class="yir-metric"><div class="yir-metric-val">${yir.avg_rating ?? "—"}</div><div class="yir-metric-lbl">Avg Rating</div></div>
    <div class="yir-metric"><div class="yir-metric-val" style="font-size:1.05rem;">${escapeHtml(topAuthorStr)}</div><div class="yir-metric-lbl">Most-Read Author</div></div>
  `;

  const monthly = yir.monthly || [];
  const maxCount = Math.max(1, ...monthly.map((m) => m.count));
  document.getElementById("yir-bars").innerHTML = monthly
    .map((m) => {
      const pct = m.count > 0 ? Math.max(12, Math.round((m.count / maxCount) * 76)) : 0;
      return `
        <div class="yir-bar-col" title="${m.month}: ${m.count} book(s)">
          <span class="yir-bar-count">${m.count > 0 ? m.count : ""}</span>
          <div class="yir-bar-fill ${m.count === 0 ? "empty" : ""}" style="height: ${pct}px;"></div>
          <span class="yir-bar-lbl">${m.month}</span>
        </div>
      `;
    })
    .join("");

  const hof = yir.hall_of_fame || [];
  const hofEl = document.getElementById("yir-hof");
  hofEl.innerHTML = hof.length
    ? hof
        .map(
          (b) => `
            <div class="hof-item">
              <div class="hof-mini-cover">${
                b.cover_url
                  ? `<img src="${escapeHtml(b.cover_url)}" alt="${escapeHtml(b.title)}" loading="lazy" />`
                  : "★"
              }</div>
              <div style="min-width:0;">
                <div style="font-weight:600; font-size:0.9rem; line-height:1.2;">${escapeHtml(b.title)}</div>
                <div class="small muted">${escapeHtml(b.author || "")}</div>
              </div>
            </div>
          `
        )
        .join("")
    : `<span class="small muted">Rate your favorite reads 5★ to see your ${yir.year} Hall of Fame here.</span>`;
}

async function loadProfile(year = null) {
  try {
    const url = year ? `/api/profile?year=${year}` : "/api/profile";
    const profile = await api(url);
    state.profile = profile;
    renderQuickPicksFromProfile(profile);

    document.getElementById("nav-count").textContent = profile.stats.total_books || 0;
    document.getElementById("dna-summary").textContent =
      profile.ai_summary ||
      "Click 'Refresh Reading DNA' once you've imported a few books to generate your personalized reading summary.";

    if (profile.reader_name) {
      document.getElementById("dna-label").textContent = `Ex Libris · ${profile.reader_name}'s Reading DNA`;
    }

    document.getElementById("profile-stats").innerHTML = `
      <div class="stat-tile"><div class="stat-value">${profile.stats.read}</div><div class="stat-label">Books Read</div></div>
      <div class="stat-tile"><div class="stat-value">${profile.stats.to_read}</div><div class="stat-label">To Be Read</div></div>
      <div class="stat-tile"><div class="stat-value">${profile.stats.currently_reading}</div><div class="stat-label">Reading Now</div></div>
      <div class="stat-tile"><div class="stat-value">${profile.stats.avg_rating ?? "—"}</div><div class="stat-label">Avg Star Rating</div></div>
    `;

    renderYearInReview(profile.year_in_review);

    const p = profile.preferences || {};
    document.getElementById("pref-fav-tropes").value = (p.favorite_tropes || []).join(", ");
    document.getElementById("pref-avoid-tropes").value = (p.avoid_tropes || []).join(", ");
    document.getElementById("pref-fav-authors").value = (p.favorite_authors || []).join(", ");
    document.getElementById("pref-spice").value = p.preferred_spice || "any";
    document.getElementById("pref-length").value = p.preferred_length || "any";
    document.getElementById("pref-pacing").value = p.preferred_pacing || "any";
    document.getElementById("pref-notes").value = p.extra_notes || "";

    state.profileWarnings = new Set(p.avoid_warnings || []);
    renderProfileWarningChips();

    // Seed Discover's avoid warnings from saved defaults if user hasn't picked any yet
    if (!state.selectedWarnings.size && (p.avoid_warnings || []).length) {
      state.selectedWarnings = new Set(p.avoid_warnings);
      renderWarningChips();
    }

    document.getElementById("profile-top-authors").innerHTML = profile.top_authors.length
      ? profile.top_authors
          .map(
            (a) =>
              `<span class="mini-pill">${escapeHtml(a.author)} (${a.count}${
                a.avg_rating ? ` · ${a.avg_rating}★` : ""
              })</span>`
          )
          .join("")
      : `<span class="small muted">Import your reading history to see your top authors.</span>`;

    document.getElementById("profile-top-genres").innerHTML = profile.top_genres.length
      ? profile.top_genres
          .map((g) => `<span class="mini-pill">${escapeHtml(g.name)} (${g.count})</span>`)
          .join("")
      : `<span class="small muted">Genres &amp; shelves will appear as you import or add books.</span>`;

    document.getElementById("profile-loved-books").innerHTML = profile.loved_books.length
      ? profile.loved_books
          .slice(0, 10)
          .map(
            (b) =>
              `<li><span><strong>${escapeHtml(b.title)}</strong> <span class="muted">by ${escapeHtml(b.author || "Unknown")}</span></span><span>${
                b.rating ? "★".repeat(b.rating) : ""
              }</span></li>`
          )
          .join("")
      : `<li class="muted">No rated or read books yet.</li>`;
  } catch (err) {
    console.error(err);
  }
}

function initProfileForm() {
  document.getElementById("profile-prefs-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/profile/preferences", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          favorite_tropes: splitCsv(document.getElementById("pref-fav-tropes").value),
          avoid_tropes: splitCsv(document.getElementById("pref-avoid-tropes").value),
          avoid_warnings: Array.from(state.profileWarnings),
          favorite_authors: splitCsv(document.getElementById("pref-fav-authors").value),
          preferred_spice: document.getElementById("pref-spice").value,
          preferred_length: document.getElementById("pref-length").value,
          preferred_pacing: document.getElementById("pref-pacing").value,
          extra_notes: document.getElementById("pref-notes").value.trim(),
        }),
      });
      state.selectedWarnings = new Set(state.profileWarnings);
      renderWarningChips();
      showToast("Taste preferences saved!");
      loadProfile();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("refresh-dna-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Generating...";
    try {
      const res = await api("/api/profile/summary", { method: "POST" });
      document.getElementById("dna-summary").textContent = res.ai_summary;
      showToast("Reading DNA refreshed!");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "✦ Refresh Reading DNA";
    }
  });
}

// ---------- Settings ----------

async function loadZlibCliStatus() {
  const el = document.getElementById("zlib-cli-status");
  try {
    const st = await api("/api/sources/zlib-cli/status");
    if (!st.binary) {
      el.textContent = st.detail || "zlib was not found.";
      return;
    }
    const parts = [st.version || "zlib"];
    if (!st.enabled) {
      parts.push("disabled in Settings");
    } else if (!st.logged_in) {
      parts.push(st.detail || "not logged in");
    } else if (st.quota_known) {
      parts.push(`logged in · ${st.daily_remaining} of ${st.daily_allowed} downloads left today`);
    } else {
      parts.push("logged in");
    }
    el.textContent = parts.join(" · ");
  } catch (err) {
    el.textContent = `Could not check the zlib CLI: ${err.message}`;
  }
}

async function loadSettings() {
  try {
    const [s, sources] = await Promise.all([api("/api/settings"), api("/api/sources")]);
    state.settings = s;
    applyPersonalization(s);

    document.getElementById("set-reader-name").value = s.reader_name || "";
    document.getElementById("set-gift-note").value = s.gift_note || "";
    document.getElementById("set-gift-from").value = s.gift_note_from || "";

    document.getElementById("set-llm-provider").value = s.llm_provider || "auto";
    document.getElementById("set-openai-url").value = s.openai_base_url || "";
    document.getElementById("set-openai-model").value = s.openai_model || "";
    document.getElementById("set-anthropic-model").value = s.anthropic_model || "";
    document.getElementById("set-gemini-model").value = s.gemini_model || "";
    document.getElementById("set-ollama-url").value = s.ollama_base_url || "";
    document.getElementById("set-ollama-model").value = s.ollama_model || "";

    document.getElementById("set-amazon-domain").value = s.amazon_domain || "amazon.com";
    document.getElementById("set-opds-url").value = s.opds_url || "";
    document.getElementById("set-opds-user").value = s.opds_username || "";

    document.getElementById("set-zlib-cli-enabled").checked = s.zlib_cli_enabled !== false;
    document.getElementById("set-zlib-cli-path").value = s.zlib_cli_path || "";
    document.getElementById("set-zlib-cli-language").value = s.zlib_cli_language || "";
    loadZlibCliStatus();

    document.getElementById("set-kindle-email").value = s.kindle_email || "";
    document.getElementById("set-smtp-host").value = s.smtp_host || "";
    document.getElementById("set-smtp-port").value = s.smtp_port || 587;
    document.getElementById("set-smtp-user").value = s.smtp_username || "";
    document.getElementById("set-smtp-from").value = s.smtp_from_email || "";

    ["openai_api_key", "anthropic_api_key", "gemini_api_key", "hardcover_api_key", "opds_password", "smtp_password"].forEach((k) => {
      const badge = document.getElementById(`badge-${k}`);
      if (badge) badge.textContent = s[`${k}_set`] ? "✓ configured" : "";
    });

    let engineLabel = s.effective_llm_provider;
    if (s.effective_llm_provider === "none") {
      engineLabel = s.hardcover_configured
        ? "Hardcover (live catalog)"
        : "Free Catalog (add Hardcover or LLM key in Settings)";
    } else if (s.hardcover_configured) {
      engineLabel = `${s.effective_llm_provider} + Hardcover`;
    }
    document.getElementById("provider-indicator").textContent = `Engine: ${engineLabel}`;

    document.getElementById("sources-status-list").innerHTML = sources
      .map(
        (src) => `
          <div class="source-tile">
            <div class="row-between">
              <strong>${escapeHtml(src.display_name)}</strong>
              <span class="source-status ${src.configured ? "on" : "off"}">${src.configured ? "Active" : "Not configured"}</span>
            </div>
            <p class="small muted" style="margin-top: 0.35rem;">${escapeHtml(src.description)}</p>
            ${src.supports_epub_download ? `<span class="mini-pill">Supports Send-to-Kindle</span>` : ""}
          </div>
        `
      )
      .join("");
  } catch (err) {
    console.error(err);
  }
}

function initSettingsForm() {
  document.getElementById("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const banner = document.getElementById("settings-banner");
    const payload = {
      reader_name: document.getElementById("set-reader-name").value.trim(),
      gift_note: document.getElementById("set-gift-note").value.trim(),
      gift_note_from: document.getElementById("set-gift-from").value.trim(),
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
      amazon_domain: document.getElementById("set-amazon-domain").value.trim(),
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
    };

    try {
      await api("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      ["set-openai-key", "set-anthropic-key", "set-gemini-key", "set-hardcover-key", "set-opds-pass", "set-smtp-pass"].forEach(
        (id) => (document.getElementById(id).value = "")
      );
      banner.className = "banner banner-success";
      banner.textContent = "Settings saved!";
      banner.classList.remove("hidden");
      loadSettings();
      loadProfile();
    } catch (err) {
      banner.className = "banner banner-error";
      banner.textContent = err.message;
      banner.classList.remove("hidden");
    }
  });

  const testHcBtn = document.getElementById("test-hardcover-btn");
  if (testHcBtn) {
    testHcBtn.addEventListener("click", async () => {
      const statusEl = document.getElementById("hardcover-status-text");
      const orig = testHcBtn.textContent;
      testHcBtn.disabled = true;
      testHcBtn.textContent = "Testing...";
      try {
        const res = await api("/api/hardcover/status");
        if (res.ok) {
          statusEl.textContent = `✓ Connected as @${res.username || res.name} (${res.books_count} books on Hardcover)`;
        } else {
          statusEl.textContent = `✗ ${res.error || "Not connected"}`;
        }
      } catch (err) {
        statusEl.textContent = `✗ ${err.message}`;
      } finally {
        testHcBtn.disabled = false;
        testHcBtn.textContent = orig;
      }
    });
  }
}

async function refreshHeaderStats() {
  try {
    const profile = await api("/api/profile");
    document.getElementById("nav-count").textContent = profile.stats.total_books || 0;
  } catch {
    // ignore
  }
}

// ---------- Boot ----------

document.addEventListener("DOMContentLoaded", () => {
  registerPwa();
  initThemeToggle();
  initStatusBar();
  initTabs();
  renderTropeGroups();
  renderWarningChips();
  initAddBookModal();
  initSaveMoodModal();
  initEnrichButton();
  initImports();
  initProfileForm();
  initSettingsForm();

  document.getElementById("add-trope-btn").addEventListener("click", addCustomTrope);
  document.getElementById("custom-trope-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      addCustomTrope();
    }
  });
  document.getElementById("clear-tropes-btn").addEventListener("click", () => {
    state.selectedTropes.clear();
    renderTropeGroups();
    renderSelectedTropesBar();
  });
  document.getElementById("clear-warnings-btn").addEventListener("click", () => {
    state.selectedWarnings.clear();
    renderWarningChips();
  });
  document.getElementById("recommend-btn").addEventListener("click", runRecommendations);
  const refinePanel = document.getElementById("refine-panel");
  refinePanel.addEventListener("input", updateRefineSummary);
  refinePanel.addEventListener("change", updateRefineSummary);
  updateRefineSummary();
  document.getElementById("tbr-mood-btn").addEventListener("click", () => runTbrPick("mood"));
  document.getElementById("tbr-spin-btn").addEventListener("click", () => runTbrPick("random"));
  document.getElementById("shelves-tbr-spin-btn").addEventListener("click", () => runTbrPick("random"));

  document.querySelectorAll("#shelf-filters .filter-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.currentShelf = pill.dataset.shelf;
      document.querySelectorAll("#shelf-filters .filter-pill").forEach((p) =>
        p.classList.toggle("active", p === pill)
      );
      loadShelves();
    });
  });

  let searchTimer;
  document.getElementById("shelf-search").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadShelves, 220);
  });

  loadSavedMoods();
  loadRecommendationHistory();
  loadProfile();
  loadSettings();
});
