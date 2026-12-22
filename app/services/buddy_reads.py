"""Shared household buddy-read sessions and profile overlap discovery.

Privacy-aware across FOIR's multi-reader household architecture:
- Only includes household readers whose ``share_favorites_with_friends`` toggle
  is enabled (true by default) in overlap discovery.
- Respects ``share_name_on_favorites`` when rendering reader labels in overlap
  cards (falls back to a friendly household label when anonymous), while active
  buddy-read participants explicitly opt in by starting or joining a session.
- Supports spoiler-safe reading check-in notes gated by each reader's current
  progress percentage (auto-synced from both shelf updates and the in-browser
  EPUB reader).
"""

from __future__ import annotations

from collections import Counter, defaultdict
import re
from typing import Any

from app.db import Database, get_effective_setting, normalize_key
from app.services.ebook_library import saved_epub_path
from app.services.profile import author_group_key, normalize_author_display
from app.services.users import get_user_db, list_all_user_dbs

SPOILER_BUFFER_PCT = 5


def _isbn_key(isbn: str) -> str:
    return re.sub(r"[^0-9Xx]", "", isbn or "").upper()


def _reader_display_label(
    user: dict[str, Any],
    udb: Database,
    *,
    is_self: bool = False,
    for_buddy_participant: bool = False,
) -> tuple[str, bool]:
    """Return ``(label, is_named)`` honoring privacy controls."""
    raw_name = str(
        get_effective_setting(udb, "reader_name")
        or user.get("display_name")
        or f"Reader #{user['id']}"
    ).strip()
    if is_self or for_buddy_participant:
        return raw_name, True
    show_name = bool(get_effective_setting(udb, "share_name_on_favorites"))
    if show_name and raw_name:
        return raw_name, True
    return f"Household Reader #{int(user['id'])}", False


def _extract_reader_signals(udb: Database) -> dict[str, Any]:
    """Collect normalized book maps, favorite authors, and trope/genre sets for one reader."""
    books = udb.list_books(limit=10000)
    prefs, _summary = udb.get_profile_prefs()
    by_norm: dict[str, dict[str, Any]] = {}
    by_isbn: dict[str, dict[str, Any]] = {}
    tbr_keys: set[str] = set()
    reading_keys: set[str] = set()
    loved_keys: set[str] = set()
    read_keys: set[str] = set()
    dnf_keys: set[str] = set()
    author_displays: dict[str, str] = {}
    authors: set[str] = set()
    trope_displays: dict[str, str] = {}
    tropes: Counter[str] = Counter()

    for b in books:
        title = str(b.get("title") or "").strip()
        if not title:
            continue
        author = str(b.get("author") or "").strip()
        nkey = normalize_key(title, author)
        ikey = _isbn_key(str(b.get("isbn") or ""))
        by_norm.setdefault(nkey, b)
        if ikey:
            by_isbn.setdefault(ikey, b)

        shelf = str(b.get("shelf") or "")
        rating = b.get("rating")
        if shelf == "to-read":
            tbr_keys.add(nkey)
        elif shelf == "currently-reading":
            reading_keys.add(nkey)
        elif shelf == "read":
            read_keys.add(nkey)
            if rating is None or float(rating) >= 4.0:
                loved_keys.add(nkey)
        elif shelf in ("dnf", "dismissed"):
            dnf_keys.add(nkey)

        if shelf in ("read", "currently-reading") and (rating is None or float(rating) >= 3.5):
            akey = author_group_key(author)
            if akey:
                authors.add(akey)
                author_displays.setdefault(akey, normalize_author_display(author) or author)
            for tag in list(b.get("tropes") or []) + list(b.get("genres") or []):
                clean = " ".join(str(tag or "").split()).strip()
                if len(clean) >= 2:
                    tkey = clean.lower()
                    tropes[tkey] += 2 if (rating or 0) >= 4.0 else 1
                    trope_displays.setdefault(tkey, clean)

    for fav_t in prefs.get("favorite_tropes") or []:
        clean = " ".join(str(fav_t or "").split()).strip()
        if clean:
            tkey = clean.lower()
            tropes[tkey] += 3
            trope_displays.setdefault(tkey, clean)
    for fav_a in prefs.get("favorite_authors") or []:
        akey = author_group_key(str(fav_a or ""))
        if akey:
            authors.add(akey)
            author_displays.setdefault(akey, normalize_author_display(str(fav_a)) or str(fav_a))

    return {
        "books": books,
        "by_norm": by_norm,
        "by_isbn": by_isbn,
        "tbr_keys": tbr_keys,
        "reading_keys": reading_keys,
        "loved_keys": loved_keys,
        "read_keys": read_keys,
        "dnf_keys": dnf_keys,
        "authors": authors,
        "author_displays": author_displays,
        "tropes": tropes,
        "trope_displays": trope_displays,
        "preferred_spice": str(prefs.get("preferred_spice") or "any"),
    }


def _compute_compatibility(my_sig: dict[str, Any], other_sig: dict[str, Any]) -> tuple[int, list[str], list[str]]:
    """Compute a deterministic 0-100 taste compatibility score plus shared authors & tropes."""
    shared_author_keys = my_sig["authors"] & other_sig["authors"]
    author_union = my_sig["authors"] | other_sig["authors"]
    author_sim = (len(shared_author_keys) / len(author_union)) if author_union else 0.0

    my_trope_set = set(my_sig["tropes"].keys())
    other_trope_set = set(other_sig["tropes"].keys())
    shared_trope_keys = my_trope_set & other_trope_set
    trope_union = my_trope_set | other_trope_set
    trope_sim = (len(shared_trope_keys) / len(trope_union)) if trope_union else 0.0

    shared_loved = my_sig["loved_keys"] & other_sig["loved_keys"]
    loved_union = my_sig["loved_keys"] | other_sig["loved_keys"]
    loved_sim = (len(shared_loved) / len(loved_union)) if loved_union else 0.0

    shared_tbr = my_sig["tbr_keys"] & other_sig["tbr_keys"]
    tbr_bonus = min(0.18, len(shared_tbr) * 0.06)

    spice_bonus = 0.0
    if (
        my_sig["preferred_spice"] != "any"
        and my_sig["preferred_spice"] == other_sig["preferred_spice"]
    ):
        spice_bonus = 0.08

    # Smoothly scale raw similarity into an intuitive household compatibility percentage
    raw = (
        0.40 * min(1.0, trope_sim * 1.6)
        + 0.30 * min(1.0, author_sim * 1.8)
        + 0.22 * min(1.0, loved_sim * 2.0)
        + tbr_bonus
        + spice_bonus
    )
    if not shared_trope_keys and not shared_author_keys and not shared_loved and not shared_tbr:
        score = 0
    else:
        score = max(12, min(99, int(round(raw * 100))))

    shared_authors = sorted(
        [
            my_sig["author_displays"].get(k) or other_sig["author_displays"].get(k) or k
            for k in shared_author_keys
        ]
    )[:8]
    shared_tropes = [
        my_sig["trope_displays"].get(k) or other_sig["trope_displays"].get(k) or k
        for k in sorted(
            shared_trope_keys,
            key=lambda k: -(my_sig["tropes"][k] + other_sig["tropes"][k]),
        )[:10]
    ]
    return score, shared_authors, shared_tropes


def _has_shared_epub_file(central_db: Database, *, title: str, author: str, isbn: str) -> bool:
    try:
        shared = central_db.find_shared_epub(title=title, author=author, isbn=isbn)
    except Exception:
        shared = None
    if not shared:
        return False
    path = saved_epub_path(str(shared.get("rel_path") or ""))
    return bool(path and path.is_file())


def build_household_overlaps(
    user_db: Database,
    *,
    limit: int = 24,
) -> dict[str, Any]:
    """Discover shared TBR, mutual favorites, reading overlap, and taste compatibility."""
    central = user_db.central_db
    my_uid = int(getattr(user_db, "user_id", 1) or 1)
    all_pairs = list_all_user_dbs(central)
    household_size = len(all_pairs)

    if household_size <= 1:
        return {
            "household_size": household_size,
            "sharing_readers_count": 0,
            "members": [],
            "shared_tbr": [],
            "shared_reading": [],
            "mutual_favorites": [],
            "overlap_recommendations": [],
        }

    my_sig = _extract_reader_signals(user_db)
    active_buddy_by_norm = {
        str(br["norm_key"]): int(br["id"])
        for br in central.list_buddy_reads(include_archived=False, limit=100)
        if br.get("status") == "active"
    }

    members_out: list[dict[str, Any]] = []
    shared_tbr_agg: dict[str, dict[str, Any]] = {}
    shared_reading_agg: dict[str, dict[str, Any]] = {}
    mutual_fav_agg: dict[str, dict[str, Any]] = {}
    rec_agg: dict[str, dict[str, Any]] = {}
    sharing_count = 0

    for user, other_db in all_pairs:
        uid = int(user["id"])
        if uid == my_uid:
            continue
        if not bool(get_effective_setting(other_db, "share_favorites_with_friends")):
            continue
        sharing_count += 1
        label, is_named = _reader_display_label(user, other_db, is_self=False)
        other_sig = _extract_reader_signals(other_db)
        compat, shared_authors, shared_tropes = _compute_compatibility(my_sig, other_sig)

        # Shared TBR
        overlap_tbr_keys = my_sig["tbr_keys"] & other_sig["tbr_keys"]
        for nkey in overlap_tbr_keys:
            my_book = my_sig["by_norm"][nkey]
            other_book = other_sig["by_norm"][nkey]
            entry = shared_tbr_agg.setdefault(
                nkey,
                {
                    "title": str(my_book.get("title") or other_book.get("title") or ""),
                    "author": str(my_book.get("author") or other_book.get("author") or ""),
                    "isbn": str(my_book.get("isbn") or other_book.get("isbn") or ""),
                    "cover_url": str(my_book.get("cover_url") or other_book.get("cover_url") or ""),
                    "series_name": str(my_book.get("series_name") or other_book.get("series_name") or ""),
                    "series_position": my_book.get("series_position") or other_book.get("series_position"),
                    "my_book_id": int(my_book["id"]),
                    "my_shelf": str(my_book.get("shelf") or "to-read"),
                    "my_progress_pct": int(my_book.get("progress_pct") or 0),
                    "my_rating": my_book.get("rating"),
                    "has_epub": bool(my_book.get("has_epub"))
                    or bool(other_book.get("has_epub"))
                    or _has_shared_epub_file(
                        central,
                        title=str(my_book.get("title") or ""),
                        author=str(my_book.get("author") or ""),
                        isbn=str(my_book.get("isbn") or ""),
                    ),
                    "active_buddy_read_id": active_buddy_by_norm.get(nkey),
                    "other_readers": [],
                },
            )
            entry["other_readers"].append(
                {
                    "user_id": uid,
                    "display_name": label,
                    "is_named": is_named,
                    "shelf": "to-read",
                    "rating": other_book.get("rating"),
                    "progress_pct": int(other_book.get("progress_pct") or 0),
                }
            )

        # Shared currently-reading (or one reading + other TBR/reading)
        overlap_reading = my_sig["reading_keys"] & (other_sig["reading_keys"] | other_sig["tbr_keys"])
        other_reading_my_tbr = other_sig["reading_keys"] & my_sig["tbr_keys"]
        for nkey in overlap_reading | other_reading_my_tbr:
            my_book = my_sig["by_norm"][nkey]
            other_book = other_sig["by_norm"][nkey]
            entry = shared_reading_agg.setdefault(
                nkey,
                {
                    "title": str(my_book.get("title") or other_book.get("title") or ""),
                    "author": str(my_book.get("author") or other_book.get("author") or ""),
                    "isbn": str(my_book.get("isbn") or other_book.get("isbn") or ""),
                    "cover_url": str(my_book.get("cover_url") or other_book.get("cover_url") or ""),
                    "series_name": str(my_book.get("series_name") or other_book.get("series_name") or ""),
                    "series_position": my_book.get("series_position") or other_book.get("series_position"),
                    "my_book_id": int(my_book["id"]),
                    "my_shelf": str(my_book.get("shelf") or ""),
                    "my_progress_pct": int(my_book.get("progress_pct") or 0),
                    "my_rating": my_book.get("rating"),
                    "has_epub": bool(my_book.get("has_epub"))
                    or bool(other_book.get("has_epub"))
                    or _has_shared_epub_file(
                        central,
                        title=str(my_book.get("title") or ""),
                        author=str(my_book.get("author") or ""),
                        isbn=str(my_book.get("isbn") or ""),
                    ),
                    "active_buddy_read_id": active_buddy_by_norm.get(nkey),
                    "other_readers": [],
                },
            )
            entry["other_readers"].append(
                {
                    "user_id": uid,
                    "display_name": label,
                    "is_named": is_named,
                    "shelf": str(other_book.get("shelf") or ""),
                    "rating": other_book.get("rating"),
                    "progress_pct": int(other_book.get("progress_pct") or 0),
                }
            )

        # Mutual favorites (both read & rated 4★+ or loved)
        overlap_loved = my_sig["loved_keys"] & other_sig["loved_keys"]
        for nkey in overlap_loved:
            my_book = my_sig["by_norm"][nkey]
            other_book = other_sig["by_norm"][nkey]
            entry = mutual_fav_agg.setdefault(
                nkey,
                {
                    "title": str(my_book.get("title") or other_book.get("title") or ""),
                    "author": str(my_book.get("author") or other_book.get("author") or ""),
                    "isbn": str(my_book.get("isbn") or other_book.get("isbn") or ""),
                    "cover_url": str(my_book.get("cover_url") or other_book.get("cover_url") or ""),
                    "series_name": str(my_book.get("series_name") or other_book.get("series_name") or ""),
                    "series_position": my_book.get("series_position") or other_book.get("series_position"),
                    "my_book_id": int(my_book["id"]),
                    "my_shelf": str(my_book.get("shelf") or "read"),
                    "my_progress_pct": int(my_book.get("progress_pct") or 100),
                    "my_rating": my_book.get("rating"),
                    "has_epub": bool(my_book.get("has_epub")) or bool(other_book.get("has_epub")),
                    "active_buddy_read_id": active_buddy_by_norm.get(nkey),
                    "other_readers": [],
                },
            )
            entry["other_readers"].append(
                {
                    "user_id": uid,
                    "display_name": label,
                    "is_named": is_named,
                    "shelf": "read",
                    "rating": other_book.get("rating"),
                    "progress_pct": 100,
                }
            )

        # Overlap recommendations: books they rated 4.5+ that I haven't read/DNF'd
        my_trope_set = set(my_sig["tropes"].keys())
        for nkey in other_sig["loved_keys"]:
            if nkey in my_sig["read_keys"] or nkey in my_sig["dnf_keys"] or nkey in my_sig["reading_keys"]:
                continue
            ob = other_sig["by_norm"][nkey]
            rating_val = ob.get("rating")
            if rating_val is None or float(rating_val) < 4.5:
                continue
            book_tags = {
                str(t or "").strip().lower()
                for t in list(ob.get("tropes") or []) + list(ob.get("genres") or [])
                if str(t or "").strip()
            }
            matched_tropes = [
                my_sig["trope_displays"].get(k) or k
                for k in sorted(book_tags & my_trope_set)
            ][:4]
            mine = my_sig["by_norm"].get(nkey)
            entry = rec_agg.setdefault(
                nkey,
                {
                    "title": str(ob.get("title") or ""),
                    "author": str(ob.get("author") or ""),
                    "isbn": str(ob.get("isbn") or ""),
                    "cover_url": str(ob.get("cover_url") or ""),
                    "series_name": str(ob.get("series_name") or ""),
                    "series_position": ob.get("series_position"),
                    "my_book_id": int(mine["id"]) if mine else None,
                    "my_shelf": str(mine.get("shelf") or "") if mine else "",
                    "my_progress_pct": int(mine.get("progress_pct") or 0) if mine else 0,
                    "my_rating": mine.get("rating") if mine else None,
                    "has_epub": bool(ob.get("has_epub"))
                    or _has_shared_epub_file(
                        central,
                        title=str(ob.get("title") or ""),
                        author=str(ob.get("author") or ""),
                        isbn=str(ob.get("isbn") or ""),
                    ),
                    "active_buddy_read_id": active_buddy_by_norm.get(nkey),
                    "matched_tropes": matched_tropes,
                    "other_readers": [],
                },
            )
            entry["other_readers"].append(
                {
                    "user_id": uid,
                    "display_name": label,
                    "is_named": is_named,
                    "shelf": "read",
                    "rating": rating_val,
                    "progress_pct": 100,
                }
            )

        members_out.append(
            {
                "user_id": uid,
                "display_name": label,
                "is_named": is_named,
                "compatibility_pct": compat,
                "shared_tbr_count": len(overlap_tbr_keys),
                "shared_reading_count": len(overlap_reading | other_reading_my_tbr),
                "mutual_favorites_count": len(overlap_loved),
                "shared_authors": shared_authors,
                "shared_tropes": shared_tropes,
            }
        )

    members_out.sort(
        key=lambda m: (-m["compatibility_pct"], -m["shared_tbr_count"], m["display_name"].lower())
    )

    shared_tbr = sorted(
        shared_tbr_agg.values(),
        key=lambda x: (-len(x["other_readers"]), -int(x["has_epub"]), x["title"].lower()),
    )[:limit]
    shared_reading = sorted(
        shared_reading_agg.values(),
        key=lambda x: (-len(x["other_readers"]), -x["my_progress_pct"], x["title"].lower()),
    )[:limit]
    mutual_favorites = sorted(
        mutual_fav_agg.values(),
        key=lambda x: (-len(x["other_readers"]), -(float(x["my_rating"] or 0)), x["title"].lower()),
    )[:limit]
    overlap_recs = sorted(
        rec_agg.values(),
        key=lambda x: (
            -len(x["other_readers"]),
            -len(x.get("matched_tropes") or []),
            -int(x["has_epub"]),
            x["title"].lower(),
        ),
    )[:limit]

    return {
        "household_size": household_size,
        "sharing_readers_count": sharing_count,
        "members": members_out,
        "shared_tbr": shared_tbr,
        "shared_reading": shared_reading,
        "mutual_favorites": mutual_favorites,
        "overlap_recommendations": overlap_recs,
    }


def _decorate_buddy_read(
    central_db: Database,
    buddy_read: dict[str, Any],
    *,
    viewer_user_id: int,
    users_by_id: dict[int, tuple[dict[str, Any], Database]],
) -> dict[str, Any]:
    bid = int(buddy_read["id"])
    raw_members = central_db.list_buddy_read_members(bid)
    raw_notes = central_db.list_buddy_read_notes(bid, limit=100)

    my_member = next((m for m in raw_members if int(m["user_id"]) == int(viewer_user_id)), None)
    my_progress = int(my_member["progress_pct"]) if my_member else 0
    my_book_id = my_member.get("book_id") if my_member else None

    # Also check if viewer already has this book on their shelves
    viewer_pair = users_by_id.get(int(viewer_user_id))
    viewer_has_epub = False
    if viewer_pair:
        _, vdb = viewer_pair
        vbook = vdb.get_book(int(my_book_id)) if my_book_id else None
        if vbook is None:
            vbook = vdb.find_book_by_title_author(
                buddy_read["title"], buddy_read.get("author") or ""
            )
        if vbook:
            my_book_id = int(vbook["id"])
            viewer_has_epub = bool(vbook.get("has_epub"))
            if my_member and int(vbook.get("progress_pct") or 0) > my_progress:
                my_progress = int(vbook.get("progress_pct") or 0)

    shared_epub = central_db.find_shared_epub(
        title=buddy_read["title"],
        author=buddy_read.get("author") or "",
        isbn=buddy_read.get("isbn") or "",
    )
    has_shared_epub = False
    if shared_epub:
        p = saved_epub_path(str(shared_epub.get("rel_path") or ""))
        has_shared_epub = bool(p and p.is_file())

    members_out: list[dict[str, Any]] = []
    for m in raw_members:
        muid = int(m["user_id"])
        pair = users_by_id.get(muid)
        if pair:
            u, udb = pair
            name, _ = _reader_display_label(
                u, udb, is_self=(muid == int(viewer_user_id)), for_buddy_participant=True
            )
        else:
            name = f"Reader #{muid}"
        members_out.append(
            {
                "user_id": muid,
                "display_name": name,
                "is_me": muid == int(viewer_user_id),
                "book_id": m.get("book_id"),
                "status": str(m.get("status") or "joined"),
                "progress_pct": int(m.get("progress_pct") or 0),
                "current_chapter": str(m.get("current_chapter") or ""),
                "joined_at": str(m.get("joined_at") or ""),
                "updated_at": str(m.get("updated_at") or ""),
            }
        )

    notes_out: list[dict[str, Any]] = []
    for n in raw_notes:
        nuid = int(n["user_id"])
        pair = users_by_id.get(nuid)
        if pair:
            u, udb = pair
            author_name, _ = _reader_display_label(
                u, udb, is_self=(nuid == int(viewer_user_id)), for_buddy_participant=True
            )
        else:
            author_name = f"Reader #{nuid}"
        note_pct = int(n.get("progress_pct") or 0)
        is_mine = nuid == int(viewer_user_id)
        spoiler_locked = (
            not is_mine
            and buddy_read.get("status") != "completed"
            and note_pct > (my_progress + SPOILER_BUFFER_PCT)
        )
        notes_out.append(
            {
                "id": int(n["id"]),
                "buddy_read_id": bid,
                "user_id": nuid,
                "display_name": author_name,
                "is_mine": is_mine,
                "progress_pct": note_pct,
                "chapter_label": str(n.get("chapter_label") or ""),
                "note": str(n.get("note") or ""),
                "quote": str(n.get("quote") or ""),
                "spoiler_locked": spoiler_locked,
                "created_at": str(n.get("created_at") or ""),
            }
        )

    return {
        **buddy_read,
        "joined": my_member is not None and my_member.get("status") != "invited",
        "my_status": str(my_member.get("status") or "") if my_member else "",
        "my_book_id": my_book_id,
        "my_progress_pct": my_progress,
        "has_epub": viewer_has_epub or has_shared_epub,
        "viewer_has_epub": viewer_has_epub,
        "shared_epub_id": int(shared_epub["id"]) if (shared_epub and has_shared_epub) else None,
        "members": members_out,
        "notes": notes_out,
    }


def _ensure_book_for_buddy_member(
    central_db: Database,
    member_db: Database,
    *,
    book_id: int | None = None,
    title: str,
    author: str = "",
    isbn: str = "",
    cover_url: str = "",
    series_name: str = "",
    series_position: float | None = None,
) -> dict[str, Any]:
    book = member_db.get_book(int(book_id)) if book_id else None
    if book is None:
        book = member_db.find_book_by_title_author(title, author)
    if book is None:
        book, _ = member_db.upsert_book(
            {
                "title": title,
                "author": author,
                "isbn": isbn,
                "cover_url": cover_url,
                "shelf": "currently-reading",
                "series_name": series_name,
                "series_position": series_position,
                "source_origin": "buddy-read",
            }
        )
    # Link shared EPUB automatically if available and member doesn't have one yet
    if not book.get("has_epub"):
        shared = central_db.find_shared_epub(title=title, author=author, isbn=isbn)
        if shared:
            rel_path = str(shared.get("rel_path") or "").strip()
            path = saved_epub_path(rel_path)
            if path and path.is_file():
                member_db.set_book_epub(int(book["id"]), rel_path)
                refreshed = member_db.get_book(int(book["id"]))
                if refreshed:
                    book = refreshed
    return book


def list_household_buddy_reads(
    user_db: Database,
    *,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    central = user_db.central_db
    viewer_uid = int(getattr(user_db, "user_id", 1) or 1)
    users_by_id = {int(u["id"]): (u, udb) for u, udb in list_all_user_dbs(central)}
    rows = central.list_buddy_reads(include_archived=include_archived, limit=100)
    return [
        _decorate_buddy_read(central, row, viewer_user_id=viewer_uid, users_by_id=users_by_id)
        for row in rows
    ]


def start_buddy_read(
    user_db: Database,
    *,
    book_id: int | None = None,
    title: str = "",
    author: str = "",
    isbn: str = "",
    cover_url: str = "",
    series_name: str = "",
    series_position: float | None = None,
    target_date: str = "",
    invite_user_ids: list[int] | None = None,
) -> dict[str, Any]:
    central = user_db.central_db
    creator_uid = int(getattr(user_db, "user_id", 1) or 1)

    source_book = user_db.get_book(int(book_id)) if book_id else None
    resolved_title = (title or (source_book.get("title") if source_book else "") or "").strip()
    if not resolved_title:
        raise ValueError("Provide a book_id or title to start a buddy read.")
    resolved_author = (author or (source_book.get("author") if source_book else "") or "").strip()
    resolved_isbn = (isbn or (source_book.get("isbn") if source_book else "") or "").strip()
    resolved_cover = (cover_url or (source_book.get("cover_url") if source_book else "") or "").strip()
    resolved_series = (series_name or (source_book.get("series_name") if source_book else "") or "").strip()
    resolved_pos = (
        series_position
        if series_position is not None
        else (source_book.get("series_position") if source_book else None)
    )

    my_book = _ensure_book_for_buddy_member(
        central,
        user_db,
        book_id=source_book["id"] if source_book else None,
        title=resolved_title,
        author=resolved_author,
        isbn=resolved_isbn,
        cover_url=resolved_cover,
        series_name=resolved_series,
        series_position=resolved_pos,
    )

    br = central.create_buddy_read(
        title=resolved_title,
        author=resolved_author,
        isbn=resolved_isbn,
        cover_url=resolved_cover or str(my_book.get("cover_url") or ""),
        series_name=resolved_series,
        series_position=resolved_pos,
        target_date=target_date,
        created_by_user_id=creator_uid,
    )
    central.upsert_buddy_read_member(
        int(br["id"]),
        creator_uid,
        book_id=int(my_book["id"]),
        status="joined",
        progress_pct=int(my_book.get("progress_pct") or 0),
    )

    for inv_uid in invite_user_ids or []:
        if int(inv_uid) == creator_uid:
            continue
        if central.get_user(int(inv_uid)) is None:
            continue
        other_db = get_user_db(central, int(inv_uid))
        other_book = other_db.find_book_by_title_author(resolved_title, resolved_author)
        central.upsert_buddy_read_member(
            int(br["id"]),
            int(inv_uid),
            book_id=int(other_book["id"]) if other_book else None,
            status="invited",
            progress_pct=int(other_book.get("progress_pct") or 0) if other_book else 0,
        )

    users_by_id = {int(u["id"]): (u, udb) for u, udb in list_all_user_dbs(central)}
    refreshed = central.get_buddy_read(int(br["id"])) or br
    return _decorate_buddy_read(
        central, refreshed, viewer_user_id=creator_uid, users_by_id=users_by_id
    )


def join_buddy_read(user_db: Database, buddy_read_id: int) -> dict[str, Any]:
    central = user_db.central_db
    uid = int(getattr(user_db, "user_id", 1) or 1)
    br = central.get_buddy_read(int(buddy_read_id))
    if not br:
        raise ValueError("Buddy read not found.")

    my_book = _ensure_book_for_buddy_member(
        central,
        user_db,
        title=br["title"],
        author=br.get("author") or "",
        isbn=br.get("isbn") or "",
        cover_url=br.get("cover_url") or "",
        series_name=br.get("series_name") or "",
        series_position=br.get("series_position"),
    )
    central.upsert_buddy_read_member(
        int(br["id"]),
        uid,
        book_id=int(my_book["id"]),
        status="joined",
        progress_pct=int(my_book.get("progress_pct") or 0),
    )
    users_by_id = {int(u["id"]): (u, udb) for u, udb in list_all_user_dbs(central)}
    refreshed = central.get_buddy_read(int(br["id"])) or br
    return _decorate_buddy_read(
        central, refreshed, viewer_user_id=uid, users_by_id=users_by_id
    )


def update_buddy_read_state(
    user_db: Database,
    buddy_read_id: int,
    *,
    status: str | None = None,
    target_date: str | None = None,
    progress_pct: int | None = None,
    current_chapter: str | None = None,
) -> dict[str, Any]:
    central = user_db.central_db
    uid = int(getattr(user_db, "user_id", 1) or 1)
    br = central.get_buddy_read(int(buddy_read_id))
    if not br:
        raise ValueError("Buddy read not found.")

    if status is not None or target_date is not None:
        central.update_buddy_read(int(br["id"]), status=status, target_date=target_date)

    if progress_pct is not None or current_chapter is not None:
        my_book = _ensure_book_for_buddy_member(
            central,
            user_db,
            title=br["title"],
            author=br.get("author") or "",
            isbn=br.get("isbn") or "",
            cover_url=br.get("cover_url") or "",
            series_name=br.get("series_name") or "",
            series_position=br.get("series_position"),
        )
        pct = max(0, min(100, int(progress_pct))) if progress_pct is not None else int(my_book.get("progress_pct") or 0)
        central.upsert_buddy_read_member(
            int(br["id"]),
            uid,
            book_id=int(my_book["id"]),
            status="finished" if pct >= 100 else "joined",
            progress_pct=pct,
            current_chapter=current_chapter,
        )
        # Keep personal book's progress_pct synced too
        if progress_pct is not None:
            patch: dict[str, Any] = {"progress_pct": pct}
            if my_book.get("shelf") == "to-read" and pct > 0:
                patch["shelf"] = "currently-reading"
            user_db.update_book(int(my_book["id"]), patch)

    users_by_id = {int(u["id"]): (u, udb) for u, udb in list_all_user_dbs(central)}
    refreshed = central.get_buddy_read(int(br["id"])) or br
    return _decorate_buddy_read(
        central, refreshed, viewer_user_id=uid, users_by_id=users_by_id
    )


def add_buddy_read_note(
    user_db: Database,
    buddy_read_id: int,
    *,
    note: str,
    progress_pct: int | None = None,
    chapter_label: str = "",
    quote: str = "",
) -> dict[str, Any]:
    central = user_db.central_db
    uid = int(getattr(user_db, "user_id", 1) or 1)
    br = central.get_buddy_read(int(buddy_read_id))
    if not br:
        raise ValueError("Buddy read not found.")

    members = central.list_buddy_read_members(int(br["id"]))
    my_member = next((m for m in members if int(m["user_id"]) == uid), None)
    if my_member is None:
        # Auto-join the reader when posting a check-in note
        join_buddy_read(user_db, int(br["id"]))
        members = central.list_buddy_read_members(int(br["id"]))
        my_member = next((m for m in members if int(m["user_id"]) == uid), None)

    eff_pct = (
        max(0, min(100, int(progress_pct)))
        if progress_pct is not None
        else (int(my_member["progress_pct"]) if my_member else 0)
    )
    created = central.create_buddy_read_note(
        buddy_read_id=int(br["id"]),
        user_id=uid,
        progress_pct=eff_pct,
        chapter_label=chapter_label,
        note=note,
        quote=quote,
    )
    user = central.get_user(uid) or {"id": uid, "display_name": f"Reader #{uid}"}
    author_name, _ = _reader_display_label(
        user, user_db, is_self=True, for_buddy_participant=True
    )
    return {
        **created,
        "display_name": author_name,
        "is_mine": True,
        "spoiler_locked": False,
    }
