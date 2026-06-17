"""Tests for src/pipeline/crossref.py — pure matchers + offline-replayed fetchers."""
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pipeline import crossref as cr  # noqa: E402


# ── recorded CrossRef responses (trimmed to the fields the code reads) ──────────
DOI_RESPONSE = {
    "message": {
        "DOI": "10.1037/0033-2909.133.1.65",
        "title": ["The Nature of Procrastination"],
        "type": "journal-article",
        "author": [{"given": "Piers", "family": "Steel"}],
        "issued": {"date-parts": [[2007]]},
    }
}
TITLE_RESPONSE = {
    "message": {
        "items": [
            {"title": ["The Nature of Procrastination"],
             "author": [{"given": "Piers", "family": "Steel"}],
             "issued": {"date-parts": [[2007]]}, "type": "journal-article"},
            {"title": ["Something Unrelated"], "author": [{"family": "Nobody"}]},
        ]
    }
}


def _opener(payload):
    def fake(req, timeout=10):
        return io.BytesIO(json.dumps(payload).encode())
    return fake


def test_crossref_by_doi_replayed():
    msg = cr.crossref_by_doi("10.1037/0033-2909.133.1.65", opener=_opener(DOI_RESPONSE))
    assert msg["DOI"] == "10.1037/0033-2909.133.1.65"
    assert msg["title"][0] == "The Nature of Procrastination"
    assert msg["type"] == "journal-article"


def test_crossref_by_title_replayed():
    items = cr.crossref_by_title("nature of procrastination", opener=_opener(TITLE_RESPONSE))
    assert len(items) == 2
    assert items[0]["title"][0] == "The Nature of Procrastination"


def test_jaccard_known_values():
    # stopwords (the/of) dropped → both sides {nature, procrastination}
    assert cr.jaccard("The Nature of Procrastination", "Nature of Procrastination") == 1.0
    # {nature,procrastination} ∩ {nature,procrastination,meta,analytic,review} = 2/5
    assert abs(cr.jaccard("The Nature of Procrastination",
                          "Nature of Procrastination: A Meta-Analytic Review") - 0.4) < 1e-9
    # disjoint content words → 0
    assert cr.jaccard("The Nature of Procrastination", "Quantum Gravity Loops") == 0.0
    assert cr.jaccard("", "") == 0.0


def test_jaccard_identical_is_one():
    assert cr.jaccard("Distributed Cognition", "distributed cognition!") == 1.0


def test_author_matches():
    authors = [{"given": "Piers", "family": "Steel"}]
    assert cr.author_matches("steel-2007-procrastination", authors)
    assert not cr.author_matches("hutchins-1995-cognition", authors)


def test_year_matches_within_one():
    assert cr.year_matches("steel-2007-x", 2007)
    assert cr.year_matches("steel-2007-x", 2008)
    assert cr.year_matches("steel-2007-x", 2006)
    assert not cr.year_matches("steel-2007-x", 2010)


def test_year_matches_no_year_in_slug_passes():
    # slug without a parseable year → don't filter (returns True)
    assert cr.year_matches("steel", 2007)
    assert cr.year_matches("steel-procrastination-x", 1999)
