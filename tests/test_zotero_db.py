"""Characterization tests for src/pipeline/zotero_db.py against a fixture DB."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from fixtures.zotero_fixture import make_db  # noqa: E402
from pipeline import zotero_db as zdb  # noqa: E402


@pytest.fixture
def db(tmp_path):
    conn = make_db(tmp_path / "z.sqlite")
    yield conn
    conn.close()


def _title_of(c, key):
    return c.execute(
        """SELECT idv.value FROM items i JOIN itemData id ON i.itemID=id.itemID
             JOIN itemDataValues idv ON id.valueID=idv.valueID
            WHERE i.key=? AND id.fieldID=110""", (key,)
    ).fetchone()[0]


def test_random_key_valid_alphabet(db):
    c = db.cursor()
    for _ in range(1000):
        k = zdb.random_key(c, check_collections=True)
        assert len(k) == 8 and not (set(k) & set("01O"))


def test_normalize_title():
    assert zdb.normalize_title("The  Náture, of X!") == "the nature of x"
    assert zdb.normalize_title("") == ""


def test_clean_given():
    # Actual behavior of the ported regex `^[A-Z][a-z]+\.,?\s*`: strips a
    # "Word." style honorific. (It does NOT strip "PhD," — capital D, no period.)
    assert zdb.clean_given("Prof. Jennifer N.") == "Jennifer N."
    assert zdb.clean_given("Dr. Alan") == "Alan"
    assert zdb.clean_given("Jennifer") == "Jennifer"
    assert zdb.clean_given("PhD, Jennifer N.") == "PhD, Jennifer N."  # not stripped


def test_get_or_create_collection(db):
    c = db.cursor()
    cid, key, created = zdb.get_or_create_collection(c, "My Topic")
    assert created and len(key) == 8 and not (set(key) & set("01O"))
    cid2, key2, created2 = zdb.get_or_create_collection(c, "My Topic")
    assert (cid2, key2) == (cid, key) and created2 is False


def test_insert_then_index_and_match(db):
    c = db.cursor()
    cid, _, _ = zdb.get_or_create_collection(c, "T")
    rec = {
        "item_type": "journalArticle", "title": "The Nature of Procrastination",
        "doi": "10.1037/0033-2909.133.1.65", "journal": "Psych Bulletin",
        "year": "2007", "authors": [{"first": "Piers", "last": "Steel"}],
    }
    slug_to_key, log = zdb.match_or_insert(c, {"steel2007": rec}, cid, {}, {})
    key = slug_to_key["steel2007"]
    assert log[0][1] == "inserted" and not (set(key) & set("01O"))

    # re-index: DOI dedup (the primary, working path) sees it
    by_doi, by_tay, items = zdb.index_collection(c, cid)
    assert len(items) == 1
    assert "10.1037/0033-2909.133.1.65" in by_doi

    # second pass with same DOI → matched, not inserted (no duplicate)
    s2k, log2 = zdb.match_or_insert(c, {"dup": dict(rec)}, cid, by_doi, by_tay)
    assert log2[0][1] == "matched-doi" and s2k["dup"] == key
    assert c.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


def test_year_and_journal_stored_on_insert_and_tay_dedup(db):
    """Labeled follow-up fix: records carry 'year'/'journal'; insert now aliases
    them to the Zotero fields date/publicationTitle, so an inserted item stores
    both and title+author+year dedup works (a no-DOI duplicate matches)."""
    c = db.cursor()
    cid, _, _ = zdb.get_or_create_collection(c, "T")
    rec = {"item_type": "journalArticle", "title": "Distributed Cognition",
           "year": "2000", "journal": "MIT Press",
           "authors": [{"first": "Ed", "last": "Hutchins"}]}
    _, log = zdb.match_or_insert(c, {"a": dict(rec)}, cid, {}, {})
    key = log[0][2]
    stored = {r[0] for r in c.execute(
        "SELECT id.fieldID FROM items i JOIN itemData id ON i.itemID=id.itemID WHERE i.key=?", (key,))}
    assert 14 in stored and 12 in stored  # date + publicationTitle now stored
    by_doi, by_tay, _ = zdb.index_collection(c, cid)
    assert ("distributed cognition", "hutchins", "2000") in by_tay  # year present
    _, log2 = zdb.match_or_insert(c, {"b": dict(rec)}, cid, by_doi, by_tay)
    assert log2[0][1] == "matched-tay"  # no-DOI duplicate now dedups correctly
    assert c.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


def test_merge_only_fills_empty_fields(db):
    c = db.cursor()
    cid, _, _ = zdb.get_or_create_collection(c, "T")
    # insert with a DOI but no volume
    rec = {"item_type": "journalArticle", "title": "Paper", "doi": "10.1/x",
           "year": "2020", "authors": [{"first": "A", "last": "Bee"}]}
    zdb.match_or_insert(c, {"x": rec}, cid, {}, {})
    by_doi, by_tay, _ = zdb.index_collection(c, cid)
    existing = by_doi["10.1/x"]
    # merge new metadata: volume is empty → filled; DOI present → untouched
    changes = zdb.merge_into_existing(c, existing, {"volume": "12", "doi": "10.9/SHOULD-NOT-OVERWRITE"})
    assert "volume" in changes and "DOI" not in changes
    doi = c.execute(
        "SELECT idv.value FROM itemData id JOIN itemDataValues idv ON id.valueID=idv.valueID "
        "WHERE id.itemID=? AND id.fieldID=26", (existing["item_id"],)).fetchone()[0]
    assert doi == "10.1/x"


def test_invalid_field_for_type_skipped(db):
    c = db.cursor()
    # 'volume' (fieldID 4) is valid for journalArticle but not preprint
    assert zdb.field_id_for(c, "journalArticle", "volume") == 4
    assert zdb.field_id_for(c, "preprint", "volume") is None


def test_apply_title_case_to_inserted_only(db):
    c = db.cursor()
    cid, _, _ = zdb.get_or_create_collection(c, "T")
    rec = {"item_type": "journalArticle", "title": "the nature of procrastination",
           "doi": "10.1/steel", "year": "2007", "authors": [{"first": "P", "last": "Steel"}]}
    _, log = zdb.match_or_insert(c, {"s": rec}, cid, {}, {})
    fixed = zdb.apply_title_case_to_inserted(c, log)
    key = log[0][2]
    assert _title_of(c, key) == "The Nature of Procrastination"
    assert any(k == key for k, _ in fixed)

    # a matched item (same DOI) must NOT be re-cased
    by_doi, by_tay, _ = zdb.index_collection(c, cid)
    _, log2 = zdb.match_or_insert(c, {"s2": dict(rec)}, cid, by_doi, by_tay)
    assert log2[0][1] == "matched-doi"
    fixed2 = zdb.apply_title_case_to_inserted(c, log2)
    assert fixed2 == []
