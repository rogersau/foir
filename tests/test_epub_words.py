"""Tests for EPUB most-mentioned words extraction, LLM grouping, and API."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.services import epub_words
from app.services.ebook_library import delete_saved_epub, save_epub_to_library


def make_story_epub(
    title: str = "Quarantine Shadows",
    creator: str = "Test Author",
    chapters: dict[str, str] | None = None,
) -> bytes:
    buf = io.BytesIO()
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    docs = chapters or {
        "copyright.xhtml": (
            "<html><body><p>Copyright 2026 Publisher Press. All rights reserved. "
            "ISBN 9780000000000.</p></body></html>"
        ),
        "ch1.xhtml": (
            "<html><head><title>Chapter 1</title><style>p{color:black}</style></head><body>"
            "<p>In the corridor, Kieran whispered a warning about the shadow. "
            "Kieran's shadow stretched across the quarantine hall while everyone whispered.</p>"
            "<p>Whispering in the dark, Kieran heard another whisper near the shadow. "
            "Shadows moved past the quarantine gate, and Kieran gripped the blade.</p>"
            "<p>The blade glinted as Kieran whispered again under the shadow of Everlake.</p>"
            "</body></html>"
        ),
    }

    manifest_items = []
    spine_items = []
    for idx, fname in enumerate(docs.keys(), start=1):
        item_id = Path(fname).stem
        manifest_items.append(
            f'<item id="{item_id}" href="{fname}" media-type="application/xhtml+xml"/>'
        )
        spine_items.append(f'<itemref idref="{item_id}"/>')

    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{creator}</dc:creator>"
        "<dc:language>en</dc:language>"
        "</metadata>"
        f"<manifest>{''.join(manifest_items)}</manifest>"
        f"<spine>{''.join(spine_items)}</spine>"
        "</package>"
    )

    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            zipfile.ZipInfo("mimetype"),
            b"application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        for fname, html in docs.items():
            zf.writestr(f"OEBPS/{fname}", html)
    return buf.getvalue()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = Database(db_path=tmp_path / "words.db")
    books_dir = tmp_path / "books"
    monkeypatch.setattr(main_module, "db", db)
    monkeypatch.setattr(settings, "books_dir", books_dir)
    monkeypatch.setattr(settings, "llm_provider", "none")
    return db, books_dir


def test_extract_epub_word_stats_skips_frontmatter_and_counts_accurately():
    data = make_story_epub()
    extracted = epub_words.extract_epub_word_stats(data)

    assert extracted["total_words"] > 40
    raw = extracted["raw_counts"]
    # Copyright page should be skipped
    assert "publisher" not in raw
    assert "press" not in raw
    # Possessive Kieran's folds into kieran
    assert raw["kieran"] == 5
    assert raw["whispered"] == 3
    assert raw["whispering"] == 1
    assert raw["whisper"] == 1
    assert raw["shadow"] == 4
    assert raw["shadows"] == 1

    # Proper noun detection flags Kieran
    by_word = {c["word"]: c for c in extracted["candidates"]}
    assert by_word["kieran"]["proper"] is True
    assert by_word["shadow"]["proper"] is False


def test_fallback_grouping_merges_inflections():
    data = make_story_epub()
    extracted = epub_words.extract_epub_word_stats(data)
    stats = epub_words.build_fallback_word_stats(extracted)

    assert stats["llm_refined"] is False
    by_label = {w["label"].lower(): w for w in stats["words"]}
    assert "kieran" in by_label
    assert by_label["kieran"]["count"] == 5
    assert by_label["kieran"]["category"] == "character"
    assert by_label["kieran"]["member_counts"] == {"kieran": 5}
    # shadow + shadows merged
    assert by_label["shadow"]["count"] == 5
    assert by_label["shadow"]["member_counts"] == {"shadow": 4, "shadows": 1}
    # whisper + whispered + whispering merged
    whisper_group = next(w for w in stats["words"] if "whisper" in w["label"].lower())
    assert whisper_group["count"] == 5
    assert whisper_group["member_counts"] == {
        "whispered": 3,
        "whisper": 1,
        "whispering": 1,
    }
    # Per-word counts always add up to the group total.
    for group in stats["words"]:
        assert sum(group["member_counts"].values()) == group["count"]


def test_backfill_member_counts_for_older_stats():
    stats = {
        "words": [
            {
                "label": "hot",
                "count": 5,
                "category": "word",
                "members": ["hot", "heat", "gone"],
            },
            {
                "label": "kieran",
                "count": 5,
                "category": "character",
                "members": ["kieran"],
                "member_counts": {"kieran": 5},
            },
        ]
    }
    raw = {"hot": 3, "heat": 2, "kieran": 5}

    assert epub_words.stats_need_member_counts(stats) is True
    filled = epub_words.backfill_member_counts(stats, raw)

    # Members missing from the raw pass are skipped rather than guessed.
    assert filled["words"][0]["member_counts"] == {"hot": 3, "heat": 2}
    # Existing counts are left untouched.
    assert filled["words"][1]["member_counts"] == {"kieran": 5}
    assert epub_words.stats_need_member_counts(filled) is False


def test_explicit_words_are_counted_not_filtered():
    """Sexual vocabulary must survive stopword and filler filtering."""
    data = make_story_epub(
        chapters={
            "ch1.xhtml": (
                "<html><body><p>Clit, clit and clit again while the shadow held. "
                "Clit clit.</p></body></html>"
            )
        }
    )
    extracted = epub_words.extract_epub_word_stats(data)
    stats = epub_words.build_fallback_word_stats(extracted)

    assert extracted["raw_counts"]["clit"] == 5
    by_label = {w["label"].lower(): w for w in stats["words"]}
    assert by_label["clit"]["count"] == 5
    assert by_label["clit"]["member_counts"] == {"clit": 5}


@pytest.mark.asyncio
async def test_llm_refinement_recomputes_exact_counts_and_ignores_hallucinations(
    env, monkeypatch: pytest.MonkeyPatch
):
    db, _ = env
    data = make_story_epub()
    extracted = epub_words.extract_epub_word_stats(data)

    async def fake_call_llm(_db, _provider, _sys, _usr):
        return json.dumps(
            {
                "summary": "Tense whispers and looming shadows around Kieran.",
                "words": [
                    {
                        "label": "whisper",
                        "category": "motif",
                        "members": ["whisper", "whispered", "whispering", "inventedword"],
                    },
                    {
                        "label": "shadow",
                        "category": "motif",
                        "members": ["shadow", "shadows", "whisper"],  # duplicate 'whisper' ignored
                    },
                    {
                        "label": "Kieran",
                        "category": "character",
                        "members": ["kieran"],
                    },
                    {
                        "label": "GhostEntry",
                        "category": "word",
                        "members": ["not_in_book"],
                    },
                ],
            }
        )

    monkeypatch.setattr(epub_words, "resolve_llm_provider", lambda _db: "openai")
    monkeypatch.setattr(epub_words, "_call_llm", fake_call_llm)

    stats = await epub_words.refine_word_stats_with_llm(
        db,
        book_title="Quarantine Shadows",
        book_author="Test Author",
        extracted=extracted,
    )

    assert stats["llm_refined"] is True
    assert stats["provider"] == "openai"
    assert "whispers" in stats["summary"].lower()
    by_label = {w["label"]: w for w in stats["words"]}
    assert "GhostEntry" not in by_label
    assert by_label["whisper"]["count"] == 5
    assert "inventedword" not in by_label["whisper"]["members"]
    assert by_label["whisper"]["member_counts"] == {
        "whispered": 3,
        "whisper": 1,
        "whispering": 1,
    }
    # Duplicate claim on 'whisper' was not double-counted in 'shadow'
    assert by_label["shadow"]["count"] == 5
    assert by_label["shadow"]["member_counts"] == {"shadow": 4, "shadows": 1}
    assert by_label["Kieran"]["count"] == 5
    assert by_label["Kieran"]["category"] == "character"
    assert by_label["Kieran"]["member_counts"] == {"kieran": 5}


def test_save_epub_generates_word_stats_and_delete_clears_them(env):
    db, _ = env
    book, _ = db.upsert_book({"title": "Quarantine Shadows", "author": "Test Author"})
    data = make_story_epub()

    save_epub_to_library(db, book, data, title="Quarantine Shadows", author="Test Author")

    stored = db.get_book_word_stats(book["id"])
    assert stored is not None
    assert stored["total_words"] > 40
    assert len(stored["words"]) > 0

    refreshed_book = db.get_book(book["id"])
    assert refreshed_book["has_word_stats"] is True

    delete_saved_epub(db, refreshed_book)
    assert db.get_book_word_stats(book["id"]) is None


def test_word_stats_api_get_and_refresh(env, monkeypatch: pytest.MonkeyPatch):
    db, _ = env
    client = TestClient(main_module.app)

    book_no_epub, _ = db.upsert_book({"title": "No File", "author": "Someone"})
    res0 = client.get(f"/api/books/{book_no_epub['id']}/word-stats")
    assert res0.status_code == 200
    assert res0.json()["has_epub"] is False

    book, _ = db.upsert_book({"title": "Quarantine Shadows", "author": "Test Author"})
    save_epub_to_library(
        db, book, make_story_epub(), title="Quarantine Shadows", author="Test Author"
    )

    res1 = client.get(f"/api/books/{book['id']}/word-stats")
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["has_epub"] is True
    assert body1["stats"]["total_words"] > 40
    assert all(entry.get("member_counts") for entry in body1["stats"]["words"])

    # Older saved stats (predating per-word counts) are backfilled on read.
    stored = db.get_book_word_stats(book["id"])
    assert stored is not None
    for entry in stored["words"]:
        entry.pop("member_counts", None)
    db.set_book_word_stats(book["id"], stored)

    res_backfill = client.get(f"/api/books/{book['id']}/word-stats")
    assert res_backfill.status_code == 200
    for entry in res_backfill.json()["stats"]["words"]:
        assert entry["member_counts"]
        assert sum(entry["member_counts"].values()) == entry["count"]
    assert all(
        entry.get("member_counts")
        for entry in db.get_book_word_stats(book["id"])["words"]
    )

    async def fake_call_llm(_db, _provider, _sys, _usr):
        return json.dumps(
            {
                "summary": "Dark corridor tension.",
                "words": [
                    {"label": "whisper", "category": "motif", "members": ["whisper", "whispered", "whispering"]},
                    {"label": "Kieran", "category": "character", "members": ["kieran"]},
                ],
            }
        )

    monkeypatch.setattr(epub_words, "resolve_llm_provider", lambda _db: "gemini")
    monkeypatch.setattr(epub_words, "_call_llm", fake_call_llm)

    res2 = client.post(f"/api/books/{book['id']}/word-stats/refresh")
    assert res2.status_code == 200
    body2 = res2.json()
    assert body2["status"] == "ready"
    assert body2["stats"]["llm_refined"] is True
    assert body2["stats"]["summary"] == "Dark corridor tension."
    assert body2["stats"]["words"][0]["count"] == 5


def test_schedule_unrefined_skips_catalog_scan_while_batch_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One-at-a-time EPUB imports must not re-scan the catalog per file."""
    import asyncio

    db = Database(db_path=tmp_path / "words.db")
    monkeypatch.setattr(epub_words, "resolve_llm_provider", lambda _db: "gemini")
    scans: list[int] = []
    real_list_books = db.list_books

    def counting_list_books(*args, **kwargs):
        scans.append(1)
        return real_list_books(*args, **kwargs)

    monkeypatch.setattr(db, "list_books", counting_list_books)

    async def scenario() -> int:
        task = asyncio.create_task(asyncio.sleep(60))
        epub_words._UNREFINED_BATCH_TASK = task
        try:
            return epub_words.schedule_unrefined_epub_word_analyses(db)
        finally:
            task.cancel()
            epub_words._UNREFINED_BATCH_TASK = None
            try:
                await task
            except asyncio.CancelledError:
                pass

    assert asyncio.run(scenario()) == 0
    assert scans == []
