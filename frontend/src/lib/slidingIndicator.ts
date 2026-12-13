/**
 * Smooth sliding-pill / underline indicators for tabs and segmented controls.
 *
 * Direct, typed port of `syncSlidingIndicator` / `syncAllSlidingIndicators`
 * from `app/static/app.js`. The DOM contract is intentionally identical:
 * the indicator is a `<span class="sliding-indicator">` prepended to the
 * container, positioned with translate3d, and marked `is-instant` for the
 * first paint so it never animates in from (0, 0).
 */

export type SlidingIndicatorMode = "pill" | "underline";

export interface SlidingIndicatorOptions {
  mode?: SlidingIndicatorMode;
  insetX?: number;
  instant?: boolean;
}

export function syncSlidingIndicator(
  container: HTMLElement | null,
  activeSelector: string,
  opts: SlidingIndicatorOptions = {},
): void {
  if (!container) return;
  const { mode = "pill", insetX = 0, instant = false } = opts;
  const active = container.querySelector<HTMLElement>(activeSelector);
  let indicator = container.querySelector<HTMLElement>(":scope > .sliding-indicator");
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
    // Force layout so the initial snap never animates from (0, 0)
    void indicator.offsetWidth;
    container.dataset.sliderReady = "1";
    requestAnimationFrame(() => {
      indicator.classList.remove("is-instant");
    });
  }
}

export interface SyncAllSlidingIndicatorsOptions {
  instant?: boolean;
}

export function syncAllSlidingIndicators(
  opts: SyncAllSlidingIndicatorsOptions = {},
): void {
  const { instant = false } = opts;
  const navTabs = document.querySelector<HTMLElement>(".nav-tabs");
  if (navTabs) {
    const isMobileNav =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(max-width: 768px)").matches;
    const activeTab = navTabs.querySelector<HTMLElement>(".nav-tab.active");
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
    document.querySelector<HTMLElement>(".discover-mode-switch"),
    ".discover-mode-btn.active",
    { mode: "pill", instant },
  );
  syncSlidingIndicator(
    document.getElementById("shelf-filters"),
    ".filter-pill[data-shelf].active",
    { mode: "pill", instant },
  );
  syncSlidingIndicator(
    document.getElementById("trope-tabs"),
    ".trope-tab.active",
    { mode: "underline", instant },
  );
}
