"""Tests for the daily-review ledger + dateModified-ordered worklist (issue #2)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from fixtures.zotero_fixture import make_db  # noqa: E402
from pipeline import zotero_db as zdb  # noqa: E402
from daily_review import cli, ledger, worklist  # noqa: E402


@pytest.fixture
def db(tmp_path):
    conn = make_db(tmp_path / "z.sqlite")
    yield conn
    conn.close()


def _add_item(conn, key, date_modified, title=None, type_id=4):
    """Insert a fixture item with an explicit dateModified (and optional title)."""
    c = conn.cursor()
    c.execute(
        "INSERT INTO items (itemTypeID, key, dateAdded, dateModified, clientDateModified) "
        "VALUES (?,?,?,?,?)",
        (type_id, key, date_modified, date_modified, date_modified),
    )
    item_id = c.lastrowid
    if title is not None:
        vid = zdb.upsert_value(c, title)
        c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,110,?)", (item_id, vid))
    conn.commit()
    return item_id


# ── ledger I/O ──────────────────────────────────────────────────────────────
def test_load_ledger_missing_file_returns_empty(tmp_path):
    assert ledger.load_ledger(tmp_path / "nope" / "review-ledger.json") == {}


def test_ledger_roundtrips_json_and_creates_dir(tmp_path):
    path = tmp_path / "daily-review" / "review-ledger.json"
    data = {"ABCD2345": {"reviewed_date": "2026-06-19", "dateModified_snapshot": "2026-06-19 01:00:00"}}
    ledger.save_ledger(data, path)
    assert path.exists()
    assert ledger.load_ledger(path) == data


def test_mark_reviewed_upserts_entry():
    led = {}
    ledger.mark_reviewed(led, "KEY23456", "2026-06-19 02:00:00", reviewed_date="2026-06-19")
    assert led["KEY23456"] == {
        "reviewed_date": "2026-06-19",
        "dateModified_snapshot": "2026-06-19 02:00:00",
    }


# ── worklist ──────────────────────────────────────────────────────────────────
def test_worklist_orders_by_datemodified_desc_and_marks_new(db):
    _add_item(db, "OLD23456", "2026-06-01 00:00:00", "Old paper")
    _add_item(db, "NEW23456", "2026-06-18 00:00:00", "New paper")
    items = worklist.build_worklist(db, ledger={})
    assert [w.key for w in items] == ["NEW23456", "OLD23456"]
    assert all(w.reason == "new" for w in items)


def test_worklist_excludes_items_with_matching_snapshot(db):
    _add_item(db, "DONE2345", "2026-06-10 00:00:00", "Reviewed")
    led = {"DONE2345": {"reviewed_date": "2026-06-11", "dateModified_snapshot": "2026-06-10 00:00:00"}}
    assert worklist.build_worklist(db, ledger=led) == []


def test_worklist_requeues_item_edited_after_review(db):
    _add_item(db, "EDIT2345", "2026-06-15 09:00:00", "Edited later")
    led = {"EDIT2345": {"reviewed_date": "2026-06-11", "dateModified_snapshot": "2026-06-10 00:00:00"}}
    items = worklist.build_worklist(db, ledger=led)
    assert len(items) == 1 and items[0].reason == "re-review"


def test_worklist_excludes_attachments_and_notes(db):
    _add_item(db, "ART23456", "2026-06-10 00:00:00", "Article", type_id=4)
    _add_item(db, "NOTE2345", "2026-06-12 00:00:00", None, type_id=1)
    _add_item(db, "ATT23456", "2026-06-13 00:00:00", None, type_id=14)
    items = worklist.build_worklist(db, ledger={})
    assert [w.key for w in items] == ["ART23456"]


def test_worklist_limit_applies_after_filtering(db):
    # Mix a reviewed (excluded) item among new ones; limit must count only the kept ones.
    _add_item(db, "SKIP2345", "2026-06-20 00:00:00", "Already done")
    led = {"SKIP2345": {"reviewed_date": "2026-06-20", "dateModified_snapshot": "2026-06-20 00:00:00"}}
    _add_item(db, "AAA23456", "2026-06-14 00:00:00", "P4")
    _add_item(db, "BBB23456", "2026-06-13 00:00:00", "P3")
    _add_item(db, "CCC23456", "2026-06-12 00:00:00", "P2")
    items = worklist.build_worklist(db, ledger=led, limit=2)
    assert [w.key for w in items] == ["AAA23456", "BBB23456"]


def test_format_worklist_includes_key_title_datemodified_and_reason():
    items = [
        worklist.WorklistItem(
            key="ABCD2345", title="Some Title", date_modified="2026-06-18 00:00:00", reason="new"
        )
    ]
    out = worklist.format_worklist(items)
    for token in ("ABCD2345", "Some Title", "2026-06-18", "new"):
        assert token in out


# ── CLI ───────────────────────────────────────────────────────────────────────
def test_cli_prints_worklist_from_db_file(tmp_path, capsys):
    db_path = tmp_path / "z.sqlite"
    conn = make_db(db_path)
    _add_item(conn, "NEW23456", "2026-06-18 00:00:00", "Fresh paper")
    conn.close()
    ledger_path = tmp_path / "review-ledger.json"  # absent → all new

    rc = cli.main(["--db", str(db_path), "--ledger", str(ledger_path)])

    out = capsys.readouterr().out
    assert rc == 0
    assert "NEW23456" in out and "Fresh paper" in out


def test_cli_opens_db_read_only(tmp_path, capsys):
    """The dry-run CLI must not modify the Zotero DB — opening read-only enforces it."""
    db_path = tmp_path / "z.sqlite"
    conn = make_db(db_path)
    _add_item(conn, "RO223456", "2026-06-18 00:00:00", "Read only")
    conn.close()
    mtime_before = db_path.stat().st_mtime_ns

    cli.main(["--db", str(db_path), "--ledger", str(tmp_path / "ledger.json")])

    assert db_path.stat().st_mtime_ns == mtime_before
