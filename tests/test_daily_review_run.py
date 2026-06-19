"""Tests for the daily-review skeleton write-path pass (issue #3).

This slice marks each worklist item `metadata-reviewed`, records the post-write
dateModified snapshot to the ledger, writes a dated report, and reads/appends a
lessons file. The quit/relaunch of Zotero is a shell wrapper documented in the
skill; here we test the Python core against the fixture DB with Zotero "closed".
"""
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from fixtures.zotero_fixture import make_db  # noqa: E402
from pipeline import zotero_db as zdb  # noqa: E402
from daily_review import (  # noqa: E402
    backup, lessons, ledger, nightly, report, run, tagging, worklist,
)


def _add_item(conn, key, date_modified, title=None, type_id=4):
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


@pytest.fixture
def db(tmp_path):
    conn = make_db(tmp_path / "z.sqlite")
    yield conn
    conn.close()


# ── tagging ───────────────────────────────────────────────────────────────────
def test_add_tag_creates_tag_and_links_item(db):
    _add_item(db, "TAG23456", "2026-06-10 00:00:00", "Paper")
    tagging.add_tag(db, "TAG23456", "metadata-reviewed")
    names = [r["name"] for r in db.execute(
        """SELECT t.name FROM itemTags it JOIN tags t ON it.tagID=t.tagID
             JOIN items i ON it.itemID=i.itemID WHERE i.key='TAG23456'""")]
    assert names == ["metadata-reviewed"]


def test_add_tag_bumps_datemodified_and_returns_snapshot(db):
    _add_item(db, "BMP23456", "2020-01-01 00:00:00", "Old")
    snapshot = tagging.add_tag(db, "BMP23456", "metadata-reviewed")
    stored = db.execute("SELECT dateModified FROM items WHERE key='BMP23456'").fetchone()[0]
    assert snapshot == stored
    assert snapshot != "2020-01-01 00:00:00"  # the write bumped it


def test_add_tag_is_idempotent(db):
    _add_item(db, "IDM23456", "2026-06-10 00:00:00", "Paper")
    tagging.add_tag(db, "IDM23456", "metadata-reviewed")
    tagging.add_tag(db, "IDM23456", "metadata-reviewed")
    n = db.execute(
        """SELECT COUNT(*) FROM itemTags it JOIN items i ON it.itemID=i.itemID
            WHERE i.key='IDM23456'""").fetchone()[0]
    assert n == 1


def test_add_tag_marks_item_unsynced(db):
    _add_item(db, "SYN23456", "2026-06-10 00:00:00", "Paper")
    db.execute("UPDATE items SET synced=1 WHERE key='SYN23456'")
    tagging.add_tag(db, "SYN23456", "metadata-reviewed")
    assert db.execute("SELECT synced FROM items WHERE key='SYN23456'").fetchone()[0] == 0


# ── lessons ───────────────────────────────────────────────────────────────────
def test_read_lessons_missing_returns_empty(tmp_path):
    assert lessons.read_lessons(tmp_path / "lessons.md") == ""


def test_ensure_seeded_creates_file_with_seed(tmp_path):
    path = tmp_path / "dr" / "lessons.md"
    lessons.ensure_seeded(path, "Binding rules: stored copies only.")
    assert path.exists()
    assert "stored copies only" in lessons.read_lessons(path)


def test_ensure_seeded_does_not_clobber_existing(tmp_path):
    path = tmp_path / "lessons.md"
    path.write_text("existing wisdom")
    lessons.ensure_seeded(path, "SEED")
    assert lessons.read_lessons(path) == "existing wisdom"


def test_append_lesson_adds_dated_entry(tmp_path):
    path = tmp_path / "lessons.md"
    lessons.append_lesson(path, "KAIST session died mid-run", date_str="2026-06-19")
    text = lessons.read_lessons(path)
    assert "2026-06-19" in text and "KAIST session died" in text


# ── report ────────────────────────────────────────────────────────────────────
def test_write_report_creates_dated_file_with_counts(tmp_path):
    path = report.write_report(
        tmp_path / "reports",
        date_str="2026-06-19",
        processed=[("AAA23456", "First paper", "marked"), ("BBB23456", "Second", "marked")],
        errors=[("CCC23456", "tag write failed")],
    )
    assert path == tmp_path / "reports" / "2026-06-19.md"
    text = path.read_text()
    assert "2026-06-19" in text
    assert "First paper" in text and "Second" in text
    assert "CCC23456" in text and "tag write failed" in text
    assert "2" in text  # processed count


def test_write_report_lists_auto_applied_edits(tmp_path):
    path = report.write_report(
        tmp_path / "reports",
        date_str="2026-06-19",
        processed=[("AAA23456", "Paper", "marked")],
        edits=[("AAA23456", "title", "Old Title", "New Title")],
    )
    text = path.read_text()
    assert "title" in text and "Old Title" in text and "New Title" in text


# ── backup ────────────────────────────────────────────────────────────────────
def test_backup_db_writes_independent_copy(tmp_path):
    src = tmp_path / "z.sqlite"
    conn = make_db(src)
    _add_item(conn, "BAK23456", "2026-06-10 00:00:00", "Paper")
    conn.close()
    dest = tmp_path / "z.bak.sqlite"
    backup.backup_db(src, dest)
    assert dest.exists()
    bak = sqlite3.connect(dest)
    assert bak.execute("SELECT COUNT(*) FROM items WHERE key='BAK23456'").fetchone()[0] == 1
    bak.close()


# ── run_pass (orchestration) ────────────────────────────────────────────────────
def test_run_pass_tags_items_and_records_ledger(db, tmp_path):
    _add_item(db, "RUN23456", "2026-06-15 00:00:00", "To review")
    state = {"ledger": {}, "ledger_path": tmp_path / "ledger.json",
             "reports_dir": tmp_path / "reports", "lessons_path": tmp_path / "lessons.md"}
    summary = run.run_pass(db, date_str="2026-06-19", **state)

    # the item is tagged
    names = [r["name"] for r in db.execute(
        """SELECT t.name FROM itemTags it JOIN tags t ON it.tagID=t.tagID
             JOIN items i ON it.itemID=i.itemID WHERE i.key='RUN23456'""")]
    assert "metadata-reviewed" in names
    # ledger has a snapshot equal to the item's (now bumped) dateModified
    led = ledger.load_ledger(tmp_path / "ledger.json")
    stored = db.execute("SELECT dateModified FROM items WHERE key='RUN23456'").fetchone()[0]
    assert led["RUN23456"]["dateModified_snapshot"] == stored
    assert summary["processed"] == 1


def test_run_pass_makes_item_excluded_next_time(db, tmp_path):
    _add_item(db, "TWICE234", "2026-06-15 00:00:00", "Once")
    state = {"ledger_path": tmp_path / "ledger.json",
             "reports_dir": tmp_path / "reports", "lessons_path": tmp_path / "lessons.md"}
    run.run_pass(db, ledger={}, date_str="2026-06-19", **state)
    led = ledger.load_ledger(tmp_path / "ledger.json")
    # the second night sees nothing to do for that item
    assert worklist.build_worklist(db, ledger=led) == []


def test_run_pass_rolls_back_db_and_ledger_on_error(db, tmp_path, monkeypatch):
    _add_item(db, "FAIL2345", "2026-06-15 00:00:00", "Will fail")

    def boom(*a, **k):
        raise RuntimeError("simulated mid-batch failure")

    monkeypatch.setattr(tagging, "add_tag", boom)
    ledger_path = tmp_path / "ledger.json"
    with pytest.raises(RuntimeError):
        run.run_pass(db, ledger={}, ledger_path=ledger_path,
                     reports_dir=tmp_path / "reports", lessons_path=tmp_path / "lessons.md",
                     date_str="2026-06-19")
    # nothing half-written: no tag rows, no ledger file
    assert db.execute("SELECT COUNT(*) FROM itemTags").fetchone()[0] == 0
    assert not ledger_path.exists()


def test_run_pass_applies_corrections_and_queues(db, tmp_path):
    from daily_review import corrections
    _add_item(db, "COR23456", "2026-06-15 00:00:00", "Old Title")
    item_id = db.execute("SELECT itemID FROM items WHERE key='COR23456'").fetchone()[0]
    pending = tmp_path / "pending-corrections.md"

    def fake_corrector(conn, key):
        applied = corrections.apply_auto_edits(conn, item_id, "journalArticle", {"title": "New Title"})
        queued = [{"field": "venue", "current": "Old J", "proposed": "New J",
                   "source": "crossref", "confidence": "doi_match"}]
        return applied, queued

    run.run_pass(db, ledger={}, ledger_path=tmp_path / "ledger.json",
                 reports_dir=tmp_path / "reports", lessons_path=tmp_path / "lessons.md",
                 pending_path=pending, corrector=fake_corrector, date_str="2026-06-19")

    # auto-edit landed in the DB
    title = db.execute(
        "SELECT idv.value FROM itemData id JOIN itemDataValues idv ON id.valueID=idv.valueID "
        "WHERE id.itemID=? AND id.fieldID=110", (item_id,)).fetchone()[0]
    assert title == "New Title"
    # queued correction written, and the auto-edit logged in the report
    assert "venue" in pending.read_text() and "New J" in pending.read_text()
    assert "New Title" in (tmp_path / "reports" / "2026-06-19.md").read_text()


def test_run_pass_records_pdf_outcomes_in_report(db, tmp_path):
    _add_item(db, "PDF23456", "2026-06-15 00:00:00", "Needs a PDF")

    def fake_filler(conn, key):
        return {"outcome": "attached", "key": key}

    summary = run.run_pass(db, ledger={}, ledger_path=tmp_path / "ledger.json",
                           reports_dir=tmp_path / "reports", lessons_path=tmp_path / "lessons.md",
                           pdf_filler=fake_filler, date_str="2026-06-19")
    assert summary["pdf_attached"] == 1
    assert "attached" in (tmp_path / "reports" / "2026-06-19.md").read_text()


# ── nightly orchestration (backup → dry-run → live) ─────────────────────────────
def test_dry_run_does_not_touch_live_db(tmp_path):
    db_path = tmp_path / "z.sqlite"
    conn = make_db(db_path)
    _add_item(conn, "DRY23456", "2026-06-15 00:00:00", "Dry")
    conn.close()

    summary = nightly.dry_run(db_path, ledger={}, date_str="2026-06-19")

    assert summary["processed"] == 1
    live = sqlite3.connect(db_path)
    assert live.execute("SELECT COUNT(*) FROM itemTags").fetchone()[0] == 0  # live untouched
    live.close()


def test_run_nightly_backs_up_then_persists_to_live_and_state(tmp_path):
    db_path = tmp_path / "z.sqlite"
    conn = make_db(db_path)
    _add_item(conn, "NGT23456", "2026-06-15 00:00:00", "Nightly")
    conn.close()
    state = tmp_path / "state"

    summary = nightly.run_nightly(db_path, state, date_str="2026-06-19")

    assert summary["processed"] == 1
    live = sqlite3.connect(db_path)
    assert live.execute("SELECT COUNT(*) FROM itemTags").fetchone()[0] == 1  # live tagged
    live.close()
    assert (state / "review-ledger.json").exists()
    assert (state / "reports" / "2026-06-19.md").exists()
    assert list((state / "backups").glob("*.sqlite"))  # a backup was taken


def test_main_emit_gaps_writes_runner_worklist(tmp_path):
    import json
    from pipeline import zotero_db as zdb
    db_path = tmp_path / "z.sqlite"
    conn = make_db(db_path)
    c = conn.cursor()
    c.execute("INSERT INTO items (itemTypeID, key, libraryID) VALUES (4,'GAP23456',1)")
    iid = c.lastrowid
    vid = zdb.upsert_value(c, "10.1/x")
    c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,26,?)", (iid, vid))
    conn.commit()
    conn.close()
    out = tmp_path / "work.json"

    rc = nightly.main(["--db", str(db_path), "--state-dir", str(tmp_path / "state"),
                       "--date", "2026-06-19", "--emit-gaps", str(out)])

    assert rc == 0
    data = json.loads(out.read_text())
    assert data[0]["zotero_key"] == "GAP23456" and data[0]["doi"] == "10.1/x"


def test_main_fetch_results_attaches_downloaded_pdf(tmp_path):
    import json
    from pipeline import zotero_db as zdb
    db_path = tmp_path / "z.sqlite"
    conn = make_db(db_path)
    c = conn.cursor()
    c.execute("INSERT INTO items (itemTypeID, key, libraryID, dateModified) VALUES (4,'DLD23456',1,'2026-06-15 00:00:00')")
    iid = c.lastrowid
    vid = zdb.upsert_value(c, "10.1/x")
    c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,26,?)", (iid, vid))
    conn.commit()
    conn.close()
    pdf = tmp_path / "DLD23456.pdf"
    pdf.write_bytes(b"%PDF-1.4 body")
    results = tmp_path / "results.json"
    results.write_text(json.dumps([{"zotero_key": "DLD23456", "doi": "10.1/x",
                                    "status": "ok", "pdf": str(pdf)}]))

    rc = nightly.main(["--db", str(db_path), "--state-dir", str(tmp_path / "state"),
                       "--date", "2026-06-19", "--fetch-results", str(results)])

    assert rc == 0
    live = sqlite3.connect(db_path)
    n = live.execute("""SELECT COUNT(*) FROM itemAttachments ia JOIN items p ON ia.parentItemID=p.itemID
                         WHERE p.key='DLD23456' AND ia.linkMode=0""").fetchone()[0]
    live.close()
    assert n == 1


def test_nightly_cli_runs_end_to_end(tmp_path, capsys):
    db_path = tmp_path / "z.sqlite"
    conn = make_db(db_path)
    _add_item(conn, "CLI23456", "2026-06-15 00:00:00", "Via CLI")
    conn.close()
    state = tmp_path / "state"

    rc = nightly.main(["--db", str(db_path), "--state-dir", str(state), "--date", "2026-06-19"])

    assert rc == 0
    live = sqlite3.connect(db_path)
    assert live.execute("SELECT COUNT(*) FROM itemTags").fetchone()[0] == 1
    live.close()
