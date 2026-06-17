"""Tests for src/pipeline/itemtype.py — characterizes SKILL.md 2e behavior
plus the never-default-to-webpage guarantee."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pipeline.itemtype import (  # noqa: E402
    CROSSREF_TO_ZOTERO_TYPE,
    DEFAULT_FIELD_IDS,
    DEFAULT_ITEM_TYPE,
    field_ids_for,
    resolve_item_type,
)


def test_known_crossref_types_map_as_in_skill():
    # The original SKILL.md 2e mapping must be preserved exactly.
    assert resolve_item_type("journal-article") == "journalArticle"
    assert resolve_item_type("proceedings-article") == "conferencePaper"
    assert resolve_item_type("book-chapter") == "bookSection"
    assert resolve_item_type("posted-content") == "preprint"
    assert resolve_item_type("book") == "book"
    assert resolve_item_type("dissertation") == "thesis"
    assert resolve_item_type("report") == "report"
    assert resolve_item_type("dataset") == "dataset"


def test_case_and_whitespace_insensitive():
    assert resolve_item_type("  Journal-Article ") == "journalArticle"


def test_unknown_type_never_webpage():
    # The whole point of the fix: unknown → journalArticle, NOT webpage.
    assert resolve_item_type("totally-unknown-type") == DEFAULT_ITEM_TYPE
    assert resolve_item_type(None) == DEFAULT_ITEM_TYPE
    assert resolve_item_type("") == DEFAULT_ITEM_TYPE
    assert DEFAULT_ITEM_TYPE != "webpage"


def test_no_mapping_value_is_webpage():
    assert "webpage" not in CROSSREF_TO_ZOTERO_TYPE.values()


def test_crossref_wins_over_openalex():
    assert resolve_item_type("book", openalex_type="article") == "book"


def test_openalex_used_when_crossref_missing_or_unknown():
    assert resolve_item_type(None, openalex_type="preprint") == "preprint"
    assert resolve_item_type("mystery", openalex_type="report") == "report"


def test_ssrn_working_paper_resolves_to_preprint_not_webpage():
    # SSRN "Broken Ladder" came in as webpage before; posted-content → preprint.
    assert resolve_item_type("posted-content", has_doi=False) == "preprint"


def test_field_ids_fallback():
    assert field_ids_for("journalArticle")["publicationTitle"] == 12
    assert field_ids_for("nonexistent") == DEFAULT_FIELD_IDS
