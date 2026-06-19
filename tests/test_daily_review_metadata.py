"""Tests for reading an item's current metadata + PDF presence (issue #4)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from fixtures.zotero_fixture import make_db  # noqa: E402
from pipeline import zotero_db as zdb  # noqa: E402
from daily_review import metadata  # noqa: E402


@pytest.fixture
def db(tmp_path):
    conn = make_db(tmp_path / "z.sqlite")
    yield conn
    conn.close()


def _journal_item(conn, key, **fields):
    c = conn.cursor()
    c.execute("INSERT INTO items (itemTypeID, key) VALUES (4, ?)", (key,))
    item_id = c.lastrowid
    name_to_fid = {"title": 110, "publicationTitle": 12, "DOI": 26, "volume": 4,
                   "issue": 5, "pages": 10, "date": 14}
    for name, value in fields.items():
        vid = zdb.upsert_value(c, value)
        c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)",
                  (item_id, name_to_fid[name], vid))
    conn.commit()
    return item_id


def _add_author(conn, item_id, first, last, order):
    c = conn.cursor()
    c.execute("INSERT INTO creators (firstName, lastName, fieldMode) VALUES (?,?,0)", (first, last))
    c.execute("INSERT INTO itemCreators (itemID, creatorID, creatorTypeID, orderIndex) VALUES (?,?,1,?)",
              (item_id, c.lastrowid, order))
    conn.commit()


def _add_pdf(conn, parent_id, content_type="application/pdf", link_mode=0):
    c = conn.cursor()
    c.execute("INSERT INTO items (itemTypeID, key) VALUES (14, 'ATT'||?)", (parent_id,))
    att_id = c.lastrowid
    c.execute("INSERT INTO itemAttachments (itemID, parentItemID, linkMode, contentType, path) "
              "VALUES (?,?,?,?, 'storage:x.pdf')", (att_id, parent_id, link_mode, content_type))
    conn.commit()


def test_read_item_metadata_returns_fields_and_authors(db):
    iid = _journal_item(db, "MET23456", title="The Nature of X", DOI="10.1/x",
                        publicationTitle="Journal of X", date="2007-03-01",
                        volume="12", issue="3", pages="65-94")
    _add_author(db, iid, "Piers", "Steel", 0)
    m = metadata.read_item_metadata(db, "MET23456")
    assert m["title"] == "The Nature of X"
    assert m["doi"] == "10.1/x"
    assert m["venue"] == "Journal of X"
    assert m["year"] == "2007"
    assert m["volume"] == "12" and m["issue"] == "3" and m["pages"] == "65-94"
    assert m["authors"] == [("Steel", "Piers")]
    assert m["item_type"] == "journalArticle"


def test_read_item_metadata_missing_fields_are_none(db):
    _journal_item(db, "BARE2345", title="Only a title")
    m = metadata.read_item_metadata(db, "BARE2345")
    assert m["title"] == "Only a title"
    assert m["doi"] is None and m["venue"] is None and m["year"] is None
    assert m["authors"] == []


def test_has_pdf_true_for_stored_pdf_attachment(db):
    iid = _journal_item(db, "PDF23456", title="Has PDF")
    _add_pdf(db, iid)
    assert metadata.has_pdf(db, "PDF23456") is True


def test_has_pdf_false_when_only_snapshot_or_none(db):
    iid = _journal_item(db, "NOPDF234", title="No real PDF")
    _add_pdf(db, iid, content_type="text/html")  # snapshot, not a PDF
    assert metadata.has_pdf(db, "NOPDF234") is False
