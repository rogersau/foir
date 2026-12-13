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
      "Brother's Best Friend",
      "Single Dad",
      "Workplace Romance",
      "College / New Adult",
      "Young Adult",
      "LGBTQ+ Romance",
    ],
  },
  {
    label: "Spicy / Smut",
    items: [
      "Hockey Romance",
      "Sports Romance",
      "Why Choose / Reverse Harem",
      "MMF / Ménage",
      "Cowboy / Ranch Romance",
      "Small Town Romance",
      "Possessive / Alpha MMC",
      "Billionaire Romance",
      "Dark Romance",
      "Mafia Romance",
      "Bully Romance",
      "Age Gap",
      "Omegaverse",
      "MM Romance",
    ],
  },
  {
    label: "Fantasy",
    items: [
      "Romantasy",
      "Dark Romantasy",
      "Paranormal Romance",
      "Fae / Court Intrigue",
      "Fated Mates",
      "Magic Academy",
      "Dragons",
      "Shifters / Wolves",
      "Vampires",
      "Deadly Trials",
      "Found Family",
      "Strong FMC",
      "Cozy Fantasy",
      "Political Intrigue",
      "Heist",
      "Dystopian",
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

const VALID_TABS = new Set(["discover", "shelves", "profile", "settings"]);
const VALID_SHELVES = new Set(["all", "to-read", "read", "currently-reading", "dnf"]);

const state = {
  activeTab: "discover",
  selectedTropes: new Set(),
  selectedWarnings: new Set(),
  activeTropeTab: "Romance",
  profileWarnings: new Set(),
  currentShelf: "all",
  groupBySeries: true,
  expandedSeries: new Set(),
  seriesOverview: [],
  seriesCatalogCache: {},
  books: [],
  tropeCounts: null,
  profile: null,
  settings: null,
  savedMoods: [],
  history: [],
  lastRecommendationId: null,
};

// ---------- Helpers ----------

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && !url.startsWith("/api/auth/")) {
      window.location.href = "/pair";
    }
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

function parseRouteFromHash(hash = window.location.hash) {
  const cleaned = String(hash || "").replace(/^#\/?/, "").split("?")[0];
  if (!cleaned) return null;
  const [rawTab, rawShelf] = cleaned.split("/");
  // Import History now lives inside Preferences; keep old links working.
  const tab = rawTab === "import" ? "settings" : rawTab;
  if (!VALID_TABS.has(tab)) return null;
  const shelf = tab === "shelves" && VALID_SHELVES.has(rawShelf) ? rawShelf : null;
  return { tab, shelf };
}

function getInitialRoute() {
  const fromHash = parseRouteFromHash();
  if (fromHash) {
    return {
      tab: fromHash.tab,
      shelf: fromHash.tab === "shelves" ? (fromHash.shelf || "all") : null,
    };
  }
  let savedTab = null;
  let savedShelf = null;
  try {
    savedTab = localStorage.getItem("foir-active-tab");
    savedShelf = localStorage.getItem("foir-active-shelf");
  } catch {
    // ignore storage errors
  }
  const tab = savedTab === "import" ? "settings" : (VALID_TABS.has(savedTab) ? savedTab : "discover");
  const shelf = tab === "shelves" && VALID_SHELVES.has(savedShelf) ? savedShelf : "all";
  return { tab, shelf };
}

function formatRouteHash(tab, shelf = state.currentShelf) {
  if (tab === "shelves" && shelf && shelf !== "all" && VALID_SHELVES.has(shelf)) {
    return `#shelves/${shelf}`;
  }
  return `#${tab}`;
}

function setActiveShelf(shelf, opts = {}) {
  const { updateUrl = true, reload = true } = opts;
  const normalized = VALID_SHELVES.has(shelf) ? shelf : "all";
  state.currentShelf = normalized;
  document.querySelectorAll("#shelf-filters .filter-pill[data-shelf]").forEach((p) =>
    p.classList.toggle("active", p.dataset.shelf === normalized)
  );
  try {
    localStorage.setItem("foir-active-shelf", normalized);
  } catch {
    // ignore storage errors
  }
  if (updateUrl && state.activeTab === "shelves") {
    const nextHash = formatRouteHash("shelves", normalized);
    if (window.location.hash !== nextHash) {
      history.replaceState(null, "", nextHash);
    }
  }
  if (reload) loadShelves();
}

function switchTab(target, opts = {}) {
  const { updateHistory = true, replace = false, scrollTop = true, skipLoad = false, shelf = null } = opts;
  const nextTab = VALID_TABS.has(target) ? target : "discover";
  state.activeTab = nextTab;

  if (nextTab === "shelves" && shelf !== null) {
    setActiveShelf(shelf, { updateUrl: false, reload: false });
  }

  document.querySelectorAll(".nav-tab").forEach((b) => {
    const isActive = b.dataset.tab === nextTab;
    b.classList.toggle("active", isActive);
    b.setAttribute("aria-selected", String(isActive));
  });
  document.querySelectorAll(".tab-panel").forEach((p) =>
    p.classList.toggle("active", p.id === `tab-${nextTab}`)
  );
  document.documentElement.removeAttribute("data-initial-tab");

  try {
    localStorage.setItem("foir-active-tab", nextTab);
  } catch {
    // ignore storage errors
  }

  if (updateHistory) {
    const nextHash = formatRouteHash(nextTab, state.currentShelf);
    if (window.location.hash !== nextHash) {
      if (replace) {
        history.replaceState(null, "", nextHash);
      } else {
        history.pushState(null, "", nextHash);
      }
    }
  }

  if (scrollTop && window.scrollY > 0) window.scrollTo({ top: 0 });
  if (!skipLoad) {
    if (nextTab === "shelves") loadShelves();
    if (nextTab === "profile") loadProfile();
    if (nextTab === "settings") loadSettings();
  }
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

let _adminName = "";

function applyPersonalization(s) {
  _adminName = (s.admin_name || "").trim();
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
  const christmasEnabled = s.christmas_greeting_enabled !== false;
  if (!giftNote || !christmasEnabled) {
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

let _currentClippingId = null;
let _clippingDismissedThisVisit = false;

async function loadRandomClipping({ excludeId = null } = {}) {
  const card = document.getElementById("clipping-card");
  if (!card) return;
  const s = state.settings || {};
  if (s.show_random_clipping === false || _clippingDismissedThisVisit) {
    card.classList.add("hidden");
    return;
  }
  try {
    const qs = excludeId ? `?exclude_id=${encodeURIComponent(excludeId)}` : "";
    const data = await api(`/api/clippings/random${qs}`);
    const clip = data.clipping;
    if (!clip) {
      card.classList.add("hidden");
      return;
    }
    _currentClippingId = clip.id;
    document.getElementById("clipping-quote-text").textContent = `“${clip.quote}”`;
    const sourceText = clip.book_author
      ? `— ${clip.book_title}, ${clip.book_author}`
      : `— ${clip.book_title}`;
    document.getElementById("clipping-quote-source").textContent = sourceText;
    const nextBtn = document.getElementById("next-clipping-btn");
    if (nextBtn) {
      nextBtn.classList.toggle("hidden", (data.total || 0) <= 1);
      nextBtn.onclick = () => loadRandomClipping({ excludeId: _currentClippingId });
    }
    const dismissBtn = document.getElementById("dismiss-clipping-btn");
    if (dismissBtn) {
      dismissBtn.onclick = () => {
        _clippingDismissedThisVisit = true;
        card.classList.add("hidden");
      };
    }
    card.classList.remove("hidden");
  } catch {
    card.classList.add("hidden");
  }
}

// ---------- Navigation ----------

function initTabs() {
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  const syncFromHash = () => {
    const route = parseRouteFromHash();
    const targetTab = route ? route.tab : "discover";
    const targetShelf = targetTab === "shelves" ? (route && route.shelf ? route.shelf : "all") : null;
    if (targetTab === state.activeTab) {
      if (targetTab === "shelves" && targetShelf !== state.currentShelf) {
        setActiveShelf(targetShelf, { updateUrl: false, reload: true });
      }
      return;
    }
    switchTab(targetTab, { updateHistory: false, shelf: targetShelf });
  };

  window.addEventListener("popstate", syncFromHash);
  window.addEventListener("hashchange", syncFromHash);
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

async function loadTropeCounts() {
  try {
    const data = await api("/api/tropes/counts");
    state.tropeCounts = data.counts || {};
    renderTropeGroups();
  } catch {
    // Counts are a nicety on the chips; leave them off if unavailable.
  }
}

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
        .map((t) => {
          const count = state.tropeCounts
            ? state.tropeCounts[t.toLowerCase()] ?? 0
            : null;
          const countHtml =
            count === null
              ? ""
              : `<span class="chip-count${count ? "" : " is-zero"}">(${count})</span>`;
          const countTitle =
            count === null
              ? ""
              : ` title="${count} book${count === 1 ? "" : "s"} in your library tagged with this trope"`;
          return `<button type="button" class="chip ${
            state.selectedTropes.has(t) ? "selected" : ""
          }" aria-pressed="${state.selectedTropes.has(t)}" data-trope="${escapeHtml(t)}"${countTitle}>${escapeHtml(t)}${countHtml}</button>`;
        })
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
    state.lastRecommendationId = data.recommendation_id || null;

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

// ---------- EPUB Grab: one button, mark what was grabbed, try another ----------
//
// Clicking "Grab Book" fetches ONE validated EPUB (the server's best/first
// candidate) and keeps the bytes in this tab. The panel then marks exactly
// which file was grabbed (title/author inside the EPUB, source, filename)
// and offers: Send to Kindle / Download (browser) / Try another. "Try
// another" excludes the grabbed candidate server-side and fetches the next.
// If the Kindle send fails, the grabbed bytes are already here, so the
// Download button (highlighted, plus a link in the error line) is the fallback.

const grabObjectUrls = new Set();

function releaseGrabObjectUrls() {
  grabObjectUrls.forEach((u) => URL.revokeObjectURL(u));
  grabObjectUrls.clear();
}

function epubGrabPanelHtml() {
  return `
    <div class="epub-grab-panel hidden">
      <p class="epub-grabbed-mark hidden"></p>
      <div class="epub-grab-actions hidden">
        <button type="button" class="btn btn-primary btn-sm epub-send-btn">Send to Kindle →</button>
        <a class="btn btn-secondary btn-sm epub-download-btn" href="#" download>Download ↓</a>
        <button type="button" class="btn btn-ghost btn-sm epub-try-another-btn">↻ Try another</button>
      </div>
      <p class="epub-grab-error hidden"></p>
    </div>`;
}

function filenameFromContentDisposition(cd) {
  if (!cd) return "";
  const star = cd.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  if (star) {
    try {
      return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ""));
    } catch {
      // fall through to the plain filename below
    }
  }
  const plain = cd.match(/filename\s*=\s*"([^"]+)"/i) || cd.match(/filename\s*=\s*([^;]+)/i);
  return plain ? plain[1].trim() : "";
}

async function fetchGrabbedEpub(book, excludedKeys = []) {
  const q = new URLSearchParams();
  if (book.title) q.set("title", book.title);
  if (book.author) q.set("author", book.author);
  if (book.isbn) q.set("isbn", book.isbn);
  (excludedKeys || []).forEach((k) => q.append("exclude", k));

  const res = await fetch(`/api/fetch-epub?${q.toString()}`);
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    const err = new Error(data.detail || `Grab failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  const blob = await res.blob();
  const decoded = (name) => {
    const v = res.headers.get(name);
    if (!v) return "";
    try {
      return decodeURIComponent(v);
    } catch {
      return v;
    }
  };
  const fallbackName =
    `${book.title || "book"}${book.author ? ` - ${book.author}` : ""}.epub`
      .replace(/[\\/:*?"<>|]/g, "")
      .trim() || "book.epub";
  return {
    blob,
    filename: filenameFromContentDisposition(res.headers.get("content-disposition")) || fallbackName,
    candidate: decoded("x-foir-candidate"),
    sourceName: decoded("x-foir-source-name") || res.headers.get("x-foir-source") || "",
    epubTitle: res.headers.get("x-foir-epub-title") || "",
    epubCreator: decoded("x-foir-epub-creator"),
    details: decoded("x-foir-option-details"),
  };
}

function wireEpubGrab(root, book) {
  const grabBtn = root.querySelector(".grab-epub-btn");
  const panel = root.querySelector(".epub-grab-panel");
  if (!grabBtn || !panel) return;
  const markEl = panel.querySelector(".epub-grabbed-mark");
  const actionsEl = panel.querySelector(".epub-grab-actions");
  const sendBtn = panel.querySelector(".epub-send-btn");
  const downloadBtn = panel.querySelector(".epub-download-btn");
  const tryBtn = panel.querySelector(".epub-try-another-btn");
  const errorEl = panel.querySelector(".epub-grab-error");
  const grabLabel = grabBtn.textContent;
  const tryLabel = tryBtn.textContent;

  const state = { current: null, excluded: [], tries: 0, busy: false, objectUrl: null };

  function showError(html) {
    errorEl.innerHTML = html;
    errorEl.classList.remove("hidden");
  }
  function clearError() {
    errorEl.textContent = "";
    errorEl.classList.add("hidden");
  }
  function setBusy(busy) {
    state.busy = busy;
    grabBtn.disabled = busy;
    tryBtn.disabled = busy;
    sendBtn.disabled = busy;
    grabBtn.textContent = busy ? "Grabbing…" : grabLabel;
    tryBtn.textContent = busy ? "Grabbing…" : tryLabel;
  }

  function renderGrabbed() {
    const g = state.current;
    const heading = [g.epubTitle, g.epubCreator].filter(Boolean).join(" — ") || g.filename;
    const bits = [g.filename];
    if (g.sourceName) bits.push(`via ${g.sourceName}`);
    if (g.details) bits.push(g.details);
    if (state.tries > 1) bits.push(`grab #${state.tries}`);
    markEl.innerHTML = `✓ Grabbed: <strong>${escapeHtml(heading)}</strong> <span class="muted">(${escapeHtml(
      bits.join(" · ")
    )})</span>`;
    downloadBtn.href = state.objectUrl;
    downloadBtn.download = g.filename;
    downloadBtn.classList.remove("epub-download-fallback");
    panel.classList.remove("hidden");
    markEl.classList.remove("hidden");
    actionsEl.classList.remove("hidden");
    sendBtn.textContent = "Send to Kindle →";
    grabBtn.classList.add("hidden");
  }

  async function grabNext() {
    if (state.busy) return;
    if (state.current && !state.current.candidate) {
      showError("This server didn't identify which EPUB it grabbed, so I can't fetch a different one.");
      return;
    }
    const excludeList = [...state.excluded];
    if (state.current) excludeList.push(state.current.candidate);
    setBusy(true);
    clearError();
    try {
      const grabbed = await fetchGrabbedEpub(book, excludeList);
      if (state.current) state.excluded.push(state.current.candidate);
      if (state.objectUrl) {
        URL.revokeObjectURL(state.objectUrl);
        grabObjectUrls.delete(state.objectUrl);
      }
      state.objectUrl = URL.createObjectURL(grabbed.blob);
      grabObjectUrls.add(state.objectUrl);
      state.current = grabbed;
      state.tries += 1;
      renderGrabbed();
    } catch (err) {
      if (state.current) {
        showError(
          err.status === 404 || err.status === 422
            ? "No other EPUB found — that's the last one. This one is still grabbed above."
            : `Couldn't grab another (${escapeHtml(err.message)}) — keeping the last one grabbed.`
        );
      } else {
        panel.classList.remove("hidden");
        markEl.classList.add("hidden");
        actionsEl.classList.add("hidden");
        showError(escapeHtml(err.message));
      }
    } finally {
      setBusy(false);
    }
  }

  async function sendCurrent() {
    if (state.busy || !state.current) return;
    state.busy = true;
    sendBtn.disabled = true;
    tryBtn.disabled = true;
    sendBtn.textContent = "Sending…";
    clearError();
    try {
      const fd = new FormData();
      fd.append(
        "file",
        new File([state.current.blob], state.current.filename, { type: "application/epub+zip" })
      );
      fd.append("title", state.current.epubTitle || book.title || state.current.filename);
      fd.append("author", state.current.epubCreator || book.author || "");
      const res = await api("/api/kindle/send-upload", { method: "POST", body: fd });
      showToast(res.message || "Sent to Kindle!");
      sendBtn.textContent = "✓ Sent to Kindle";
      downloadBtn.classList.remove("epub-download-fallback");
    } catch (err) {
      sendBtn.textContent = "Retry Send to Kindle →";
      downloadBtn.classList.add("epub-download-fallback");
      showError(
        `Couldn't send to Kindle: ${escapeHtml(err.message)} — ` +
          `<a href="${state.objectUrl}" download="${escapeHtml(state.current.filename)}">download it on this device instead ↓</a>`
      );
      showToast("Kindle send failed — you can download the EPUB instead.", true);
    } finally {
      state.busy = false;
      sendBtn.disabled = false;
      tryBtn.disabled = false;
    }
  }

  grabBtn.addEventListener("click", grabNext);
  tryBtn.addEventListener("click", grabNext);
  sendBtn.addEventListener("click", sendCurrent);
  downloadBtn.addEventListener("click", (e) => {
    if (!state.current) e.preventDefault();
  });
}

function renderRecommendationCards(recs, opts = {}) {
  const resultsEl = document.getElementById("rec-results");
  releaseGrabObjectUrls();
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

      // One Grab button for every EPUB source (it fetches a single best
      // candidate); link-only sources (Kindle Store, Libby) stay as links.
      const epubSources = (book.sources || []).filter((s) => s.can_send_to_kindle);
      const links = (book.sources || [])
        .filter((s) => !s.can_send_to_kindle)
        .map(
          (s) =>
            `<a class="btn btn-secondary btn-sm" href="${escapeHtml(s.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(s.label)} ↗</a>`
        )
        .join("");
      const grabBlock = epubSources.length
        ? `<div class="epub-grab">
            <div class="source-actions">
              <button type="button" class="btn btn-accent btn-sm grab-epub-btn">↓ Grab Book</button>
              ${links}
            </div>
            ${epubGrabPanelHtml()}
          </div>`
        : links
        ? `<div class="source-actions">${links}</div>`
        : "";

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
          ${grabBlock}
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
        api("/api/recommendations/feedback", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            recommendation_id: state.lastRecommendationId,
            title: book.title,
            author: book.author,
            action: shelf,
            book,
          }),
        }).catch(() => {});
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

  resultsEl.querySelectorAll(".rec-card").forEach((card) => {
    wireEpubGrab(card, recs[Number(card.dataset.recIdx)]);
  });
}

// ---------- Shelves, Series Grouping & Library Enrichment ----------

function formatSeriesPos(pos) {
  if (pos === null || pos === undefined || pos === "") return "";
  const n = Number(pos);
  if (Number.isNaN(n)) return "";
  return Number.isInteger(n) ? `#${n}` : `#${n}`;
}

function renderShelfBookCard(b) {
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

  const posText = formatSeriesPos(b.series_position);
  const seriesBadge = b.series_name
    ? `<button type="button" class="series-badge edit-series-trigger" data-id="${b.id}" title="Edit series">${escapeHtml(
        b.series_name
      )}${posText ? ` · ${escapeHtml(posText)}` : ""}</button>`
    : `<button type="button" class="series-badge series-badge-empty edit-series-trigger" data-id="${b.id}" title="Assign to a series">+ Series</button>`;

  const hasCustomCover = Boolean(b.cover_url && b.cover_url.startsWith("/api/book-covers/"));
  const coverBadge = `<button type="button" class="series-badge ${
    hasCustomCover ? "" : "series-badge-empty"
  } custom-cover-trigger" data-id="${b.id}" title="Generate custom book cover (updates EPUB too)">${
    hasCustomCover ? "✦ Custom Cover" : "↻ Cover"
  }</button>`;

  return `
    <div class="shelf-card" data-book-id="${b.id}">
      <div class="shelf-card-main">
        ${thumb}
        <div class="shelf-card-info">
          <div class="shelf-card-head">
            <div>
              <h3 style="font-size: 1.12rem; line-height: 1.25;">${escapeHtml(b.title)}</h3>
              <div class="rec-author">${escapeHtml(b.author || "Unknown author")}</div>
              <div class="shelf-card-badges">${seriesBadge}${coverBadge}</div>
            </div>
            <button type="button" class="icon-btn delete-book-btn" data-id="${b.id}" title="Remove">×</button>
          </div>
          <div class="series-edit-row hidden" data-edit-for="${b.id}">
            <input type="text" class="series-edit-name" value="${escapeHtml(b.series_name || "")}" placeholder="Series name" />
            <input type="number" step="0.5" min="0" class="series-edit-pos" value="${
              b.series_position ?? ""
            }" placeholder="#" />
            <button type="button" class="btn btn-primary btn-sm series-edit-save" data-id="${b.id}">Save</button>
            <button type="button" class="btn btn-ghost btn-sm series-edit-cancel" data-id="${b.id}">Cancel</button>
          </div>
          <div class="cover-edit-row hidden" data-cover-edit-for="${b.id}">
            <div class="cover-edit-controls">
              <select class="cover-edit-style" aria-label="Cover style preset">
                <option value="">Style: Auto (Story-Matched)</option>
                <option value="collectors">Collector's Hardback</option>
                <option value="discreet">Discreet &amp; Minimalist</option>
                <option value="romcom">Illustrated Rom-Com</option>
                <option value="dark_fantasy">Dark Fantasy &amp; Foil</option>
                <option value="bookplate">Vintage Bookplate</option>
              </select>
              <div class="cover-ref-wrap">
                <select class="cover-edit-ref" aria-label="Copy style from another book">
                  <option value="">Copy style from a book…</option>
                </select>
                <img class="cover-ref-thumb hidden" alt="" />
              </div>
              <input type="text" class="cover-edit-hint" placeholder="Optional details (e.g. snowy forest, silver crown)" />
            </div>
            <div class="cover-edit-actions">
              <button type="button" class="btn btn-primary btn-sm cover-edit-generate" data-id="${b.id}">✦ Generate Cover</button>
              ${
                hasCustomCover
                  ? `<button type="button" class="btn btn-secondary btn-sm cover-edit-revert" data-id="${b.id}">Revert</button>`
                  : ""
              }
              <button type="button" class="btn btn-ghost btn-sm cover-edit-cancel" data-id="${b.id}">Cancel</button>
            </div>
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
      <div class="epub-grab">
        <div class="row-between">
          <span class="small muted">${escapeHtml(metaBits)}</span>
          <button type="button" class="btn btn-accent btn-sm grab-epub-btn">↓ Grab Book</button>
        </div>
        ${epubGrabPanelHtml()}
      </div>
    </div>
  `;
}

function wireShelfBookCards(container, booksById) {
  container.querySelectorAll(".star-btn").forEach((btn) => {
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

  container.querySelectorAll(".shelf-select").forEach((sel) => {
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

  container.querySelectorAll(".delete-book-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/books/${btn.dataset.id}`, { method: "DELETE" });
      showToast("Removed from library.");
      loadShelves();
      refreshHeaderStats();
    });
  });

  container.querySelectorAll(".edit-series-trigger").forEach((btn) => {
    btn.addEventListener("click", () => {
      const row = container.querySelector(`.series-edit-row[data-edit-for="${btn.dataset.id}"]`);
      if (!row) return;
      row.classList.toggle("hidden");
      if (!row.classList.contains("hidden")) {
        row.querySelector(".series-edit-name")?.focus();
      }
    });
  });

  container.querySelectorAll(".series-edit-cancel").forEach((btn) => {
    btn.addEventListener("click", () => {
      const row = container.querySelector(`.series-edit-row[data-edit-for="${btn.dataset.id}"]`);
      if (row) row.classList.add("hidden");
    });
  });

  const populateCoverRefSelect = (row, currentBookId) => {
    const sel = row.querySelector(".cover-edit-ref");
    if (!sel || sel.dataset.populated === "1") return;
    sel.dataset.populated = "1";
    const currentBook = booksById.get(Number(currentBookId));
    const currentSeries = ((currentBook && currentBook.series_name) || "").trim().toLowerCase();

    const candidates = (state.books || []).filter(
      (x) => Number(x.id) !== Number(currentBookId) && x.cover_url
    );
    const sameSeries = [];
    const others = [];
    for (const c of candidates) {
      if (currentSeries && (c.series_name || "").trim().toLowerCase() === currentSeries) {
        sameSeries.push(c);
      } else {
        others.push(c);
      }
    }
    sameSeries.sort((a, b) => (a.series_position ?? 999) - (b.series_position ?? 999) || (a.title || "").localeCompare(b.title || ""));
    others.sort((a, b) => (a.title || "").localeCompare(b.title || ""));

    const makeOpts = (list) =>
      list
        .map((c) => {
          const label = c.author ? `${c.title} — ${c.author}` : c.title;
          return `<option value="${c.id}" data-cover="${escapeHtml(c.cover_url)}">${escapeHtml(label)}</option>`;
        })
        .join("");

    let html = `<option value="">Copy style from a book…</option>`;
    if (sameSeries.length) {
      html += `<optgroup label="Same Series">${makeOpts(sameSeries)}</optgroup>`;
    }
    if (others.length) {
      html += `<optgroup label="Your Library">${makeOpts(others)}</optgroup>`;
    }
    sel.innerHTML = html;

    const thumb = row.querySelector(".cover-ref-thumb");
    sel.addEventListener("change", () => {
      const opt = sel.selectedOptions && sel.selectedOptions[0];
      const url = opt ? opt.dataset.cover || "" : "";
      if (thumb) {
        if (url) {
          thumb.src = url;
          thumb.classList.remove("hidden");
        } else {
          thumb.removeAttribute("src");
          thumb.classList.add("hidden");
        }
      }
    });
  };

  container.querySelectorAll(".custom-cover-trigger").forEach((btn) => {
    btn.addEventListener("click", () => {
      const row = container.querySelector(`.cover-edit-row[data-cover-edit-for="${btn.dataset.id}"]`);
      if (!row) return;
      row.classList.toggle("hidden");
      if (!row.classList.contains("hidden")) {
        populateCoverRefSelect(row, btn.dataset.id);
        row.querySelector(".cover-edit-style")?.focus();
      }
    });
  });

  container.querySelectorAll(".cover-edit-cancel").forEach((btn) => {
    btn.addEventListener("click", () => {
      const row = container.querySelector(`.cover-edit-row[data-cover-edit-for="${btn.dataset.id}"]`);
      if (row) row.classList.add("hidden");
    });
  });

  container.querySelectorAll(".cover-edit-generate").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      const row = container.querySelector(`.cover-edit-row[data-cover-edit-for="${id}"]`);
      const hint = row ? (row.querySelector(".cover-edit-hint")?.value || "").trim() : "";
      const stylePreset = row ? (row.querySelector(".cover-edit-style")?.value || "").trim() : "";
      const refRaw = row ? (row.querySelector(".cover-edit-ref")?.value || "").trim() : "";
      const payload = {
        prompt_hint: hint,
        style_preset: stylePreset,
      };
      if (refRaw) payload.style_from_book_id = Number(refRaw);

      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Generating…";
      try {
        const res = await api(`/api/books/${id}/generate-cover`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const epubMsg = res.patched_epubs
          ? ` Updated ${res.patched_epubs} saved EPUB${res.patched_epubs === 1 ? "" : "s"} too.`
          : " Future EPUB grabs & Kindle sends will use it.";
        showToast(`New cover created!${epubMsg}`);
        await loadShelves();
      } catch (err) {
        showToast(err.message || "Could not generate cover.", true);
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  });

  container.querySelectorAll(".cover-edit-revert").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      btn.disabled = true;
      try {
        await api(`/api/books/${id}/revert-cover`, { method: "POST" });
        showToast("Original cover restored.");
        await loadShelves();
      } catch (err) {
        showToast(err.message || "Could not revert cover.", true);
        btn.disabled = false;
      }
    });
  });

  container.querySelectorAll(".series-edit-save").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      const row = container.querySelector(`.series-edit-row[data-edit-for="${id}"]`);
      if (!row) return;
      const nameVal = row.querySelector(".series-edit-name").value.trim();
      const rawPos = row.querySelector(".series-edit-pos").value.trim();
      const payload = { series_name: nameVal };
      if (nameVal && rawPos !== "") {
        payload.series_position = Number(rawPos);
      } else if (!nameVal) {
        payload.series_position = 0;
      }
      try {
        await api(`/api/books/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        showToast(nameVal ? `Assigned to ${nameVal}.` : "Cleared series.");
        loadShelves();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });

  container.querySelectorAll(".shelf-card[data-book-id]").forEach((card) => {
    const book = booksById.get(Number(card.dataset.bookId));
    if (book) wireEpubGrab(card, book);
  });
}

async function addMissingSeriesBookToTbr(book, seriesName, seriesId, btnEl) {
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = "Adding…";
  }
  try {
    await api("/api/books", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: book.title,
        author: book.author || "",
        cover_url: book.cover_url || "",
        published_year: book.published_year || null,
        page_count: book.page_count || null,
        shelf: "to-read",
        series_name: seriesName,
        series_position: book.position ?? null,
        series_id: seriesId || null,
        source_origin: "series-next",
      }),
    });
    showToast(`Added "${book.title}" to your To Be Read shelf!`);
    refreshHeaderStats();
    loadShelves();
  } catch (err) {
    showToast(err.message, true);
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = "+ Add to TBR";
    }
  }
}

function renderMissingBooksHtml(missingBooks, seriesName, seriesId) {
  if (!missingBooks || !missingBooks.length) {
    return `<p class="small muted">You have all known books in this series on your shelves!</p>`;
  }
  return `
    <div class="series-missing-list">
      ${missingBooks
        .map((m, idx) => {
          const pos = formatSeriesPos(m.position);
          const meta = [m.published_year || "", m.page_count ? `${m.page_count}p` : "", m.upcoming ? "Upcoming" : ""]
            .filter(Boolean)
            .join(" · ");
          return `
            <div class="series-missing-card" data-missing-idx="${idx}">
              <div class="series-missing-top">
                <div>
                  <div class="small muted">${escapeHtml(pos || "Book")} ${meta ? `· ${escapeHtml(meta)}` : ""}</div>
                  <strong>${escapeHtml(m.title)}</strong>
                </div>
              </div>
              <div class="epub-grab">
                <div class="series-next-actions">
                  <button type="button" class="btn btn-secondary btn-sm add-missing-tbr-btn" data-missing-idx="${idx}">+ Add to TBR</button>
                  ${
                    m.upcoming
                      ? ""
                      : `<button type="button" class="btn btn-accent btn-sm grab-epub-btn">↓ Grab Book</button>`
                  }
                </div>
                ${m.upcoming ? "" : epubGrabPanelHtml()}
              </div>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

async function loadShelves() {
  const search = document.getElementById("shelf-search").value.trim();
  const params = new URLSearchParams({ shelf: state.currentShelf });
  if (search) params.set("search", search);

  try {
    const [books, seriesOverview] = await Promise.all([
      api(`/api/books?${params.toString()}`),
      api(`/api/series?shelf=${encodeURIComponent(state.currentShelf)}`).catch(() => []),
    ]);
    state.books = books;
    state.seriesOverview = Array.isArray(seriesOverview) ? seriesOverview : [];
    renderShelves();
    loadTropeCounts();
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderShelves() {
  const el = document.getElementById("shelves-list");
  releaseGrabObjectUrls();
  if (!state.books.length) {
    el.className = "shelf-grid";
    el.innerHTML = `<div class="card"><p class="muted">No books on this shelf yet. Import your Goodreads / Amazon history or click <strong>+ Add a Book</strong>.</p></div>`;
    return;
  }

  const booksById = new Map(state.books.map((b) => [b.id, b]));
  const search = document.getElementById("shelf-search").value.trim();

  // Flat view when Group Series is toggled off
  if (!state.groupBySeries) {
    el.className = "shelf-grid";
    el.innerHTML = state.books.map(renderShelfBookCard).join("");
    wireShelfBookCards(el, booksById);
    return;
  }

  // Group books that have a series_name
  const overviewByName = new Map(
    state.seriesOverview.map((g) => [g.series_name.toLowerCase(), g])
  );
  const groupedMap = new Map();
  const standaloneBooks = [];

  for (const b of state.books) {
    const sName = (b.series_name || "").trim();
    if (!sName) {
      standaloneBooks.push(b);
      continue;
    }
    const key = sName.toLowerCase();
    if (!groupedMap.has(key)) {
      groupedMap.set(key, {
        key,
        series_name: sName,
        books: [],
        overview: overviewByName.get(key) || null,
      });
    }
    groupedMap.get(key).books.push(b);
  }

  // Sort books within each series by reading order (position ascending, then title)
  const seriesGroups = Array.from(groupedMap.values());
  for (const g of seriesGroups) {
    g.books.sort((a, b) => {
      const pa = a.series_position ?? 9999;
      const pb = b.series_position ?? 9999;
      if (pa !== pb) return pa - pb;
      return (a.title || "").localeCompare(b.title || "");
    });
  }
  // Multi-book series first, then by count desc, then alphabetical
  seriesGroups.sort((a, b) => {
    const ca = a.overview ? a.overview.owned_count : a.books.length;
    const cb = b.overview ? b.overview.owned_count : b.books.length;
    if (cb !== ca) return cb - ca;
    return a.series_name.localeCompare(b.series_name);
  });

  // If no series detected yet, show flat grid cleanly
  if (!seriesGroups.length) {
    el.className = "shelf-grid";
    el.innerHTML = standaloneBooks.map(renderShelfBookCard).join("");
    wireShelfBookCards(el, booksById);
    return;
  }

  el.className = "shelves-grouped-root";

  const seriesHtml = seriesGroups
    .map((g) => {
      const ov = g.overview;
      const author = (ov && ov.author) || g.books.find((b) => b.author)?.author || "";
      const seriesId = (ov && ov.series_id) || g.books.find((b) => b.series_id)?.series_id || null;
      const totalBooks = (ov && ov.series_total) || g.books.find((b) => b.series_total)?.series_total || null;
      const ownedCount = ov ? ov.owned_count : g.books.length;
      const readCount = ov ? ov.read_count : g.books.filter((b) => b.shelf === "read").length;
      const tbrCount = ov ? ov.tbr_count : g.books.filter((b) => b.shelf === "to-read").length;
      const readingCount = ov ? ov.reading_count : g.books.filter((b) => b.shelf === "currently-reading").length;
      const expanded = state.expandedSeries.has(g.key) || Boolean(search);

      const fanCovers = g.books
        .slice(0, 4)
        .map((b) =>
          b.cover_url
            ? `<div class="series-fan-item"><img src="${escapeHtml(b.cover_url)}" alt="${escapeHtml(b.title)}" loading="lazy" /></div>`
            : `<div class="series-fan-item"><span>${escapeHtml(formatSeriesPos(b.series_position) || b.title.slice(0, 14))}</span></div>`
        )
        .join("");

      const pills = [];
      pills.push(
        `<span class="mini-pill">${ownedCount}${totalBooks && totalBooks >= ownedCount ? ` of ${totalBooks}` : ""} ${
          ownedCount === 1 ? "book" : "books"
        }</span>`
      );
      if (readCount) pills.push(`<span class="mini-pill">${readCount} read</span>`);
      if (readingCount) pills.push(`<span class="mini-pill">${readingCount} reading</span>`);
      if (tbrCount) pills.push(`<span class="mini-pill">${tbrCount} TBR</span>`);

      const nextBook = (state.seriesCatalogCache[g.key] && state.seriesCatalogCache[g.key].next_book) || (ov && ov.next_book) || null;
      const missingBooks =
        (state.seriesCatalogCache[g.key] && state.seriesCatalogCache[g.key].missing_books) ||
        (ov && ov.missing_books) ||
        [];
      const hasCatalog = Boolean(state.seriesCatalogCache[g.key] || (ov && ov.has_catalog));

      let nextStripHtml = "";
      if (nextBook) {
        const nextPos = formatSeriesPos(nextBook.position);
        const tag = nextBook.in_library ? "Next on TBR" : "Next in Series";
        nextStripHtml = `
          <div class="series-next-strip" data-series-next="${escapeHtml(g.key)}">
            <div class="series-next-label">
              <span class="series-next-tag">${tag}</span>
              <strong>${escapeHtml(nextBook.title)}</strong>
              ${nextPos ? `<span class="small muted">${escapeHtml(nextPos)}</span>` : ""}
            </div>
            <div class="epub-grab">
              <div class="series-next-actions">
                ${
                  nextBook.in_library
                    ? ""
                    : `<button type="button" class="btn btn-secondary btn-sm next-add-tbr-btn" data-series-key="${escapeHtml(g.key)}">+ Add to TBR</button>`
                }
                <button type="button" class="btn btn-accent btn-sm grab-epub-btn">↓ Grab Book</button>
              </div>
              ${epubGrabPanelHtml()}
            </div>
          </div>
        `;
      }

      const bannerUrl = ov && ov.banner_url ? ov.banner_url : "";
      const headerHtml = bannerUrl
        ? `
          <div class="series-header series-banner" role="button" tabindex="0" aria-expanded="${expanded ? "true" : "false"}">
            <img class="series-banner-img" src="${escapeHtml(bannerUrl)}" alt="" loading="lazy" />
            <div class="series-banner-scrim"></div>
            <button type="button" class="series-art-btn" data-series-name="${escapeHtml(g.series_name)}" title="Regenerate series banner artwork">↻ Art</button>
            <div class="series-banner-content">
              <div class="series-header-info">
                <div class="series-title-row">
                  <h3>${escapeHtml(g.series_name)}</h3>
                  ${author ? `<span class="rec-author">${escapeHtml(author)}</span>` : ""}
                </div>
                <div class="series-meta-row">${pills.join("")}</div>
              </div>
              <span class="series-chevron">▸</span>
            </div>
          </div>
        `
        : `
          <div class="series-header" role="button" tabindex="0" aria-expanded="${expanded ? "true" : "false"}">
            <div class="series-covers-fan">${fanCovers}</div>
            <div class="series-header-info">
              <div class="series-title-row">
                <h3>${escapeHtml(g.series_name)}</h3>
                ${author ? `<span class="rec-author">${escapeHtml(author)}</span>` : ""}
              </div>
              <div class="series-meta-row">${pills.join("")}</div>
            </div>
            <button type="button" class="series-art-btn series-art-btn-light" data-series-name="${escapeHtml(g.series_name)}" title="Generate full-bleed series banner artwork">✦ Art</button>
            <span class="series-chevron">▸</span>
          </div>
        `;

      return `
        <div class="series-group ${expanded ? "expanded" : ""} ${bannerUrl ? "has-banner" : ""}" data-series-key="${escapeHtml(g.key)}" data-series-name="${escapeHtml(g.series_name)}" data-series-id="${seriesId || ""}">
          ${headerHtml}
          ${nextStripHtml}
          <div class="series-body ${expanded ? "" : "hidden"}">
            <div class="series-books-grid">
              ${g.books.map(renderShelfBookCard).join("")}
            </div>
            <div class="series-missing-box">
              <div class="series-missing-head">
                <span class="small muted">Other books in ${escapeHtml(g.series_name)}</span>
                <button type="button" class="btn btn-ghost btn-sm fetch-series-catalog-btn" data-series-key="${escapeHtml(g.key)}">
                  ${hasCatalog ? "↻ Refresh Series List" : "✦ Check Missing / Next Books"}
                </button>
              </div>
              <div class="series-missing-container" data-missing-for="${escapeHtml(g.key)}">
                ${hasCatalog ? renderMissingBooksHtml(missingBooks, g.series_name, seriesId) : ""}
              </div>
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  const standaloneHtml = standaloneBooks.length
    ? `
      <div>
        <div class="series-section-heading">
          <h3>Standalone &amp; Unpaired Books</h3>
          <span class="small muted">${standaloneBooks.length} ${standaloneBooks.length === 1 ? "book" : "books"}</span>
        </div>
        <div class="shelf-grid">
          ${standaloneBooks.map(renderShelfBookCard).join("")}
        </div>
      </div>
    `
    : "";

  el.innerHTML = `
    <div>
      <div class="series-section-heading">
        <h3>Series on Your Shelf</h3>
        <span class="small muted">${seriesGroups.length} ${seriesGroups.length === 1 ? "series" : "series"}</span>
      </div>
      <div class="series-groups">${seriesHtml}</div>
    </div>
    ${standaloneHtml}
  `;

  // Wire all book cards inside series & standalone sections
  wireShelfBookCards(el, booksById);

  // Wire series expand/collapse, next-book actions, and missing-book catalog lookup
  const groupLookup = new Map(seriesGroups.map((g) => [g.key, g]));

  el.querySelectorAll(".series-group").forEach((groupEl) => {
    const key = groupEl.dataset.seriesKey;
    const seriesName = groupEl.dataset.seriesName;
    const seriesId = groupEl.dataset.seriesId ? Number(groupEl.dataset.seriesId) : null;
    const g = groupLookup.get(key);
    const ov = g && g.overview;

    const header = groupEl.querySelector(".series-header");
    const body = groupEl.querySelector(".series-body");
    const toggle = () => {
      const isOpen = groupEl.classList.toggle("expanded");
      body.classList.toggle("hidden", !isOpen);
      header.setAttribute("aria-expanded", isOpen ? "true" : "false");
      if (isOpen) {
        state.expandedSeries.add(key);
      } else {
        state.expandedSeries.delete(key);
      }
    };
    header.addEventListener("click", toggle);
    header.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        toggle();
      }
    });

    const artBtn = groupEl.querySelector(".series-art-btn");
    if (artBtn) {
      artBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const orig = artBtn.textContent;
        artBtn.disabled = true;
        artBtn.textContent = "Drawing…";
        try {
          await api("/api/series/generate-art", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ series_name: seriesName }),
          });
          showToast(`Banner updated for ${seriesName}.`);
          await loadShelves();
        } catch (err) {
          showToast(err.message || "Could not generate series artwork.", true);
          artBtn.disabled = false;
          artBtn.textContent = orig;
        }
      });
    }

    // Wire "Next in Series" strip buttons
    const nextStrip = groupEl.querySelector(".series-next-strip");
    const nextBook = (state.seriesCatalogCache[key] && state.seriesCatalogCache[key].next_book) || (ov && ov.next_book) || null;
    if (nextStrip && nextBook) {
      wireEpubGrab(nextStrip, nextBook);
      const addNextBtn = nextStrip.querySelector(".next-add-tbr-btn");
      if (addNextBtn) {
        addNextBtn.addEventListener("click", () =>
          addMissingSeriesBookToTbr(nextBook, seriesName, seriesId, addNextBtn)
        );
      }
    }

    // Wire already-rendered missing book cards
    const wireMissingCards = (missingList) => {
      const container = groupEl.querySelector(".series-missing-container");
      if (!container) return;
      container.querySelectorAll(".series-missing-card").forEach((card) => {
        const idx = Number(card.dataset.missingIdx);
        const mBook = missingList[idx];
        if (!mBook) return;
        if (!mBook.upcoming) {
          wireEpubGrab(card, mBook);
        }
        const addBtn = card.querySelector(".add-missing-tbr-btn");
        if (addBtn) {
          addBtn.addEventListener("click", () =>
            addMissingSeriesBookToTbr(mBook, seriesName, seriesId, addBtn)
          );
        }
      });
    };

    const initialMissing =
      (state.seriesCatalogCache[key] && state.seriesCatalogCache[key].missing_books) ||
      (ov && ov.missing_books) ||
      [];
    if (initialMissing.length) {
      wireMissingCards(initialMissing);
    }

    // Wire on-demand Hardcover series catalog fetch
    const fetchBtn = groupEl.querySelector(".fetch-series-catalog-btn");
    if (fetchBtn) {
      fetchBtn.addEventListener("click", async () => {
        fetchBtn.disabled = true;
        fetchBtn.textContent = "Checking series…";
        try {
          const qs = new URLSearchParams({ name: seriesName });
          if (seriesId) qs.set("series_id", String(seriesId));
          const res = await api(`/api/series/catalog?${qs.toString()}`);
          state.seriesCatalogCache[key] = res;
          const container = groupEl.querySelector(".series-missing-container");
          if (container) {
            container.innerHTML = renderMissingBooksHtml(res.missing_books || [], seriesName, res.series_id || seriesId);
            wireMissingCards(res.missing_books || []);
          }
          fetchBtn.textContent = "↻ Refresh Series List";
        } catch (err) {
          showToast(err.message, true);
          fetchBtn.textContent = "✦ Check Missing / Next Books";
        } finally {
          fetchBtn.disabled = false;
        }
      });
    }
  });
}

function initGroupSeriesToggle() {
  const btn = document.getElementById("group-series-toggle");
  if (!btn) return;
  try {
    const saved = localStorage.getItem("foir-group-series");
    if (saved === "false") state.groupBySeries = false;
  } catch (_) {}

  const syncUi = () => {
    btn.classList.toggle("active", state.groupBySeries);
    btn.setAttribute("aria-pressed", state.groupBySeries ? "true" : "false");
  };
  syncUi();

  btn.addEventListener("click", () => {
    state.groupBySeries = !state.groupBySeries;
    try {
      localStorage.setItem("foir-group-series", String(state.groupBySeries));
    } catch (_) {}
    syncUi();
    renderShelves();
  });
}

function initIllustrateSeriesButton() {
  const btn = document.getElementById("illustrate-series-btn");
  const banner = document.getElementById("enrich-banner");
  if (!btn) return;
  const origLabel = btn.textContent;
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    btn.textContent = "Illustrating…";
    if (banner) {
      banner.classList.remove("hidden");
      banner.textContent = "Generating full-bleed series banners with Nano Banana…";
    }
    try {
      const res = await api("/api/series/generate-art/batch?limit=6", { method: "POST" });
      if (banner) {
        if (res.generated > 0) {
          banner.textContent = `Illustrated ${res.generated} series${res.remaining ? ` (${res.remaining} remaining — click again for more)` : ""}.`;
        } else if (res.remaining === 0) {
          banner.textContent = "Every series on your shelf already has banner artwork!";
        } else {
          banner.textContent = (res.failed && res.failed[0] && res.failed[0].error) || "Could not generate banners.";
        }
      }
      await loadShelves();
    } catch (err) {
      showToast(err.message || "Could not illustrate series.", true);
      if (banner) banner.classList.add("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = origLabel;
    }
  });
}

function initDetectSeriesButton() {
  const btn = document.getElementById("detect-series-btn");
  const banner = document.getElementById("enrich-banner");
  if (!btn) return;
  const origLabel = btn.textContent;
  let running = false;
  let stopRequested = false;

  btn.addEventListener("click", async () => {
    if (running) {
      stopRequested = true;
      btn.disabled = true;
      btn.textContent = "Stopping…";
      return;
    }

    running = true;
    stopRequested = false;
    btn.textContent = "■ Stop Pairing";
    banner.classList.remove("hidden");
    banner.textContent = "Matching books into series with Hardcover, fuzzy matching, and AI…";

    let totalChecked = 0;
    let totalMatched = 0;
    let totalTarget = null;
    let lastRemaining = 0;

    try {
      while (!stopRequested) {
        const res = await api("/api/books/detect-series?limit=25", { method: "POST" });
        if (totalTarget === null) {
          totalTarget = res.total_needing_before ?? res.checked + res.remaining;
        }
        totalChecked += res.checked;
        totalMatched += res.matched;
        lastRemaining = res.remaining;

        if (res.checked === 0) break;

        if (res.remaining > 0 && !stopRequested) {
          banner.textContent = `Pairing series… ${totalChecked} of ${totalTarget} checked (${totalMatched} placed into series, ${res.remaining} remaining).`;
          btn.textContent = `■ Stop (${totalChecked}/${totalTarget})`;
        }

        loadShelves();
        if (res.remaining === 0) break;
      }

      if (totalChecked === 0) {
        banner.textContent = "All books on your shelves have already been checked for series!";
      } else if (stopRequested && lastRemaining > 0) {
        banner.textContent = `Paused after checking ${totalChecked} books (${totalMatched} placed into series). ${lastRemaining} remaining — click again to resume.`;
      } else {
        banner.textContent = `Done! Checked ${totalChecked} books and paired ${totalMatched} into series.`;
      }
      loadShelves();
      loadProfile();
    } catch (err) {
      showToast(err.message, true);
      if (totalChecked > 0) {
        banner.textContent = `Paired ${totalMatched} of ${totalChecked} checked books before an error occurred. Click again to resume.`;
      }
    } finally {
      running = false;
      stopRequested = false;
      btn.disabled = false;
      btn.textContent = origLabel;
    }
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
        loadSettings();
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
        loadSettings();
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
        loadSettings();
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
    const s = await api("/api/settings");
    state.settings = s;
    applyPersonalization(s);

    const readerNameEl = document.getElementById("set-reader-name");
    if (readerNameEl) readerNameEl.value = s.reader_name || "";
    const giftNoteEl = document.getElementById("set-gift-note");
    if (giftNoteEl) giftNoteEl.value = s.gift_note || "";
    const giftFromEl = document.getElementById("set-gift-from");
    if (giftFromEl) giftFromEl.value = s.gift_note_from || "";
    const christmasEl = document.getElementById("set-christmas-greeting-enabled");
    if (christmasEl) christmasEl.checked = s.christmas_greeting_enabled !== false;
    const randomClipEl = document.getElementById("set-show-random-clipping");
    if (randomClipEl) randomClipEl.checked = s.show_random_clipping !== false;
    const clipHint = document.getElementById("clippings-pref-hint");
    if (clipHint) {
      const n = Number(s.clippings_count || 0);
      clipHint.textContent = n > 0
        ? `You have ${n} Kindle highlight${n === 1 ? "" : "s"} saved. A random one will greet you each time you open FOIR.`
        : "Import your Kindle My Clippings.txt under Import Reading History in Preferences to see a random highlight each time you open FOIR.";
    }
    loadRandomClipping();
    const kindleEl = document.getElementById("set-kindle-email");
    if (kindleEl) kindleEl.value = s.kindle_email || "";
    const amazonEl = document.getElementById("set-amazon-domain");
    if (amazonEl) {
      const dom = s.amazon_domain || "amazon.com";
      if (![...amazonEl.options].some((o) => o.value === dom)) {
        const opt = document.createElement("option");
        opt.value = dom;
        opt.textContent = dom;
        amazonEl.appendChild(opt);
      }
      amazonEl.value = dom;
    }

    let engineLabel = s.effective_llm_provider;
    if (s.effective_llm_provider === "none") {
      engineLabel = s.hardcover_configured ? "Hardcover" : "Book Catalog";
    } else if (s.hardcover_configured) {
      engineLabel = `${s.effective_llm_provider} + Hardcover`;
    }
    const indicator = document.getElementById("provider-indicator");
    if (indicator) indicator.textContent = `Engine: ${engineLabel}`;
  } catch (err) {
    console.error(err);
  }
}

function initSettingsForm() {
  const lightBtn = document.getElementById("pref-theme-light");
  const darkBtn = document.getElementById("pref-theme-dark");
  const syncThemeButtons = () => {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    if (lightBtn) lightBtn.className = cur === "light" ? "btn btn-primary" : "btn btn-secondary";
    if (darkBtn) darkBtn.className = cur === "dark" ? "btn btn-primary" : "btn btn-secondary";
  };
  if (lightBtn) {
    lightBtn.addEventListener("click", () => {
      applyTheme("light");
      syncThemeButtons();
    });
  }
  if (darkBtn) {
    darkBtn.addEventListener("click", () => {
      applyTheme("dark");
      syncThemeButtons();
    });
  }
  syncThemeButtons();

  const form = document.getElementById("settings-form");
  if (!form) return;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const banner = document.getElementById("settings-banner");
    const payload = {
      reader_name: document.getElementById("set-reader-name").value.trim(),
      gift_note: document.getElementById("set-gift-note").value.trim(),
      gift_note_from: document.getElementById("set-gift-from").value.trim(),
      christmas_greeting_enabled: document.getElementById("set-christmas-greeting-enabled").checked,
      show_random_clipping: document.getElementById("set-show-random-clipping").checked,
      kindle_email: document.getElementById("set-kindle-email").value.trim(),
      amazon_domain: document.getElementById("set-amazon-domain").value.trim(),
    };
    _clippingDismissedThisVisit = false;

    try {
      await api("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      banner.className = "banner banner-success";
      banner.textContent = "Preferences saved!";
      banner.classList.remove("hidden");
      loadSettings();
      loadProfile();
    } catch (err) {
      banner.className = "banner banner-error";
      banner.textContent = err.message;
      banner.classList.remove("hidden");
    }
  });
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
  initChangeRequestModal();
  initEnrichButton();
  initDetectSeriesButton();
  initIllustrateSeriesButton();
  initGroupSeriesToggle();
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

  document.querySelectorAll("#shelf-filters .filter-pill[data-shelf]").forEach((pill) => {
    pill.addEventListener("click", () => {
      setActiveShelf(pill.dataset.shelf, { updateUrl: true, reload: true });
    });
  });

  let searchTimer;
  document.getElementById("shelf-search").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadShelves, 220);
  });

  const initialRoute = getInitialRoute();
  switchTab(initialRoute.tab, {
    replace: true,
    scrollTop: false,
    skipLoad: true,
    shelf: initialRoute.shelf,
  });
  if (initialRoute.tab === "shelves") {
    loadShelves();
  }

  loadTropeCounts();
  loadSavedMoods();
  loadRecommendationHistory();
  loadProfile();
  loadSettings();
});


let _lastGeneratedPairUrl = "";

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
      statusEl.textContent = `Device pairing is ON. Paired devices stay signed in for ${data.session_days} days (auto-renews on use).`;
    } else {
      pillEl.textContent = "Open (Local)";
      pillEl.className = "source-status off";
      statusEl.textContent = "Device pairing is currently OFF (set DEVICE_AUTH_ENABLED=true in .env when exposing via Cloudflare Tunnel). You can still generate pairing codes below.";
    }

    const devices = data.devices || [];
    if (!devices.length) {
      listEl.innerHTML = `<p class="small muted">No paired devices yet. Generate a pairing code to link a phone or tablet.</p>`;
      return;
    }

    listEl.innerHTML = devices
      .map((d) => {
        const isCurrent = data.current_device_id && d.id === data.current_device_id;
        const lastSeen = d.last_seen_at ? new Date(d.last_seen_at).toLocaleDateString() : "";
        return `
          <div class="source-tile row-between">
            <div>
              <strong>${escapeHtml(d.name)}</strong>
              ${isCurrent ? `<span class="mini-pill" style="margin-left: 0.4rem;">This device</span>` : ""}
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

function initPairedDevicesUI() {
  const genBtn = document.getElementById("generate-pair-code-btn");
  const copyBtn = document.getElementById("copy-pair-link-btn");
  if (!genBtn) return;

  genBtn.addEventListener("click", async () => {
    const labelInput = document.getElementById("new-pair-label");
    const box = document.getElementById("generated-pair-box");
    genBtn.disabled = true;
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
      genBtn.disabled = false;
    }
  });

  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      if (!_lastGeneratedPairUrl) return;
      try {
        await navigator.clipboard.writeText(_lastGeneratedPairUrl);
        showToast("Pairing link copied!");
      } catch {
        showToast("Could not copy automatically — select the link below.", true);
      }
    });
  }
}

// ---------- In-App Change Requests (T3 Code) ----------

const ACTIVE_CHANGE_STATUSES = new Set(["idle", "preparing", "queued", "starting", "running", "waiting"]);
let _changeReqPollTimer = null;
let _changeReqKnownStatuses = new Map();

function _formatChangeStatus(status) {
  const s = String(status || "starting").toLowerCase();
  if (s === "completed") return { label: "Done", cls: "done" };
  if (s === "waiting") return { label: "Needs reply", cls: "waiting" };
  if (s === "failed" || s === "cancelled" || s === "interrupted") return { label: s, cls: "failed" };
  return { label: "Working…", cls: "working" };
}

function _tabFriendlyName(tab) {
  const names = {
    discover: "Find a Book",
    shelves: "My Shelves",
    profile: "Taste Profile",
    settings: "Preferences",
  };
  return names[tab] || tab || "FOIR";
}

function _stopChangeReqPolling() {
  if (_changeReqPollTimer) {
    clearInterval(_changeReqPollTimer);
    _changeReqPollTimer = null;
  }
}

function _startChangeReqPolling() {
  _stopChangeReqPolling();
  _changeReqPollTimer = setInterval(() => {
    const modal = document.getElementById("change-request-modal");
    if (!modal || modal.classList.contains("hidden")) {
      _stopChangeReqPolling();
      return;
    }
    loadChangeRequests({ refresh: true, quiet: true });
  }, 6000);
}

async function loadChangeRequestStatus() {
  const textEl = document.getElementById("change-request-conn-text");
  const pillEl = document.getElementById("change-request-conn-pill");
  if (!textEl || !pillEl) return;
  try {
    const st = await api("/api/change-requests/status");
    if (st.reachable) {
      pillEl.textContent = "Ready";
      pillEl.className = "source-status on";
      textEl.textContent = "Ready to take your request.";
    } else {
      pillEl.textContent = "Unavailable";
      pillEl.className = "source-status off";
      const contact = _adminName || "the admin";
      textEl.textContent = `Change requests are temporarily unavailable — let ${contact} know!`;
    }
  } catch (err) {
    pillEl.textContent = "Error";
    pillEl.className = "source-status off";
    textEl.textContent = err.message;
  }
}

function renderChangeRequests(items) {
  const listEl = document.getElementById("change-requests-list");
  if (!listEl) return;
  if (!items || !items.length) {
    listEl.innerHTML = `<p class="small muted">No change requests yet. Describe a tweak above and T3 Code will get right on it.</p>`;
    return;
  }

  let anyNewlyCompleted = false;
  items.forEach((item) => {
    const prev = _changeReqKnownStatuses.get(item.id);
    if (prev && ACTIVE_CHANGE_STATUSES.has(prev) && item.status === "completed") {
      anyNewlyCompleted = true;
    }
    _changeReqKnownStatuses.set(item.id, item.status);
  });

  if (anyNewlyCompleted) {
    const banner = document.getElementById("change-request-reload-banner");
    if (banner) banner.classList.remove("hidden");
  }

  listEl.innerHTML = items
    .map((item) => {
      const badge = _formatChangeStatus(item.status);
      const when = item.created_at ? new Date(item.created_at).toLocaleString() : "";
      const replyHtml = item.last_reply
        ? `<div class="change-req-reply">${escapeHtml(item.last_reply)}</div>`
        : "";
      const contact = _adminName || "the admin";
      const errorHtml = item.error
        ? `<p class="small" style="color: #9e3b2e;">Something went wrong with this request — let ${escapeHtml(contact)} know.</p>`
        : "";
      const followupPlaceholder =
        item.status === "waiting"
          ? "Reply to the question…"
          : "Send a follow-up or tweak…";
      const followupHtml = item.thread_id
        ? `
          <form class="change-req-followup" data-request-id="${item.id}">
            <input type="text" placeholder="${followupPlaceholder}" maxlength="4000" required />
            <button type="submit" class="btn btn-secondary btn-sm">Reply</button>
          </form>
        `
        : "";

      return `
        <div class="change-req-item">
          <div class="change-req-header">
            <div>
              <div class="change-req-title">${escapeHtml(item.title || "Change request")}</div>
              <div class="change-req-meta">${escapeHtml(when)}${item.page_context ? ` · ${escapeHtml(item.page_context)}` : ""}</div>
            </div>
            <span class="change-req-status ${badge.cls}">${escapeHtml(badge.label)}</span>
          </div>
          <div class="change-req-desc">${escapeHtml(item.description)}</div>
          ${replyHtml}
          ${errorHtml}
          ${followupHtml}
        </div>
      `;
    })
    .join("");

  listEl.querySelectorAll(".change-req-followup").forEach((form) => {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = form.getAttribute("data-request-id");
      const input = form.querySelector("input");
      const btn = form.querySelector("button");
      const msg = (input.value || "").trim();
      if (!msg) return;
      btn.disabled = true;
      try {
        await api(`/api/change-requests/${id}/follow-up`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: msg }),
        });
        input.value = "";
        showToast("Follow-up sent to T3 Code!");
        await loadChangeRequests({ refresh: false });
        _startChangeReqPolling();
      } catch (err) {
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  });

  const hasActive = items.some((i) => ACTIVE_CHANGE_STATUSES.has(i.status));
  if (hasActive) {
    _startChangeReqPolling();
  } else {
    _stopChangeReqPolling();
  }
}

async function loadChangeRequests({ refresh = false, quiet = false } = {}) {
  try {
    const qs = refresh ? "?refresh=true" : "";
    const items = await api(`/api/change-requests${qs}`);
    renderChangeRequests(items);
  } catch (err) {
    if (!quiet) showToast(err.message, true);
  }
}

function initChangeRequestModal() {
  const modal = document.getElementById("change-request-modal");
  const openBtn = document.getElementById("open-change-request-btn");
  const closeBtn = document.getElementById("close-change-request-btn");
  const backdrop = document.getElementById("close-change-request-backdrop");
  const form = document.getElementById("change-request-form");
  const input = document.getElementById("change-request-input");
  const submitBtn = document.getElementById("submit-change-request-btn");
  const refreshBtn = document.getElementById("refresh-change-requests-btn");
  const reloadBtn = document.getElementById("reload-after-change-btn");
  const contextHint = document.getElementById("change-request-context-hint");
  if (!modal || !openBtn || !form) return;

  const closeModal = () => {
    modal.classList.add("hidden");
    _stopChangeReqPolling();
  };

  const openModal = () => {
    const tabName = _tabFriendlyName(state.activeTab);
    if (contextHint) contextHint.textContent = `Current screen: ${tabName}`;
    modal.classList.remove("hidden");
    loadChangeRequestStatus();
    loadChangeRequests({ refresh: true, quiet: true });
    setTimeout(() => input && input.focus(), 50);
  };

  openBtn.addEventListener("click", openModal);
  if (closeBtn) closeBtn.addEventListener("click", closeModal);
  if (backdrop) backdrop.addEventListener("click", closeModal);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !modal.classList.contains("hidden")) {
      closeModal();
    }
  });

  modal.querySelectorAll(".change-starter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const prefix = chip.getAttribute("data-prefix") || "";
      if (!input.value.trim()) {
        input.value = prefix;
      }
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    });
  });

  if (refreshBtn) {
    refreshBtn.addEventListener("click", () => loadChangeRequests({ refresh: true }));
  }

  if (reloadBtn) {
    reloadBtn.addEventListener("click", () => window.location.reload());
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const description = (input.value || "").trim();
    if (description.length < 3) {
      showToast("Please describe what you'd like changed.", true);
      return;
    }
    const origLabel = submitBtn.textContent;
    submitBtn.disabled = true;
    submitBtn.textContent = "Sending…";
    try {
      await api("/api/change-requests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          description,
          page_context: _tabFriendlyName(state.activeTab),
        }),
      });
      input.value = "";
      showToast("Sent to T3 Code! It'll update FOIR once ready.");
      await loadChangeRequests({ refresh: false });
      _startChangeReqPolling();
    } catch (err) {
      showToast(err.message, true);
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = origLabel;
    }
  });
}
