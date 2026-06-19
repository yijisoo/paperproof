"""Tests for the real corrector: read metadata, fetch CrossRef+OpenAlex by DOI,
run consensus, apply auto-edits (issue #4). Fetchers are injected — no network."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from fixtures.zotero_fixture import make_db  # noqa: E402
from pipeline import zotero_db as zdb  # noqa: E402
from daily_review import corrector as corrector_mod  # noqa: E402


@pytest.fixture
def db(tmp_path):
    conn = make_db(tmp_path / "z.sqlite")
    yield conn
    conn.close()


def _item(conn, key, **fields):
    c = conn.cursor()
    c.execute("INSERT INTO items (itemTypeID, key) VALUES (4, ?)", (key,))
    item_id = c.lastrowid
    name_to_fid = {"title": 110, "publicationTitle": 12, "DOI": 26, "date": 14}
    for name, value in fields.items():
        vid = zdb.upsert_value(c, value)
        c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)",
                  (item_id, name_to_fid[name], vid))
    conn.commit()
    return item_id


def _meta(title=None, year=None, venue=None, authors=None):
    return {"title": title, "year": year, "venue": venue, "authors": authors or [],
            "volume": None, "issue": None, "pages": None}


def test_corrector_applies_tier_a_and_returns_queue(db):
    # substantive difference (typo), not case-only — case-only is intentionally ignored
    iid = _item(db, "CDO23456", title="The Nature of Procrastnation", DOI="10.1/x",
                publicationTitle="Jrnl A")
    cr = _meta(title="The Nature of Procrastination", venue="Journal B")
    oa = _meta(title="The Nature of Procrastination", venue="Journal C")  # venue disagrees → queued
    corrector = corrector_mod.make_corrector(lambda doi: cr, lambda doi: oa)

    applied, queued = corrector(db, "CDO23456")

    new_title = db.execute(
        "SELECT idv.value FROM itemData id JOIN itemDataValues idv ON id.valueID=idv.valueID "
        "WHERE id.itemID=? AND id.fieldID=110", (iid,)).fetchone()[0]
    assert new_title == "The Nature of Procrastination"  # title auto-applied
    assert ("title", "The Nature of Procrastnation", "The Nature of Procrastination") in applied
    assert any(q["field"] == "venue" for q in queued)  # venue queued


def test_corrector_skips_items_without_doi_and_never_fetches(db):
    _item(db, "NODOI234", title="No DOI here")

    def boom(doi):
        raise AssertionError("should not fetch without a DOI")

    corrector = corrector_mod.make_corrector(boom, boom)
    assert corrector(db, "NODOI234") == ([], [])


def test_corrector_records_error_and_skips_on_fetch_failure(db):
    _item(db, "FAIL234X", title="Has DOI", DOI="10.1/x")

    def boom(doi):
        raise RuntimeError("crossref down")

    corrector = corrector_mod.make_corrector(boom, lambda doi: _meta())
    applied, queued = corrector(db, "FAIL234X")
    assert applied == [] and queued == []
    assert corrector.errors and corrector.errors[0][0] == "FAIL234X"
