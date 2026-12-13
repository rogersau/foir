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

const VALID_TABS = new Set(["swipe", "discover", "shelves", "profile", "settings"]);
const VALID_SHELVES = new Set(["all", "to-read", "read", "currently-reading", "dnf", "downloaded"]);

const state = {
  activeTab: "swipe",
  selectedTropes: new Set(),
  selectedAvoidTropes: new Set(),
  selectedWarnings: new Set(),
  activeTropeTab: "Romance",
  profileWarnings: new Set(),
  currentShelf: "all",
  currentSort: "recent",
  currentFormat: "",
  currentTag: "",
  customTags: [],
  currentlyReadingBooks: [],
  groupBySeries: true,
  expandedSeries: new Set(),
  seriesOverview: [],
  seriesCatalogCache: {},
  books: [],
  releaseAlerts: [],
  releaseUnreadCount: 0,
  releaseLastCheckedAt: "",
  tropeCounts: null,
  profile: null,
  settings: null,
  savedMoods: [],
  history: [],
  lastRecommendationId: null,
  activeRecJobId: null,
  activeRecJobStartedAt: null,
  activeRecBooks: [],
  activeRecOpts: {},
  lastRecPayload: null,
  doomScrollActive: false,
  doomScrollExhausted: false,
  doomScrollAutoBatches: 0,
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

function isGatewayBlip(err) {
  return /\((502|503|504)\)/.test((err && err.message) || "");
}

// Long AI requests can outlive a redeploy; Cloudflare answers 502/503/504
// while the app restarts. Retry once instead of showing a broken search.
async function apiRetryGatewayBlip(url, opts = {}, retries = 1) {
  try {
    return await api(url, opts);
  } catch (err) {
    if (!isGatewayBlip(err) || retries <= 0) throw err;
    await new Promise((resolve) => setTimeout(resolve, 1500));
    return apiRetryGatewayBlip(url, opts, retries - 1);
  }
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
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 3000);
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
  const tab = savedTab === "import" ? "settings" : (VALID_TABS.has(savedTab) ? savedTab : "swipe");
  const shelf = tab === "shelves" && VALID_SHELVES.has(savedShelf) ? savedShelf : "all";
  return { tab, shelf };
}

function formatRouteHash(tab, shelf = state.currentShelf) {
  if (tab === "shelves" && shelf && shelf !== "all" && VALID_SHELVES.has(shelf)) {
    return `#shelves/${shelf}`;
  }
  return `#${tab}`;
}

// ---------- Sliding Switch / Tab Indicators ----------

function syncSlidingIndicator(container, activeSelector, opts = {}) {
  if (!container) return;
  const { mode = "pill", insetX = 0, instant = false } = opts;
  const active = container.querySelector(activeSelector);
  let indicator = container.querySelector(":scope > .sliding-indicator");
  if (!indicator) {
    indicator = document.createElement("span");
    indicator.className = "sliding-indicator is-instant";
    indicator.setAttribute("aria-hidden", "true");
    container.prepend(indicator);
  }
  if (!active || container.offsetWidth === 0 || active.offsetWidth === 0) {
    return;
  }

  const isFirst = container.dataset.sliderReady !== "1";
  if (isFirst || instant) {
    indicator.classList.add("is-instant");
  }

  const rawX = active.offsetLeft;
  const rawW = active.offsetWidth;
  const x = rawX + insetX;
  const w = Math.max(0, rawW - insetX * 2);

  if (mode === "underline") {
    indicator.style.width = `${w}px`;
    indicator.style.transform = `translate3d(${x}px, 0, 0)`;
  } else {
    indicator.style.width = `${w}px`;
    indicator.style.height = `${active.offsetHeight}px`;
    indicator.style.transform = `translate3d(${x}px, ${active.offsetTop}px, 0)`;
  }
  indicator.style.opacity = "1";

  if (isFirst || instant) {
    // Force layout so the initial snap never animates from (0,0)
    void indicator.offsetWidth;
    container.dataset.sliderReady = "1";
    requestAnimationFrame(() => {
      indicator.classList.remove("is-instant");
    });
  }
}

function syncAllSlidingIndicators(opts = {}) {
  const { instant = false } = opts;
  const navTabs = document.querySelector(".nav-tabs");
  if (navTabs) {
    const isMobileNav = window.matchMedia("(max-width: 768px)").matches;
    const activeTab = navTabs.querySelector(".nav-tab.active");
    const insetX = isMobileNav
      ? Math.round((activeTab ? activeTab.offsetWidth : 0) * 0.28)
      : 10;
    syncSlidingIndicator(navTabs, ".nav-tab.active", {
      mode: "underline",
      insetX,
      instant,
    });
  }
  syncSlidingIndicator(
    document.querySelector(".discover-mode-switch"),
    ".discover-mode-btn.active",
    { mode: "pill", instant }
  );
  syncSlidingIndicator(
    document.getElementById("shelf-filters"),
    ".filter-pill[data-shelf].active",
    { mode: "pill", instant }
  );
  syncSlidingIndicator(
    document.getElementById("trope-tabs"),
    ".trope-tab.active",
    { mode: "underline", instant }
  );
}

function setActiveShelf(shelf, opts = {}) {
  const { updateUrl = true, reload = true } = opts;
  const normalized = VALID_SHELVES.has(shelf) ? shelf : "all";
  state.currentShelf = normalized;
  document.querySelectorAll("#shelf-filters .filter-pill[data-shelf]").forEach((p) =>
    p.classList.toggle("active", p.dataset.shelf === normalized)
  );
  syncSlidingIndicator(
    document.getElementById("shelf-filters"),
    ".filter-pill[data-shelf].active",
    { mode: "pill" }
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
  const nextTab = VALID_TABS.has(target) ? target : "swipe";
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
  document.body.classList.toggle("swipe-home-active", nextTab === "swipe");
  document.documentElement.removeAttribute("data-initial-tab");
  requestAnimationFrame(() => syncAllSlidingIndicators());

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
    if (nextTab === "swipe") ensureSwipeDeckLoaded();
    if (nextTab === "shelves") loadShelves();
    if (nextTab === "profile") loadProfile();
    if (nextTab === "settings") loadSettings();
  }
}

// ---------- Theme & PWA ----------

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

function resolveTheme(pref) {
  return pref === "light" || pref === "dark" ? pref : getSystemTheme();
}

function syncThemeUi() {
  const pref = getThemePreference();
  const effective = document.documentElement.getAttribute("data-theme") || resolveTheme(pref);
  const isDark = effective === "dark";

  const icon = document.getElementById("theme-toggle-icon");
  const label = document.getElementById("theme-toggle-label");
  const themeMeta = document.getElementById("theme-color-meta");
  if (icon) icon.textContent = isDark ? "☀" : "☾";
  if (label) label.textContent = isDark ? "Paper" : "Night";
  if (themeMeta) themeMeta.setAttribute("content", isDark ? "#151514" : "#f3f0e8");

  const lightBtn = document.getElementById("pref-theme-light");
  const darkBtn = document.getElementById("pref-theme-dark");
  const deviceBtn = document.getElementById("pref-theme-device");
  if (lightBtn) {
    lightBtn.className = pref === "light" ? "btn btn-primary" : "btn btn-secondary";
    lightBtn.setAttribute("aria-pressed", String(pref === "light"));
  }
  if (darkBtn) {
    darkBtn.className = pref === "dark" ? "btn btn-primary" : "btn btn-secondary";
    darkBtn.setAttribute("aria-pressed", String(pref === "dark"));
  }
  if (deviceBtn) {
    deviceBtn.className = pref === "device" ? "btn btn-primary" : "btn btn-secondary";
    deviceBtn.setAttribute("aria-pressed", String(pref === "device"));
  }
}

function applyTheme(pref, { persist = true } = {}) {
  const normalized = pref === "light" || pref === "dark" ? pref : "device";
  if (persist) {
    try {
      localStorage.setItem("foir-theme", normalized);
    } catch {}
  }
  const effective = resolveTheme(normalized);
  document.documentElement.setAttribute("data-theme", effective);
  syncThemeUi();
}

function initThemeToggle() {
  const btn = document.getElementById("theme-toggle-btn");
  if (btn) {
    btn.addEventListener("click", () => {
      const isDark = document.documentElement.getAttribute("data-theme") === "dark";
      applyTheme(isDark ? "light" : "dark");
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

  window.addEventListener("storage", (e) => {
    if (e.key === "foir-theme") {
      applyTheme(getThemePreference(), { persist: false });
    }
  });

  applyTheme(getThemePreference(), { persist: false });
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
    setDiscoverMode("mood");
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
    const targetTab = route ? route.tab : "swipe";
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

function applyMoodToDiscover(m) {
  state.selectedTropes = new Set(m.tropes || []);
  state.selectedAvoidTropes = new Set(m.avoid_tropes || []);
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
  updateRefineSummary();
}

function renderSavedMoods() {
  const el = document.getElementById("saved-moods-list");
  if (!state.savedMoods.length) {
    el.innerHTML = `<span class="small muted">No saved moods yet — pick some tropes or use Mood Swipe to create one.</span>`;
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
      applyMoodToDiscover(m);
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
          avoid_tropes: Array.from(state.selectedAvoidTropes),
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

  const existingTropeButtons = tabsEl.querySelectorAll(":scope > .trope-tab[data-tab-label]");
  if (existingTropeButtons.length === TROPE_GROUPS.length) {
    TROPE_GROUPS.forEach((g, idx) => {
      const btn = existingTropeButtons[idx];
      const picked = g.items.filter((t) => state.selectedTropes.has(t)).length;
      const active = g.label === state.activeTropeTab;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
      btn.innerHTML = `${escapeHtml(g.label)}${
        picked ? `<span class="trope-tab-count">${picked}</span>` : ""
      }`;
    });
  } else {
    tabsEl.innerHTML = TROPE_GROUPS.map((g) => {
      const picked = g.items.filter((t) => state.selectedTropes.has(t)).length;
      const active = g.label === state.activeTropeTab;
      return `<button type="button" role="tab" aria-selected="${active}" class="trope-tab ${active ? "active" : ""}" data-tab-label="${escapeHtml(g.label)}">${escapeHtml(g.label)}${
        picked ? `<span class="trope-tab-count">${picked}</span>` : ""
      }</button>`;
    }).join("");
    tabsEl.querySelectorAll("[data-tab-label]").forEach((tab) => {
      tab.addEventListener("click", () => {
        state.activeTropeTab = tab.dataset.tabLabel;
        renderTropeGroups();
      });
    });
  }
  syncSlidingIndicator(tabsEl, ".trope-tab.active", { mode: "underline" });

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
  } else {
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

  const avoidBar = document.getElementById("selected-avoid-tropes-bar");
  if (avoidBar) {
    const avoided = Array.from(state.selectedAvoidTropes);
    if (!avoided.length) {
      avoidBar.classList.add("hidden");
    } else {
      avoidBar.classList.remove("hidden");
      avoidBar.innerHTML =
        `<span class="selected-bar-label">Skipping</span>` +
        avoided
          .map(
            (t) =>
              `<button type="button" class="picked mini-pill-avoid" data-remove-avoid="${escapeHtml(t)}" title="Stop skipping">${escapeHtml(t)}<span aria-hidden="true">×</span></button>`
          )
          .join("");
      avoidBar.querySelectorAll("[data-remove-avoid]").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.selectedAvoidTropes.delete(btn.dataset.removeAvoid);
          renderSelectedTropesBar();
        });
      });
    }
  }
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
        stopRecJobPolling({ clearStored: false, resetButton: true });
        document.getElementById("rec-loading").classList.add("hidden");
        document.getElementById("rec-enrich-status").classList.add("hidden");
        const recs = (item.response && item.response.recommendations) || [];
        state.lastRecommendationId = item.id || null;
        state.lastRecPayload = item.request ? { ...item.request, exclude_titles: [] } : null;
        state.doomScrollActive = recs.length > 0 && Boolean(state.lastRecPayload);
        state.doomScrollExhausted = false;
        state.doomScrollAutoBatches = 0;
        _recBatchCount = 1;
        renderRecommendationCards(recs);
        updateLoadMoreUi();
        showToast(`Restored ${recs.length} recommendations from ${(item.created_at || "").slice(0, 10)}.`);
        document.getElementById("rec-results").scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
  } catch (err) {
    console.error(err);
  }
}

// ---------- Recommendations, Doom-Scroll & TBR Roulette ----------

const REC_JOB_STORAGE_KEY = "foir-active-rec-job";
const MAX_AUTO_DOOM_SCROLL_BATCHES = 6;
let _recPollTimer = null;
let _recElapsedTimer = null;
let _recPollFailures = 0;
let _recCardsRenderedForJob = null;
let _recJobMode = "replace"; // "replace" | "append"
let _recBatchIndexMap = null;
let _recBatchCount = 1;
let _doomScrollObserver = null;

function normTitleKey(title) {
  return String(title || "")
    .toLowerCase()
    .replace(/\([^)]*\)/g, "")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function toRoman(num) {
  const map = [
    [10, "X"],
    [9, "IX"],
    [5, "V"],
    [4, "IV"],
    [1, "I"],
  ];
  let n = Math.max(1, num);
  let out = "";
  for (const [val, sym] of map) {
    while (n >= val) {
      out += sym;
      n -= val;
    }
  }
  return out;
}

function saveActiveRecJob(id, startedAt = Date.now()) {
  try {
    localStorage.setItem(REC_JOB_STORAGE_KEY, JSON.stringify({ id, startedAt }));
  } catch {
    // ignore storage errors in private browsing
  }
}

function loadActiveRecJob() {
  try {
    const raw = localStorage.getItem(REC_JOB_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || !parsed.id) return null;
    if (parsed.startedAt && Date.now() - parsed.startedAt > 30 * 60 * 1000) {
      localStorage.removeItem(REC_JOB_STORAGE_KEY);
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function clearActiveRecJob() {
  try {
    localStorage.removeItem(REC_JOB_STORAGE_KEY);
  } catch {
    // ignore
  }
}

function formatElapsed(ms) {
  const sec = Math.max(0, Math.floor(ms / 1000));
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}m ${String(s).padStart(2, "0")}s`;
}

function updateRecElapsed() {
  const formatted = state.activeRecJobStartedAt
    ? formatElapsed(Date.now() - state.activeRecJobStartedAt)
    : "";
  const topEl = document.getElementById("rec-loading-elapsed");
  const bottomEl = document.getElementById("rec-load-more-elapsed");
  if (_recJobMode === "append") {
    if (bottomEl) bottomEl.textContent = formatted;
    if (topEl) topEl.textContent = "";
  } else {
    if (topEl) topEl.textContent = formatted;
    if (bottomEl) bottomEl.textContent = "";
  }
}

function updateLoadMoreUi({ loading = false, message = "" } = {}) {
  const wrap = document.getElementById("rec-load-more-wrap");
  const idleEl = document.getElementById("rec-load-more-idle");
  const hintEl = document.getElementById("rec-load-more-hint");
  const btnEl = document.getElementById("rec-load-more-btn");
  const loadingEl = document.getElementById("rec-load-more-loading");
  const textEl = document.getElementById("rec-load-more-text");
  const endEl = document.getElementById("rec-load-more-end");
  if (!wrap) return;

  if (!state.doomScrollActive && !loading) {
    wrap.classList.add("hidden");
    return;
  }

  wrap.classList.remove("hidden");
  if (loading) {
    idleEl.classList.add("hidden");
    endEl.classList.add("hidden");
    loadingEl.classList.remove("hidden");
    if (textEl) textEl.textContent = message || "Digging deeper for more picks…";
    return;
  }

  loadingEl.classList.add("hidden");
  if (state.doomScrollExhausted) {
    idleEl.classList.add("hidden");
    endEl.textContent = `That's all ${state.activeRecBooks.length} matching picks for this mood — tweak your tropes for a fresh set.`;
    endEl.classList.remove("hidden");
    return;
  }

  endEl.classList.add("hidden");
  idleEl.classList.remove("hidden");
  const batchSize = (state.lastRecPayload && state.lastRecPayload.count) || 6;
  if (btnEl) btnEl.textContent = `+ Load ${batchSize} More`;
  if (hintEl) {
    hintEl.textContent =
      state.doomScrollAutoBatches >= MAX_AUTO_DOOM_SCROLL_BATCHES
        ? `Showing ${state.activeRecBooks.length} picks — tap to keep scrolling`
        : "Keep scrolling for more picks";
  }
}

function stopRecJobPolling({ clearStored = false, resetButton = false } = {}) {
  if (_recPollTimer) {
    clearTimeout(_recPollTimer);
    _recPollTimer = null;
  }
  if (_recElapsedTimer) {
    clearInterval(_recElapsedTimer);
    _recElapsedTimer = null;
  }
  _recPollFailures = 0;
  state.activeRecJobId = null;
  state.activeRecJobStartedAt = null;
  if (clearStored) {
    clearActiveRecJob();
  }
  const elapsedEl = document.getElementById("rec-loading-elapsed");
  if (elapsedEl) elapsedEl.textContent = "";
  const bottomElapsedEl = document.getElementById("rec-load-more-elapsed");
  if (bottomElapsedEl) bottomElapsedEl.textContent = "";
  const cancelBtn = document.getElementById("rec-cancel-btn");
  if (cancelBtn) cancelBtn.classList.add("hidden");
  if (resetButton) {
    const btn = document.getElementById("recommend-btn");
    if (btn) btn.disabled = false;
  }
}

function applyRecommendationJobState(job) {
  const btn = document.getElementById("recommend-btn");
  const loading = document.getElementById("rec-loading");
  const loadingText = document.getElementById("rec-loading-text");
  const cancelBtn = document.getElementById("rec-cancel-btn");
  const enrichBar = document.getElementById("rec-enrich-status");
  const enrichText = document.getElementById("rec-enrich-text");
  const warnEl = document.getElementById("rec-warning");

  const isAppend = _recJobMode === "append";

  if (!isAppend) {
    if (job.warning) {
      warnEl.textContent = job.warning;
      warnEl.classList.remove("hidden");
    } else {
      warnEl.classList.add("hidden");
    }
  }

  if (job.status === "queued" || job.status === "running") {
    if (isAppend) {
      updateLoadMoreUi({
        loading: true,
        message: job.stage_message || "Digging deeper for more picks…",
      });
    } else {
      btn.disabled = true;
      loadingText.textContent =
        job.stage_message || "Picking books to match your mood & taste…";
      loading.classList.remove("hidden");
      if (cancelBtn) cancelBtn.classList.remove("hidden");
      if (enrichBar) enrichBar.classList.add("hidden");
    }
    return true;
  }

  if (job.status === "enriching") {
    const recs = job.recommendations || [];
    if (isAppend) {
      updateLoadMoreUi({
        loading: true,
        message: job.stage_message || "Checking covers & download sources…",
      });
      if (_recCardsRenderedForJob !== job.id) {
        _recCardsRenderedForJob = job.id;
        _recBatchIndexMap = appendRecommendationCards(recs);
      } else {
        patchRecommendationCards(recs, _recBatchIndexMap);
      }
    } else {
      btn.disabled = true;
      loading.classList.add("hidden");
      if (cancelBtn) cancelBtn.classList.add("hidden");
      if (enrichBar && enrichText) {
        enrichText.textContent =
          job.stage_message || "Checking covers & download sources…";
        enrichBar.classList.remove("hidden");
      }
      if (_recCardsRenderedForJob !== job.id) {
        _recCardsRenderedForJob = job.id;
        renderRecommendationCards(recs);
      } else {
        patchRecommendationCards(recs);
      }
    }
    return true;
  }

  if (job.status === "completed") {
    const recs = job.recommendations || [];
    if (isAppend) {
      if (_recCardsRenderedForJob !== job.id) {
        _recCardsRenderedForJob = job.id;
        _recBatchIndexMap = appendRecommendationCards(recs);
      } else {
        patchRecommendationCards(recs, _recBatchIndexMap);
      }
      const addedCount = _recBatchIndexMap ? Object.keys(_recBatchIndexMap).length : 0;
      if (addedCount === 0) {
        state.doomScrollExhausted = true;
      }
      stopRecJobPolling({ clearStored: false, resetButton: true });
      updateLoadMoreUi({ loading: false });
      return false;
    }

    loading.classList.add("hidden");
    if (enrichBar) enrichBar.classList.add("hidden");
    btn.disabled = false;
    state.lastRecommendationId = job.recommendation_id || null;
    if (job.request && Object.keys(job.request).length && !state.lastRecPayload) {
      state.lastRecPayload = { ...job.request, exclude_titles: [] };
    }
    if (_recCardsRenderedForJob !== job.id) {
      _recCardsRenderedForJob = job.id;
      renderRecommendationCards(recs);
    } else {
      patchRecommendationCards(recs);
    }
    stopRecJobPolling({ clearStored: true, resetButton: true });
    state.doomScrollActive = recs.length > 0 && Boolean(state.lastRecPayload);
    state.doomScrollExhausted = false;
    updateLoadMoreUi({ loading: false });
    loadRecommendationHistory();
    return false;
  }

  if (job.status === "failed") {
    if (isAppend) {
      stopRecJobPolling({ clearStored: false, resetButton: true });
      state.doomScrollAutoBatches = MAX_AUTO_DOOM_SCROLL_BATCHES;
      updateLoadMoreUi({ loading: false });
      showToast(job.error || "Couldn't load more picks — tap Load More to try again.", true);
      return false;
    }
    loading.classList.add("hidden");
    if (enrichBar) enrichBar.classList.add("hidden");
    stopRecJobPolling({ clearStored: true, resetButton: true });
    showToast(job.error || "Recommendation search failed. Please try again.", true);
    return false;
  }

  // cancelled or unknown terminal state
  if (isAppend) {
    stopRecJobPolling({ clearStored: false, resetButton: true });
    state.doomScrollAutoBatches = MAX_AUTO_DOOM_SCROLL_BATCHES;
    updateLoadMoreUi({ loading: false });
    return false;
  }
  loading.classList.add("hidden");
  if (enrichBar) enrichBar.classList.add("hidden");
  stopRecJobPolling({ clearStored: true, resetButton: true });
  return false;
}

async function pollRecommendationJob(jobId) {
  if (state.activeRecJobId !== jobId) return;
  try {
    const job = await api(`/api/recommendations/jobs/${encodeURIComponent(jobId)}`);
    if (state.activeRecJobId !== jobId) return;
    _recPollFailures = 0;
    const shouldContinue = applyRecommendationJobState(job);
    if (shouldContinue && state.activeRecJobId === jobId) {
      _recPollTimer = setTimeout(() => pollRecommendationJob(jobId), 1000);
    }
  } catch (err) {
    if (state.activeRecJobId !== jobId) return;
    if (/\(404\)/.test(err.message || "")) {
      if (_recJobMode === "append") {
        stopRecJobPolling({ clearStored: false, resetButton: true });
        updateLoadMoreUi({ loading: false });
      } else {
        document.getElementById("rec-loading").classList.add("hidden");
        document.getElementById("rec-enrich-status").classList.add("hidden");
        stopRecJobPolling({ clearStored: true, resetButton: true });
      }
      return;
    }
    _recPollFailures += 1;
    if (_recPollFailures <= 20) {
      if (_recPollFailures >= 2) {
        if (_recJobMode === "append") {
          const moreText = document.getElementById("rec-load-more-text");
          if (moreText) moreText.textContent = "Reconnecting to server…";
        } else {
          const loadingText = document.getElementById("rec-loading-text");
          const enrichText = document.getElementById("rec-enrich-text");
          if (loadingText && !document.getElementById("rec-loading").classList.contains("hidden")) {
            loadingText.textContent = "Reconnecting to server…";
          }
          if (enrichText && !document.getElementById("rec-enrich-status").classList.contains("hidden")) {
            enrichText.textContent = "Reconnecting to server…";
          }
        }
      }
      _recPollTimer = setTimeout(() => pollRecommendationJob(jobId), 1800);
    } else {
      if (_recJobMode === "append") {
        stopRecJobPolling({ clearStored: false, resetButton: true });
        state.doomScrollAutoBatches = MAX_AUTO_DOOM_SCROLL_BATCHES;
        updateLoadMoreUi({ loading: false });
        showToast("Lost connection while loading more picks — tap Load More to try again.", true);
      } else {
        document.getElementById("rec-loading").classList.add("hidden");
        document.getElementById("rec-enrich-status").classList.add("hidden");
        stopRecJobPolling({ clearStored: false, resetButton: true });
        showToast("Lost connection while waiting for recommendations. Reload to check results.", true);
      }
    }
  }
}

function watchRecommendationJob(
  jobId,
  startedAt = Date.now(),
  initialJob = null,
  { mode = "replace" } = {}
) {
  stopRecJobPolling({ clearStored: false, resetButton: false });
  _recJobMode = mode;
  _recBatchIndexMap = null;
  state.activeRecJobId = jobId;
  state.activeRecJobStartedAt = startedAt;
  if (mode === "replace") {
    saveActiveRecJob(jobId, startedAt);
  }
  updateRecElapsed();
  _recElapsedTimer = setInterval(updateRecElapsed, 1000);

  if (initialJob) {
    const keepGoing = applyRecommendationJobState(initialJob);
    if (!keepGoing) return;
  }
  _recPollTimer = setTimeout(() => pollRecommendationJob(jobId), initialJob ? 900 : 0);
}

async function cancelActiveRecJob() {
  const jobId = state.activeRecJobId;
  const wasAppend = _recJobMode === "append";
  stopRecJobPolling({ clearStored: !wasAppend, resetButton: true });
  if (wasAppend) {
    state.doomScrollAutoBatches = MAX_AUTO_DOOM_SCROLL_BATCHES;
    updateLoadMoreUi({ loading: false });
  } else {
    document.getElementById("rec-loading").classList.add("hidden");
    document.getElementById("rec-enrich-status").classList.add("hidden");
  }
  if (jobId) {
    api(`/api/recommendations/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
    }).catch(() => {});
  }
  showToast(wasAppend ? "Paused loading more picks." : "Search cancelled.");
}

async function resumeActiveRecommendationJob() {
  const stored = loadActiveRecJob();
  if (stored && stored.id) {
    watchRecommendationJob(stored.id, stored.startedAt || Date.now(), null, { mode: "replace" });
    return;
  }
  try {
    const data = await api("/api/recommendations/jobs/latest");
    if (data && data.job && data.job.id) {
      const req = data.job.request || {};
      // Skip auto-resuming an append-only background job into an empty page
      if (Array.isArray(req.exclude_titles) && req.exclude_titles.length > 0) {
        return;
      }
      const parsedTs = Date.parse(data.job.created_at || "");
      watchRecommendationJob(
        data.job.id,
        Number.isNaN(parsedTs) ? Date.now() : parsedTs,
        data.job,
        { mode: "replace" }
      );
    }
  } catch {
    // quiet on boot
  }
}

async function loadMoreRecommendations({ auto = false } = {}) {
  if (!state.doomScrollActive || state.doomScrollExhausted || state.activeRecJobId) {
    return;
  }
  if (!state.lastRecPayload) return;

  if (!auto) {
    // Manual tap resets the auto-scroll window so she can keep doom-scrolling
    state.doomScrollAutoBatches = 0;
  }

  const excludeTitles = state.activeRecBooks
    .map((b) => (b && b.title ? String(b.title).trim() : ""))
    .filter(Boolean);

  const payload = {
    ...state.lastRecPayload,
    exclude_titles: excludeTitles,
  };

  _recCardsRenderedForJob = null;
  updateLoadMoreUi({ loading: true, message: "Digging deeper for more picks…" });

  try {
    const job = await apiRetryGatewayBlip("/api/recommendations/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    watchRecommendationJob(job.id, Date.now(), job, { mode: "append" });
  } catch (err) {
    state.doomScrollAutoBatches = MAX_AUTO_DOOM_SCROLL_BATCHES;
    updateLoadMoreUi({ loading: false });
    showToast(err.message, true);
  }
}

function initDoomScrollObserver() {
  const sentinel = document.getElementById("rec-load-more-sentinel");
  if (!sentinel || typeof IntersectionObserver === "undefined") return;
  if (_doomScrollObserver) _doomScrollObserver.disconnect();
  _doomScrollObserver = new IntersectionObserver(
    (entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      if (state.activeTab !== "discover") return;
      if (!state.doomScrollActive || state.doomScrollExhausted || state.activeRecJobId) return;
      if (state.doomScrollAutoBatches >= MAX_AUTO_DOOM_SCROLL_BATCHES) return;
      state.doomScrollAutoBatches += 1;
      loadMoreRecommendations({ auto: true });
    },
    { rootMargin: "320px 0px" }
  );
  _doomScrollObserver.observe(sentinel);
}

async function runRecommendations() {
  const btn = document.getElementById("recommend-btn");
  const loading = document.getElementById("rec-loading");
  const enrichBar = document.getElementById("rec-enrich-status");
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
    avoid_tropes: Array.from(state.selectedAvoidTropes),
    standalone_only: document.getElementById("standalone-check").checked,
    completed_series_only: document.getElementById("completed-check").checked,
    new_releases_only: document.getElementById("new-releases-check").checked,
    use_taste_profile: document.getElementById("use-profile-check").checked,
    count: parseInt(document.getElementById("count-select").value, 10) || 6,
  };

  if (state.activeRecJobId) {
    const prevId = state.activeRecJobId;
    api(`/api/recommendations/jobs/${encodeURIComponent(prevId)}/cancel`, {
      method: "POST",
    }).catch(() => {});
  }
  stopRecJobPolling({ clearStored: true, resetButton: false });
  _recCardsRenderedForJob = null;
  _recBatchCount = 1;
  state.lastRecPayload = { ...payload, exclude_titles: [] };
  state.doomScrollActive = false;
  state.doomScrollExhausted = false;
  state.doomScrollAutoBatches = 0;
  updateLoadMoreUi({ loading: false });

  btn.disabled = true;
  document.getElementById("rec-loading-text").textContent = "Starting search…";
  loading.classList.remove("hidden");
  if (enrichBar) enrichBar.classList.add("hidden");
  warnEl.classList.add("hidden");
  resultsEl.innerHTML = "";

  try {
    const job = await apiRetryGatewayBlip("/api/recommendations/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    watchRecommendationJob(job.id, Date.now(), job, { mode: "replace" });
  } catch (err) {
    btn.disabled = false;
    loading.classList.add("hidden");
    showToast(err.message, true);
  }
}

async function runTbrPick(mode = "mood") {
  const loading = document.getElementById("rec-loading");
  const enrichBar = document.getElementById("rec-enrich-status");
  const resultsEl = document.getElementById("rec-results");
  const warnEl = document.getElementById("rec-warning");

  stopRecJobPolling({ clearStored: false, resetButton: true });
  _recCardsRenderedForJob = null;
  state.doomScrollActive = false;
  state.doomScrollExhausted = false;
  updateLoadMoreUi({ loading: false });
  if (enrichBar) enrichBar.classList.add("hidden");

  switchTab("discover");
  setDiscoverMode("mood");
  document.getElementById("rec-loading-text").textContent =
    mode === "random"
      ? "Spinning your To Be Read shelf..."
      : "Matching your To Be Read shelf against tonight's vibe...";
  loading.classList.remove("hidden");
  warnEl.classList.add("hidden");
  resultsEl.innerHTML = "";

  try {
    const data = await apiRetryGatewayBlip("/api/tbr/pick", {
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

// ---------- Direct Book Search (Find a Book -> Search a Book) ----------

let _directSearchToken = 0;
let _directSearchBooks = [];

function setDiscoverMode(mode, { focusInput = false } = {}) {
  const isSearch = mode === "search";
  const moodBtn = document.getElementById("discover-mode-mood-btn");
  const searchBtn = document.getElementById("discover-mode-search-btn");
  const moodPanel = document.getElementById("discover-mood-panel");
  const searchPanel = document.getElementById("discover-book-search-panel");
  const moodResults = document.getElementById("discover-mood-results-wrap");
  const searchResults = document.getElementById("discover-search-results-wrap");

  if (moodBtn) {
    moodBtn.classList.toggle("active", !isSearch);
    moodBtn.setAttribute("aria-selected", String(!isSearch));
  }
  if (searchBtn) {
    searchBtn.classList.toggle("active", isSearch);
    searchBtn.setAttribute("aria-selected", String(isSearch));
  }
  syncSlidingIndicator(
    document.querySelector(".discover-mode-switch"),
    ".discover-mode-btn.active",
    { mode: "pill" }
  );
  if (moodPanel) moodPanel.classList.toggle("hidden", isSearch);
  if (moodResults) moodResults.classList.toggle("hidden", isSearch);
  if (searchPanel) searchPanel.classList.toggle("hidden", !isSearch);
  if (searchResults) searchResults.classList.toggle("hidden", !isSearch);
  if (!isSearch) {
    requestAnimationFrame(() =>
      syncSlidingIndicator(document.getElementById("trope-tabs"), ".trope-tab.active", {
        mode: "underline",
      })
    );
  }

  if (isSearch && focusInput) {
    const input = document.getElementById("direct-book-search-input");
    if (input) setTimeout(() => input.focus(), 20);
  }
}

function formatLibraryShelfBadge(shelf) {
  if (shelf === "to-read") return `<span class="verified-tag">§ On Your TBR</span>`;
  if (shelf === "currently-reading") return `<span class="verified-tag">📖 Reading</span>`;
  if (shelf === "read") return `<span class="verified-tag">✓ Already Read</span>`;
  if (shelf === "dnf") return `<span class="verified-tag">DNF</span>`;
  return "";
}

function renderDirectSearchCardHtml(book, idx) {
  const cover = book.cover_url
    ? `<img src="${escapeHtml(book.cover_url)}" alt="${escapeHtml(book.title)}" loading="lazy" />`
    : `<span>${escapeHtml(book.title)}</span>`;

  const submeta = [
    formatLibraryShelfBadge(book.library_shelf),
    book.has_epub ? `<span class="verified-tag">↓ EPUB Saved</span>` : "",
    book.published_year ? `${book.published_year}` : "",
    book.page_count ? `${book.page_count} pp` : "",
  ]
    .filter(Boolean)
    .join(" · ");

  const genres = (book.genres || [])
    .slice(0, 4)
    .map((g) => `<span class="mini-pill">${escapeHtml(g)}</span>`)
    .join("");

  const descText = (book.description || "").trim();
  const isLongDesc = descText.length > 190;
  const blurbHtml = descText
    ? `
      <div class="rec-blurb-wrap">
        <div class="blurb-label">Blurb</div>
        <p class="rec-desc ${isLongDesc ? "clamped" : ""}" id="search-blurb-${idx}">${escapeHtml(descText)}</p>
        ${
          isLongDesc
            ? `<button type="button" class="link-btn blurb-toggle-btn" data-target="search-blurb-${idx}">Read full blurb ▾</button>`
            : ""
        }
      </div>
    `
    : "";

  const sourcesHtml = buildRecSourcesHtml(book);
  const onTbr = book.library_shelf === "to-read";
  const isReading = book.library_shelf === "currently-reading";
  const isRead = book.library_shelf === "read";

  return `
    <article class="rec-card ${book.enriching ? "is-enriching" : ""}" data-search-idx="${idx}">
      <div class="rec-top">
        <div class="cover-wrap">${cover}</div>
        <div class="rec-meta">
          <h3>${escapeHtml(book.title)}</h3>
          <div class="rec-author">${escapeHtml(book.author || "Unknown author")}</div>
          <div class="rec-submeta">${submeta}</div>
          ${genres ? `<div class="pill-list" style="margin-top: 0.5rem;">${genres}</div>` : ""}
        </div>
      </div>
      <div class="rec-blurb-slot">${blurbHtml}</div>
      <div class="rec-sources-slot" data-wired="${book.enriching ? "0" : "1"}">${sourcesHtml}</div>
      <div class="shelf-actions">
        <button type="button" class="btn btn-primary btn-sm search-save-shelf-btn" data-idx="${idx}" data-shelf="to-read" ${onTbr ? "disabled" : ""}>
          ${onTbr ? "✓ On TBR" : "+ Save to TBR"}
        </button>
        <button type="button" class="btn btn-secondary btn-sm search-save-shelf-btn" data-idx="${idx}" data-shelf="currently-reading" ${isReading ? "disabled" : ""}>
          ${isReading ? "✓ Reading" : "Start Reading"}
        </button>
        <button type="button" class="btn btn-ghost btn-sm search-save-shelf-btn" data-idx="${idx}" data-shelf="read" ${isRead ? "disabled" : ""}>
          ${isRead ? "✓ Read" : "Already Read"}
        </button>
      </div>
    </article>
  `;
}

function wireDirectSearchCard(card) {
  wireBlurbToggle(card);
  const idx = Number(card.dataset.searchIdx);
  const book = _directSearchBooks[idx];
  if (book && !book.enriching) {
    wireEpubGrab(card, book);
  }
  card.querySelectorAll(".search-save-shelf-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const latestBook = _directSearchBooks[Number(btn.dataset.idx)];
      if (!latestBook) return;
      const shelf = btn.dataset.shelf;
      try {
        await api("/api/books", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: latestBook.title,
            author: latestBook.author,
            isbn: latestBook.isbn,
            shelf,
            cover_url: latestBook.cover_url,
            description: latestBook.description,
            published_year: latestBook.published_year,
            page_count: latestBook.page_count,
            genres: latestBook.genres,
            source_origin: "search",
          }),
        });
        latestBook.library_shelf = shelf;
        const label =
          shelf === "currently-reading"
            ? "Moved to Currently Reading — happy reading!"
            : shelf === "to-read"
            ? "Saved to To Be Read!"
            : "Marked as Read!";
        showToast(label);
        card.querySelectorAll(".search-save-shelf-btn").forEach((b) => {
          const s = b.dataset.shelf;
          b.disabled = s === shelf;
          if (s === "to-read") b.textContent = s === shelf ? "✓ On TBR" : "+ Save to TBR";
          else if (s === "currently-reading") b.textContent = s === shelf ? "✓ Reading" : "Start Reading";
          else if (s === "read") b.textContent = s === shelf ? "✓ Read" : "Already Read";
        });
        const submetaEl = card.querySelector(".rec-submeta");
        if (submetaEl) {
          submetaEl.innerHTML = [
            formatLibraryShelfBadge(latestBook.library_shelf),
            latestBook.has_epub ? `<span class="verified-tag">↓ EPUB Saved</span>` : "",
            latestBook.published_year ? `${latestBook.published_year}` : "",
            latestBook.page_count ? `${latestBook.page_count} pp` : "",
          ]
            .filter(Boolean)
            .join(" · ");
        }
        refreshHeaderStats();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });
}

async function runDirectBookSearch(event) {
  if (event) event.preventDefault();
  const input = document.getElementById("direct-book-search-input");
  const btn = document.getElementById("direct-book-search-btn");
  const loading = document.getElementById("book-search-loading");
  const statusEl = document.getElementById("book-search-status");
  const statusText = document.getElementById("book-search-status-text");
  const resultsEl = document.getElementById("book-search-results");
  if (!input || !resultsEl) return;

  const q = input.value.trim();
  if (!q) {
    input.focus();
    return;
  }

  const token = ++_directSearchToken;
  if (btn) btn.disabled = true;
  if (loading) loading.classList.remove("hidden");
  if (statusEl) statusEl.classList.add("hidden");
  resultsEl.innerHTML = "";
  _directSearchBooks = [];

  try {
    const hits = await api(`/api/catalog/search?q=${encodeURIComponent(q)}&limit=10`);
    if (token !== _directSearchToken) return;

    if (!hits || !hits.length) {
      resultsEl.innerHTML = `<div class="card"><p class="muted">No books found for <strong>${escapeHtml(q)}</strong>. Try checking the spelling or searching by author name.</p></div>`;
      return;
    }

    _directSearchBooks = hits.map((h) => ({
      ...h,
      sources: [],
      enriching: true,
    }));

    resultsEl.innerHTML = _directSearchBooks
      .map((book, idx) => renderDirectSearchCardHtml(book, idx))
      .join("");
    resultsEl.querySelectorAll(".rec-card").forEach((card) => wireDirectSearchCard(card));

    if (loading) loading.classList.add("hidden");
    if (btn) btn.disabled = false;

    // Progressively look up download/link sources (concurrency = 3)
    const total = _directSearchBooks.length;
    let done = 0;
    if (statusEl && statusText) {
      statusText.textContent = `Checking download sources (0/${total})…`;
      statusEl.classList.remove("hidden");
    }

    let cursor = 0;
    const workers = Array.from({ length: Math.min(3, total) }, async () => {
      while (cursor < total) {
        const idx = cursor++;
        if (token !== _directSearchToken) return;
        const book = _directSearchBooks[idx];
        const params = new URLSearchParams();
        if (book.title) params.set("title", book.title);
        if (book.author) params.set("author", book.author);
        if (book.isbn) params.set("isbn", book.isbn);
        let sources = [];
        try {
          sources = await api(`/api/sources/lookup?${params.toString()}`);
        } catch {
          sources = [];
        }
        if (token !== _directSearchToken) return;

        book.sources = Array.isArray(sources) ? sources : [];
        book.enriching = false;
        const card = resultsEl.querySelector(`.rec-card[data-search-idx="${idx}"]`);
        if (card) {
          card.classList.remove("is-enriching");
          const sourcesSlot = card.querySelector(".rec-sources-slot");
          if (sourcesSlot) {
            sourcesSlot.innerHTML = buildRecSourcesHtml(book);
            sourcesSlot.dataset.wired = "1";
            wireEpubGrab(card, book);
          }
        }
        done += 1;
        if (statusText && token === _directSearchToken) {
          statusText.textContent = `Checking download sources (${done}/${total})…`;
        }
      }
    });

    await Promise.all(workers);
    if (token === _directSearchToken && statusEl) {
      statusEl.classList.add("hidden");
    }
  } catch (err) {
    if (token === _directSearchToken) {
      resultsEl.innerHTML = `<div class="card"><p class="muted">${escapeHtml(err.message || "Search failed.")}</p></div>`;
    }
  } finally {
    if (token === _directSearchToken) {
      if (loading) loading.classList.add("hidden");
      if (btn) btn.disabled = false;
    }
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

async function fetchGrabbedEpub(book, excludedKeys = [], context = {}) {
  const q = new URLSearchParams();
  if (book.title) q.set("title", book.title);
  if (book.author) q.set("author", book.author);
  if (book.isbn) q.set("isbn", book.isbn);
  const knownBookId = book.book_id ?? book.id;
  if (knownBookId !== undefined && knownBookId !== null && knownBookId !== "") {
    q.set("book_id", String(knownBookId));
  }
  const seriesName = context.seriesName || book.series_name || "";
  if (seriesName) q.set("series_name", seriesName);
  const seriesPosition = book.position ?? book.series_position;
  if (seriesPosition !== undefined && seriesPosition !== null && seriesPosition !== "") {
    q.set("series_position", String(seriesPosition));
  }
  const seriesId = context.seriesId ?? book.series_id;
  if (seriesId !== undefined && seriesId !== null && seriesId !== "") {
    q.set("series_id", String(seriesId));
  }
  if (book.cover_url) q.set("cover_url", book.cover_url);
  if (book.published_year) q.set("published_year", String(book.published_year));
  if (book.page_count) q.set("page_count", String(book.page_count));
  q.set("save", "1");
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
    saved: res.headers.get("x-foir-saved") === "1",
    savedBookId: res.headers.get("x-foir-book-id") || "",
    savedFilename: decoded("x-foir-library-filename"),
    saveError: decoded("x-foir-save-error"),
  };
}

function wireEpubGrab(root, book, context = {}) {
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
    const prefix = g.saved ? "✓ Saved to your library:" : "✓ Grabbed:";
    markEl.innerHTML = `${prefix} <strong>${escapeHtml(heading)}</strong> <span class="muted">(${escapeHtml(
      bits.join(" · ")
    )}${g.saved && g.savedFilename ? ` · ${escapeHtml(g.savedFilename)}` : ""})</span>`;
    downloadBtn.href = state.objectUrl;
    downloadBtn.download = g.filename;
    downloadBtn.classList.remove("epub-download-fallback");
    panel.classList.remove("hidden");
    markEl.classList.remove("hidden");
    actionsEl.classList.remove("hidden");
    sendBtn.textContent = "Send to Kindle →";
    grabBtn.classList.add("hidden");
    if (!g.saved && g.saveError) {
      showError(
        `Grabbed, but couldn't save it to your library: ${escapeHtml(g.saveError)}. ` +
          "You can still download or send it."
      );
    }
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
      const grabbed = await fetchGrabbedEpub(book, excludeList, context);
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

function buildRecSubmetaHtml(book, opts = {}) {
  return [
    opts.isTbrPick ? `<span class="verified-tag">§ On Your TBR</span>` : "",
    book.published_year ? `${book.published_year}` : "",
    book.page_count ? `${book.page_count} pp` : "",
    book.verified && !opts.isTbrPick
      ? `<span class="verified-tag">✓ Published</span>`
      : book.enriching && !opts.isTbrPick
      ? `<span>Verifying…</span>`
      : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

function buildRecSourcesHtml(book) {
  if (book.enriching) {
    return `<div class="rec-sources-pending">Checking catalog &amp; download sources…</div>`;
  }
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
  if (epubSources.length) {
    return `<div class="epub-grab">
        <div class="source-actions">
          <button type="button" class="btn btn-accent btn-sm grab-epub-btn">↓ Grab Book</button>
          ${links}
        </div>
        ${epubGrabPanelHtml()}
      </div>`;
  }
  return links ? `<div class="source-actions">${links}</div>` : "";
}

function buildRecBlurbHtml(book, idx) {
  const descText = (book.description || "").trim();
  if (!descText) return "";
  const isLongDesc = descText.length > 190;
  return `
    <div class="rec-blurb-wrap">
      <div class="blurb-label">Blurb</div>
      <p class="rec-desc ${isLongDesc ? "clamped" : ""}" id="rec-blurb-${idx}">${escapeHtml(descText)}</p>
      ${
        isLongDesc
          ? `<button type="button" class="link-btn blurb-toggle-btn" data-target="rec-blurb-${idx}">Read full blurb ▾</button>`
          : ""
      }
    </div>
  `;
}

function wireBlurbToggle(card) {
  card.querySelectorAll(".blurb-toggle-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = document.getElementById(btn.dataset.target);
      if (!target) return;
      const expanded = !target.classList.toggle("clamped");
      card.dataset.blurbToggled = "1";
      btn.textContent = expanded ? "Show less ▴" : "Read full blurb ▾";
    });
  });
}

function renderRecCardHtml(book, idx, opts = {}) {
  const cover = book.cover_url
    ? `<img src="${escapeHtml(book.cover_url)}" alt="${escapeHtml(book.title)}" loading="lazy" />`
    : `<span>${escapeHtml(book.title)}</span>`;

  const submeta = buildRecSubmetaHtml(book, opts);

  const tropes = (book.matched_tropes || [])
    .map((t) => `<span class="mini-pill">${escapeHtml(t)}</span>`)
    .join("");

  const sourcesHtml = buildRecSourcesHtml(book);
  const blurbHtml = buildRecBlurbHtml(book, idx);

  return `
    <article class="rec-card ${book.enriching ? "is-enriching" : ""}" data-rec-idx="${idx}">
      <div class="rec-top">
        <div class="cover-wrap">${cover}</div>
        <div class="rec-meta">
          <h3>${escapeHtml(book.title)}</h3>
          <div class="rec-author">${escapeHtml(book.author || "Unknown author")}</div>
          <div class="rec-submeta">${submeta}</div>
          <div class="pill-list" style="margin-top: 0.5rem;">${tropes}</div>
        </div>
      </div>
      <div class="rec-blurb-slot">${blurbHtml}</div>
      ${book.reason ? `<div class="rec-reason">${escapeHtml(book.reason)}</div>` : ""}
      <div class="rec-sources-slot" data-wired="${book.enriching ? "0" : "1"}">${sourcesHtml}</div>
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
}

function wireRecCard(card) {
  wireBlurbToggle(card);
  const idx = Number(card.dataset.recIdx);
  const book = state.activeRecBooks[idx];
  if (book && !book.enriching) {
    wireEpubGrab(card, book);
  }
  card.querySelectorAll(".save-shelf-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const latestBook = state.activeRecBooks[Number(btn.dataset.idx)];
      if (!latestBook) return;
      const shelf = btn.dataset.shelf;
      try {
        await api("/api/books", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: latestBook.title,
            author: latestBook.author,
            isbn: latestBook.isbn,
            shelf,
            cover_url: latestBook.cover_url,
            description: latestBook.description,
            published_year: latestBook.published_year,
            page_count: latestBook.page_count,
            genres: latestBook.genres,
            tropes: latestBook.matched_tropes,
            source_origin: "recommendation",
          }),
        });
        api("/api/recommendations/feedback", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            recommendation_id: state.lastRecommendationId,
            title: latestBook.title,
            author: latestBook.author,
            action: shelf,
            book: latestBook,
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
}

function patchRecommendationCards(updatedRecs, indexMap = null) {
  const resultsEl = document.getElementById("rec-results");
  if (!resultsEl) return;
  const opts = state.activeRecOpts || {};

  updatedRecs.forEach((nextBook, batchIdx) => {
    const globalIdx = indexMap ? indexMap[batchIdx] : batchIdx;
    if (globalIdx === undefined || globalIdx === null) return;

    const prevBook = state.activeRecBooks[globalIdx];
    state.activeRecBooks[globalIdx] = { ...nextBook };

    const card = resultsEl.querySelector(`.rec-card[data-rec-idx="${globalIdx}"]`);
    if (!card) return;

    card.classList.toggle("is-enriching", Boolean(nextBook.enriching));

    // Update cover only when a new cover URL arrives
    if (nextBook.cover_url && (!prevBook || prevBook.cover_url !== nextBook.cover_url)) {
      const coverWrap = card.querySelector(".cover-wrap");
      if (coverWrap) {
        coverWrap.innerHTML = `<img src="${escapeHtml(nextBook.cover_url)}" alt="${escapeHtml(nextBook.title)}" loading="lazy" />`;
      }
    }

    // Update year / page count / Verified badge
    const submetaEl = card.querySelector(".rec-submeta");
    if (submetaEl) {
      submetaEl.innerHTML = buildRecSubmetaHtml(nextBook, opts);
    }

    // Update blurb if enriched description arrived and user hasn't toggled it
    const nextDesc = (nextBook.description || "").trim();
    const prevDesc = ((prevBook && prevBook.description) || "").trim();
    if (nextDesc && nextDesc !== prevDesc && card.dataset.blurbToggled !== "1") {
      const blurbSlot = card.querySelector(".rec-blurb-slot");
      if (blurbSlot) {
        blurbSlot.innerHTML = buildRecBlurbHtml(nextBook, globalIdx);
        wireBlurbToggle(card);
      }
    }

    // Populate and wire download/link sources once this book finishes enriching
    if (!nextBook.enriching) {
      const sourcesSlot = card.querySelector(".rec-sources-slot");
      if (sourcesSlot && sourcesSlot.dataset.wired !== "1") {
        sourcesSlot.innerHTML = buildRecSourcesHtml(nextBook);
        sourcesSlot.dataset.wired = "1";
        wireEpubGrab(card, state.activeRecBooks[globalIdx]);
      }
    }
  });
}

function appendRecommendationCards(newRecs, opts = {}) {
  const resultsEl = document.getElementById("rec-results");
  const indexMap = {};
  if (!resultsEl || !Array.isArray(newRecs) || !newRecs.length) return indexMap;

  const existingTitles = new Set(
    state.activeRecBooks.map((b) => normTitleKey(b && b.title)).filter(Boolean)
  );
  const toAppend = [];
  newRecs.forEach((book, batchIdx) => {
    const key = normTitleKey(book && book.title);
    if (!key || existingTitles.has(key)) return;
    existingTitles.add(key);
    const globalIdx = state.activeRecBooks.length;
    state.activeRecBooks.push({ ...book });
    indexMap[batchIdx] = globalIdx;
    toAppend.push({ book, globalIdx });
  });

  if (!toAppend.length) return indexMap;

  _recBatchCount += 1;
  const mergedOpts = { ...(state.activeRecOpts || {}), ...(opts || {}) };
  const dividerHtml = `<div class="rec-batch-divider"><span>Page ${toRoman(_recBatchCount)} · More picks</span></div>`;
  const cardsHtml = toAppend
    .map(({ book, globalIdx }) => renderRecCardHtml(book, globalIdx, mergedOpts))
    .join("");

  resultsEl.insertAdjacentHTML("beforeend", dividerHtml + cardsHtml);
  toAppend.forEach(({ globalIdx }) => {
    const card = resultsEl.querySelector(`.rec-card[data-rec-idx="${globalIdx}"]`);
    if (card) wireRecCard(card);
  });

  return indexMap;
}

function renderRecommendationCards(recs, opts = {}) {
  const resultsEl = document.getElementById("rec-results");
  releaseGrabObjectUrls();
  state.activeRecBooks = (recs || []).map((b) => ({ ...b }));
  state.activeRecOpts = opts || {};

  if (!recs.length) {
    resultsEl.innerHTML = `<div class="card"><p class="muted">No matches found — try tweaking your tropes or saving a few books to your shelves first!</p></div>`;
    return;
  }

  resultsEl.innerHTML = recs
    .map((book, idx) => renderRecCardHtml(book, idx, opts))
    .join("");

  resultsEl.querySelectorAll(".rec-card").forEach((card) => wireRecCard(card));
}

// ---------- Shelves, Series Grouping & Library Enrichment ----------

function formatSeriesPos(pos) {
  if (pos === null || pos === undefined || pos === "") return "";
  const n = Number(pos);
  if (Number.isNaN(n)) return "";
  return Number.isInteger(n) ? `#${n}` : `#${n}`;
}

function formatSpiceBadge(spice) {
  if (spice === null || spice === undefined) return "";
  if (spice === 0) return `<span class="bespoke-pill bespoke-pill-spice" title="Spice: Closed door">Closed door</span>`;
  return `<span class="bespoke-pill bespoke-pill-spice" title="Spice: ${spice}/5">${"🌶️".repeat(spice)}</span>`;
}

function formatTearsBadge(tears) {
  if (tears === null || tears === undefined || tears === 0) return "";
  return `<span class="bespoke-pill" title="Emotional damage: ${tears}/5">${"💧".repeat(tears)}</span>`;
}

const FORMAT_LABELS = {
  kindle: "Kindle",
  physical: "Physical",
  audiobook: "Audio",
  library: "Library",
};

function renderShelfBookCard(b) {
  const ratingVal = b.rating !== null && b.rating !== undefined ? Number(b.rating) : 0;
  const stars = [1, 2, 3, 4, 5]
    .map((n) => {
      let cls = "";
      if (ratingVal >= n) cls = "filled";
      else if (ratingVal >= n - 0.5) cls = "half";
      return `<button type="button" class="star-btn ${cls}" data-book-id="${b.id}" data-rating="${n}" title="Rate ${n} stars (tap again for half-star)">★</button>`;
    })
    .join("");
  const ratingNumBadge = ratingVal > 0 && !Number.isInteger(ratingVal)
    ? `<span class="rating-num-badge">${ratingVal}</span>`
    : "";

  const thumb = b.cover_url
    ? `<div class="shelf-thumb shelf-thumb-clickable" data-open-detail="${b.id}" title="Open ratings &amp; notes"><img src="${escapeHtml(b.cover_url)}" alt="${escapeHtml(b.title)}" loading="lazy" /></div>`
    : `<div class="shelf-thumb shelf-thumb-clickable" data-open-detail="${b.id}" title="Open ratings &amp; notes"><span>${escapeHtml(b.title)}</span></div>`;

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

  const hasNotesOrBespoke = Boolean(
    b.notes ||
    b.spice_rating !== null && b.spice_rating !== undefined ||
    b.tears_rating !== null && b.tears_rating !== undefined ||
    b.would_reread ||
    (b.custom_tags && b.custom_tags.length)
  );
  const detailBadge = `<button type="button" class="series-badge ${
    hasNotesOrBespoke ? "" : "series-badge-empty"
  } open-detail-trigger" data-id="${b.id}" title="Rate (half-stars, chillis, tears) &amp; add personal notes">✎ ${
    hasNotesOrBespoke ? "Review &amp; Notes" : "Rate &amp; Notes"
  }</button>`;

  const epubBadge = b.has_epub
    ? `<a class="series-badge epub-badge" href="/api/books/${b.id}/epub" download title="Download saved EPUB${b.epub_filename ? `: ${escapeHtml(b.epub_filename)}` : ""}">✓ EPUB</a>`
    : "";
  const wordsBadge = b.has_epub
    ? `<button type="button" class="series-badge open-words-trigger" data-id="${b.id}" title="View most mentioned words in this EPUB">✦ Words</button>`
    : "";
  const epubRemove =
    b.has_epub && state.currentShelf === "downloaded"
      ? `<button type="button" class="series-badge series-badge-empty epub-remove-btn" data-id="${b.id}" title="Remove the saved EPUB file (keeps the book on its shelf)">× File</button>`
      : "";

  const bespokeBits = [
    formatSpiceBadge(b.spice_rating),
    formatTearsBadge(b.tears_rating),
    b.would_reread ? `<span class="bespoke-pill" title="Would re-read">♥ Re-read</span>` : "",
    b.reread_count > 0 ? `<span class="bespoke-pill" title="Re-read count">↻ Read ${b.reread_count + 1}×</span>` : "",
    b.book_format && FORMAT_LABELS[b.book_format]
      ? `<span class="bespoke-pill">${escapeHtml(FORMAT_LABELS[b.book_format])}</span>`
      : "",
    b.shelf === "dnf" && b.dnf_type
      ? `<span class="bespoke-pill bespoke-pill-dnf">${b.dnf_type === "soft" ? "Soft DNF" : "Hard DNF"}${
          b.dnf_reason ? `: ${escapeHtml(b.dnf_reason)}` : ""
        }</span>`
      : b.shelf === "dnf" && b.dnf_reason
      ? `<span class="bespoke-pill bespoke-pill-dnf">DNF: ${escapeHtml(b.dnf_reason)}</span>`
      : "",
    b.shelf === "currently-reading" && b.progress_pct > 0
      ? `<span class="bespoke-pill">${b.progress_pct}% read</span>`
      : "",
  ].filter(Boolean);

  const customTagPills =
    b.custom_tags && b.custom_tags.length
      ? b.custom_tags
          .map((t) => `<span class="bespoke-pill">#${escapeHtml(t)}</span>`)
          .join("")
      : "";

  return `
    <div class="shelf-card" data-book-id="${b.id}">
      <div class="shelf-card-main">
        ${thumb}
        <div class="shelf-card-info">
          <div class="shelf-card-head">
            <div>
              <h3 class="shelf-title-clickable" data-open-detail="${b.id}" style="font-size: 1.12rem; line-height: 1.25;">${escapeHtml(b.title)}</h3>
              <div class="rec-author">${escapeHtml(b.author || "Unknown author")}</div>
              <div class="shelf-card-badges">${detailBadge}${seriesBadge}${coverBadge}${epubBadge}${wordsBadge}${epubRemove}</div>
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
            <div class="stars">${stars}${ratingNumBadge}</div>
            <select class="shelf-select" data-id="${b.id}">
              <option value="to-read" ${b.shelf === "to-read" ? "selected" : ""}>To Be Read</option>
              <option value="currently-reading" ${b.shelf === "currently-reading" ? "selected" : ""}>Reading</option>
              <option value="read" ${b.shelf === "read" ? "selected" : ""}>Read</option>
              <option value="dnf" ${b.shelf === "dnf" ? "selected" : ""}>DNF</option>
              <option value="dismissed" ${b.shelf === "dismissed" ? "selected" : ""}>Dismissed</option>
            </select>
          </div>
          ${
            bespokeBits.length || customTagPills
              ? `<div class="shelf-bespoke-row">${bespokeBits.join("")}${customTagPills}</div>`
              : ""
          }
          ${
            b.notes
              ? `<div class="shelf-note-preview" data-open-detail="${b.id}" title="Click to read or edit notes">“${escapeHtml(b.notes)}”</div>`
              : ""
          }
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
          <button type="button" class="btn btn-accent btn-sm grab-epub-btn">${b.has_epub ? "↻ Replace EPUB" : "↓ Grab Book"}</button>
        </div>
        ${epubGrabPanelHtml()}
      </div>
    </div>
  `;
}

function wireShelfBookCards(container, booksById) {
  container.querySelectorAll("[data-open-detail], .open-detail-trigger").forEach((el) => {
    el.addEventListener("click", () => {
      const id = Number(el.dataset.openDetail || el.dataset.id);
      const book = booksById.get(id);
      if (book) openBookDetailModal(book);
    });
  });

  container.querySelectorAll(".open-words-trigger").forEach((el) => {
    el.addEventListener("click", () => {
      const id = Number(el.dataset.id);
      const book = booksById.get(id);
      if (book) openBookDetailModal(book, { focusWords: true });
    });
  });

  container.querySelectorAll(".star-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.bookId);
      const clicked = Number(btn.dataset.rating);
      const existing = booksById.get(id);
      // Tapping the same full star toggles down to half-star (e.g. 5 -> 4.5)
      const nextRating = existing && existing.rating === clicked ? clicked - 0.5 : clicked;
      await api(`/api/books/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rating: nextRating }),
      });
      loadShelves();
    });
  });

  container.querySelectorAll(".shelf-select").forEach((sel) => {
    sel.addEventListener("change", async () => {
      const id = Number(sel.dataset.id);
      const newShelf = sel.value;
      const patch = { shelf: newShelf };
      if (newShelf === "read") {
        const existing = booksById.get(id);
        if (existing && !existing.date_read) {
          patch.date_read = new Date().toISOString().slice(0, 10);
        }
        patch.progress_pct = 100;
      }
      const updated = await api(`/api/books/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      showToast("Shelf updated.");
      refreshHeaderStats();
      loadShelves();
      if (newShelf === "read" || newShelf === "dnf") {
        openBookDetailModal(updated, { justFinished: newShelf === "read" });
      }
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

  container.querySelectorAll(".epub-remove-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!window.confirm("Remove the saved EPUB file? The book stays on your shelf.")) return;
      try {
        await api(`/api/books/${btn.dataset.id}/epub`, { method: "DELETE" });
        showToast("Saved EPUB removed.");
        loadShelves();
      } catch (err) {
        showToast(err.message, true);
      }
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
  const params = new URLSearchParams({
    shelf: state.currentShelf,
    sort: state.currentSort || "recent",
  });
  if (search) params.set("search", search);
  if (state.currentFormat) params.set("book_format", state.currentFormat);
  if (state.currentTag) params.set("tag", state.currentTag);

  try {
    const [books, seriesOverview, crBooks, customTags] = await Promise.all([
      api(`/api/books?${params.toString()}`),
      api(`/api/series?shelf=${encodeURIComponent(state.currentShelf)}`).catch(() => []),
      api("/api/books?shelf=currently-reading&sort=recent").catch(() => []),
      api("/api/books/tags").catch(() => []),
    ]);
    state.books = books;
    state.seriesOverview = Array.isArray(seriesOverview) ? seriesOverview : [];
    state.currentlyReadingBooks = Array.isArray(crBooks) ? crBooks : [];
    state.customTags = Array.isArray(customTags) ? customTags : [];
    renderCurrentlyReadingStrip();
    renderShelfTagFilters();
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
      wireEpubGrab(nextStrip, nextBook, { seriesName, seriesId });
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
          wireEpubGrab(card, mBook, { seriesName, seriesId });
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

  const renderEpubImportBanner = (res, label) => {
    banner.className = "banner banner-success";
    const notes = res.notes && res.notes.length
      ? `<br/><span class="small">${escapeHtml(res.notes.join(" "))}</span>`
      : "";
    banner.innerHTML = `<strong>${escapeHtml(label)}:</strong> ${res.imported} new ${
      res.imported === 1 ? "book" : "books"
    } added, ${res.linked || 0} linked to existing ${
      (res.linked || 0) === 1 ? "book" : "books"
    }, ${res.skipped} skipped${notes}`;
    banner.classList.remove("hidden");
  };

  const epubLibraryForm = document.getElementById("epub-library-import-form");
  if (epubLibraryForm) {
    epubLibraryForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fileInput = epubLibraryForm.querySelector('input[type="file"]');
      if (!fileInput.files.length) return;
      const fd = new FormData();
      Array.from(fileInput.files).forEach((file) => fd.append("files", file));
      fd.append("shelf", document.getElementById("epub-import-shelf").value);
      const btn = epubLibraryForm.querySelector('button[type="submit"]');
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = `Importing ${fileInput.files.length} EPUB${fileInput.files.length === 1 ? "" : "s"}…`;
      try {
        const res = await api("/api/import/epubs", { method: "POST", body: fd });
        renderEpubImportBanner(res, "EPUB import complete");
        fileInput.value = "";
        refreshHeaderStats();
        loadProfile();
        if (state.activeTab === "shelves") loadShelves();
      } catch (err) {
        banner.className = "banner banner-error";
        banner.textContent = err.message;
        banner.classList.remove("hidden");
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  }

  const scanEpubsBtn = document.getElementById("scan-epubs-btn");
  if (scanEpubsBtn) {
    scanEpubsBtn.addEventListener("click", async () => {
      const shelf = document.getElementById("epub-import-shelf").value;
      const orig = scanEpubsBtn.textContent;
      scanEpubsBtn.disabled = true;
      scanEpubsBtn.textContent = "Scanning books folder…";
      try {
        const res = await api(
          `/api/import/epubs/scan?shelf=${encodeURIComponent(shelf)}`,
          { method: "POST" }
        );
        renderEpubImportBanner(res, "Books folder scanned");
        refreshHeaderStats();
        loadProfile();
        if (state.activeTab === "shelves") loadShelves();
      } catch (err) {
        banner.className = "banner banner-error";
        banner.textContent = err.message;
        banner.classList.remove("hidden");
      } finally {
        scanEpubsBtn.disabled = false;
        scanEpubsBtn.textContent = orig;
      }
    });
  }

  document.querySelectorAll(".upload-form").forEach((form) => {
    if (form.id === "epub-upload-kindle-form" || form.id === "epub-library-import-form") return;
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

  const spiceMetric =
    yir.avg_spice !== null && yir.avg_spice !== undefined
      ? `<div class="yir-metric"><div class="yir-metric-val">${yir.avg_spice} 🌶️</div><div class="yir-metric-lbl">Avg Spice</div></div>`
      : "";

  document.getElementById("yir-metrics").innerHTML = `
    <div class="yir-metric"><div class="yir-metric-val">${yir.books_read}</div><div class="yir-metric-lbl">Books in ${yir.year}</div></div>
    <div class="yir-metric"><div class="yir-metric-val">${(yir.pages_read || 0).toLocaleString()}</div><div class="yir-metric-lbl">Pages Logged</div></div>
    <div class="yir-metric"><div class="yir-metric-val">${yir.avg_rating ?? "—"}</div><div class="yir-metric-lbl">Avg Rating</div></div>
    ${spiceMetric}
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
  const deviceBtn = document.getElementById("pref-theme-device");
  if (lightBtn) {
    lightBtn.addEventListener("click", () => applyTheme("light"));
  }
  if (darkBtn) {
    darkBtn.addEventListener("click", () => applyTheme("dark"));
  }
  if (deviceBtn) {
    deviceBtn.addEventListener("click", () => applyTheme("device"));
  }
  syncThemeUi();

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
  initBookDetailModal();
  initReleaseRadar();
  initShelfSortAndFilters();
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
    state.selectedAvoidTropes.clear();
    renderTropeGroups();
    renderSelectedTropesBar();
  });
  document.getElementById("clear-warnings-btn").addEventListener("click", () => {
    state.selectedWarnings.clear();
    renderWarningChips();
  });
  initMoodSwipe();
  document.getElementById("recommend-btn").addEventListener("click", runRecommendations);
  const discoverMoodModeBtn = document.getElementById("discover-mode-mood-btn");
  const discoverSearchModeBtn = document.getElementById("discover-mode-search-btn");
  if (discoverMoodModeBtn) {
    discoverMoodModeBtn.addEventListener("click", () => setDiscoverMode("mood"));
  }
  if (discoverSearchModeBtn) {
    discoverSearchModeBtn.addEventListener("click", () =>
      setDiscoverMode("search", { focusInput: true })
    );
  }
  const directBookSearchForm = document.getElementById("direct-book-search-form");
  if (directBookSearchForm) {
    directBookSearchForm.addEventListener("submit", runDirectBookSearch);
  }
  let sliderResizeTimer;
  window.addEventListener("resize", () => {
    clearTimeout(sliderResizeTimer);
    sliderResizeTimer = setTimeout(() => syncAllSlidingIndicators({ instant: true }), 80);
  });
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(() => syncAllSlidingIndicators({ instant: true }));
  }
  const gotoSwipeBtn = document.getElementById("goto-swipe-btn");
  if (gotoSwipeBtn) gotoSwipeBtn.addEventListener("click", () => switchTab("swipe"));
  const recCancelBtn = document.getElementById("rec-cancel-btn");
  if (recCancelBtn) recCancelBtn.addEventListener("click", cancelActiveRecJob);
  const recLoadMoreBtn = document.getElementById("rec-load-more-btn");
  if (recLoadMoreBtn) recLoadMoreBtn.addEventListener("click", () => loadMoreRecommendations({ auto: false }));
  const recLoadMoreStopBtn = document.getElementById("rec-load-more-stop-btn");
  if (recLoadMoreStopBtn) recLoadMoreStopBtn.addEventListener("click", cancelActiveRecJob);
  initDoomScrollObserver();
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
  if (initialRoute.tab === "swipe") {
    ensureSwipeDeckLoaded();
  }
  if (initialRoute.tab === "shelves") {
    loadShelves();
  }

  loadTropeCounts();
  loadSavedMoods();
  loadRecommendationHistory();
  resumeActiveRecommendationJob();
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
    swipe: "Mood Swipe",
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

// ---------- Mood Swipe (Taste Generator Home Page) ----------

const SWIPE_MIN_VOTES = 3;
const swipeState = {
  queue: [],
  votes: [],
  historyStack: [],
  seenTitles: new Set(),
  pinnedTropes: new Set(),
  vetoedTropes: new Set(),
  savedToTbrTitles: new Set(),
  loadingDeck: false,
  deckPromise: null,
  synthesizing: false,
  synthesizedProfile: null,
  initialized: false,
};

function _swipeCardKey(card) {
  return normTitleKey(card && card.title);
}

function ensureSwipeDeckLoaded() {
  if (swipeState.synthesizedProfile) return;
  if (swipeState.queue.length > 0 || swipeState.loadingDeck) return;
  loadSwipeDeck({ initial: true });
}

async function loadSwipeDeck({ initial = false, prefetch = false } = {}) {
  if (swipeState.loadingDeck && swipeState.deckPromise) {
    return swipeState.deckPromise;
  }
  const loadingEl = document.getElementById("swipe-loading");
  const loadingText = document.getElementById("swipe-loading-text");
  const deckArea = document.getElementById("swipe-deck-area");
  const warnEl = document.getElementById("swipe-warning");

  swipeState.loadingDeck = true;
  if (!prefetch && swipeState.queue.length === 0) {
    if (loadingText) {
      loadingText.textContent =
        swipeState.votes.length > 0
          ? "Adapting the next stack to your mood…"
          : "Pulling a stack of books & quotes to read your mood…";
    }
    if (loadingEl) loadingEl.classList.remove("hidden");
    if (deckArea) deckArea.classList.add("hidden");
  }

  const reqBody = {
    votes: swipeState.votes.map((v) => ({
      title: v.title,
      author: v.author || "",
      decision: v.decision,
      tropes: v.tropes || [],
      vibe: v.vibe || "",
      spice_level: v.spice_level || "",
    })),
    pinned_tropes: Array.from(swipeState.pinnedTropes),
    vetoed_tropes: Array.from(swipeState.vetoedTropes),
    exclude_titles: Array.from(swipeState.seenTitles),
    count: 6,
  };

  const promise = (async () => {
    try {
      const data = await apiRetryGatewayBlip("/api/swipe/deck", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(reqBody),
      });
      if (warnEl) {
        if (data.warning) {
          warnEl.textContent = data.warning;
          warnEl.classList.remove("hidden");
        } else if (initial) {
          warnEl.classList.add("hidden");
        }
      }
      const existingQueued = new Set(swipeState.queue.map(_swipeCardKey));
      const fresh = (data.cards || []).filter((c) => {
        const key = _swipeCardKey(c);
        if (!key || swipeState.seenTitles.has(c.title) || existingQueued.has(key)) return false;
        existingQueued.add(key);
        return true;
      });
      fresh.forEach((c) => {
        if (c.title) swipeState.seenTitles.add(c.title);
      });
      swipeState.queue.push(...fresh);
      if (!swipeState.synthesizedProfile) {
        renderSwipeDeck();
      }
    } catch (err) {
      if (!prefetch) {
        showToast(err.message || "Couldn't load swipe cards.", true);
        if (loadingText) {
          loadingText.textContent = "Couldn't load cards right now — tap Start fresh to try again.";
        }
      }
    } finally {
      swipeState.loadingDeck = false;
      swipeState.deckPromise = null;
    }
  })();

  swipeState.deckPromise = promise;
  return promise;
}

function formatSpiceLabel(spice) {
  const s = String(spice || "").toLowerCase();
  if (!s || s === "any") return "";
  if (s.includes("none") || s.includes("closed")) return "Closed door";
  if (s.includes("mild") || s.includes("fade")) return "Mild spice";
  if (s.includes("high") || s.includes("spicy")) return "High spice";
  if (s.includes("medium") || s.includes("open")) return "Open door";
  return spice;
}

function formatSpiceDots(spice) {
  const s = String(spice || "").toLowerCase();
  if (!s || s === "any") return "";
  if (s.includes("none") || s.includes("closed")) return "○○○○○";
  if (s.includes("mild") || s.includes("fade")) return "●●○○○";
  if (s.includes("high") || s.includes("spicy")) return "●●●●●";
  if (s.includes("medium") || s.includes("open")) return "●●●○○";
  return "";
}

const CLOTH_THEMES = ["dj-cloth-ink", "dj-cloth-euc", "dj-cloth-clay", "dj-cloth-slate"];

function _clothThemeFor(title) {
  let h = 0;
  const s = String(title || "");
  for (let i = 0; i < s.length; i += 1) {
    h = (h * 31 + s.charCodeAt(i)) >>> 0;
  }
  return CLOTH_THEMES[h % CLOTH_THEMES.length];
}

function buildClothJacketHtml(card) {
  const theme = _clothThemeFor(card.title);
  return `
    <div class="dj-cloth ${theme}">
      <span class="dj-cloth-mark" aria-hidden="true">✦</span>
      <span class="dj-cloth-title">${escapeHtml(card.title || "Untitled")}</span>
      <span class="dj-cloth-author">${escapeHtml(card.author || "Unknown")}</span>
    </div>
  `;
}

function buildJacketCoverHtml(card) {
  if (card.cover_url) {
    return `<img src="${escapeHtml(card.cover_url)}" alt="${escapeHtml(card.title)}" data-fallback-cloth="1" />`;
  }
  return buildClothJacketHtml(card);
}

function wireCoverFallbacks(root, card) {
  if (!root || !card) return;
  root.querySelectorAll('img[data-fallback-cloth="1"]').forEach((img) => {
    img.addEventListener("error", () => {
      const parent = img.parentElement;
      if (parent) parent.innerHTML = buildClothJacketHtml(card);
    }, { once: true });
  });
}

function buildSwipeCardHtml(card, { isPeek = false } = {}) {
  const coverInner = buildJacketCoverHtml(card);
  if (isPeek) {
    return `
      <div class="dj-peek" aria-hidden="true">
        <div class="dj-cover-frame dj-peek-cover">${coverInner}</div>
      </div>
    `;
  }

  const slipText = card.quote || card.blurb || "";
  const slipKicker = card.quote ? "♪ Overheard on BookTok" : "From the jacket";
  const slipHtml = slipText
    ? `
      <div class="dj-slip">
        <div class="dj-tape" aria-hidden="true"></div>
        <div class="dj-slip-kicker">
          <span>${slipKicker}</span>
          ${card.page_count ? `<span>${card.page_count} pp</span>` : ""}
        </div>
        <p class="dj-slip-quote">${card.quote ? `“${escapeHtml(card.quote)}”` : escapeHtml(slipText)}</p>
      </div>
    `
    : "";

  const spiceLabel = formatSpiceLabel(card.spice_level);
  const backMeta = [
    card.published_year ? String(card.published_year) : "",
    card.page_count ? `${card.page_count} pp` : "",
    spiceLabel,
  ]
    .filter(Boolean)
    .join(" · ");

  return `
    <article class="dj-card swipe-card-active">
      <div class="swipe-stamp swipe-stamp-yes" aria-hidden="true">Yes · Into It</div>
      <div class="swipe-stamp swipe-stamp-no" aria-hidden="true">Nope · Pass</div>
      <div class="swipe-stamp swipe-stamp-super" aria-hidden="true">★ Saved to TBR</div>

      <div class="dj-front">
        <button type="button" class="dj-flip-pill" data-dj-flip="1">↻ Blurb</button>
        <span class="dj-side-cue left" aria-hidden="true">← Pass</span>
        <span class="dj-side-cue right" aria-hidden="true">Yes →</span>
        <div class="dj-cover-frame">${coverInner}</div>
        ${slipHtml}
      </div>

      <div class="dj-back">
        <div class="dj-back-top">
          <span>Back Cover · ${escapeHtml(card.vibe || "Blurb")}</span>
          <button type="button" class="link-btn" data-dj-flip="1">↻ Front cover</button>
        </div>
        ${card.quote ? `<blockquote class="dj-back-quote">“${escapeHtml(card.quote)}”</blockquote>` : ""}
        <p class="dj-back-blurb">${escapeHtml(card.blurb || "No extra synopsis available — go with your gut on the vibe and tropes below!")}</p>
        <div class="dj-back-foot">
          <span>${escapeHtml(card.author || "Unknown author")}</span>
          <span>${escapeHtml(backMeta)}</span>
        </div>
      </div>
    </article>
  `;
}

function renderSwipeMetaBelow(card) {
  const el = document.getElementById("swipe-meta-below");
  if (!el) return;
  if (!card) {
    el.innerHTML = "";
    return;
  }

  const spiceDots = formatSpiceDots(card.spice_level);
  const bits = [
    card.published_year ? String(card.published_year) : "",
    card.page_count ? `${card.page_count}pp` : "",
    spiceDots ? `<span class="dj-spice-dots" title="${escapeHtml(formatSpiceLabel(card.spice_level))}">${spiceDots}</span>` : "",
  ]
    .filter(Boolean)
    .join(" · ");

  const tropesHtml = (card.tropes || [])
    .slice(0, 4)
    .map((t) => {
      const st = _swipeTropeState(t);
      const cls = st === "pinned" ? "is-pinned" : st === "vetoed" ? "is-vetoed" : "";
      return `<button type="button" class="swipe-trope-chip ${cls}" data-swipe-trope="${escapeHtml(t)}" aria-label="${escapeHtml(_swipeTropeAria(t, st))}">${_swipeTropeChipInner(t, st)}</button>`;
    })
    .join("");

  el.innerHTML = `
    <div class="dj-title-row">
      <div class="dj-title-left">
        <h3>${escapeHtml(card.title)}</h3>
        <div class="dj-title-by">${card.author ? `by ${escapeHtml(card.author)}` : "Unknown author"}</div>
      </div>
      <div class="dj-title-right">
        ${card.vibe ? `<span class="dj-vibe-tag">${escapeHtml(card.vibe)}</span>` : ""}
        ${bits ? `<span class="dj-meta-bits">${bits}</span>` : ""}
      </div>
    </div>
    ${
      tropesHtml
        ? `<div class="dj-tropes-wrap">${tropesHtml}</div>
           <div class="dj-tropes-hint">Tap trope: × skip · ♥ lock in</div>`
        : ""
    }
  `;

  el.querySelectorAll("[data-swipe-trope]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleSwipeTrope(btn.dataset.swipeTrope);
    });
  });
}

function _swipeTropeState(trope) {
  if (swipeState.pinnedTropes.has(trope)) return "pinned";
  if (swipeState.vetoedTropes.has(trope)) return "vetoed";
  return "neutral";
}

function _swipeTropeChipInner(trope, st) {
  const mark = st === "pinned" ? "♥" : st === "vetoed" ? "×" : "";
  return `${mark ? `<span aria-hidden="true">${mark}</span>` : ""}<span>${escapeHtml(trope)}</span>`;
}

function _swipeTropeAria(trope, st) {
  if (st === "pinned") return `${trope}: locked in. Tap to clear.`;
  if (st === "vetoed") return `${trope}: skipped. Tap to lock it in.`;
  return `${trope}. Tap to skip this trope.`;
}

function toggleSwipeTrope(trope) {
  if (!trope) return;
  if (swipeState.vetoedTropes.has(trope)) {
    swipeState.vetoedTropes.delete(trope);
    swipeState.pinnedTropes.add(trope);
  } else if (swipeState.pinnedTropes.has(trope)) {
    swipeState.pinnedTropes.delete(trope);
  } else {
    swipeState.vetoedTropes.add(trope);
  }
  const metaEl = document.getElementById("swipe-meta-below");
  if (metaEl) {
    metaEl.querySelectorAll("[data-swipe-trope]").forEach((btn) => {
      const t = btn.dataset.swipeTrope;
      const st = _swipeTropeState(t);
      btn.classList.toggle("is-pinned", st === "pinned");
      btn.classList.toggle("is-vetoed", st === "vetoed");
      btn.innerHTML = _swipeTropeChipInner(t, st);
      btn.setAttribute("aria-label", _swipeTropeAria(t, st));
    });
  }
  renderSwipeRadar();
}

function toggleActiveCardFlip() {
  const deckEl = document.getElementById("swipe-deck");
  const cardEl = deckEl && deckEl.querySelector(".swipe-card-active");
  if (!cardEl) return;
  const flipped = cardEl.classList.toggle("is-flipped");
  const cue = document.getElementById("swipe-flip-hint");
  if (cue) {
    cue.textContent = flipped ? "↻ Tap for front cover" : "↻ Tap cover for blurb";
  }
}

function wireSwipeCardGestures(cardEl) {
  let startX = 0;
  let startY = 0;
  let dx = 0;
  let dy = 0;
  let dragging = false;
  let didMove = false;
  let lockedAxis = null; // "x" | "y-up" | "scroll"
  let pointerId = null;

  const stampYes = cardEl.querySelector(".swipe-stamp-yes");
  const stampNo = cardEl.querySelector(".swipe-stamp-no");
  const stampSuper = cardEl.querySelector(".swipe-stamp-super");

  function resetVisual() {
    cardEl.classList.remove("is-dragging");
    cardEl.style.transform = "";
    if (stampYes) stampYes.style.opacity = "0";
    if (stampNo) stampNo.style.opacity = "0";
    if (stampSuper) stampSuper.style.opacity = "0";
  }

  cardEl.querySelectorAll("[data-dj-flip]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleActiveCardFlip();
    });
  });

  cardEl.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    if (e.target.closest("button")) return;
    startX = e.clientX;
    startY = e.clientY;
    dx = 0;
    dy = 0;
    dragging = true;
    didMove = false;
    lockedAxis = null;
    pointerId = e.pointerId;
  });

  cardEl.addEventListener("pointermove", (e) => {
    if (!dragging || e.pointerId !== pointerId) return;
    dx = e.clientX - startX;
    dy = e.clientY - startY;

    if (!lockedAxis) {
      if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
      didMove = true;
      if (Math.abs(dx) >= Math.abs(dy)) {
        lockedAxis = "x";
        cardEl.classList.add("is-dragging");
        try { cardEl.setPointerCapture(pointerId); } catch {}
      } else if (dy < -16 && Math.abs(dy) > Math.abs(dx) * 1.4 && !cardEl.classList.contains("is-flipped")) {
        lockedAxis = "y-up";
        cardEl.classList.add("is-dragging");
        try { cardEl.setPointerCapture(pointerId); } catch {}
      } else {
        lockedAxis = "scroll";
        dragging = false;
        return;
      }
    }

    if (lockedAxis === "x") {
      const rot = Math.max(-14, Math.min(14, dx * 0.045));
      cardEl.style.transform = `translate3d(${dx}px, ${dy * 0.14}px, 0) rotate(${rot}deg)`;
      const strength = Math.min(1, Math.max(0, (Math.abs(dx) - 20) / 75));
      if (stampYes) stampYes.style.opacity = dx > 20 ? String(strength) : "0";
      if (stampNo) stampNo.style.opacity = dx < -20 ? String(strength) : "0";
      if (stampSuper) stampSuper.style.opacity = "0";
    } else if (lockedAxis === "y-up") {
      const clampedY = Math.min(0, dy);
      cardEl.style.transform = `translate3d(${dx * 0.25}px, ${clampedY}px, 0)`;
      const strength = Math.min(1, Math.max(0, (-clampedY - 25) / 80));
      if (stampSuper) stampSuper.style.opacity = String(strength);
      if (stampYes) stampYes.style.opacity = "0";
      if (stampNo) stampNo.style.opacity = "0";
    }
  });

  function finishDrag(e) {
    if (!dragging || (e && e.pointerId !== pointerId)) return;
    dragging = false;
    try { cardEl.releasePointerCapture(pointerId); } catch {}

    if (lockedAxis === "x" && dx > 85) {
      commitSwipe("yes");
      return;
    }
    if (lockedAxis === "x" && dx < -85) {
      commitSwipe("no");
      return;
    }
    if (lockedAxis === "y-up" && dy < -95) {
      commitSwipe("super");
      return;
    }
    resetVisual();
    // Clean tap on the jacket flips between front cover and back-cover blurb
    if (!didMove && e && e.type === "pointerup") {
      toggleActiveCardFlip();
    }
  }

  cardEl.addEventListener("pointerup", finishDrag);
  cardEl.addEventListener("pointercancel", finishDrag);
}

function renderSwipeDeck() {
  const loadingEl = document.getElementById("swipe-loading");
  const deckArea = document.getElementById("swipe-deck-area");
  const deckEl = document.getElementById("swipe-deck");
  const undoBtn = document.getElementById("swipe-undo-btn");
  const flipCue = document.getElementById("swipe-flip-hint");
  if (!deckEl) return;

  if (undoBtn) {
    undoBtn.disabled = swipeState.historyStack.length === 0;
  }
  if (flipCue) {
    flipCue.textContent = "↻ Tap cover for blurb";
  }

  if (swipeState.queue.length === 0) {
    if (deckArea) deckArea.classList.add("hidden");
    if (loadingEl) loadingEl.classList.remove("hidden");
    renderSwipeMetaBelow(null);
    if (!swipeState.loadingDeck) {
      loadSwipeDeck({ initial: false });
    }
    renderSwipeRadar();
    return;
  }

  if (loadingEl) loadingEl.classList.add("hidden");
  if (deckArea) deckArea.classList.remove("hidden");

  const activeCard = swipeState.queue[0];
  const nextCard = swipeState.queue[1] || null;
  deckEl.innerHTML =
    (nextCard ? buildSwipeCardHtml(nextCard, { isPeek: true }) : "") +
    buildSwipeCardHtml(activeCard, { isPeek: false });

  const peekEl = deckEl.querySelector(".dj-peek");
  if (peekEl && nextCard) wireCoverFallbacks(peekEl, nextCard);

  const activeEl = deckEl.querySelector(".swipe-card-active");
  if (activeEl) {
    wireCoverFallbacks(activeEl, activeCard);
    wireSwipeCardGestures(activeEl);
  }

  renderSwipeMetaBelow(activeCard);
  renderSwipeRadar();

  if (swipeState.queue.length <= 3 && !swipeState.loadingDeck) {
    loadSwipeDeck({ prefetch: true });
  }
}

function _swipeCanReveal() {
  const total = swipeState.votes.length;
  const hasExplicit = swipeState.pinnedTropes.size > 0 || swipeState.vetoedTropes.size > 0;
  return total >= SWIPE_MIN_VOTES || (total >= 1 && hasExplicit);
}

function renderSwipeRadar() {
  const counterEl = document.getElementById("swipe-card-counter");
  if (counterEl) {
    counterEl.textContent = `Card ${swipeState.historyStack.length + 1}`;
  }

  const total = swipeState.votes.length;
  const canReveal = _swipeCanReveal();

  // Bookmark ribbon
  const ribbonBtn = document.getElementById("swipe-ribbon-btn");
  const ribbonNum = document.getElementById("swipe-ribbon-count");
  const ribbonState = document.getElementById("swipe-ribbon-state");
  if (ribbonBtn) {
    ribbonBtn.classList.toggle("hidden", Boolean(swipeState.synthesizedProfile));
    ribbonBtn.classList.toggle("is-ready", canReveal);
    if (ribbonNum) ribbonNum.textContent = String(total);
    if (ribbonState) ribbonState.textContent = canReveal ? "Ready" : `of ${SWIPE_MIN_VOTES}`;
  }

  // Optional explicit reveal button once ready
  const revealBar = document.getElementById("swipe-reveal-bar");
  const synthBtn = document.getElementById("swipe-synthesize-btn");
  if (revealBar && synthBtn) {
    revealBar.classList.toggle("hidden", !canReveal);
    synthBtn.disabled = !canReveal || swipeState.synthesizing;
  }

  // Compute live 1-line signal
  const signalEl = document.getElementById("swipe-signal-line");
  if (!signalEl) return;

  const yesScores = new Map();
  const noScores = new Map();
  swipeState.pinnedTropes.forEach((t) => yesScores.set(t, (yesScores.get(t) || 0) + 3));
  swipeState.vetoedTropes.forEach((t) => noScores.set(t, (noScores.get(t) || 0) + 3));
  swipeState.votes.forEach((v) => {
    const weight = v.decision === "super" ? 2 : 1;
    (v.tropes || []).forEach((t) => {
      if (v.decision === "no") noScores.set(t, (noScores.get(t) || 0) + 1);
      else yesScores.set(t, (yesScores.get(t) || 0) + weight);
    });
  });

  const leaning = Array.from(yesScores.entries())
    .filter(([t, score]) => score > (noScores.get(t) || 0) && !swipeState.vetoedTropes.has(t))
    .sort((a, b) => b[1] - a[1])
    .slice(0, 3)
    .map(([t]) => t);

  const rulingOut = Array.from(noScores.entries())
    .filter(([t, score]) => score > (yesScores.get(t) || 0) || swipeState.vetoedTropes.has(t))
    .sort((a, b) => b[1] - a[1])
    .slice(0, 3)
    .map(([t]) => t);

  if (!leaning.length && !rulingOut.length) {
    signalEl.classList.add("hidden");
    signalEl.innerHTML = "";
    return;
  }

  signalEl.classList.remove("hidden");
  signalEl.innerHTML = [
    leaning.length
      ? `<span>Leaning ♥ <b>${escapeHtml(leaning.join(", "))}</b></span>`
      : "",
    rulingOut.length
      ? `<span>Out <s>${escapeHtml(rulingOut.join(", "))}</s></span>`
      : "",
  ]
    .filter(Boolean)
    .join("");
}

function saveSwipeCardToTbr(card) {
  if (!card || !card.title) return;
  const key = _swipeCardKey(card);
  if (swipeState.savedToTbrTitles.has(key)) return;
  swipeState.savedToTbrTitles.add(key);
  api("/api/books", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: card.title,
      author: card.author || "",
      isbn: card.isbn || "",
      shelf: "to-read",
      cover_url: card.cover_url || "",
      description: card.blurb || "",
      published_year: card.published_year || null,
      page_count: card.page_count || null,
      tropes: card.tropes || [],
      source_origin: "mood-swipe",
    }),
  })
    .then(() => {
      refreshHeaderStats();
      showToast(`★ Saved "${card.title}" to your To Be Read shelf!`);
    })
    .catch((err) => {
      swipeState.savedToTbrTitles.delete(key);
      showToast(err.message, true);
    });
}

function markSwipeCardAsRead(card) {
  if (!card || !card.title) return;
  api("/api/books", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: card.title,
      author: card.author || "",
      isbn: card.isbn || "",
      shelf: "read",
      cover_url: card.cover_url || "",
      description: card.blurb || "",
      published_year: card.published_year || null,
      page_count: card.page_count || null,
      tropes: card.tropes || [],
      source_origin: "mood-swipe",
    }),
  })
    .then(() => {
      refreshHeaderStats();
      showToast(`✓ Added "${card.title}" to your Read shelf.`);
    })
    .catch((err) => {
      showToast(err.message || "Couldn't add book to Read shelf.", true);
    });
}

function commitSwipe(decision) {
  if (!swipeState.queue.length || swipeState.synthesizedProfile) return;
  const card = swipeState.queue.shift();
  const deckEl = document.getElementById("swipe-deck");
  const activeEl = deckEl && deckEl.querySelector(".swipe-card-active");

  if (decision === "skip-read") {
    swipeState.historyStack.push({ card, voteAdded: false });
    markSwipeCardAsRead(card);
  } else {
    const vote = {
      title: card.title,
      author: card.author || "",
      decision,
      tropes: card.tropes || [],
      vibe: card.vibe || "",
      spice_level: card.spice_level || "",
      card,
    };
    swipeState.votes.push(vote);
    swipeState.historyStack.push({ card, voteAdded: true });
    if (decision === "super") {
      saveSwipeCardToTbr(card);
    }
  }

  if (activeEl) {
    const flyClass =
      decision === "yes"
        ? "swipe-card-fly-right"
        : decision === "super"
        ? "swipe-card-fly-up"
        : "swipe-card-fly-left";
    activeEl.classList.remove("is-dragging");
    activeEl.classList.add(flyClass);
    setTimeout(() => renderSwipeDeck(), 210);
  } else {
    renderSwipeDeck();
  }
}

function undoLastSwipe() {
  if (!swipeState.historyStack.length) return;
  const last = swipeState.historyStack.pop();
  if (last.voteAdded) {
    swipeState.votes.pop();
  }
  swipeState.queue.unshift(last.card);
  renderSwipeDeck();
}

const swipeMatchState = {
  jobId: null,
  startedAt: null,
  mode: "replace",
  renderedForJob: null,
  batchIndexMap: null,
  batchCount: 1,
  autoBatches: 0,
  books: [],
  payload: null,
  recommendationId: null,
  exhausted: false,
  pollTimer: null,
  elapsedTimer: null,
  pollFailures: 0,
  observer: null,
};

function stopSwipeMatchPolling({ cancelServer = false } = {}) {
  const prevId = swipeMatchState.jobId;
  if (swipeMatchState.pollTimer) {
    clearTimeout(swipeMatchState.pollTimer);
    swipeMatchState.pollTimer = null;
  }
  if (swipeMatchState.elapsedTimer) {
    clearInterval(swipeMatchState.elapsedTimer);
    swipeMatchState.elapsedTimer = null;
  }
  swipeMatchState.jobId = null;
  swipeMatchState.startedAt = null;
  swipeMatchState.pollFailures = 0;
  const elapsedEl = document.getElementById("swipe-rec-loading-elapsed");
  if (elapsedEl) elapsedEl.textContent = "";
  if (cancelServer && prevId) {
    api(`/api/recommendations/jobs/${encodeURIComponent(prevId)}/cancel`, {
      method: "POST",
    }).catch(() => {});
  }
}

function updateSwipeRecMoreUi({ loading = false, message = "" } = {}) {
  const wrap = document.getElementById("swipe-rec-more-wrap");
  const idleEl = document.getElementById("swipe-rec-more-idle");
  const hintEl = document.getElementById("swipe-rec-more-hint");
  const loadingEl = document.getElementById("swipe-rec-more-loading");
  const textEl = document.getElementById("swipe-rec-more-text");
  const endEl = document.getElementById("swipe-rec-more-end");
  if (!wrap) return;

  if (!swipeMatchState.books.length && !loading) {
    wrap.classList.add("hidden");
    return;
  }
  wrap.classList.remove("hidden");
  if (loading) {
    idleEl.classList.add("hidden");
    endEl.classList.add("hidden");
    loadingEl.classList.remove("hidden");
    if (textEl) textEl.textContent = message || "Digging deeper for more matches…";
    return;
  }
  loadingEl.classList.add("hidden");
  if (swipeMatchState.exhausted) {
    idleEl.classList.add("hidden");
    endEl.textContent = `That's all ${swipeMatchState.books.length} matches for this mood — tap Keep Swiping to shift the vibe.`;
    endEl.classList.remove("hidden");
    return;
  }
  endEl.classList.add("hidden");
  idleEl.classList.remove("hidden");
  if (hintEl) {
    hintEl.textContent =
      swipeMatchState.autoBatches >= MAX_AUTO_DOOM_SCROLL_BATCHES
        ? `Showing ${swipeMatchState.books.length} matches — tap to load more`
        : "Keep scrolling for more matches";
  }
}

function renderSwipeMatchCardHtml(book, idx, { isTopPick = false } = {}) {
  const cover = book.cover_url
    ? `<img src="${escapeHtml(book.cover_url)}" alt="${escapeHtml(book.title)}" loading="lazy" />`
    : `<span>${escapeHtml(book.title)}</span>`;
  const submeta = buildRecSubmetaHtml(book, {});
  const tropes = (book.matched_tropes || [])
    .map((t) => `<span class="mini-pill">${escapeHtml(t)}</span>`)
    .join("");
  const sourcesHtml = buildRecSourcesHtml(book);
  const descText = (book.description || "").trim();
  const isLongDesc = descText.length > 190;
  const blurbId = `swipe-rec-blurb-${idx}`;
  const blurbHtml = descText
    ? `<div class="rec-blurb-wrap">
         <div class="blurb-label">Blurb</div>
         <p class="rec-desc ${isLongDesc ? "clamped" : ""}" id="${blurbId}">${escapeHtml(descText)}</p>
         ${isLongDesc ? `<button type="button" class="link-btn blurb-toggle-btn" data-target="${blurbId}">Read full blurb ▾</button>` : ""}
       </div>`
    : "";

  return `
    <article class="rec-card ${book.enriching ? "is-enriching" : ""} ${isTopPick ? "is-top-match" : ""}" data-swipe-rec-idx="${idx}">
      ${isTopPick ? `<div class="swipe-top-pick-badge">✦ Top Match for Tonight</div>` : ""}
      <div class="rec-top">
        <div class="cover-wrap">${cover}</div>
        <div class="rec-meta">
          <h3>${escapeHtml(book.title)}</h3>
          <div class="rec-author">${escapeHtml(book.author || "Unknown author")}</div>
          <div class="rec-submeta">${submeta}</div>
          <div class="pill-list" style="margin-top: 0.5rem;">${tropes}</div>
        </div>
      </div>
      <div class="rec-blurb-slot">${blurbHtml}</div>
      ${book.reason ? `<div class="rec-reason">${escapeHtml(book.reason)}</div>` : ""}
      <div class="rec-sources-slot" data-wired="${book.enriching ? "0" : "1"}">${sourcesHtml}</div>
      <div class="shelf-actions">
        <button type="button" class="btn btn-primary btn-sm save-shelf-btn" data-idx="${idx}" data-shelf="to-read">+ Save to TBR</button>
        <button type="button" class="btn btn-ghost btn-sm save-shelf-btn" data-idx="${idx}" data-shelf="read">Already Read</button>
        <button type="button" class="btn btn-ghost btn-sm save-shelf-btn" data-idx="${idx}" data-shelf="dismissed">Not for Me</button>
      </div>
    </article>
  `;
}

function wireSwipeMatchCard(card) {
  wireBlurbToggle(card);
  const idx = Number(card.dataset.swipeRecIdx);
  const book = swipeMatchState.books[idx];
  if (book && !book.enriching) {
    wireEpubGrab(card, book);
  }
  card.querySelectorAll(".save-shelf-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const latestBook = swipeMatchState.books[Number(btn.dataset.idx)];
      if (!latestBook) return;
      const shelf = btn.dataset.shelf;
      try {
        await api("/api/books", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: latestBook.title,
            author: latestBook.author,
            isbn: latestBook.isbn,
            shelf,
            cover_url: latestBook.cover_url,
            description: latestBook.description,
            published_year: latestBook.published_year,
            page_count: latestBook.page_count,
            genres: latestBook.genres,
            tropes: latestBook.matched_tropes,
            source_origin: "mood-swipe",
          }),
        });
        api("/api/recommendations/feedback", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            recommendation_id: swipeMatchState.recommendationId,
            title: latestBook.title,
            author: latestBook.author,
            action: shelf,
            book: latestBook,
          }),
        }).catch(() => {});
        const label =
          shelf === "to-read"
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
}

function renderSwipeMatchCards(recs) {
  const resultsEl = document.getElementById("swipe-rec-results");
  if (!resultsEl) return;
  swipeMatchState.books = (recs || []).map((b) => ({ ...b }));
  if (!recs || !recs.length) {
    resultsEl.innerHTML = `<div class="card"><p class="muted">No matches found — tap Keep Swiping or tweak the mood above.</p></div>`;
    return;
  }
  resultsEl.innerHTML = recs
    .map((book, idx) => renderSwipeMatchCardHtml(book, idx, { isTopPick: idx === 0 }))
    .join("");
  resultsEl.querySelectorAll(".rec-card").forEach((c) => wireSwipeMatchCard(c));
}

function appendSwipeMatchCards(newRecs) {
  const resultsEl = document.getElementById("swipe-rec-results");
  const indexMap = {};
  if (!resultsEl || !Array.isArray(newRecs) || !newRecs.length) return indexMap;

  const existing = new Set(swipeMatchState.books.map((b) => normTitleKey(b && b.title)).filter(Boolean));
  const toAppend = [];
  newRecs.forEach((book, batchIdx) => {
    const key = normTitleKey(book && book.title);
    if (!key || existing.has(key)) return;
    existing.add(key);
    const globalIdx = swipeMatchState.books.length;
    swipeMatchState.books.push({ ...book });
    indexMap[batchIdx] = globalIdx;
    toAppend.push({ book, globalIdx });
  });
  if (!toAppend.length) return indexMap;

  swipeMatchState.batchCount += 1;
  const dividerHtml = `<div class="rec-batch-divider"><span>Page ${toRoman(swipeMatchState.batchCount)} · More matches</span></div>`;
  const cardsHtml = toAppend
    .map(({ book, globalIdx }) => renderSwipeMatchCardHtml(book, globalIdx, { isTopPick: false }))
    .join("");
  resultsEl.insertAdjacentHTML("beforeend", dividerHtml + cardsHtml);
  toAppend.forEach(({ globalIdx }) => {
    const card = resultsEl.querySelector(`.rec-card[data-swipe-rec-idx="${globalIdx}"]`);
    if (card) wireSwipeMatchCard(card);
  });
  return indexMap;
}

function patchSwipeMatchCards(updatedRecs, indexMap = null) {
  const resultsEl = document.getElementById("swipe-rec-results");
  if (!resultsEl) return;
  updatedRecs.forEach((nextBook, batchIdx) => {
    const globalIdx = indexMap ? indexMap[batchIdx] : batchIdx;
    if (globalIdx === undefined || globalIdx === null) return;
    const prevBook = swipeMatchState.books[globalIdx];
    swipeMatchState.books[globalIdx] = { ...nextBook };

    const card = resultsEl.querySelector(`.rec-card[data-swipe-rec-idx="${globalIdx}"]`);
    if (!card) return;
    card.classList.toggle("is-enriching", Boolean(nextBook.enriching));

    if (nextBook.cover_url && (!prevBook || prevBook.cover_url !== nextBook.cover_url)) {
      const cw = card.querySelector(".cover-wrap");
      if (cw) cw.innerHTML = `<img src="${escapeHtml(nextBook.cover_url)}" alt="${escapeHtml(nextBook.title)}" loading="lazy" />`;
    }
    const sub = card.querySelector(".rec-submeta");
    if (sub) sub.innerHTML = buildRecSubmetaHtml(nextBook, {});

    const nextDesc = (nextBook.description || "").trim();
    const prevDesc = ((prevBook && prevBook.description) || "").trim();
    if (nextDesc && nextDesc !== prevDesc && card.dataset.blurbToggled !== "1") {
      const bs = card.querySelector(".rec-blurb-slot");
      if (bs) {
        const isLong = nextDesc.length > 190;
        const bid = `swipe-rec-blurb-${globalIdx}`;
        bs.innerHTML = `<div class="rec-blurb-wrap"><div class="blurb-label">Blurb</div><p class="rec-desc ${isLong ? "clamped" : ""}" id="${bid}">${escapeHtml(nextDesc)}</p>${isLong ? `<button type="button" class="link-btn blurb-toggle-btn" data-target="${bid}">Read full blurb ▾</button>` : ""}</div>`;
        wireBlurbToggle(card);
      }
    }
    if (!nextBook.enriching) {
      const slot = card.querySelector(".rec-sources-slot");
      if (slot && slot.dataset.wired !== "1") {
        slot.innerHTML = buildRecSourcesHtml(nextBook);
        slot.dataset.wired = "1";
        wireEpubGrab(card, swipeMatchState.books[globalIdx]);
      }
    }
  });
}

function applySwipeMatchJob(job) {
  const loading = document.getElementById("swipe-rec-loading");
  const loadingText = document.getElementById("swipe-rec-loading-text");
  const enrichBar = document.getElementById("swipe-rec-enrich-status");
  const enrichText = document.getElementById("swipe-rec-enrich-text");
  const warnEl = document.getElementById("swipe-rec-warning");
  const isAppend = swipeMatchState.mode === "append";

  if (!isAppend && warnEl) {
    if (job.warning) {
      warnEl.textContent = job.warning;
      warnEl.classList.remove("hidden");
    } else {
      warnEl.classList.add("hidden");
    }
  }

  if (job.status === "queued" || job.status === "running") {
    if (isAppend) {
      updateSwipeRecMoreUi({ loading: true, message: job.stage_message || "Digging deeper for more matches…" });
    } else {
      if (loadingText) loadingText.textContent = job.stage_message || "Finding your top book matches for tonight…";
      if (loading) loading.classList.remove("hidden");
      if (enrichBar) enrichBar.classList.add("hidden");
    }
    return true;
  }

  if (job.status === "enriching") {
    const recs = job.recommendations || [];
    if (isAppend) {
      updateSwipeRecMoreUi({ loading: true, message: job.stage_message || "Checking covers & download sources…" });
      if (swipeMatchState.renderedForJob !== job.id) {
        swipeMatchState.renderedForJob = job.id;
        swipeMatchState.batchIndexMap = appendSwipeMatchCards(recs);
      } else {
        patchSwipeMatchCards(recs, swipeMatchState.batchIndexMap);
      }
    } else {
      if (loading) loading.classList.add("hidden");
      if (enrichBar && enrichText) {
        enrichText.textContent = job.stage_message || "Checking covers & download sources…";
        enrichBar.classList.remove("hidden");
      }
      if (swipeMatchState.renderedForJob !== job.id) {
        swipeMatchState.renderedForJob = job.id;
        renderSwipeMatchCards(recs);
      } else {
        patchSwipeMatchCards(recs);
      }
    }
    return true;
  }

  if (job.status === "completed") {
    const recs = job.recommendations || [];
    if (isAppend) {
      if (swipeMatchState.renderedForJob !== job.id) {
        swipeMatchState.renderedForJob = job.id;
        swipeMatchState.batchIndexMap = appendSwipeMatchCards(recs);
      } else {
        patchSwipeMatchCards(recs, swipeMatchState.batchIndexMap);
      }
      const added = swipeMatchState.batchIndexMap ? Object.keys(swipeMatchState.batchIndexMap).length : 0;
      if (added === 0) swipeMatchState.exhausted = true;
      stopSwipeMatchPolling();
      updateSwipeRecMoreUi({ loading: false });
      return false;
    }

    if (loading) loading.classList.add("hidden");
    if (enrichBar) enrichBar.classList.add("hidden");
    swipeMatchState.recommendationId = job.recommendation_id || null;
    if (swipeMatchState.renderedForJob !== job.id) {
      swipeMatchState.renderedForJob = job.id;
      renderSwipeMatchCards(recs);
    } else {
      patchSwipeMatchCards(recs);
    }
    stopSwipeMatchPolling();
    updateSwipeRecMoreUi({ loading: false });
    loadRecommendationHistory();
    return false;
  }

  // failed or cancelled
  if (isAppend) {
    stopSwipeMatchPolling();
    swipeMatchState.autoBatches = MAX_AUTO_DOOM_SCROLL_BATCHES;
    updateSwipeRecMoreUi({ loading: false });
    if (job.status === "failed") showToast(job.error || "Couldn't load more matches.", true);
    return false;
  }
  if (loading) loading.classList.add("hidden");
  if (enrichBar) enrichBar.classList.add("hidden");
  stopSwipeMatchPolling();
  if (job.status === "failed") showToast(job.error || "Couldn't load book matches right now.", true);
  return false;
}

async function pollSwipeMatchJob(jobId) {
  if (swipeMatchState.jobId !== jobId) return;
  try {
    const job = await api(`/api/recommendations/jobs/${encodeURIComponent(jobId)}`);
    if (swipeMatchState.jobId !== jobId) return;
    swipeMatchState.pollFailures = 0;
    if (applySwipeMatchJob(job) && swipeMatchState.jobId === jobId) {
      swipeMatchState.pollTimer = setTimeout(() => pollSwipeMatchJob(jobId), 950);
    }
  } catch (err) {
    if (swipeMatchState.jobId !== jobId) return;
    swipeMatchState.pollFailures += 1;
    if (swipeMatchState.pollFailures <= 15 && !/\(404\)/.test(err.message || "")) {
      swipeMatchState.pollTimer = setTimeout(() => pollSwipeMatchJob(jobId), 1600);
    } else {
      stopSwipeMatchPolling();
      document.getElementById("swipe-rec-loading")?.classList.add("hidden");
      document.getElementById("swipe-rec-enrich-status")?.classList.add("hidden");
      updateSwipeRecMoreUi({ loading: false });
      showToast("Lost connection while loading matches.", true);
    }
  }
}

function buildSwipeMatchPayload() {
  const p = swipeState.synthesizedProfile || {};
  const rejectedTitles = swipeState.votes
    .filter((v) => v.decision === "no")
    .map((v) => v.title)
    .filter(Boolean);
  return {
    tropes: p.tropes || [],
    avoid_tropes: p.avoid_tropes || [],
    avoid_warnings: p.avoid_warnings || [],
    similar_books: p.similar_books || [],
    similar_authors: p.similar_authors || [],
    mood_prompt: (document.getElementById("swipe-mood-prompt")?.value || p.mood_prompt || "").trim(),
    spice_level: document.getElementById("swipe-mood-spice")?.value || p.spice_level || "any",
    length_pref: document.getElementById("swipe-mood-length")?.value || p.length_pref || "any",
    standalone_only: Boolean(p.standalone_only),
    completed_series_only: Boolean(p.completed_series_only),
    use_taste_profile: true,
    count: 6,
    exclude_titles: rejectedTitles,
  };
}

async function startSwipeMatchRecommendations() {
  stopSwipeMatchPolling({ cancelServer: true });
  swipeMatchState.mode = "replace";
  swipeMatchState.renderedForJob = null;
  swipeMatchState.batchIndexMap = null;
  swipeMatchState.batchCount = 1;
  swipeMatchState.autoBatches = 0;
  swipeMatchState.exhausted = false;
  swipeMatchState.books = [];
  swipeMatchState.payload = buildSwipeMatchPayload();

  const resultsEl = document.getElementById("swipe-rec-results");
  const loadingEl = document.getElementById("swipe-rec-loading");
  const loadingText = document.getElementById("swipe-rec-loading-text");
  const enrichBar = document.getElementById("swipe-rec-enrich-status");
  if (resultsEl) resultsEl.innerHTML = "";
  if (enrichBar) enrichBar.classList.add("hidden");
  updateSwipeRecMoreUi({ loading: false });
  if (loadingText) loadingText.textContent = "Finding your top book matches for tonight…";
  if (loadingEl) loadingEl.classList.remove("hidden");

  try {
    const job = await apiRetryGatewayBlip("/api/recommendations/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(swipeMatchState.payload),
    });
    swipeMatchState.jobId = job.id;
    swipeMatchState.startedAt = Date.now();
    swipeMatchState.elapsedTimer = setInterval(() => {
      const el = document.getElementById("swipe-rec-loading-elapsed");
      if (el && swipeMatchState.startedAt) {
        el.textContent = formatElapsed(Date.now() - swipeMatchState.startedAt);
      }
    }, 1000);
    if (applySwipeMatchJob(job)) {
      swipeMatchState.pollTimer = setTimeout(() => pollSwipeMatchJob(job.id), 850);
    }
  } catch (err) {
    if (loadingEl) loadingEl.classList.add("hidden");
    showToast(err.message || "Couldn't fetch book matches.", true);
  }
}

async function loadMoreSwipeMatches({ auto = false } = {}) {
  if (!swipeState.synthesizedProfile || swipeMatchState.exhausted || swipeMatchState.jobId || !swipeMatchState.payload) {
    return;
  }
  if (!auto) swipeMatchState.autoBatches = 0;

  const shownTitles = swipeMatchState.books.map((b) => b && b.title).filter(Boolean);
  const rejectedTitles = swipeState.votes.filter((v) => v.decision === "no").map((v) => v.title).filter(Boolean);
  const payload = {
    ...swipeMatchState.payload,
    exclude_titles: Array.from(new Set([...rejectedTitles, ...shownTitles])),
  };

  swipeMatchState.mode = "append";
  swipeMatchState.renderedForJob = null;
  swipeMatchState.batchIndexMap = null;
  updateSwipeRecMoreUi({ loading: true, message: "Digging deeper for more matches…" });

  try {
    const job = await apiRetryGatewayBlip("/api/recommendations/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    swipeMatchState.jobId = job.id;
    if (applySwipeMatchJob(job)) {
      swipeMatchState.pollTimer = setTimeout(() => pollSwipeMatchJob(job.id), 900);
    }
  } catch (err) {
    swipeMatchState.autoBatches = MAX_AUTO_DOOM_SCROLL_BATCHES;
    updateSwipeRecMoreUi({ loading: false });
    showToast(err.message || "Couldn't load more matches.", true);
  }
}

function initSwipeMatchScrollObserver() {
  const sentinel = document.getElementById("swipe-rec-more-sentinel");
  if (!sentinel || typeof IntersectionObserver === "undefined") return;
  if (swipeMatchState.observer) swipeMatchState.observer.disconnect();
  swipeMatchState.observer = new IntersectionObserver(
    (entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      if (state.activeTab !== "swipe" || !swipeState.synthesizedProfile) return;
      if (swipeMatchState.exhausted || swipeMatchState.jobId || !swipeMatchState.books.length) return;
      if (swipeMatchState.autoBatches >= MAX_AUTO_DOOM_SCROLL_BATCHES) return;
      swipeMatchState.autoBatches += 1;
      loadMoreSwipeMatches({ auto: true });
    },
    { rootMargin: "320px 0px" }
  );
  swipeMatchState.observer.observe(sentinel);
}

function resetSwipeSession() {
  stopSwipeMatchPolling({ cancelServer: true });
  swipeState.queue = [];
  swipeState.votes = [];
  swipeState.historyStack = [];
  swipeState.seenTitles.clear();
  swipeState.pinnedTropes.clear();
  swipeState.vetoedTropes.clear();
  swipeState.synthesizedProfile = null;
  swipeMatchState.books = [];
  document.getElementById("swipe-result").classList.add("hidden");
  document.querySelector(".swipe-shell")?.classList.remove("hidden");
  document.getElementById("swipe-stage").classList.remove("hidden");
  renderSwipeRadar();
  loadSwipeDeck({ initial: true });
}

function renderSynthesizedMoodResult(profile) {
  swipeState.synthesizedProfile = {
    ...profile,
    tropes: [...(profile.tropes || [])],
    avoid_tropes: [...(profile.avoid_tropes || [])],
  };

  document.querySelector(".swipe-shell")?.classList.add("hidden");
  const resultEl = document.getElementById("swipe-result");
  resultEl.classList.remove("hidden");
  document.getElementById("swipe-edit-mood-panel")?.classList.add("hidden");

  const saveBtn = document.getElementById("swipe-save-only-btn");
  if (saveBtn) {
    saveBtn.disabled = false;
    saveBtn.textContent = "+ Save Mood for Later";
  }

  const nameDisplay = document.getElementById("swipe-match-name-display");
  if (nameDisplay) nameDisplay.textContent = profile.suggested_name || "Tonight's Book Mood";

  const statsEl = document.getElementById("swipe-result-stats");
  if (statsEl) {
    const total = swipeState.votes.length;
    const liked = swipeState.votes.filter((v) => v.decision === "yes" || v.decision === "super").length;
    const passed = swipeState.votes.filter((v) => v.decision === "no").length;
    statsEl.textContent = total
      ? `Read from ${total} swipe${total === 1 ? "" : "s"} · ${liked} liked · ${passed} passed`
      : "";
  }

  document.getElementById("swipe-vibe-summary").textContent =
    profile.vibe_summary || "Here's the reading mood we picked up from your swipes.";
  document.getElementById("swipe-mood-name").value = profile.suggested_name || "Tonight's Swipe Mood";
  document.getElementById("swipe-mood-prompt").value = profile.mood_prompt || "";
  document.getElementById("swipe-mood-spice").value = profile.spice_level || "any";
  document.getElementById("swipe-mood-length").value = profile.length_pref || "any";

  function drawResultPills() {
    const p = swipeState.synthesizedProfile;
    const summaryPillsEl = document.getElementById("swipe-match-summary-pills");
    if (summaryPillsEl) {
      summaryPillsEl.innerHTML = [
        ...p.tropes.map((t) => `<span class="mini-pill">♥ ${escapeHtml(t)}</span>`),
        ...p.avoid_tropes.map((t) => `<span class="mini-pill mini-pill-avoid">× ${escapeHtml(t)}</span>`),
      ].join("");
    }

    const tropesEl = document.getElementById("swipe-result-tropes");
    const avoidEl = document.getElementById("swipe-result-avoid");
    if (!tropesEl || !avoidEl) return;
    tropesEl.innerHTML = p.tropes.length
      ? p.tropes
          .map(
            (t) =>
              `<button type="button" class="mini-pill mini-pill-removable" data-rm-win="${escapeHtml(t)}" title="Remove">${escapeHtml(t)} ×</button>`
          )
          .join("")
      : `<span class="small muted">None selected</span>`;
    avoidEl.innerHTML = p.avoid_tropes.length
      ? p.avoid_tropes
          .map(
            (t) =>
              `<button type="button" class="mini-pill mini-pill-avoid mini-pill-removable" data-rm-avoid="${escapeHtml(t)}" title="Remove">${escapeHtml(t)} ×</button>`
          )
          .join("")
      : `<span class="small muted">No strict exclusions</span>`;

    tropesEl.querySelectorAll("[data-rm-win]").forEach((btn) => {
      btn.addEventListener("click", () => {
        p.tropes = p.tropes.filter((x) => x !== btn.dataset.rmWin);
        drawResultPills();
      });
    });
    avoidEl.querySelectorAll("[data-rm-avoid]").forEach((btn) => {
      btn.addEventListener("click", () => {
        p.avoid_tropes = p.avoid_tropes.filter((x) => x !== btn.dataset.rmAvoid);
        drawResultPills();
      });
    });
  }
  drawResultPills();

  // Collapsible liked-books quick-TBR drawer
  const likedWrap = document.getElementById("swipe-liked-books-wrap");
  const likedCountEl = document.getElementById("swipe-liked-count");
  const likedList = document.getElementById("swipe-result-liked-books");
  const likedVotes = swipeState.votes.filter((v) => v.decision === "yes" || v.decision === "super");
  if (!likedVotes.length) {
    likedWrap.classList.add("hidden");
  } else {
    likedWrap.classList.remove("hidden");
    likedWrap.open = false;
    if (likedCountEl) likedCountEl.textContent = String(likedVotes.length);
    likedList.innerHTML = likedVotes
      .map((v, i) => {
        const alreadySaved = swipeState.savedToTbrTitles.has(_swipeCardKey(v.card || v));
        return `
          <div class="swipe-liked-row">
            <div class="swipe-liked-book">
              <span class="swipe-liked-mark" aria-hidden="true">${v.decision === "super" ? "★" : "♥"}</span><strong>${escapeHtml(v.title)}</strong>
              ${v.author ? `<span class="muted"> by ${escapeHtml(v.author)}</span>` : ""}
            </div>
            <button type="button" class="btn btn-secondary btn-sm swipe-quick-tbr-btn" data-liked-idx="${i}" ${alreadySaved ? "disabled" : ""}>
              ${alreadySaved ? "✓ On TBR" : "+ Save to TBR"}
            </button>
          </div>
        `;
      })
      .join("");
    likedList.querySelectorAll(".swipe-quick-tbr-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const v = likedVotes[Number(btn.dataset.likedIdx)];
        if (!v) return;
        saveSwipeCardToTbr(v.card || v);
        btn.disabled = true;
        btn.textContent = "✓ On TBR";
      });
    });
  }

  window.scrollTo({ top: 0, behavior: "smooth" });
  // Immediately kick off book recommendations for this exact mood!
  startSwipeMatchRecommendations();
}

async function runSwipeSynthesize() {
  if (swipeState.synthesizing || swipeState.votes.length === 0) return;
  const btn = document.getElementById("swipe-synthesize-btn");
  const ribbonState = document.getElementById("swipe-ribbon-state");
  const orig = btn ? btn.textContent : "";
  swipeState.synthesizing = true;
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Finding your matches…";
  }
  if (ribbonState) ribbonState.textContent = "…";

  try {
    const profile = await apiRetryGatewayBlip("/api/swipe/synthesize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        votes: swipeState.votes.map((v) => ({
          title: v.title,
          author: v.author || "",
          decision: v.decision,
          tropes: v.tropes || [],
          vibe: v.vibe || "",
          spice_level: v.spice_level || "",
        })),
        pinned_tropes: Array.from(swipeState.pinnedTropes),
        vetoed_tropes: Array.from(swipeState.vetoedTropes),
      }),
    });
    renderSynthesizedMoodResult(profile);
  } catch (err) {
    showToast(err.message || "Couldn't decode mood right now.", true);
  } finally {
    swipeState.synthesizing = false;
    if (btn && orig) btn.textContent = orig;
    renderSwipeRadar();
  }
}

async function saveSynthesizedMood({ refreshMatches = false } = {}) {
  const p = swipeState.synthesizedProfile;
  if (!p) return;
  const name = (document.getElementById("swipe-mood-name").value || p.suggested_name || "Tonight's Mood").trim();
  if (!name) {
    showToast("Give your mood profile a name first.", true);
    document.getElementById("swipe-mood-name").focus();
    return;
  }

  const moodPayload = {
    name,
    tropes: p.tropes || [],
    avoid_tropes: p.avoid_tropes || [],
    avoid_warnings: p.avoid_warnings || [],
    similar_books: p.similar_books || [],
    similar_authors: p.similar_authors || [],
    mood_prompt: (document.getElementById("swipe-mood-prompt").value || "").trim(),
    spice_level: document.getElementById("swipe-mood-spice").value || "any",
    length_pref: document.getElementById("swipe-mood-length").value || "any",
    standalone_only: Boolean(p.standalone_only),
    completed_series_only: Boolean(p.completed_series_only),
  };

  const findBtn = document.getElementById("swipe-save-and-find-btn");
  const saveBtn = document.getElementById("swipe-save-only-btn");
  if (findBtn) findBtn.disabled = true;
  if (saveBtn) saveBtn.disabled = true;

  try {
    const saved = await api("/api/moods", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(moodPayload),
    });
    await loadSavedMoods();
    const nameDisplay = document.getElementById("swipe-match-name-display");
    if (nameDisplay) nameDisplay.textContent = saved.name;
    if (saveBtn) saveBtn.textContent = "✓ Saved to Moods";
    showToast(`Saved "${saved.name}" to your Saved Moods!`);
    if (refreshMatches) {
      document.getElementById("swipe-edit-mood-panel")?.classList.add("hidden");
      startSwipeMatchRecommendations();
    }
  } catch (err) {
    showToast(err.message || "Couldn't save mood profile.", true);
    if (saveBtn) saveBtn.disabled = false;
  } finally {
    if (findBtn) findBtn.disabled = false;
  }
}

function initMoodSwipe() {
  if (swipeState.initialized) return;
  swipeState.initialized = true;

  const noBtn = document.getElementById("swipe-no-btn");
  const yesBtn = document.getElementById("swipe-yes-btn");
  const superBtn = document.getElementById("swipe-super-btn");
  const undoBtn = document.getElementById("swipe-undo-btn");
  const readBtn = document.getElementById("swipe-already-read-btn");
  const resetBtn = document.getElementById("swipe-reset-btn");
  const synthBtn = document.getElementById("swipe-synthesize-btn");
  const ribbonBtn = document.getElementById("swipe-ribbon-btn");
  const keepBtn = document.getElementById("swipe-keep-swiping-btn");
  const startOverBtn = document.getElementById("swipe-start-over-btn");
  const saveFindBtn = document.getElementById("swipe-save-and-find-btn");
  const saveOnlyBtn = document.getElementById("swipe-save-only-btn");
  const toggleEditBtn = document.getElementById("swipe-toggle-edit-btn");
  const moreBtn = document.getElementById("swipe-rec-more-btn");
  const moreStopBtn = document.getElementById("swipe-rec-more-stop-btn");

  if (noBtn) noBtn.addEventListener("click", () => commitSwipe("no"));
  if (yesBtn) yesBtn.addEventListener("click", () => commitSwipe("yes"));
  if (superBtn) superBtn.addEventListener("click", () => commitSwipe("super"));
  if (undoBtn) undoBtn.addEventListener("click", undoLastSwipe);
  if (readBtn) readBtn.addEventListener("click", () => commitSwipe("skip-read"));
  if (resetBtn) resetBtn.addEventListener("click", resetSwipeSession);
  if (synthBtn) synthBtn.addEventListener("click", runSwipeSynthesize);
  if (ribbonBtn) {
    ribbonBtn.addEventListener("click", () => {
      if (_swipeCanReveal()) {
        runSwipeSynthesize();
      } else {
        const rem = Math.max(1, SWIPE_MIN_VOTES - swipeState.votes.length);
        showToast(`Swipe ${rem} more book${rem === 1 ? "" : "s"} to unlock your matches!`);
      }
    });
  }
  if (keepBtn) {
    keepBtn.addEventListener("click", () => {
      stopSwipeMatchPolling({ cancelServer: true });
      swipeState.synthesizedProfile = null;
      document.getElementById("swipe-result").classList.add("hidden");
      document.querySelector(".swipe-shell")?.classList.remove("hidden");
      document.getElementById("swipe-stage").classList.remove("hidden");
      renderSwipeDeck();
    });
  }
  if (toggleEditBtn) {
    toggleEditBtn.addEventListener("click", () => {
      document.getElementById("swipe-edit-mood-panel")?.classList.toggle("hidden");
    });
  }
  if (startOverBtn) startOverBtn.addEventListener("click", resetSwipeSession);
  if (saveFindBtn) saveFindBtn.addEventListener("click", () => saveSynthesizedMood({ refreshMatches: true }));
  if (saveOnlyBtn) saveOnlyBtn.addEventListener("click", () => saveSynthesizedMood({ refreshMatches: false }));
  if (moreBtn) moreBtn.addEventListener("click", () => loadMoreSwipeMatches({ auto: false }));
  if (moreStopBtn) {
    moreStopBtn.addEventListener("click", () => {
      stopSwipeMatchPolling({ cancelServer: true });
      swipeMatchState.autoBatches = MAX_AUTO_DOOM_SCROLL_BATCHES;
      updateSwipeRecMoreUi({ loading: false });
      showToast("Paused loading more matches.");
    });
  }
  initSwipeMatchScrollObserver();

  // Keyboard shortcuts when on Mood Swipe tab
  document.addEventListener("keydown", (e) => {
    if (state.activeTab !== "swipe" || swipeState.synthesizedProfile) return;
    const tag = (e.target && e.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (document.querySelector(".modal:not(.hidden)")) return;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      commitSwipe("no");
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      commitSwipe("yes");
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      commitSwipe("super");
    } else if (e.key === " ") {
      e.preventDefault();
      toggleActiveCardFlip();
    } else if ((e.key === "z" || e.key === "Z" || e.key === "Backspace") && swipeState.historyStack.length) {
      e.preventDefault();
      undoLastSwipe();
    }
  });
}


// ==========================================================================
// Shelf Sort, Format Filter, Custom Tags & Pinned Currently Reading Strip
// ==========================================================================

function initShelfSortAndFilters() {
  const sortSel = document.getElementById("shelf-sort");
  if (sortSel) {
    sortSel.addEventListener("change", () => {
      state.currentSort = sortSel.value;
      // When sorting by a specific metric (stars, spice, length, etc.), flat view shows exact order
      if (state.currentSort !== "recent" && state.groupBySeries) {
        state.groupBySeries = false;
        const toggle = document.getElementById("group-series-toggle");
        if (toggle) {
          toggle.classList.remove("active");
          toggle.setAttribute("aria-pressed", "false");
        }
      }
      loadShelves();
    });
  }

  const fmtSel = document.getElementById("shelf-format-filter");
  if (fmtSel) {
    fmtSel.addEventListener("change", () => {
      state.currentFormat = fmtSel.value;
      loadShelves();
    });
  }
}

function renderShelfTagFilters() {
  const wrap = document.getElementById("shelf-tag-filters");
  if (!wrap) return;
  if (!state.customTags || !state.customTags.length) {
    wrap.classList.add("hidden");
    wrap.innerHTML = "";
    return;
  }
  wrap.classList.remove("hidden");
  wrap.innerHTML = [
    `<span class="small muted" style="margin-right: 0.2rem;">Tags:</span>`,
    ...state.customTags.map(
      (t) =>
        `<button type="button" class="shelf-tag-pill ${
          state.currentTag.toLowerCase() === t.tag.toLowerCase() ? "active" : ""
        }" data-tag="${escapeHtml(t.tag)}">#${escapeHtml(t.tag)} <span class="muted">(${t.count})</span></button>`
    ),
    state.currentTag
      ? `<button type="button" class="link-btn" id="clear-shelf-tag-btn">Clear tag</button>`
      : "",
  ].join("");

  wrap.querySelectorAll(".shelf-tag-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tag = btn.dataset.tag;
      state.currentTag = state.currentTag.toLowerCase() === tag.toLowerCase() ? "" : tag;
      loadShelves();
    });
  });
  const clearBtn = document.getElementById("clear-shelf-tag-btn");
  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      state.currentTag = "";
      loadShelves();
    });
  }
}

function renderCurrentlyReadingStrip() {
  const strip = document.getElementById("currently-reading-strip");
  if (!strip) return;
  const list = state.currentlyReadingBooks || [];
  if (!list.length || state.currentShelf === "currently-reading") {
    strip.classList.add("hidden");
    strip.innerHTML = "";
    return;
  }

  strip.classList.remove("hidden");
  strip.innerHTML = `
    <div class="cr-strip-header">
      <div class="eyebrow" style="margin-bottom: 0;">Currently Reading (${list.length})</div>
      <span class="small muted">Slide progress or tap Finished to rate</span>
    </div>
    <div class="cr-cards">
      ${list
        .map((b) => {
          const pct = Math.max(0, Math.min(100, Number(b.progress_pct || 0)));
          const thumb = b.cover_url
            ? `<div class="cr-thumb" data-cr-open="${b.id}"><img src="${escapeHtml(b.cover_url)}" alt="${escapeHtml(b.title)}" /></div>`
            : `<div class="cr-thumb" data-cr-open="${b.id}">${escapeHtml(b.title)}</div>`;
          return `
            <div class="cr-card" data-cr-id="${b.id}">
              ${thumb}
              <div class="cr-body">
                <div class="cr-title" data-cr-open="${b.id}">${escapeHtml(b.title)}</div>
                <div class="small muted">${escapeHtml(b.author || "Unknown author")}</div>
                <div class="cr-progress-row">
                  <input type="range" class="cr-progress-slider" data-id="${b.id}" min="0" max="100" step="5" value="${pct}" aria-label="Reading progress for ${escapeHtml(b.title)}" />
                  <span class="cr-progress-pct">${pct}%</span>
                </div>
                <div class="cr-actions">
                  <button type="button" class="link-btn cr-notes-btn" data-id="${b.id}">✎ Notes</button>
                  <button type="button" class="btn btn-primary btn-sm cr-finish-btn" data-id="${b.id}">✓ Finished!</button>
                </div>
              </div>
            </div>
          `;
        })
        .join("")}
    </div>
  `;

  const byId = new Map(list.map((b) => [b.id, b]));

  strip.querySelectorAll("[data-cr-open], .cr-notes-btn").forEach((el) => {
    el.addEventListener("click", () => {
      const id = Number(el.dataset.crOpen || el.dataset.id);
      const book = byId.get(id);
      if (book) openBookDetailModal(book);
    });
  });

  strip.querySelectorAll(".cr-progress-slider").forEach((slider) => {
    const pctEl = slider.parentElement.querySelector(".cr-progress-pct");
    slider.addEventListener("input", () => {
      if (pctEl) pctEl.textContent = `${slider.value}%`;
    });
    slider.addEventListener("change", async () => {
      const id = Number(slider.dataset.id);
      const val = Number(slider.value);
      try {
        await api(`/api/books/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ progress_pct: val }),
        });
        const book = byId.get(id);
        if (book) book.progress_pct = val;
        if (val === 100) {
          showToast("100%! Tap Finished to rate & log it.");
        }
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });

  strip.querySelectorAll(".cr-finish-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.id);
      const today = new Date().toISOString().slice(0, 10);
      try {
        const updated = await api(`/api/books/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ shelf: "read", progress_pct: 100, date_read: today }),
        });
        showToast(`Finished "${updated.title}"! Add your rating & notes.`);
        refreshHeaderStats();
        loadShelves();
        openBookDetailModal(updated, { justFinished: true });
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });
}

// ==========================================================================
// Book Detail & Bespoke Rating Modal (Half-Stars, Chillis, Tears, Notes)
// ==========================================================================

const bookDetailState = {
  book: null,
  rating: null,
  spiceRating: null,
  tearsRating: null,
  dnfType: "",
  rereadCount: 0,
  readDates: [],
  tags: [],
};

const SPICE_LABELS = [
  "0 · Closed door / No spice",
  "1 · Glimpses & kisses",
  "2 · Mild / Behind closed doors",
  "3 · Open door / Steamy",
  "4 · Explicit & plentiful",
  "5 · Unhinged / Scorching",
];

const SPICE_SHORT_LABELS = [
  "0 / 5 · Closed door",
  "1 / 5 · Glimpses 🌶️",
  "2 / 5 · Mild 🌶️",
  "3 / 5 · Steamy 🌶️",
  "4 / 5 · Explicit 🌶️",
  "5 / 5 · Scorching 🌶️",
];

const TEARS_SHORT_LABELS = [
  "0 / 5 · Dry eyes",
  "1 / 5 · Misty 💧",
  "2 / 5 · In the feels 💧",
  "3 / 5 · Definitely cried 💧",
  "4 / 5 · Ugly crying 💧",
  "5 / 5 · Destroyed 💧",
];

function renderBookDetailStarScale() {
  const track = document.getElementById("bd-star-track");
  const readout = document.getElementById("bd-star-readout");
  const clearBtn = document.getElementById("bd-star-clear");
  if (!track || !readout) return;

  const r = bookDetailState.rating;
  readout.textContent = r !== null && r > 0 ? `${r} ★` : "Unrated";
  if (clearBtn) clearBtn.classList.toggle("hidden", !(r !== null && r > 0));

  const steps = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5];
  track.innerHTML = steps
    .map((val) => {
      const on = r !== null && val <= r ? "on-gold" : "";
      return `<button type="button" class="oc-seg ${on}" data-val="${val}" title="${val} ★" aria-label="Rate ${val} stars"></button>`;
    })
    .join("");

  track.querySelectorAll(".oc-seg").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = Number(btn.dataset.val);
      bookDetailState.rating = bookDetailState.rating === val ? null : val;
      renderBookDetailStarScale();
    });
  });
}

function renderBookDetailScale(trackId, readoutId, clearBtnId, currentVal, onClass, labels, onSelect) {
  const track = document.getElementById(trackId);
  const readout = document.getElementById(readoutId);
  const clearBtn = document.getElementById(clearBtnId);
  if (!track || !readout) return;

  const isSet = currentVal !== null && currentVal !== undefined;
  readout.textContent = isSet ? labels[currentVal] || `${currentVal} / 5` : "Unrated";
  if (clearBtn) clearBtn.classList.toggle("hidden", !isSet);

  track.innerHTML = [0, 1, 2, 3, 4, 5]
    .map((n) => {
      const on = isSet && n <= currentVal ? onClass : "";
      return `<button type="button" class="oc-seg ${on}" data-val="${n}" title="${escapeHtml(labels[n])}" aria-label="${escapeHtml(labels[n])}"></button>`;
    })
    .join("");

  track.querySelectorAll(".oc-seg").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = Number(btn.dataset.val);
      onSelect(currentVal === val ? null : val);
    });
  });
}

function renderBookDetailWouldReread() {
  const btn = document.getElementById("bd-would-reread-btn");
  if (!btn) return;
  const on = Boolean(bookDetailState.wouldReread);
  btn.classList.toggle("active", on);
  btn.setAttribute("aria-pressed", on ? "true" : "false");
}

function renderBookDetailTags() {
  const listEl = document.getElementById("bd-tags-list");
  if (!listEl) return;
  if (!bookDetailState.tags.length) {
    listEl.innerHTML = "";
    return;
  }
  listEl.innerHTML = bookDetailState.tags
    .map(
      (t, idx) =>
        `<span class="bd-tag-chip">#${escapeHtml(t)} <button type="button" data-remove-tag="${idx}" aria-label="Remove ${escapeHtml(t)}">×</button></span>`
    )
    .join("");
  listEl.querySelectorAll("[data-remove-tag]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.removeTag);
      bookDetailState.tags.splice(idx, 1);
      renderBookDetailTags();
    });
  });
}

function addBookDetailTag(rawTag) {
  const cleaned = String(rawTag || "").trim().replace(/^#/, "");
  if (!cleaned) return;
  if (!bookDetailState.tags.some((t) => t.toLowerCase() === cleaned.toLowerCase())) {
    bookDetailState.tags.push(cleaned);
    renderBookDetailTags();
  }
}

function updateBookDetailShelfSections() {
  const shelf = document.getElementById("bd-shelf").value;
  document.getElementById("bd-progress-row").classList.toggle("hidden", shelf !== "currently-reading");
  document.getElementById("bd-dnf-row").classList.toggle("hidden", shelf !== "dnf");
}

function renderBookDetailDnfType() {
  document.querySelectorAll("#bd-dnf-type-group .chip").forEach((btn) => {
    const active = btn.dataset.dnfType === bookDetailState.dnfType;
    btn.classList.toggle("selected", active);
  });
}

function renderBookDetailRereadLabel() {
  const lbl = document.getElementById("bd-reread-label");
  if (!lbl) return;
  if (bookDetailState.rereadCount > 0) {
    const datesStr = bookDetailState.readDates.length
      ? ` · ${bookDetailState.readDates.slice(-2).join(", ")}`
      : "";
    lbl.textContent = `Read ${bookDetailState.rereadCount + 1}×${datesStr}`;
  } else {
    lbl.textContent = "First read";
  }
}

async function openBookDetailModal(book, opts = {}) {
  bookDetailState.book = book;
  bookDetailState.rating = book.rating !== null && book.rating !== undefined ? Number(book.rating) : null;
  bookDetailState.spiceRating = book.spice_rating !== null && book.spice_rating !== undefined ? Number(book.spice_rating) : null;
  bookDetailState.tearsRating = book.tears_rating !== null && book.tears_rating !== undefined ? Number(book.tears_rating) : null;
  bookDetailState.wouldReread = Boolean(book.would_reread);
  bookDetailState.dnfType = book.dnf_type || "";
  bookDetailState.rereadCount = Number(book.reread_count || 0);
  bookDetailState.readDates = Array.isArray(book.read_dates) ? [...book.read_dates] : [];
  bookDetailState.tags = Array.isArray(book.custom_tags) ? [...book.custom_tags] : [];

  document.getElementById("bd-eyebrow").textContent = opts.justFinished
    ? "Book Finished · Rate & Reflect"
    : "Reading Desk";
  document.getElementById("bd-title").textContent = book.title || "Untitled";
  document.getElementById("bd-author").textContent = book.author || "Unknown author";

  const subBits = [
    book.series_name ? `${book.series_name}${book.series_position ? ` #${book.series_position}` : ""}` : "",
    book.page_count ? `${book.page_count}p` : "",
    book.published_year ? String(book.published_year) : "",
  ].filter(Boolean);
  document.getElementById("bd-submeta").textContent = subBits.join(" · ");

  const coverWrap = document.getElementById("bd-cover-wrap");
  coverWrap.innerHTML = book.cover_url
    ? `<img src="${escapeHtml(book.cover_url)}" alt="${escapeHtml(book.title)}" />`
    : `<span>${escapeHtml(book.title)}</span>`;

  document.getElementById("bd-shelf").value = book.shelf || "to-read";
  document.getElementById("bd-format").value = book.book_format || "";
  const pct = Math.max(0, Math.min(100, Number(book.progress_pct || 0)));
  document.getElementById("bd-progress").value = pct;
  document.getElementById("bd-progress-val").textContent = `${pct}%`;
  document.getElementById("bd-dnf-reason").value = book.dnf_reason || "";
  document.getElementById("bd-date-started").value = (book.date_started || "").slice(0, 10);
  document.getElementById("bd-date-read").value = (book.date_read || "").slice(0, 10);
  document.getElementById("bd-notes").value = book.notes || "";

  // Collapse log drawer by default for calm minimalist view
  const logDrawer = document.getElementById("bd-log-drawer");
  const logBtn = document.getElementById("bd-toggle-log-btn");
  if (logDrawer) logDrawer.classList.add("hidden");
  if (logBtn) {
    logBtn.classList.remove("active");
    logBtn.setAttribute("aria-expanded", "false");
    logBtn.textContent = book.date_read ? `${book.date_read.slice(0, 10)} ▾` : "Dates & Log ▾";
  }

  const blurbWrap = document.getElementById("bd-blurb-wrap");
  if (book.description) {
    blurbWrap.classList.remove("hidden");
    document.getElementById("bd-blurb-text").textContent = book.description;
  } else {
    blurbWrap.classList.add("hidden");
  }

  updateBookDetailShelfSections();
  renderBookDetailDnfType();
  renderBookDetailWouldReread();
  renderBookDetailStarScale();

  const onSpiceSelect = (val) => {
    bookDetailState.spiceRating = val;
    renderBookDetailScale("bd-spice-track", "bd-spice-readout", "bd-spice-clear", val, "on-spice", SPICE_SHORT_LABELS, onSpiceSelect);
  };
  const onTearsSelect = (val) => {
    bookDetailState.tearsRating = val;
    renderBookDetailScale("bd-tears-track", "bd-tears-readout", "bd-tears-clear", val, "on-tears", TEARS_SHORT_LABELS, onTearsSelect);
  };
  renderBookDetailScale("bd-spice-track", "bd-spice-readout", "bd-spice-clear", bookDetailState.spiceRating, "on-spice", SPICE_SHORT_LABELS, onSpiceSelect);
  renderBookDetailScale("bd-tears-track", "bd-tears-readout", "bd-tears-clear", bookDetailState.tearsRating, "on-tears", TEARS_SHORT_LABELS, onTearsSelect);
  renderBookDetailRereadLabel();
  renderBookDetailTags();

  const modal = document.getElementById("book-detail-modal");
  modal.classList.remove("hidden");

  // Load EPUB word stats (if saved locally)
  bookDetailState.wordStats = null;
  bookDetailState.wordFilter = "all";
  if (bookDetailState.wordStatsTimer) {
    clearTimeout(bookDetailState.wordStatsTimer);
    bookDetailState.wordStatsTimer = null;
  }
  const wordsWrap = document.getElementById("bd-words-wrap");
  const wordsMeta = document.getElementById("bd-words-meta");
  const wordsSummary = document.getElementById("bd-words-summary");
  const wordsFilters = document.getElementById("bd-words-filters");
  const wordsList = document.getElementById("bd-words-list");
  if (wordsWrap) {
    if (book.has_epub) {
      wordsWrap.classList.remove("hidden");
      if (wordsMeta) wordsMeta.textContent = "Loading word breakdown…";
      if (wordsSummary) {
        wordsSummary.textContent = "";
        wordsSummary.classList.add("hidden");
      }
      if (wordsFilters) wordsFilters.classList.add("hidden");
      if (wordsList) wordsList.innerHTML = "";
      if (opts.focusWords) {
        setTimeout(() => wordsWrap.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
      }
      loadBookDetailWordStats(book.id, 0);
    } else {
      wordsWrap.classList.add("hidden");
    }
  }

  // Load Kindle highlights for this book in the background
  const clipWrap = document.getElementById("bd-clippings-wrap");
  const clipList = document.getElementById("bd-clippings-list");
  clipWrap.classList.add("hidden");
  clipList.innerHTML = "";
  try {
    const clippings = await api(`/api/books/${book.id}/clippings`);
    if (Array.isArray(clippings) && clippings.length && bookDetailState.book && bookDetailState.book.id === book.id) {
      clipWrap.classList.remove("hidden");
      clipList.innerHTML = clippings
        .slice(0, 8)
        .map((c) => `<blockquote class="bd-clipping-item">“${escapeHtml(c.quote)}”</blockquote>`)
        .join("");
    }
  } catch (_) {}
}

function renderBookDetailWordStats(payload) {
  const wrap = document.getElementById("bd-words-wrap");
  const metaEl = document.getElementById("bd-words-meta");
  const summaryEl = document.getElementById("bd-words-summary");
  const filtersEl = document.getElementById("bd-words-filters");
  const listEl = document.getElementById("bd-words-list");
  if (!wrap || !metaEl || !listEl) return;

  const stats = payload?.stats;
  if (!payload?.has_epub) {
    wrap.classList.add("hidden");
    return;
  }
  wrap.classList.remove("hidden");
  if (!stats || !Array.isArray(stats.words) || !stats.words.length) {
    metaEl.textContent = "No word stats yet — tap Refresh to analyze this EPUB.";
    if (summaryEl) summaryEl.classList.add("hidden");
    if (filtersEl) filtersEl.classList.add("hidden");
    listEl.innerHTML = "";
    return;
  }
  const totalWords = Number(stats.total_words || 0);
  const metaParts = [];
  if (totalWords > 0) metaParts.push(`${totalWords.toLocaleString()} words`);
  if (payload.status === "refining") {
    metaParts.push("Grouping similar words with AI…");
  } else if (stats.llm_refined) {
    metaParts.push("Grouped with AI");
  }
  metaEl.textContent = metaParts.join(" · ");

  if (summaryEl) {
    if (stats.summary) {
      summaryEl.textContent = stats.summary;
      summaryEl.classList.remove("hidden");
    } else {
      summaryEl.textContent = "";
      summaryEl.classList.add("hidden");
    }
  }

  const isNameCat = (c) => c === "character" || c === "place";
  const hasNames = stats.words.some((w) => isNameCat(w.category));
  const hasWords = stats.words.some((w) => !isNameCat(w.category));
  if (filtersEl) {
    if (hasNames && hasWords) {
      filtersEl.classList.remove("hidden");
      filtersEl.querySelectorAll("[data-word-filter]").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.wordFilter === bookDetailState.wordFilter);
      });
    } else {
      filtersEl.classList.add("hidden");
      bookDetailState.wordFilter = "all";
    }
  }

  const filtered = stats.words.filter((w) => {
    if (bookDetailState.wordFilter === "names") return isNameCat(w.category);
    if (bookDetailState.wordFilter === "words") return !isNameCat(w.category);
    return true;
  });

  const maxCount = Math.max(1, ...filtered.map((w) => Number(w.count || 0)));
  listEl.innerHTML = filtered
    .slice(0, 18)
    .map((w) => {
      const count = Number(w.count || 0);
      const pct = Math.max(6, Math.round((count / maxCount) * 100));
      const members = Array.isArray(w.members) ? w.members : [];
      const extraMembers = members.filter(
        (m) => String(m).toLowerCase() !== String(w.label || "").toLowerCase()
      );
      const membersHtml = extraMembers.length
        ? `<span class="bd-word-members">(${escapeHtml(extraMembers.slice(0, 4).join(", "))})</span>`
        : "";
      const catLabel =
        w.category === "character" || w.category === "place" || w.category === "motif"
          ? `<span class="bd-word-cat">${escapeHtml(w.category)}</span>`
          : "";
      return `
        <div class="bd-word-row">
          <div class="bd-word-bar" style="width: ${pct}%;"></div>
          <div class="bd-word-main">
            <span class="bd-word-label">${escapeHtml(w.label)}</span>
            ${catLabel}
            ${membersHtml}
          </div>
          <span class="bd-word-count">${count.toLocaleString()}</span>
        </div>
      `;
    })
    .join("");
}

async function loadBookDetailWordStats(bookId, attempt = 0) {
  try {
    const data = await api(`/api/books/${bookId}/word-stats`);
    if (!bookDetailState.book || bookDetailState.book.id !== bookId) return;
    bookDetailState.wordStats = data;
    renderBookDetailWordStats(data);
    if (data?.status === "refining" && attempt < 5) {
      bookDetailState.wordStatsTimer = setTimeout(() => {
        loadBookDetailWordStats(bookId, attempt + 1);
      }, 3000);
    }
  } catch (err) {
    if (!bookDetailState.book || bookDetailState.book.id !== bookId) return;
    const metaEl = document.getElementById("bd-words-meta");
    if (metaEl) metaEl.textContent = err?.message || "Could not load word stats — tap Refresh to try again.";
  }
}

function closeBookDetailModal() {
  if (bookDetailState.wordStatsTimer) {
    clearTimeout(bookDetailState.wordStatsTimer);
    bookDetailState.wordStatsTimer = null;
  }
  document.getElementById("book-detail-modal")?.classList.add("hidden");
  bookDetailState.book = null;
}

function initBookDetailModal() {
  const modal = document.getElementById("book-detail-modal");
  if (!modal) return;

  document.getElementById("close-book-detail-btn").addEventListener("click", closeBookDetailModal);
  document.getElementById("close-book-detail-backdrop").addEventListener("click", closeBookDetailModal);
  document.getElementById("bd-cancel-btn").addEventListener("click", closeBookDetailModal);

  document.getElementById("bd-shelf").addEventListener("change", updateBookDetailShelfSections);

  document.querySelectorAll("#bd-words-filters [data-word-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      bookDetailState.wordFilter = btn.dataset.wordFilter || "all";
      if (bookDetailState.wordStats) {
        renderBookDetailWordStats(bookDetailState.wordStats);
      }
    });
  });

  const refreshWordsBtn = document.getElementById("bd-words-refresh-btn");
  if (refreshWordsBtn) {
    refreshWordsBtn.addEventListener("click", async () => {
      const current = bookDetailState.book;
      if (!current) return;
      refreshWordsBtn.disabled = true;
      const orig = refreshWordsBtn.textContent;
      refreshWordsBtn.textContent = "Analyzing…";
      try {
        const data = await api(`/api/books/${current.id}/word-stats/refresh`, { method: "POST" });
        if (bookDetailState.book && bookDetailState.book.id === current.id) {
          bookDetailState.wordStats = data;
          renderBookDetailWordStats(data);
        }
        showToast("Word analysis updated.");
      } catch (err) {
        showToast(err.message || "Could not refresh word stats.", "error");
      } finally {
        refreshWordsBtn.disabled = false;
        refreshWordsBtn.textContent = orig;
      }
    });
  }

  document.getElementById("bd-would-reread-btn").addEventListener("click", () => {
    bookDetailState.wouldReread = !bookDetailState.wouldReread;
    renderBookDetailWouldReread();
  });

  document.getElementById("bd-toggle-log-btn").addEventListener("click", () => {
    const drawer = document.getElementById("bd-log-drawer");
    const btn = document.getElementById("bd-toggle-log-btn");
    const open = drawer.classList.toggle("hidden") === false;
    btn.classList.toggle("active", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
  });

  const progressSlider = document.getElementById("bd-progress");
  progressSlider.addEventListener("input", () => {
    document.getElementById("bd-progress-val").textContent = `${progressSlider.value}%`;
  });

  document.getElementById("bd-mark-finished-btn").addEventListener("click", () => {
    document.getElementById("bd-shelf").value = "read";
    progressSlider.value = 100;
    document.getElementById("bd-progress-val").textContent = "100%";
    const dateReadInput = document.getElementById("bd-date-read");
    if (!dateReadInput.value) {
      dateReadInput.value = new Date().toISOString().slice(0, 10);
    }
    updateBookDetailShelfSections();
    showToast("Marked finished! Add your rating & tap Save.");
  });

  document.querySelectorAll("#bd-dnf-type-group .chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.dnfType;
      bookDetailState.dnfType = bookDetailState.dnfType === next ? "" : next;
      renderBookDetailDnfType();
    });
  });

  document.querySelectorAll(".bd-dnf-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById("bd-dnf-reason");
      const reason = btn.dataset.reason;
      input.value = input.value.trim() ? `${input.value.trim()}; ${reason}` : reason;
    });
  });

  document.getElementById("bd-star-clear").addEventListener("click", () => {
    bookDetailState.rating = null;
    renderBookDetailStarScale();
  });

  document.getElementById("bd-spice-clear").addEventListener("click", () => {
    bookDetailState.spiceRating = null;
    const onSpiceSelect = (val) => {
      bookDetailState.spiceRating = val;
      renderBookDetailScale("bd-spice-track", "bd-spice-readout", "bd-spice-clear", val, "on-spice", SPICE_SHORT_LABELS, onSpiceSelect);
    };
    renderBookDetailScale("bd-spice-track", "bd-spice-readout", "bd-spice-clear", null, "on-spice", SPICE_SHORT_LABELS, onSpiceSelect);
  });

  document.getElementById("bd-tears-clear").addEventListener("click", () => {
    bookDetailState.tearsRating = null;
    const onTearsSelect = (val) => {
      bookDetailState.tearsRating = val;
      renderBookDetailScale("bd-tears-track", "bd-tears-readout", "bd-tears-clear", val, "on-tears", TEARS_SHORT_LABELS, onTearsSelect);
    };
    renderBookDetailScale("bd-tears-track", "bd-tears-readout", "bd-tears-clear", null, "on-tears", TEARS_SHORT_LABELS, onTearsSelect);
  });

  document.getElementById("bd-log-reread-btn").addEventListener("click", () => {
    bookDetailState.rereadCount += 1;
    const today = new Date().toISOString().slice(0, 10);
    bookDetailState.readDates.push(today);
    document.getElementById("bd-date-read").value = today;
    document.getElementById("bd-shelf").value = "read";
    updateBookDetailShelfSections();
    renderBookDetailRereadLabel();
    showToast(`Logged re-read #${bookDetailState.rereadCount}!`);
  });

  const tagInput = document.getElementById("bd-tag-input");
  document.getElementById("bd-add-tag-btn").addEventListener("click", () => {
    addBookDetailTag(tagInput.value);
    tagInput.value = "";
    tagInput.focus();
  });
  tagInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      addBookDetailTag(tagInput.value);
      tagInput.value = "";
    }
  });
  document.querySelectorAll(".bd-tag-suggest").forEach((btn) => {
    btn.addEventListener("click", () => addBookDetailTag(btn.dataset.tag));
  });

  document.getElementById("bd-save-btn").addEventListener("click", async () => {
    if (!bookDetailState.book) return;
    const btn = document.getElementById("bd-save-btn");
    btn.disabled = true;
    btn.textContent = "Saving…";
    try {
      const payload = {
        shelf: document.getElementById("bd-shelf").value,
        book_format: document.getElementById("bd-format").value,
        progress_pct: Number(document.getElementById("bd-progress").value || 0),
        date_started: document.getElementById("bd-date-started").value || "",
        date_read: document.getElementById("bd-date-read").value || "",
        rating: bookDetailState.rating === null ? 0 : bookDetailState.rating,
        spice_rating: bookDetailState.spiceRating === null ? -1 : bookDetailState.spiceRating,
        tears_rating: bookDetailState.tearsRating === null ? -1 : bookDetailState.tearsRating,
        would_reread: Boolean(bookDetailState.wouldReread),
        reread_count: bookDetailState.rereadCount,
        read_dates: bookDetailState.readDates,
        dnf_type: bookDetailState.dnfType,
        dnf_reason: document.getElementById("bd-dnf-reason").value.trim(),
        custom_tags: bookDetailState.tags,
        notes: document.getElementById("bd-notes").value.trim(),
      };
      await api(`/api/books/${bookDetailState.book.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      closeBookDetailModal();
      showToast("Saved!");
      refreshHeaderStats();
      loadShelves();
      if (state.activeTab === "profile") loadProfile();
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Save";
    }
  });
}

// ==========================================================================
// Release Radar Notifications (Next-in-Series & Favorite Author Releases)
// ==========================================================================

function updateReleaseRadarBadge(unreadCount) {
  state.releaseUnreadCount = Number(unreadCount || 0);
  const badge = document.getElementById("release-radar-badge");
  if (!badge) return;
  if (state.releaseUnreadCount > 0) {
    badge.textContent = String(state.releaseUnreadCount);
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }
}

function renderReleaseRadarList() {
  const listEl = document.getElementById("release-radar-list");
  const lastEl = document.getElementById("release-radar-last-checked");
  if (!listEl) return;

  if (lastEl) {
    if (state.releaseLastCheckedAt) {
      const dt = new Date(state.releaseLastCheckedAt);
      lastEl.textContent = Number.isNaN(dt.getTime())
        ? "Checked recently"
        : `Last checked ${dt.toLocaleDateString()} ${dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
    } else {
      lastEl.textContent = "Not checked yet — tap Check Now to scan your series & authors";
    }
  }

  const alerts = state.releaseAlerts || [];
  if (!alerts.length) {
    listEl.innerHTML = `<p class="small muted">No new series installments or author releases right now. Tap <strong>↻ Check Now</strong> to scan your library!</p>`;
    return;
  }

  listEl.innerHTML = alerts
    .map((a) => {
      const isSeries = a.alert_type === "series_next";
      const typeLabel = isSeries ? "Next in Series" : "New Author Release";
      const cover = a.cover_url
        ? `<div class="release-alert-cover"><img src="${escapeHtml(a.cover_url)}" alt="${escapeHtml(a.title)}" loading="lazy" /></div>`
        : `<div class="release-alert-cover">${escapeHtml(a.title)}</div>`;
      return `
        <div class="release-alert-card ${a.status === "new" ? "is-new" : ""}" data-alert-id="${a.id}">
          ${cover}
          <div class="release-alert-body">
            <span class="release-alert-type">${typeLabel}</span>
            <div class="release-alert-title">${escapeHtml(a.title)}</div>
            <div class="small muted">${escapeHtml(a.author || "Unknown author")}</div>
            <div class="release-alert-trigger">${escapeHtml(a.trigger_label || "")}</div>
            <div class="release-alert-actions">
              <button type="button" class="btn btn-primary btn-sm release-add-tbr-btn" data-id="${a.id}">+ Add to TBR</button>
              <button type="button" class="btn btn-ghost btn-sm release-dismiss-btn" data-id="${a.id}">Dismiss</button>
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  listEl.querySelectorAll(".release-add-tbr-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.id);
      btn.disabled = true;
      btn.textContent = "Adding…";
      try {
        const res = await api(`/api/releases/${id}/add-tbr`, { method: "POST" });
        showToast(`Added "${res.book.title}" to To Be Read!`);
        state.releaseAlerts = state.releaseAlerts.filter((x) => x.id !== id);
        renderReleaseRadarList();
        refreshHeaderStats();
        if (state.activeTab === "shelves") loadShelves();
      } catch (err) {
        showToast(err.message, true);
        btn.disabled = false;
        btn.textContent = "+ Add to TBR";
      }
    });
  });

  listEl.querySelectorAll(".release-dismiss-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.id);
      try {
        await api(`/api/releases/${id}/dismiss`, { method: "POST" });
        state.releaseAlerts = state.releaseAlerts.filter((x) => x.id !== id);
        renderReleaseRadarList();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });
}

async function loadReleaseAlerts() {
  try {
    const data = await api("/api/releases");
    state.releaseAlerts = Array.isArray(data.alerts) ? data.alerts : [];
    state.releaseLastCheckedAt = data.last_checked_at || "";
    updateReleaseRadarBadge(data.unread_count || 0);
    renderReleaseRadarList();
  } catch (_) {}
}

function initReleaseRadar() {
  const openBtn = document.getElementById("open-release-radar-btn");
  const modal = document.getElementById("release-radar-modal");
  if (!openBtn || !modal) return;

  const closeModal = () => modal.classList.add("hidden");
  document.getElementById("close-release-radar-btn").addEventListener("click", closeModal);
  document.getElementById("close-release-radar-backdrop").addEventListener("click", closeModal);

  openBtn.addEventListener("click", async () => {
    modal.classList.remove("hidden");
    await loadReleaseAlerts();
    if (state.releaseUnreadCount > 0) {
      api("/api/releases/mark-seen", { method: "POST" })
        .then(() => updateReleaseRadarBadge(0))
        .catch(() => {});
    }
  });

  const checkBtn = document.getElementById("release-radar-check-btn");
  checkBtn.addEventListener("click", async () => {
    checkBtn.disabled = true;
    checkBtn.textContent = "Scanning…";
    try {
      const res = await api("/api/releases/check", { method: "POST" });
      state.releaseAlerts = Array.isArray(res.alerts) ? res.alerts : [];
      state.releaseLastCheckedAt = res.last_checked_at || "";
      updateReleaseRadarBadge(res.unread_count || 0);
      renderReleaseRadarList();
      if (res.new_alerts > 0) {
        showToast(`Found ${res.new_alerts} new release${res.new_alerts === 1 ? "" : "s"}!`);
      } else {
        showToast(`Checked ${res.checked_series} series & ${res.checked_authors} authors — all caught up!`);
      }
    } catch (err) {
      showToast(err.message, true);
    } finally {
      checkBtn.disabled = false;
      checkBtn.textContent = "↻ Check Now";
    }
  });

  // Load badge count gently on boot
  loadReleaseAlerts();
}
