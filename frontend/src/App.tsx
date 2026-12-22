/**
 * FOIR reader application shell.
 *
 * Reproduces the legacy `app/static/index.html` body exactly: the E-Ink
 * masthead, the five tab panels (each view owns its own
 * `<section id="tab-…" class="tab-panel">`), the personalized colophon, the
 * five root-mounted modals, and the transient toast. Boot wiring lives in
 * `initStateLayer()` so the shell stays a pure description of the page.
 */

import { useEffect } from "preact/hooks";

import { Header } from "./components/Header";
import { InstallAppBanner } from "./components/InstallAppBanner";
import { Toast } from "./components/Toast";
import { AddBookModal } from "./components/modals/AddBookModal";
import { BookDetailModal } from "./components/modals/BookDetailModal";
import { ChangeRequestModal } from "./components/modals/ChangeRequestModal";
import { EpubReaderModal } from "./components/modals/EpubReaderModal";
import { InstallAppModal } from "./components/modals/InstallAppModal";
import { ReleaseRadarModal } from "./components/modals/ReleaseRadarModal";
import { SaveMoodModal } from "./components/modals/SaveMoodModal";
import { initStateLayer, readerSettings } from "./state";
import { DiscoverView } from "./views/DiscoverView";
import { ProfileView } from "./views/ProfileView";
import { SettingsView } from "./views/SettingsView";
import { ShelvesView } from "./views/ShelvesView";
import { SwipeView } from "./views/SwipeView";

/** Colophon line, personalized exactly like `applyPersonalization()` did. */
function colophonLeft(readerName: string): string {
  const name = readerName.trim();
  return name ? `EX LIBRIS ${name.toUpperCase()} · FOIR` : "FOIR · FUCK OFF, I'M READING";
}

export function App() {
  useEffect(() => initStateLayer(), []);

  const readerName = readerSettings.value?.reader_name ?? "";

  return (
    <>
      <Header />

      <main class="container">
        <InstallAppBanner />
        <SwipeView />
        <DiscoverView />
        <ShelvesView />
        <ProfileView />
        <SettingsView />
      </main>

      <footer class="colophon">
        <div class="colophon-inner">
          <span id="colophon-left">{colophonLeft(readerName)}</span>
          <span class="colophon-folio">— ❦ —</span>
          <span>E-Ink Edition · Do Not Disturb</span>
        </div>
      </footer>

      <AddBookModal />
      <SaveMoodModal />
      <ChangeRequestModal />
      <BookDetailModal />
      <EpubReaderModal />
      <ReleaseRadarModal />
      <InstallAppModal />

      <Toast />
    </>
  );
}

export default App;
