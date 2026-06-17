"""Integration smoke test: proves the names + signatures the rewritten
research-draft/SKILL.md imports and calls actually line up.

Mirrors how SKILL.md establishes the import path ($PAPERPROOF/src) and runs the
CITE + RECONCILE orchestration. Catches signature drift between the modules and
the skill's call sites — the main risk of the SKILL.md thinning, which can't be
run end-to-end here.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# exactly what SKILL.md does: sys.path.insert(0, $PAPERPROOF/src)
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import pytest

from fixtures.zotero_fixture import make_db  # noqa: E402

# The exact imports the rewritten SKILL.md performs:
from pipeline.zotero_db import (  # noqa: E402
    get_or_create_collection, index_collection, match_or_insert,
    apply_title_case_to_inserted, clean_given,
)
from pipeline.reference import parse_references  # noqa: E402
from pipeline.crossref import (  # noqa: E402
    crossref_by_doi, crossref_by_title, jaccard, author_matches, year_matches,
)
from pipeline.itemtype import (  # noqa: E402
    resolve_item_type, CROSSREF_TO_ZOTERO_TYPE, ZOTERO_FIELD_IDS, DEFAULT_FIELD_IDS,
)
from pipeline.reconcile import (  # noqa: E402
    extract_citation_contexts, safe_parse, evidence_present_in_pdf,
)


@pytest.fixture
def conn(tmp_path):
    c = make_db(tmp_path / "z.sqlite")
    yield c
    c.close()


def test_cite_orchestration_matches_skill_callsites(conn):
    c = conn.cursor()
    TOPIC_RAW = "AI and Cognition"

    # 2b: 3-tuple unpack, exactly as SKILL.md now does
    collection_id, col_key, created = get_or_create_collection(c, TOPIC_RAW)
    assert created and not (set(col_key) & set("01O"))

    # 2b': index returns the 3 names SKILL.md unpacks
    existing_by_doi, existing_by_tay, existing_items = index_collection(c, collection_id)
    assert existing_items == []

    # 2c: reference parsing
    draft = ("## References\n"
             "[@steel2007]: Steel, P. (2007). the nature of procrastination. "
             "https://doi.org/10.1037/0033-2909.133.1.65\n")
    refs = parse_references(draft)
    assert "steel2007" in refs

    # 2e: type resolution helper available and sane
    assert resolve_item_type("journal-article") == "journalArticle"

    # 2f: build citations_data and run match_or_insert with SKILL's arg order
    citations_data = {
        "steel2007": {
            "item_type": resolve_item_type("journal-article"),
            "title": "the nature of procrastination",
            "doi": "10.1037/0033-2909.133.1.65", "journal": "Psych Bulletin",
            "year": "2007", "authors": [{"first": "Piers", "last": "Steel"}],
        }
    }
    SLUG_TO_KEY, match_log = match_or_insert(
        c, citations_data, collection_id, existing_by_doi, existing_by_tay
    )
    # the exact 4-tuple unpacking SKILL.md's print loop uses
    for slug, status, key, changes in match_log:
        assert slug == "steel2007" and status == "inserted"
        assert isinstance(changes, list)
    assert not (set(SLUG_TO_KEY["steel2007"]) & set("01O"))

    # 2f': title-case applied to inserted items
    fixed = apply_title_case_to_inserted(c, match_log)
    assert any(k == SLUG_TO_KEY["steel2007"] for k, _ in fixed)

    # clean_given is importable and callable
    assert clean_given("Prof. Piers") == "Piers"


def test_reconcile_orchestration_matches_skill_callsites(conn):
    c = conn.cursor()
    collection_id, _, _ = get_or_create_collection(c, "T")
    citations_data = {
        "WXYZ3456": {"title": "Procrastination", "authors": [], "year": "2007",
                     "doi": "10.1/x", "pdf_path": None, "pdf_text_chars": 0,
                     "scan_only": False},
    }
    SLUG_TO_KEY = {"steel2007": "WXYZ3456"}
    text = "A paragraph citing [@steel2007] here."

    contexts = extract_citation_contexts(text, SLUG_TO_KEY, citations_data)
    assert len(contexts) == 1 and contexts[0]["zotero_key"] == "WXYZ3456"

    parsed = safe_parse('```json\n{"status": "accurate", "evidence": null}\n```')
    assert parsed["status"] == "accurate"
    # firewall callable with injected pdftotext output (no real file)
    assert evidence_present_in_pdf("delay of action", "x.pdf",
                                   runner=lambda p: "the voluntary delay of action") is True


def test_crossref_helpers_importable():
    # names SKILL.md 2d imports must exist and behave
    assert jaccard("a b c", "a b c") == 1.0
    assert author_matches("steel-2007-x", [{"family": "Steel"}])
    assert year_matches("steel-2007-x", 2008)
    assert callable(crossref_by_doi) and callable(crossref_by_title)
