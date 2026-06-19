"""Tests for PDF gap-fill: stored-copy attach, scanned detection, needs-login
(issue #5). Fetch + text-extraction are injected — no network, no pdftotext."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from fixtures.zotero_fixture import make_db  # noqa: E402
from daily_review import metadata, pdf_gap  # noqa: E402


@pytest.fixture
def db(tmp_path):
    conn = make_db(tmp_path / "z.sqlite")
    yield conn
    conn.close()


def _journal(conn, key):
    c = conn.cursor()
    c.execute("INSERT INTO items (itemTypeID, key, libraryID) VALUES (4, ?, 1)", (key,))
    conn.commit()
    return c.lastrowid


def _pdf_file(tmp_path, name="paper.pdf", body=b"%PDF-1.4 minimal body"):
    p = tmp_path / name
    p.write_bytes(body)
    return p


# ── stored-copy attach ──────────────────────────────────────────────────────────
def test_attach_stored_copy_creates_linkmode0_attachment(db, tmp_path):
    _journal(db, "ATT23456")
    storage = tmp_path / "storage"
    pdf = _pdf_file(tmp_path)

    key = pdf_gap.attach_stored_copy(db, "ATT23456", pdf, storage_root=storage)

    row = db.execute(
        """SELECT ia.linkMode, ia.contentType, ia.path, ia.storageHash, ia.storageModTime
             FROM itemAttachments ia JOIN items i ON ia.itemID=i.itemID WHERE i.key=?""",
        (key,)).fetchone()
    assert row["linkMode"] == 0
    assert row["contentType"] == "application/pdf"
    assert row["path"] == "storage:paper.pdf"
    assert row["storageHash"] and row["storageModTime"]
    assert (storage / key / "paper.pdf").exists()
    assert metadata.has_pdf(db, "ATT23456") is True


def test_attach_stored_copy_rejects_non_pdf(db, tmp_path):
    _journal(db, "BAD23456")
    bad = _pdf_file(tmp_path, name="x.pdf", body=b"<html>not a pdf")
    with pytest.raises(ValueError):
        pdf_gap.attach_stored_copy(db, "BAD23456", bad, storage_root=tmp_path / "s")


def test_attach_stored_copy_is_idempotent(db, tmp_path):
    _journal(db, "DUP23456")
    storage = tmp_path / "storage"
    pdf = _pdf_file(tmp_path)
    pdf_gap.attach_stored_copy(db, "DUP23456", pdf, storage_root=storage)
    second = pdf_gap.attach_stored_copy(db, "DUP23456", pdf, storage_root=storage)
    assert second is None  # already attached
    n = db.execute(
        """SELECT COUNT(*) FROM itemAttachments ia JOIN items p ON ia.parentItemID=p.itemID
            WHERE p.key='DUP23456'""").fetchone()[0]
    assert n == 1


# ── scanned detection ────────────────────────────────────────────────────────────
def test_is_scanned_true_for_image_only_pdf():
    assert pdf_gap.is_scanned("x.pdf", extract=lambda p: "   \n  \t ") is True
    assert pdf_gap.is_scanned("x.pdf", extract=lambda p: "abc" * 10) is True  # <500 chars


def test_is_scanned_false_for_text_pdf():
    assert pdf_gap.is_scanned("x.pdf", extract=lambda p: "word " * 200) is False


# ── needs-login queue ────────────────────────────────────────────────────────────
def test_record_needs_login_appends_and_dedupes(tmp_path):
    path = tmp_path / "needs-login.md"
    pdf_gap.record_needs_login(path, "PAY23456", "paywalled: Elsevier", date_str="2026-06-19")
    pdf_gap.record_needs_login(path, "PAY23456", "paywalled: Elsevier", date_str="2026-06-20")
    text = path.read_text()
    assert "PAY23456" in text and "Elsevier" in text
    assert text.count("PAY23456") == 1


# ── gap_fill orchestration ────────────────────────────────────────────────────────
def test_gap_fill_skips_items_that_already_have_a_pdf(db, tmp_path):
    _journal(db, "HAS23456")
    pdf_gap.attach_stored_copy(db, "HAS23456", _pdf_file(tmp_path), storage_root=tmp_path / "s")

    filler = pdf_gap.make_pdf_filler(
        fetch=lambda key, doi: (_ for _ in ()).throw(AssertionError("should not fetch")),
        storage_root=tmp_path / "s", needs_login_path=tmp_path / "nl.md", date_str="2026-06-19")
    assert filler(db, "HAS23456")["outcome"] == "has_pdf"


def test_gap_fill_fetches_attaches_and_reports_attached(db, tmp_path):
    _journal(db, "GET23456")
    pdf = _pdf_file(tmp_path)
    filler = pdf_gap.make_pdf_filler(
        fetch=lambda key, doi: pdf,
        extract=lambda p: "real text " * 200,
        storage_root=tmp_path / "s", needs_login_path=tmp_path / "nl.md", date_str="2026-06-19")
    result = filler(db, "GET23456")
    assert result["outcome"] == "attached"
    assert metadata.has_pdf(db, "GET23456") is True


def test_gap_fill_flags_scanned_pdf_not_counted_as_fetched(db, tmp_path):
    _journal(db, "SCN23456")
    pdf = _pdf_file(tmp_path)
    filler = pdf_gap.make_pdf_filler(
        fetch=lambda key, doi: pdf,
        extract=lambda p: "   ",  # image-only
        storage_root=tmp_path / "s", needs_login_path=tmp_path / "nl.md", date_str="2026-06-19")
    assert filler(db, "SCN23456")["outcome"] == "scanned_unverifiable"


def test_gap_fill_records_needs_login_when_fetch_finds_nothing(db, tmp_path):
    _journal(db, "MISS2345")
    nl = tmp_path / "nl.md"
    filler = pdf_gap.make_pdf_filler(
        fetch=lambda key, doi: None,  # not found / paywalled
        storage_root=tmp_path / "s", needs_login_path=nl, date_str="2026-06-19")
    result = filler(db, "MISS2345")
    assert result["outcome"] == "not_found"
    assert "MISS2345" in nl.read_text()


# ── gap worklist for the fetch-pdfs runner ───────────────────────────────────────
def _journal_doi(conn, key, doi=None):
    from pipeline import zotero_db as zdb
    c = conn.cursor()
    c.execute("INSERT INTO items (itemTypeID, key, libraryID) VALUES (4, ?, 1)", (key,))
    iid = c.lastrowid
    if doi:
        vid = zdb.upsert_value(c, doi)
        c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,26,?)", (iid, vid))
    conn.commit()
    return iid


def test_build_gap_worklist_includes_only_pdfless_items_with_doi(db, tmp_path):
    iid = _journal_doi(db, "WANT2345", doi="10.1/x")            # pdfless + DOI → included
    _journal_doi(db, "NODOI234", doi=None)                       # pdfless, no DOI → excluded
    has = _journal_doi(db, "HASP2345", doi="10.1/y")
    pdf_gap.attach_stored_copy(db, "HASP2345", _pdf_file(tmp_path), storage_root=tmp_path / "s")

    work = pdf_gap.build_gap_worklist(db, ledger={})

    keys = [w["zotero_key"] for w in work]
    assert keys == ["WANT2345"]
    assert work[0]["doi"] == "10.1/x" and work[0]["slug"] == "WANT2345"
