/**
 * Shared Household Buddy Reads & Profile Overlap Discovery panel (`#shelves/buddy`).
 *
 * Brings household readers together while honoring privacy controls:
 * - Active & completed Buddy Read sessions with live member progress bars,
 *   one-tap launch into the offline EPUB reader, and spoiler-safe check-in notes.
 * - Household Taste Compatibility cards (overlap %, shared authors & tropes).
 * - Shared TBR ("Ready for a Buddy Read"), Shared Reading, Mutual Favorites,
 *   and personalized shelf recommendations from household readers.
 */

import { Fragment } from "preact";
import { useEffect, useMemo, useState } from "preact/hooks";

import apiClient from "../api/client";
import type {
  Book,
  BuddyRead,
  BuddyReadNote,
  OverlapBook,
} from "../api/types";
import BookCover, { cleanAuthorDisplay } from "./BookCover";
import { showToast } from "../state/app";
import {
  buddyError,
  buddyLoaded,
  buddyLoading,
  buddyReads,
  createBuddyRead,
  deleteBuddyReadCheckIn,
  householdOverlaps,
  joinHouseholdBuddyRead,
  loadBuddyAndOverlaps,
  postBuddyReadCheckIn,
  updateHouseholdBuddyRead,
} from "../state/buddy";
import { openEpubReader } from "../state/reader";
import { books as shelfBooks, loadShelves } from "../state/shelves";

/** Pure helper determining whether a check-in note should stay spoiler-blurred. */
export function isNoteSpoilerHidden(
  note: Pick<BuddyReadNote, "id" | "spoiler_locked">,
  revealedIds: ReadonlySet<number>,
): boolean {
  return Boolean(note.spoiler_locked) && !revealedIds.has(note.id);
}

/* ------------------------------------------------------------------ */
/* Buddy Read Session Card                                             */
/* ------------------------------------------------------------------ */

function BuddyReadCard({ item }: { item: BuddyRead }) {
  const [joining, setJoining] = useState(false);
  const [openingReader, setOpeningReader] = useState(false);
  const [progressDraft, setProgressDraft] = useState<number>(item.my_progress_pct);
  const [savingProgress, setSavingProgress] = useState(false);

  const [noteText, setNoteText] = useState("");
  const [noteChapter, setNoteChapter] = useState("");
  const [noteQuote, setNoteQuote] = useState("");
  const [postingNote, setPostingNote] = useState(false);
  const [revealedSpoilers, setRevealedSpoilers] = useState<Set<number>>(
    () => new Set(),
  );

  useEffect(() => {
    setProgressDraft(item.my_progress_pct);
  }, [item.my_progress_pct]);

  const handleJoin = async () => {
    if (joining) return;
    setJoining(true);
    try {
      await joinHouseholdBuddyRead(item.id);
      void loadShelves();
    } finally {
      setJoining(false);
    }
  };

  const handleSaveProgress = async () => {
    if (savingProgress) return;
    setSavingProgress(true);
    try {
      await updateHouseholdBuddyRead(item.id, { progress_pct: progressDraft });
      showToast(`Updated buddy-read progress to ${progressDraft}%.`);
    } finally {
      setSavingProgress(false);
    }
  };

  const handleToggleCompleted = async () => {
    const nextStatus = item.status === "completed" ? "active" : "completed";
    await updateHouseholdBuddyRead(item.id, { status: nextStatus });
    showToast(
      nextStatus === "completed"
        ? `Marked "${item.title}" buddy read completed!`
        : `Reopened "${item.title}" buddy read.`,
    );
  };

  const handleOpenInReader = async () => {
    if (openingReader) return;
    setOpeningReader(true);
    try {
      let activeItem = item;
      if (!activeItem.joined) {
        const joined = await joinHouseholdBuddyRead(item.id);
        if (joined) activeItem = joined;
      }
      const targetBookId = activeItem.my_book_id;
      if (!targetBookId) {
        showToast("Join this buddy read to link its EPUB to your shelf first.", true);
        return;
      }
      let targetBook: Book | undefined = shelfBooks.value.find(
        (b) => b.id === targetBookId,
      );
      if (!targetBook) {
        const all = await apiClient.books.list({ shelf: "all" });
        targetBook = all.find((b) => b.id === targetBookId);
      }
      if (!targetBook || !targetBook.has_epub) {
        showToast("No saved EPUB is attached to this book yet.", true);
        return;
      }
      openEpubReader(targetBook);
    } catch {
      showToast("Couldn't open this book in the EPUB reader.", true);
    } finally {
      setOpeningReader(false);
    }
  };

  const handlePostNote = async (event: Event) => {
    event.preventDefault();
    if (!noteText.trim() || postingNote) return;
    setPostingNote(true);
    try {
      const created = await postBuddyReadCheckIn(item.id, {
        note: noteText.trim(),
        progress_pct: progressDraft,
        chapter_label: noteChapter.trim(),
        quote: noteQuote.trim(),
      });
      if (created) {
        setNoteText("");
        setNoteChapter("");
        setNoteQuote("");
      }
    } finally {
      setPostingNote(false);
    }
  };

  const revealSpoiler = (noteId: number) => {
    setRevealedSpoilers((prev) => {
      const next = new Set(prev);
      next.add(noteId);
      return next;
    });
  };

  return (
    <article class="card buddy-read-card" data-buddy-read-id={item.id}>
      <div class="buddy-card-top">
        <BookCover
          title={item.title}
          author={item.author}
          coverUrl={item.cover_url}
          variant="shelf"
          fallback="cloth"
          alt={item.title}
          loading="lazy"
        />

        <div class="buddy-card-head">
          <div class="row-between" style={{ gap: "0.5rem" }}>
            <span class="eyebrow" style={{ marginBottom: "0.2rem" }}>
              {item.status === "completed" ? "Completed Buddy Read" : "Active Buddy Read"}
            </span>
            {item.target_date ? (
              <span class="mini-pill">Target: {item.target_date}</span>
            ) : null}
          </div>
          <h4 class="buddy-card-title">{item.title}</h4>
          <div class="small muted">
            {cleanAuthorDisplay(item.author) || "Unknown author"}
          </div>

          <div class="buddy-card-actions">
            {!item.joined ? (
              <button
                type="button"
                class="btn btn-primary btn-sm"
                disabled={joining}
                onClick={() => void handleJoin()}
              >
                {joining ? "Joining…" : "+ Join Buddy Read"}
              </button>
            ) : null}

            {item.has_epub ? (
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                disabled={openingReader}
                onClick={() => void handleOpenInReader()}
              >
                {openingReader ? "Opening…" : "📖 Read Together"}
              </button>
            ) : null}

            <button
              type="button"
              class="btn btn-ghost btn-sm"
              onClick={() => void handleToggleCompleted()}
            >
              {item.status === "completed" ? "Reopen" : "Mark Complete"}
            </button>
          </div>
        </div>
      </div>

      {/* Side-by-side Household Progress */}
      <div class="buddy-members-section">
        <div class="field-label" style={{ marginBottom: "0.45rem" }}>
          Household Progress ({item.members.length})
        </div>
        <div class="buddy-member-bars">
          {item.members.map((m) => (
            <div class="buddy-member-row" key={m.user_id}>
              <div class="row-between small">
                <span>
                  <strong>{m.display_name}</strong>
                  {m.is_me ? " (You)" : ""}
                  {m.status === "invited" ? (
                    <span class="muted"> · invited</span>
                  ) : m.current_chapter ? (
                    <span class="muted"> · {m.current_chapter}</span>
                  ) : null}
                </span>
                <span class="buddy-pct-label">{m.progress_pct}%</span>
              </div>
              <div class="buddy-progress-track">
                <div
                  class={m.is_me ? "buddy-progress-fill is-me" : "buddy-progress-fill"}
                  style={{ width: `${Math.max(2, Math.min(100, m.progress_pct))}%` }}
                />
              </div>
            </div>
          ))}
        </div>

        {item.joined && item.status === "active" ? (
          <div class="buddy-progress-editor">
            <label class="small muted" for={`buddy-pct-${item.id}`}>
              Your progress: <strong>{progressDraft}%</strong>
            </label>
            <input
              id={`buddy-pct-${item.id}`}
              type="range"
              min={0}
              max={100}
              value={progressDraft}
              onInput={(e) => setProgressDraft(Number(e.currentTarget.value))}
            />
            <button
              type="button"
              class="btn btn-secondary btn-sm"
              disabled={savingProgress || progressDraft === item.my_progress_pct}
              onClick={() => void handleSaveProgress()}
            >
              {savingProgress ? "Saving…" : "Update %"}
            </button>
          </div>
        ) : null}
      </div>

      {/* Spoiler-Safe Check-In Notes */}
      <div class="buddy-notes-section">
        <div class="field-label" style={{ marginBottom: "0.45rem" }}>
          Spoiler-Safe Check-Ins ({item.notes.length})
        </div>

        {item.notes.length === 0 ? (
          <p class="small muted" style={{ margin: "0 0 0.6rem" }}>
            Drop a reaction stamped with your current % — notes ahead of another reader's
            place stay automatically blurred until they catch up.
          </p>
        ) : (
          <div class="buddy-notes-list">
            {item.notes.map((n) => {
              const hidden = isNoteSpoilerHidden(n, revealedSpoilers);
              return (
                <div
                  key={n.id}
                  class={`buddy-note-item${hidden ? " is-spoiler-locked" : ""}`}
                >
                  <div class="row-between small muted">
                    <span>
                      <strong>{n.display_name}</strong> · at {n.progress_pct}%
                      {n.chapter_label ? ` (${n.chapter_label})` : ""}
                    </span>
                    {n.is_mine ? (
                      <button
                        type="button"
                        class="link-btn small"
                        onClick={() => void deleteBuddyReadCheckIn(item.id, n.id)}
                      >
                        Remove
                      </button>
                    ) : null}
                  </div>

                  {hidden ? (
                    <div class="buddy-spoiler-shield">
                      <span>
                        Spoiler-locked until you reach {n.progress_pct}% (you're at{" "}
                        {item.my_progress_pct}%).
                      </span>
                      <button
                        type="button"
                        class="link-btn small"
                        onClick={() => revealSpoiler(n.id)}
                      >
                        Reveal anyway
                      </button>
                    </div>
                  ) : (
                    <Fragment>
                      {n.quote ? (
                        <blockquote class="buddy-note-quote">“{n.quote}”</blockquote>
                      ) : null}
                      <p class="buddy-note-text">{n.note}</p>
                    </Fragment>
                  )}
                </div>
              );
            })}
          </div>
        )}

        <form class="buddy-note-form" onSubmit={(e) => void handlePostNote(e)}>
          <div class="buddy-note-inputs">
            <input
              type="text"
              placeholder={`Share a spoiler-safe check-in at ${progressDraft}%…`}
              value={noteText}
              onInput={(e) => setNoteText(e.currentTarget.value)}
            />
            <input
              type="text"
              style={{ maxWidth: "150px" }}
              placeholder="Chapter (opt)"
              value={noteChapter}
              onInput={(e) => setNoteChapter(e.currentTarget.value)}
            />
            <button
              type="submit"
              class="btn btn-primary btn-sm"
              disabled={postingNote || !noteText.trim()}
            >
              {postingNote ? "Posting…" : "Post Check-In"}
            </button>
          </div>
        </form>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* Overlap Book Row                                                    */
/* ------------------------------------------------------------------ */

function OverlapBookTile({
  book,
  mode,
  onStartBuddy,
  onAddToTbr,
}: {
  book: OverlapBook;
  mode: "shared_tbr" | "shared_reading" | "mutual_fav" | "recommendation";
  onStartBuddy: (book: OverlapBook) => Promise<void>;
  onAddToTbr: (book: OverlapBook) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);

  const readerSummary = book.other_readers
    .map((r) => {
      if (mode === "mutual_fav" || mode === "recommendation") {
        return r.rating ? `${r.display_name} (${r.rating}★)` : r.display_name;
      }
      if (mode === "shared_reading" && r.progress_pct > 0) {
        return `${r.display_name} (${r.progress_pct}%)`;
      }
      return r.display_name;
    })
    .join(", ");

  return (
    <div class="buddy-overlap-tile">
      <BookCover
        title={book.title}
        author={book.author}
        coverUrl={book.cover_url}
        variant="shelf"
        fallback="cloth"
        alt={book.title}
        loading="lazy"
      />
      <div class="buddy-overlap-info">
        <div class="buddy-overlap-title">{book.title}</div>
        <div class="small muted">{cleanAuthorDisplay(book.author)}</div>
        <div class="buddy-overlap-readers small">
          {mode === "shared_tbr"
            ? `Also on TBR: ${readerSummary}`
            : mode === "shared_reading"
              ? `Reading with: ${readerSummary}`
              : mode === "mutual_fav"
                ? `Loved by: ${readerSummary}${book.my_rating ? ` · You: ${book.my_rating}★` : ""}`
                : `5★ pick from ${readerSummary}`}
        </div>
        {book.matched_tropes?.length ? (
          <div class="buddy-overlap-chips">
            {book.matched_tropes.map((t) => (
              <span key={t} class="mini-pill">
                {t}
              </span>
            ))}
          </div>
        ) : null}
        <div class="buddy-overlap-actions">
          {book.active_buddy_read_id ? (
            <span class="verified-tag">✦ Active Buddy Read</span>
          ) : mode === "shared_tbr" || mode === "shared_reading" ? (
            <button
              type="button"
              class="btn btn-primary btn-sm"
              disabled={busy}
              onClick={() => {
                setBusy(true);
                void onStartBuddy(book).finally(() => setBusy(false));
              }}
            >
              {busy ? "Starting…" : "✦ Start Buddy Read"}
            </button>
          ) : mode === "recommendation" && !book.my_book_id ? (
            <button
              type="button"
              class="btn btn-secondary btn-sm"
              disabled={busy}
              onClick={() => {
                setBusy(true);
                void onAddToTbr(book).finally(() => setBusy(false));
              }}
            >
              {busy ? "Adding…" : "+ Add to TBR"}
            </button>
          ) : null}
          {book.has_epub ? <span class="mini-pill">EPUB ready</span> : null}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Main Panel                                                          */
/* ------------------------------------------------------------------ */

export function BuddyReadsPanel({ search = "" }: { search?: string }) {
  const [startOpen, setStartOpen] = useState(false);
  const [selectedBookId, setSelectedBookId] = useState<string>("");
  const [customTitle, setCustomTitle] = useState("");
  const [customAuthor, setCustomAuthor] = useState("");
  const [targetDate, setTargetDate] = useState("");
  const [inviteIds, setInviteIds] = useState<number[]>([]);
  const [creating, setCreating] = useState(false);

  const overlaps = householdOverlaps.value;
  const reads = buddyReads.value;
  const loading = buddyLoading.value;
  const loaded = buddyLoaded.value;
  const error = buddyError.value;
  const myBooks = shelfBooks.value;
  const q = search.trim().toLowerCase();

  useEffect(() => {
    if (!buddyLoaded.value && !buddyLoading.value) {
      void loadBuddyAndOverlaps({ quiet: true });
    }
  }, []);

  const filteredReads = useMemo(() => {
    if (!q) return reads;
    return reads.filter((r) =>
      [r.title, r.author, r.series_name].some((v) =>
        String(v || "").toLowerCase().includes(q),
      ),
    );
  }, [reads, q]);

  const handleStartFromOverlap = async (book: OverlapBook) => {
    await createBuddyRead({
      book_id: book.my_book_id,
      title: book.title,
      author: book.author,
      isbn: book.isbn,
      cover_url: book.cover_url,
      series_name: book.series_name,
      series_position: book.series_position,
      invite_user_ids: book.other_readers.map((r) => r.user_id),
    });
  };

  const handleAddRecommendationToTbr = async (book: OverlapBook) => {
    try {
      await apiClient.books.create({
        title: book.title,
        author: book.author,
        isbn: book.isbn,
        cover_url: book.cover_url,
        shelf: "to-read",
        series_name: book.series_name,
        series_position: book.series_position,
        source_origin: "household-overlap",
      });
      showToast(`Added "${book.title}" to your TBR!`);
      void loadBuddyAndOverlaps({ quiet: true });
    } catch {
      showToast("Couldn't add that book to TBR.", true);
    }
  };

  const handleCreateCustomBuddyRead = async (event: Event) => {
    event.preventDefault();
    if (creating) return;
    const bookIdNum = selectedBookId ? Number(selectedBookId) : null;
    if (!bookIdNum && !customTitle.trim()) {
      showToast("Choose a book from your shelves or enter a title.", true);
      return;
    }
    setCreating(true);
    try {
      const created = await createBuddyRead({
        book_id: bookIdNum,
        title: bookIdNum ? "" : customTitle.trim(),
        author: bookIdNum ? "" : customAuthor.trim(),
        target_date: targetDate.trim(),
        invite_user_ids: inviteIds,
      });
      if (created) {
        setStartOpen(false);
        setSelectedBookId("");
        setCustomTitle("");
        setCustomAuthor("");
        setTargetDate("");
        setInviteIds([]);
      }
    } finally {
      setCreating(false);
    }
  };

  const toggleInvite = (uid: number) => {
    setInviteIds((prev) =>
      prev.includes(uid) ? prev.filter((id) => id !== uid) : [...prev, uid],
    );
  };

  return (
    <div class="buddy-reads-panel stack" id="buddy-reads-panel">
      {/* Hero */}
      <div class="card buddy-hero-card">
        <div class="row-between" style={{ gap: "1rem", flexWrap: "wrap" }}>
          <div>
            <div class="eyebrow" style={{ marginBottom: "0.2rem" }}>
              Household Reading Circle
            </div>
            <h3>Buddy Reads &amp; Taste Overlap</h3>
            <p class="muted small" style={{ margin: "0.25rem 0 0" }}>
              Discover shared TBR books, compare taste compatibility across household profiles,
              and read together with spoiler-safe progress check-ins.
            </p>
          </div>
          <div class="buddy-hero-actions">
            <button
              type="button"
              id="buddy-start-toggle-btn"
              class="btn btn-primary btn-sm"
              onClick={() => setStartOpen((v) => !v)}
            >
              {startOpen ? "Close Form" : "+ Start Buddy Read"}
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              disabled={loading}
              onClick={() => void loadBuddyAndOverlaps()}
            >
              {loading ? "Refreshing…" : "↻ Refresh"}
            </button>
          </div>
        </div>

        {startOpen ? (
          <form
            id="buddy-start-form"
            class="buddy-start-form stack"
            onSubmit={(e) => void handleCreateCustomBuddyRead(e)}
          >
            <div class="two-col">
              <div class="field-group">
                <label class="field-label" for="buddy-book-select">
                  Pick from Your Shelves
                </label>
                <select
                  id="buddy-book-select"
                  value={selectedBookId}
                  onChange={(e) => setSelectedBookId(e.currentTarget.value)}
                >
                  <option value="">— Or enter a title below —</option>
                  {myBooks.slice(0, 120).map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.title}
                      {b.author ? ` — ${cleanAuthorDisplay(b.author)}` : ""}
                    </option>
                  ))}
                </select>
              </div>
              <div class="field-group">
                <label class="field-label" for="buddy-target-date">
                  Target Finish Date (optional)
                </label>
                <input
                  id="buddy-target-date"
                  type="date"
                  value={targetDate}
                  onInput={(e) => setTargetDate(e.currentTarget.value)}
                />
              </div>
            </div>

            {!selectedBookId ? (
              <div class="two-col">
                <div class="field-group">
                  <label class="field-label" for="buddy-custom-title">
                    Book Title
                  </label>
                  <input
                    id="buddy-custom-title"
                    type="text"
                    placeholder="e.g. Fourth Wing"
                    value={customTitle}
                    onInput={(e) => setCustomTitle(e.currentTarget.value)}
                  />
                </div>
                <div class="field-group">
                  <label class="field-label" for="buddy-custom-author">
                    Author (optional)
                  </label>
                  <input
                    id="buddy-custom-author"
                    type="text"
                    placeholder="e.g. Rebecca Yarros"
                    value={customAuthor}
                    onInput={(e) => setCustomAuthor(e.currentTarget.value)}
                  />
                </div>
              </div>
            ) : null}

            {overlaps && overlaps.members.length > 0 ? (
              <div class="field-group">
                <label class="field-label">Invite Household Readers</label>
                <div class="buddy-invite-pills">
                  {overlaps.members.map((m) => (
                    <label key={m.user_id} class="checkbox-pill">
                      <input
                        type="checkbox"
                        checked={inviteIds.includes(m.user_id)}
                        onChange={() => toggleInvite(m.user_id)}
                      />
                      <span>{m.display_name}</span>
                    </label>
                  ))}
                </div>
              </div>
            ) : null}

            <div class="row-between">
              <span class="small muted">
                Shared EPUBs link automatically for everyone who joins.
              </span>
              <button
                type="submit"
                id="buddy-create-submit-btn"
                class="btn btn-primary btn-sm"
                disabled={creating}
              >
                {creating ? "Starting…" : "Start Buddy Read"}
              </button>
            </div>
          </form>
        ) : null}
      </div>

      {error && !loading ? <div class="banner banner-error">{error}</div> : null}

      {/* Active & Completed Buddy Reads */}
      {filteredReads.length > 0 ? (
        <section class="stack" id="buddy-reads-active-section">
          <div class="series-section-heading">
            <h3>Household Buddy Reads</h3>
            <span class="small muted">
              {filteredReads.length} {filteredReads.length === 1 ? "session" : "sessions"}
            </span>
          </div>
          <div class="buddy-reads-list">
            {filteredReads.map((br) => (
              <BuddyReadCard key={br.id} item={br} />
            ))}
          </div>
        </section>
      ) : null}

      {/* Single-reader gentle empty state */}
      {loaded && overlaps && overlaps.household_size <= 1 ? (
        <div class="card buddy-empty-card">
          <div class="eyebrow">Solo Household</div>
          <h4>Add a partner or friend to unlock Profile Overlap Discovery</h4>
          <p class="small muted" style={{ margin: "0.35rem 0 0" }}>
            When more than one reader profile exists in FOIR (under{" "}
            <a href="/admin">Admin → Readers &amp; Friends</a>), you'll see taste
            compatibility scores, shared TBR picks ready for buddy reads, and mutual 5★
            favorites right here.
          </p>
        </div>
      ) : null}

      {/* Household Taste Compatibility Cards */}
      {overlaps && overlaps.members.length > 0 ? (
        <section class="stack" id="buddy-compatibility-section">
          <div class="series-section-heading">
            <h3>Household Taste Compatibility</h3>
            <span class="small muted">
              {overlaps.members.length} sharing reader
              {overlaps.members.length === 1 ? "" : "s"}
            </span>
          </div>

          <div class="buddy-compat-grid">
            {overlaps.members.map((m) => (
              <div class="card buddy-compat-card" key={m.user_id}>
                <div class="row-between">
                  <div>
                    <div class="buddy-compat-name">{m.display_name}</div>
                    <div class="small muted">
                      {m.shared_tbr_count} shared TBR · {m.mutual_favorites_count} mutual
                      favorites
                    </div>
                  </div>
                  <div class="buddy-compat-badge">
                    <span class="buddy-compat-score">{m.compatibility_pct}%</span>
                    <span class="buddy-compat-sub">match</span>
                  </div>
                </div>

                {m.shared_tropes.length > 0 ? (
                  <div class="buddy-overlap-chips">
                    {m.shared_tropes.slice(0, 6).map((t) => (
                      <span key={t} class="mini-pill">
                        {t}
                      </span>
                    ))}
                  </div>
                ) : null}

                {m.shared_authors.length > 0 ? (
                  <p class="small muted" style={{ margin: "0.45rem 0 0" }}>
                    Shared authors: <strong>{m.shared_authors.slice(0, 4).join(", ")}</strong>
                  </p>
                ) : null}
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {/* Shared TBR — Perfect Buddy Read Picks */}
      {overlaps && overlaps.shared_tbr.length > 0 ? (
        <section class="card stack" id="buddy-shared-tbr-section">
          <div class="row-between">
            <div>
              <div class="eyebrow" style={{ marginBottom: "0.2rem" }}>
                Ready to Read Together
              </div>
              <h3>Shared To Be Read ({overlaps.shared_tbr.length})</h3>
            </div>
          </div>
          <div class="buddy-overlap-grid">
            {overlaps.shared_tbr.map((b) => (
              <OverlapBookTile
                key={`${b.title}::${b.author}`}
                book={b}
                mode="shared_tbr"
                onStartBuddy={handleStartFromOverlap}
                onAddToTbr={handleAddRecommendationToTbr}
              />
            ))}
          </div>
        </section>
      ) : null}

      {/* Shared Currently Reading */}
      {overlaps && overlaps.shared_reading.length > 0 ? (
        <section class="card stack" id="buddy-shared-reading-section">
          <div class="eyebrow" style={{ marginBottom: "0.2rem" }}>
            In Progress Across Household
          </div>
          <h3>Reading Now Overlap ({overlaps.shared_reading.length})</h3>
          <div class="buddy-overlap-grid">
            {overlaps.shared_reading.map((b) => (
              <OverlapBookTile
                key={`${b.title}::${b.author}`}
                book={b}
                mode="shared_reading"
                onStartBuddy={handleStartFromOverlap}
                onAddToTbr={handleAddRecommendationToTbr}
              />
            ))}
          </div>
        </section>
      ) : null}

      {/* Mutual Favorites + Shelf Recommendations */}
      {overlaps &&
      (overlaps.mutual_favorites.length > 0 ||
        overlaps.overlap_recommendations.length > 0) ? (
        <div class="buddy-two-col">
          {overlaps.mutual_favorites.length > 0 ? (
            <section class="card stack">
              <div class="eyebrow" style={{ marginBottom: "0.2rem" }}>
                Agreed 4–5★ Classics
              </div>
              <h3>Mutual Favorites ({overlaps.mutual_favorites.length})</h3>
              <div class="buddy-overlap-stack">
                {overlaps.mutual_favorites.slice(0, 8).map((b) => (
                  <OverlapBookTile
                    key={`${b.title}::${b.author}`}
                    book={b}
                    mode="mutual_fav"
                    onStartBuddy={handleStartFromOverlap}
                    onAddToTbr={handleAddRecommendationToTbr}
                  />
                ))}
              </div>
            </section>
          ) : null}

          {overlaps.overlap_recommendations.length > 0 ? (
            <section class="card stack">
              <div class="eyebrow" style={{ marginBottom: "0.2rem" }}>
                Trope-Matched Household Picks
              </div>
              <h3>From Their Shelves ({overlaps.overlap_recommendations.length})</h3>
              <div class="buddy-overlap-stack">
                {overlaps.overlap_recommendations.slice(0, 8).map((b) => (
                  <OverlapBookTile
                    key={`${b.title}::${b.author}`}
                    book={b}
                    mode="recommendation"
                    onStartBuddy={handleStartFromOverlap}
                    onAddToTbr={handleAddRecommendationToTbr}
                  />
                ))}
              </div>
            </section>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export default BuddyReadsPanel;
