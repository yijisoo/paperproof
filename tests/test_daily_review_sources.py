"""Tests for CrossRef + OpenAlex metadata normalization (issue #4).

No network: a fake opener returns canned JSON, mirroring how crossref.py injects
its opener.
"""
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from daily_review import sources  # noqa: E402


def fake_opener(payload):
    def _open(req, timeout=None):
        return io.BytesIO(json.dumps(payload).encode())
    return _open


def test_crossref_meta_normalizes_message():
    payload = {"message": {
        "title": ["The Nature of Procrastination"],
        "issued": {"date-parts": [[2007, 3]]},
        "container-title": ["Psychological Bulletin"],
        "author": [{"family": "Steel", "given": "Piers"}],
        "volume": "133", "issue": "1", "page": "65-94",
    }}
    m = sources.crossref_meta("10.1/x", opener=fake_opener(payload))
    assert m["title"] == "The Nature of Procrastination"
    assert m["year"] == "2007"
    assert m["venue"] == "Psychological Bulletin"
    assert m["authors"] == [("Steel", "Piers")]
    assert m["volume"] == "133" and m["issue"] == "1" and m["pages"] == "65-94"


def test_crossref_meta_tolerates_missing_fields():
    m = sources.crossref_meta("10.1/x", opener=fake_opener({"message": {"title": ["Bare"]}}))
    assert m["title"] == "Bare"
    assert m["year"] is None and m["venue"] is None and m["pages"] is None
    assert m["authors"] == []


def test_openalex_meta_normalizes_work():
    payload = {
        "display_name": "The Nature of Procrastination",
        "publication_year": 2007,
        "primary_location": {"source": {"display_name": "Psychological Bulletin"}},
        "biblio": {"volume": "133", "issue": "1", "first_page": "65", "last_page": "94"},
        "authorships": [{"author": {"display_name": "Piers Steel"}}],
    }
    m = sources.openalex_meta("10.1/x", opener=fake_opener(payload))
    assert m["title"] == "The Nature of Procrastination"
    assert m["year"] == "2007"
    assert m["venue"] == "Psychological Bulletin"
    assert m["authors"] == [("Steel", "Piers")]
    assert m["volume"] == "133" and m["issue"] == "1" and m["pages"] == "65-94"


def test_openalex_meta_tolerates_missing_fields():
    m = sources.openalex_meta("10.1/x", opener=fake_opener({"display_name": "Bare"}))
    assert m["title"] == "Bare"
    assert m["year"] is None and m["venue"] is None and m["pages"] is None
    assert m["authors"] == []


def test_openalex_single_token_author_has_empty_first_name():
    payload = {"display_name": "X", "authorships": [{"author": {"display_name": "Aristotle"}}]}
    m = sources.openalex_meta("10.1/x", opener=fake_opener(payload))
    assert m["authors"] == [("Aristotle", "")]
