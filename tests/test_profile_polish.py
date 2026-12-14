"""Tests for taste profile genre aggregation, foreign/junk tag filtering, and author deduplication."""

from __future__ import annotations

from pathlib import Path

from app.db import Database
from app.services.profile import (
    author_group_key,
    build_taste_profile,
    normalize_author_display,
)


def test_normalize_author_display_and_group_key() -> None:
    assert normalize_author_display("Kate Meader [Meader, Kate]") == "Kate Meader"
    assert normalize_author_display("Saman, Julie, Saman, J.") == "Julie Saman"
    assert normalize_author_display("Caroline Peckham, Susanne Valenti") == "Caroline Peckham & Susanne Valenti"
    assert normalize_author_display("Caroline Peckham & Susanne Valenti") == "Caroline Peckham & Susanne Valenti"
    assert normalize_author_display("Caroline Peckham and Susanne Valenti") == "Caroline Peckham & Susanne Valenti"
    assert normalize_author_display("Peckham, Caroline, Valenti, Susanne") == "Caroline Peckham & Susanne Valenti"
    assert normalize_author_display("Maas, Sarah J.") == "Sarah J. Maas"

    # Co-author separator variants and orderings share one canonical group key
    k1 = author_group_key("Caroline Peckham, Susanne Valenti")
    k2 = author_group_key("Caroline Peckham & Susanne Valenti")
    k3 = author_group_key("Caroline Peckham and Susanne Valenti")
    k4 = author_group_key("Susanne Valenti & Caroline Peckham")
    assert k1 == k2 == k3 == k4

    assert author_group_key("Kate Meader [Meader, Kate]") == author_group_key("Kate Meader")


def test_profile_merges_duplicate_authors_and_cleans_displays(tmp_path: Path) -> None:
    db = Database(tmp_path / "authors.db")

    # 9 books with comma separator + 6 books with '&' separator -> 15 total under one author entry
    for i in range(9):
        db.upsert_book(
            {
                "title": f"Zodiac Academy {i + 1}",
                "author": "Caroline Peckham, Susanne Valenti",
                "shelf": "read",
                "date_read": "2026-01-10",
            }
        )
    for i in range(6):
        db.upsert_book(
            {
                "title": f"Ruthless Boys {i + 1}",
                "author": "Caroline Peckham & Susanne Valenti",
                "shelf": "read",
                "date_read": "2026-02-10",
            }
        )
    db.upsert_book(
        {
            "title": "Irresistible You",
            "author": "Kate Meader [Meader, Kate]",
            "shelf": "read",
            "rating": 5,
            "date_read": "2026-03-01",
        }
    )
    db.upsert_book(
        {
            "title": "The Doctor",
            "author": "Saman, Julie, Saman, J.",
            "shelf": "read",
            "rating": 5,
            "date_read": "2026-03-05",
        }
    )

    profile = build_taste_profile(db, year=2026)

    assert profile.top_authors[0]["author"] == "Caroline Peckham & Susanne Valenti"
    assert profile.top_authors[0]["count"] == 15
    author_names = [a["author"] for a in profile.top_authors]
    assert "Kate Meader" in author_names
    assert "Kate Meader [Meader, Kate]" not in author_names
    assert "Julie Saman" in author_names
    assert "Saman, Julie, Saman, J." not in author_names

    # Year-in-Review top author and Hall of Fame are also cleaned/merged
    yir = profile.year_in_review
    assert yir["top_author"] == {"author": "Caroline Peckham & Susanne Valenti", "count": 15}
    hof_authors = {b["author"] for b in yir["hall_of_fame"]}
    assert "Kate Meader" in hof_authors
    assert "Julie Saman" in hof_authors

    # loved_books author display is cleaned
    loved_authors = {b["author"] for b in profile.loved_books}
    assert "Kate Meader" in loved_authors
    assert "Julie Saman" in loved_authors


def test_profile_genres_aggregate_all_read_books_and_filter_foreign_junk(tmp_path: Path) -> None:
    db = Database(tmp_path / "genres.db")

    # 1 unrated book with messy Spanish/Open Library junk tags (would have dominated old read_books[:15]!)
    db.upsert_book(
        {
            "title": "The Dispossessed",
            "author": "Ursula K. Le Guin",
            "shelf": "read",
            "genres": [
                "Anarchism",
                "Anarquismo",
                "Ciencia-ficción",
                "Fantasía",
                "Novela",
                "Roman",
                "Romane",
                "book_set",
                "Accessible book",
                "Protected DAISY",
                "In library",
                "Lending library",
                "OverDrive",
                "Large type books",
                "Fiction",
                "General",
            ],
        }
    )

    # 25 unrated Romance/Romantasy books (past the old [:15] slice)
    for i in range(25):
        db.upsert_book(
            {
                "title": f"Romantasy Hit {i + 1}",
                "author": "Sarah J. Maas",
                "shelf": "read",
                "genres": ["Romantasy", "Romance", "Fiction"],
                "tropes": ["romantasy", "Fae"],
            }
        )

    profile = build_taste_profile(db)
    genre_map = {g["name"]: g["count"] for g in profile.top_genres}
    genre_names_lower = {g["name"].lower() for g in profile.top_genres}

    # Counts all 25 read books (deduped per book across genres+tropes)
    assert genre_map["Romantasy"] == 25
    assert genre_map["Romance"] == 25
    assert genre_map["Fae"] == 25

    # Junk, foreign, and generic tags are stripped when real genres exist
    for forbidden in (
        "anarquismo",
        "ciencia-ficción",
        "fantasía",
        "novela",
        "roman",
        "romane",
        "book_set",
        "accessible book",
        "protected daisy",
        "in library",
        "lending library",
        "overdrive",
        "large type books",
        "fiction",
        "general",
    ):
        assert forbidden not in genre_names_lower


def test_profile_genres_weight_high_rated_books_higher(tmp_path: Path) -> None:
    db = Database(tmp_path / "weighted_genres.db")

    # 2 five-star Cozy Fantasy books -> weighted score 4, book count 2
    for i in range(2):
        db.upsert_book(
            {
                "title": f"Cozy {i}",
                "author": "Author A",
                "shelf": "read",
                "rating": 5,
                "genres": ["Cozy Fantasy"],
            }
        )
    # 3 unrated Thriller books -> weighted score 3, book count 3
    for i in range(3):
        db.upsert_book(
            {
                "title": f"Thriller {i}",
                "author": "Author B",
                "shelf": "read",
                "genres": ["Thriller"],
            }
        )

    profile = build_taste_profile(db)
    assert profile.top_genres[0] == {"name": "Cozy Fantasy", "count": 2}
    assert profile.top_genres[1] == {"name": "Thriller", "count": 3}
