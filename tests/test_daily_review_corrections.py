"""Tests for applying auto-edits to the DB and queuing corrections (issue #4)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from fixtures.zotero_fixture import make_db  # noqa: E402
from pipeline import zotero_db as zdb  # noqa: E402
from daily_review import corrections  # noqa: E402


@pytest.fixture
def db(tmp_path):
    conn = make_db(tmp_path / "z.sqlite")
    yield conn
    conn.close()


def _item(conn, key, **fields):
    c = conn.cursor()
    c.execute("INSERT INTO items (itemTypeID, key) VALUES (4, ?)", (key,))
    item_id = c.lastrowid
    name_to_fid = {"title": 110, "publicationTitle": 12, "date": 14, "pages": 10}
    for name, value in fields.items():
        vid = zdb.upsert_value(c, value)
        c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)",
                  (item_id, name_to_fid[name], vid))
    conn.commit()
    return item_id


def _field(conn, item_id, fid):
    row = conn.execute(
        "SELECT idv.value FROM itemData id JOIN itemDataValues idv ON id.valueID=idv.valueID "
        "WHERE id.itemID=? AND id.fieldID=?", (item_id, fid)).fetchone()
    return row[0] if row else None


# ── apply auto-edits ────────────────────────────────────────────────────────────
def test_apply_overwrites_title_and_reports_old_new(db):
    iid = _item(db, "FIX23456", title="Old Title")
    changes = corrections.apply_auto_edits(db, iid, "journalArticle", {"title": "New Title"})
    assert _field(db, iid, 110) == "New Title"
    assert ("title", "Old Title", "New Title") in changes


def test_apply_year_preserves_month_day(db):
    iid = _item(db, "YR023456", date="2006-03-15")
    corrections.apply_auto_edits(db, iid, "journalArticle", {"year": "2007"})
    assert _field(db, iid, 14) == "2007-03-15"


def test_apply_venue_maps_to_publication_title(db):
    iid = _item(db, "VN023456", publicationTitle="Old Jrnl")
    corrections.apply_auto_edits(db, iid, "journalArticle", {"venue": "New Journal"})
    assert _field(db, iid, 12) == "New Journal"


def test_apply_inserts_field_when_absent(db):
    iid = _item(db, "INS23456", title="Has title")  # no pages yet
    corrections.apply_auto_edits(db, iid, "journalArticle", {"pages": "65-94"})
    assert _field(db, iid, 10) == "65-94"


# ── queue writer ────────────────────────────────────────────────────────────────
def test_append_to_queue_creates_entry(tmp_path):
    path = tmp_path / "pending-corrections.md"
    corrections.append_to_queue(path, "2026-06-19", "ABC23456", [
        {"field": "venue", "current": "Old", "proposed": "New", "source": "crossref", "confidence": "doi_match"},
    ])
    text = path.read_text()
    assert "ABC23456" in text and "venue" in text and "New" in text


def test_append_to_queue_dedupes_same_item_and_field(tmp_path):
    path = tmp_path / "pending-corrections.md"
    entry = [{"field": "venue", "current": "Old", "proposed": "New", "source": "crossref", "confidence": "doi_match"}]
    corrections.append_to_queue(path, "2026-06-19", "ABC23456", entry)
    corrections.append_to_queue(path, "2026-06-20", "ABC23456", entry)
    assert path.read_text().count("`venue`") == 1


def test_append_to_queue_adds_different_field(tmp_path):
    path = tmp_path / "pending-corrections.md"
    corrections.append_to_queue(path, "2026-06-19", "ABC23456",
                                [{"field": "venue", "current": "O", "proposed": "N", "source": "crossref", "confidence": "doi_match"}])
    corrections.append_to_queue(path, "2026-06-19", "ABC23456",
                                [{"field": "title", "current": "O", "proposed": "N", "source": "crossref", "confidence": "doi_match"}])
    text = path.read_text()
    assert "`venue`" in text and "`title`" in text
