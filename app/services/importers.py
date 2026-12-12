"""Importers for Goodreads, Amazon Kindle data exports, StoryGraph, My Clippings, and plain text."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from typing import Any

from app.db import Database
from app.models import ImportResult

DEFAULT_SHELVES = {"read", "to-read", "currently-reading", "dnf", "did-not-finish"}


def _clean_gr_isbn(raw: str) -> str:
    # Goodreads exports ISBNs like ="9780143127741"
    cleaned = re.sub(r'[="\s]', "", raw or "")
    return re.sub(r"[^0-9Xx]", "", cleaned)


def _map_shelf(raw: str) -> str:
    val = (raw or "").strip().lower()
    if val in ("read", "finished", "completed"):
        return "read"
    if val in ("currently-reading", "reading", "in-progress"):
        return "currently-reading"
    if val in ("dnf", "did-not-finish", "abandoned", "stopped"):
        return "dnf"
    return "to-read"


def _parse_int(raw: Any) -> int | None:
    try:
        v = int(float(str(raw).strip()))
        return v if v > 0 else None
    except Exception:
        return None


def _decode_bytes(content: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def import_goodreads_csv(db: Database, content: bytes) -> ImportResult:
    """Import a Goodreads library export CSV (`goodreads_library_export.csv`)."""
    text = _decode_bytes(content)
    reader = csv.DictReader(io.StringIO(text))
    imported = updated = skipped = total = 0
    samples: list[str] = []

    for row in reader:
        total += 1
        title = (row.get("Title") or "").strip()
        author = (row.get("Author") or "").strip()
        if not title:
            skipped += 1
            continue

        isbn13 = _clean_gr_isbn(row.get("ISBN13") or "")
        isbn10 = _clean_gr_isbn(row.get("ISBN") or "")
        isbn = isbn13 or isbn10

        rating = _parse_int(row.get("My Rating"))
        if rating is not None and (rating < 1 or rating > 5):
            rating = None

        exclusive = (row.get("Exclusive Shelf") or "read").strip().lower()
        shelf = _map_shelf(exclusive)

        raw_shelves = [
            s.strip()
            for s in (row.get("Bookshelves") or "").split(",")
            if s.strip()
        ]
        # Treat custom bookshelves as genres/tropes hints
        custom_tags = [
            s.replace("-", " ").title()
            for s in raw_shelves
            if s.lower() not in DEFAULT_SHELVES
        ]
        if any(s.lower() in ("dnf", "did-not-finish") for s in raw_shelves):
            shelf = "dnf"

        date_read = (row.get("Date Read") or "").strip()
        pub_year = _parse_int(
            row.get("Original Publication Year") or row.get("Year Published")
        )
        pages = _parse_int(row.get("Number of Pages"))
        review = (row.get("My Review") or "").strip()

        book, status = db.upsert_book(
            {
                "title": title,
                "author": author,
                "isbn": isbn,
                "shelf": shelf,
                "rating": rating,
                "date_read": date_read,
                "published_year": pub_year,
                "page_count": pages,
                "genres": custom_tags[:8],
                "notes": review[:500],
                "source_origin": "goodreads",
            }
        )
        if status == "inserted":
            imported += 1
        else:
            updated += 1
        if len(samples) < 6:
            samples.append(f"{book['title']} — {book['author']}" if book["author"] else book["title"])

    return ImportResult(
        source="goodreads",
        imported=imported,
        updated=updated,
        skipped=skipped,
        total_seen=total,
        sample_titles=samples,
    )


def _clean_amazon_title(raw: str) -> tuple[str, str]:
    """Clean Kindle store suffixes like '(Kindle Edition)' and split author if present."""
    title = (raw or "").strip()
    title = re.sub(r"\s*\[Kindle Edition\]\s*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"\s*\(Kindle Edition\)\s*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"\s*-\s*Kindle edition.*$", "", title, flags=re.IGNORECASE)
    author = ""
    # Sometimes Amazon entries are formatted "Title by Author"
    m = re.match(r"^(.+?)\s+by\s+([A-Z][A-Za-z.\s'-]{2,50})$", title)
    if m and len(m.group(1)) > 3:
        title, author = m.group(1).strip(), m.group(2).strip()
    return title, author


def _is_non_book_amazon_entry(title: str, resource_type: str = "") -> bool:
    low = title.lower()
    if any(
        skip in low
        for skip in (
            "kindle user's guide",
            "oxford dictionary",
            "new oxford american dictionary",
            "sample",
            "paperwhite",
            "usb cable",
            "kindle case",
            "screen protector",
        )
    ):
        return True
    if resource_type and resource_type.lower() in ("sample", "dictionary", "pdoc_sample"):
        return True
    return False


def _extract_amazon_records_from_json(raw_bytes: bytes) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        payload = json.loads(_decode_bytes(raw_bytes))
    except Exception:
        return records

    items = payload if isinstance(payload, list) else [payload]
    for item in items:
        if not isinstance(item, dict):
            continue
        resource = item.get("resource") if isinstance(item.get("resource"), dict) else {}
        title = (
            resource.get("ProductName")
            or item.get("ProductName")
            or item.get("productName")
            or item.get("title")
            or ""
        )
        asin = (
            resource.get("ASIN")
            or item.get("ASIN")
            or item.get("asin")
            or ""
        )
        right_type = str(item.get("rightType") or item.get("RightType") or "")
        if not title:
            continue
        if _is_non_book_amazon_entry(str(title), right_type):
            continue
        cleaned_title, inferred_author = _clean_amazon_title(str(title))
        author = str(
            resource.get("Author")
            or item.get("Author")
            or item.get("author")
            or inferred_author
        )
        acquired = str(item.get("acquiredTime") or item.get("AcquiredTime") or "")[:10]
        records.append(
            {
                "title": cleaned_title,
                "author": author.strip(),
                "asin": str(asin).strip(),
                "shelf": "read",
                "date_read": acquired,
            }
        )
    return records


def _extract_amazon_records_from_csv(
    raw_bytes: bytes, filename: str
) -> tuple[list[dict[str, Any]], set[str]]:
    """Parse Amazon Kindle CSVs (Ownership, ReadingSession, OrderHistory, ReadingInsights)."""
    text = _decode_bytes(raw_bytes)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return [], set()

    headers_lower = {h.lower().strip(): h for h in reader.fieldnames if h}

    def get_col(row: dict[str, Any], *candidates: str) -> str:
        for cand in candidates:
            actual = headers_lower.get(cand.lower())
            if actual and row.get(actual):
                return str(row[actual]).strip()
        return ""

    records: list[dict[str, Any]] = []
    read_asins: set[str] = set()

    is_reading_session = "reading" in filename.lower() and "asin" in headers_lower
    is_order_history = "order" in filename.lower()

    for row in reader:
        asin = get_col(row, "asin", "product asin", "content id", "asin/isbn")
        title = get_col(
            row,
            "product name",
            "title",
            "book title",
            "item name",
            "resource.productname",
        )
        author = get_col(row, "author", "authors", "author name")
        category = get_col(row, "category", "product group", "website", "item type")
        date_val = get_col(
            row,
            "date read",
            "acquired date",
            "order date",
            "start_timestamp",
            "end_timestamp",
            "last read date",
        )[:10]

        if is_reading_session and asin:
            # ReadingSession rows prove she actually opened/read this ASIN
            millis = _parse_int(get_col(row, "total_reading_millis", "reading_time_ms")) or 0
            if millis >= 60_000 or not get_col(row, "total_reading_millis"):
                read_asins.add(asin)
            if not title:
                continue

        if not title:
            continue

        # In general Amazon Order History CSVs, skip non-book purchases if category is present
        if is_order_history and category:
            cat_l = category.lower()
            if not any(k in cat_l for k in ("book", "kindle", "ebook", "digital", "audible")):
                # Also allow if title explicitly mentions Kindle Edition
                if "kindle" not in title.lower():
                    continue

        if _is_non_book_amazon_entry(title):
            continue

        cleaned_title, inferred_author = _clean_amazon_title(title)
        records.append(
            {
                "title": cleaned_title,
                "author": author or inferred_author,
                "asin": asin,
                "shelf": "read",
                "date_read": date_val,
            }
        )

    return records, read_asins


def import_amazon_export(
    db: Database, content: bytes, filename: str = "amazon_export"
) -> ImportResult:
    """Import Amazon 'Request Your Data' Kindle ZIP or individual CSV/JSON files."""
    all_records: list[dict[str, Any]] = []
    read_asins: set[str] = set()
    notes: list[str] = []

    lower_name = filename.lower()
    if lower_name.endswith(".zip") or zipfile.is_zipfile(io.BytesIO(content)):
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            names = zf.namelist()
            matched_files = 0
            for member in names:
                m_low = member.lower()
                if m_low.endswith("/") or "__macosx" in m_low:
                    continue
                if m_low.endswith(".json"):
                    recs = _extract_amazon_records_from_json(zf.read(member))
                    if recs:
                        matched_files += 1
                        all_records.extend(recs)
                elif m_low.endswith(".csv"):
                    recs, asins = _extract_amazon_records_from_csv(zf.read(member), member)
                    if recs or asins:
                        matched_files += 1
                        all_records.extend(recs)
                        read_asins.update(asins)
            notes.append(f"Scanned {len(names)} files in ZIP ({matched_files} contained Kindle data).")
    elif lower_name.endswith(".json"):
        all_records.extend(_extract_amazon_records_from_json(content))
    else:
        recs, asins = _extract_amazon_records_from_csv(content, filename)
        all_records.extend(recs)
        read_asins.update(asins)

    # Deduplicate by (asin or normalized title)
    deduped: dict[str, dict[str, Any]] = {}
    for rec in all_records:
        key = rec["asin"] or re.sub(r"[^a-z0-9]+", "", rec["title"].lower())
        if not key:
            continue
        if key not in deduped:
            deduped[key] = rec
        else:
            if not deduped[key]["author"] and rec["author"]:
                deduped[key]["author"] = rec["author"]
            if not deduped[key]["date_read"] and rec["date_read"]:
                deduped[key]["date_read"] = rec["date_read"]

    imported = updated = skipped = 0
    samples: list[str] = []

    for rec in deduped.values():
        if rec["asin"] and read_asins and rec["asin"] in read_asins:
            rec["shelf"] = "read"
        book, status = db.upsert_book(
            {
                "title": rec["title"],
                "author": rec["author"],
                "asin": rec["asin"],
                "shelf": rec["shelf"],
                "date_read": rec["date_read"],
                "source_origin": "amazon",
            }
        )
        if status == "inserted":
            imported += 1
        else:
            updated += 1
        if len(samples) < 6:
            samples.append(f"{book['title']} — {book['author']}" if book["author"] else book["title"])

    if not deduped and read_asins:
        notes.append(
            f"Found {len(read_asins)} Kindle reading-session ASINs without book titles. "
            "Upload the full Amazon Kindle ZIP (which includes Digital.Content.Ownership) "
            "or a Goodreads CSV to map titles automatically."
        )

    return ImportResult(
        source="amazon",
        imported=imported,
        updated=updated,
        skipped=skipped,
        total_seen=len(all_records),
        sample_titles=samples,
        notes=notes,
    )


def import_storygraph_csv(db: Database, content: bytes) -> ImportResult:
    """Import a StoryGraph library export CSV."""
    text = _decode_bytes(content)
    reader = csv.DictReader(io.StringIO(text))
    imported = updated = skipped = total = 0
    samples: list[str] = []

    for row in reader:
        total += 1
        title = (row.get("Title") or "").strip()
        author = (row.get("Authors") or row.get("Author") or "").strip()
        if not title:
            skipped += 1
            continue
        isbn = _clean_gr_isbn(row.get("ISBN/UID") or "")
        shelf = _map_shelf(row.get("Read Status") or "read")
        raw_rating = row.get("Star Rating") or ""
        rating = None
        if raw_rating:
            try:
                rating = max(1, min(5, round(float(raw_rating))))
            except ValueError:
                rating = None
        moods = [m.strip() for m in (row.get("Moods") or "").split(",") if m.strip()]
        tags = [t.strip() for t in (row.get("Tags") or "").split(",") if t.strip()]

        book, status = db.upsert_book(
            {
                "title": title,
                "author": author,
                "isbn": isbn,
                "shelf": shelf,
                "rating": rating,
                "date_read": (row.get("Last Date Read") or "").strip(),
                "genres": (moods + tags)[:8],
                "source_origin": "storygraph",
            }
        )
        if status == "inserted":
            imported += 1
        else:
            updated += 1
        if len(samples) < 6:
            samples.append(f"{book['title']} — {book['author']}" if book["author"] else book["title"])

    return ImportResult(
        source="storygraph",
        imported=imported,
        updated=updated,
        skipped=skipped,
        total_seen=total,
        sample_titles=samples,
    )


def import_kindle_clippings(db: Database, content: bytes) -> ImportResult:
    """Import books AND highlight quotes from a Kindle `My Clippings.txt` file."""
    import hashlib

    text = _decode_bytes(content)
    blocks = text.split("==========")
    seen_books: dict[str, tuple[str, str]] = {}
    highlights_saved = 0
    total_blocks = 0

    for block in blocks:
        raw_lines = [ln.strip() for ln in block.strip().splitlines()]
        lines = [ln for ln in raw_lines if ln]
        if not lines:
            continue
        header = lines[0].lstrip("\ufeff").strip()
        if not header:
            continue
        total_blocks += 1
        # Format is usually "Book Title (Author Name)"
        m = re.match(r"^(.+?)\s*\(([^()]+)\)\s*$", header)
        if m:
            title, author = m.group(1).strip(), m.group(2).strip()
            # Handle "Last, First"
            if "," in author and len(author.split(",")) == 2:
                last, first = [p.strip() for p in author.split(",")]
                author = f"{first} {last}"
        else:
            title, author = header, ""
        key = f"{title.lower()}::{author.lower()}"
        seen_books[key] = (title, author)

        # Extract the highlight / note body (lines after the "- Your Highlight ..." metadata line)
        if len(lines) >= 3:
            meta_line = lines[1]
            # Skip bookmarks (they have no quote body)
            if "bookmark" not in meta_line.lower():
                quote = "\n".join(lines[2:]).strip()
                if len(quote) >= 8:
                    norm_q = re.sub(r"\s+", " ", quote.lower()).strip()
                    dedup = hashlib.sha256(f"{title.lower()}::{norm_q}".encode("utf-8")).hexdigest()
                    if db.upsert_clipping(
                        dedup_hash=dedup,
                        book_title=title,
                        book_author=author,
                        quote=quote,
                        metadata_line=meta_line,
                    ):
                        highlights_saved += 1

    imported = updated = 0
    samples: list[str] = []
    for title, author in seen_books.values():
        book, status = db.upsert_book(
            {
                "title": title,
                "author": author,
                "shelf": "read",
                "source_origin": "kindle_clippings",
            }
        )
        if status == "inserted":
            imported += 1
        else:
            updated += 1
        if len(samples) < 6:
            samples.append(f"{book['title']} — {book['author']}" if book["author"] else book["title"])

    total_clippings = db.count_clippings()
    return ImportResult(
        source="kindle_clippings",
        imported=imported,
        updated=updated,
        skipped=0,
        total_seen=len(seen_books),
        sample_titles=samples,
        notes=[
            f"Parsed {total_blocks} clippings across {len(seen_books)} unique books "
            f"({highlights_saved} new highlights saved, {total_clippings} total)."
        ],
    )


def import_quick_list(db: Database, raw_text: str, shelf: str = "read") -> ImportResult:
    """Import newline-separated books ('Title - Author', 'Title by Author', or 'Title')."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    imported = updated = skipped = 0
    samples: list[str] = []

    for line in lines:
        # Strip leading bullet or number
        line = re.sub(r"^[\-\*\d\.\)\s]+", "", line).strip()
        if not line:
            skipped += 1
            continue
        title, author = line, ""
        if " — " in line:
            title, author = [p.strip() for p in line.split(" — ", 1)]
        elif " - " in line:
            title, author = [p.strip() for p in line.split(" - ", 1)]
        elif " by " in line.lower():
            idx = line.lower().rfind(" by ")
            title, author = line[:idx].strip(), line[idx + 4 :].strip()

        book, status = db.upsert_book(
            {
                "title": title,
                "author": author,
                "shelf": _map_shelf(shelf),
                "source_origin": "quick_paste",
            }
        )
        if status == "inserted":
            imported += 1
        else:
            updated += 1
        if len(samples) < 6:
            samples.append(f"{book['title']} — {book['author']}" if book["author"] else book["title"])

    return ImportResult(
        source="quick_paste",
        imported=imported,
        updated=updated,
        skipped=skipped,
        total_seen=len(lines),
        sample_titles=samples,
    )
