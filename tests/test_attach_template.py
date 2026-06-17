"""
Golden tests for the stored-copy Zotero attach template.

These run the real attach logic against a throwaway fixture SQLite DB that
mirrors the subset of Zotero's schema the template touches. No real Zotero
DB or storage directory is involved.

The template ships as a generated script (constants substituted by the
/fetch-pdfs skill), but its core lives in `attach()` so it can be unit
tested with explicit paths.
"""
import hashlib
import importlib.util
import os
import sqlite3
from pathlib import Path

import pytest

TEMPLATE = (
    Path(__file__).resolve().parent.parent
    / "skills"
    / "fetch-pdfs"
    / "zotero_attach_template.py"
)


def _load_template():
    spec = importlib.util.spec_from_file_location("zotero_attach_template", TEMPLATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Minimal slice of the Zotero schema the template reads/writes.
SCHEMA = """
CREATE TABLE items (
    itemID INTEGER PRIMARY KEY,
    itemTypeID INT NOT NULL,
    dateAdded TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    dateModified TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    clientDateModified TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    libraryID INT NOT NULL,
    key TEXT NOT NULL,
    version INT NOT NULL DEFAULT 0,
    synced INT NOT NULL DEFAULT 0,
    UNIQUE (libraryID, key)
);
CREATE TABLE itemAttachments (
    itemID INTEGER PRIMARY KEY,
    parentItemID INT,
    linkMode INT,
    contentType TEXT,
    charsetID INT,
    path TEXT,
    syncState INT DEFAULT 0,
    storageModTime INT,
    storageHash TEXT,
    lastProcessedModificationTime INT
);
CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value);
CREATE TABLE itemData (itemID INT, fieldID INT, valueID INT);
CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
"""


@pytest.fixture
def fixture_db(tmp_path):
    """A fixture Zotero DB with one parent regular item (key=PARENT01)."""
    db = tmp_path / "zotero.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO fields (fieldID, fieldName) VALUES (110, 'title')")
    # parent item: itemTypeID 4 stands in for a journalArticle here
    conn.execute(
        "INSERT INTO items (itemID, itemTypeID, libraryID, key, version, synced) "
        "VALUES (1, 4, 1, 'PARENT01', 5, 1)"
    )
    conn.commit()
    conn.close()
    return db


@pytest.fixture
def sample_pdf(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    pdf = dest / "smith-2007-procrastination.pdf"
    pdf.write_bytes(b"%PDF-1.4\n% fixture pdf bytes\n")
    return dest, pdf


def _run(mod, db, dest, storage, *, dry_run=False):
    return mod.attach(
        attachments=[("smith-2007-procrastination.pdf", "PARENT01")],
        dest_dir=str(dest),
        db_path=str(db),
        storage_root=str(storage),
        dry_run=dry_run,
        check_running=False,
    )


def test_creates_stored_copy_not_linked_file(fixture_db, sample_pdf, tmp_path):
    mod = _load_template()
    dest, pdf = sample_pdf
    storage = tmp_path / "storage"
    storage.mkdir()

    results = _run(mod, fixture_db, dest, storage)
    assert results["success"] == ["smith-2007-procrastination.pdf"]

    conn = sqlite3.connect(fixture_db)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT ia.*, i.key FROM itemAttachments ia "
        "JOIN items i ON ia.itemID=i.itemID WHERE ia.parentItemID=1"
    ).fetchone()
    conn.close()

    assert row is not None, "no attachment row created"
    assert row["linkMode"] == 0, "must be imported_file (stored copy), never linked_file=2"
    assert row["path"] == "storage:smith-2007-procrastination.pdf"
    assert row["contentType"] == "application/pdf"
    # path must NOT be an absolute filesystem path (the corruption that mangles to storage:_Users_/_var_)
    assert not row["path"].startswith("storage:_")
    assert "/" not in row["path"][len("storage:"):]


def test_copies_bytes_with_hash_and_modtime(fixture_db, sample_pdf, tmp_path):
    mod = _load_template()
    dest, pdf = sample_pdf
    storage = tmp_path / "storage"
    storage.mkdir()

    _run(mod, fixture_db, dest, storage)

    conn = sqlite3.connect(fixture_db)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT ia.*, i.key FROM itemAttachments ia "
        "JOIN items i ON ia.itemID=i.itemID WHERE ia.parentItemID=1"
    ).fetchone()
    key = row["key"]
    conn.close()

    copied = storage / key / "smith-2007-procrastination.pdf"
    assert copied.exists(), f"bytes not copied into storage/{key}/"
    assert copied.read_bytes() == pdf.read_bytes()

    expected_md5 = hashlib.md5(pdf.read_bytes()).hexdigest()
    assert row["storageHash"] == expected_md5
    assert row["storageModTime"] is not None and row["storageModTime"] > 0
    # storageModTime is milliseconds → far larger than a seconds-based mtime
    assert row["storageModTime"] > 1_000_000_000_000


def test_title_set_from_filename(fixture_db, sample_pdf, tmp_path):
    mod = _load_template()
    dest, _ = sample_pdf
    storage = tmp_path / "storage"
    storage.mkdir()

    _run(mod, fixture_db, dest, storage)

    conn = sqlite3.connect(fixture_db)
    title = conn.execute(
        "SELECT v.value FROM itemData d "
        "JOIN itemDataValues v ON d.valueID=v.valueID WHERE d.fieldID=110"
    ).fetchone()
    conn.close()
    assert title is not None
    assert title[0] == "smith-2007-procrastination"


def test_dry_run_mutates_nothing(fixture_db, sample_pdf, tmp_path):
    mod = _load_template()
    dest, _ = sample_pdf
    storage = tmp_path / "storage"
    storage.mkdir()

    before = sqlite3.connect(fixture_db).execute(
        "SELECT COUNT(*) FROM itemAttachments"
    ).fetchone()[0]

    results = _run(mod, fixture_db, dest, storage, dry_run=True)

    after_conn = sqlite3.connect(fixture_db)
    after = after_conn.execute("SELECT COUNT(*) FROM itemAttachments").fetchone()[0]
    after_conn.close()

    assert before == after == 0, "dry-run must not insert rows into the real DB"
    assert list(storage.iterdir()) == [], "dry-run must not write into the real storage dir"
    # dry-run still reports what WOULD happen
    assert results["success"] == ["smith-2007-procrastination.pdf"]


def test_never_mutates_existing_linkmode(fixture_db, sample_pdf, tmp_path, monkeypatch):
    """Runtime guard the immutable-linkMode invariant via a SQL trace callback:
    the template must only INSERT, never UPDATE ... SET linkMode."""
    mod = _load_template()
    dest, _ = sample_pdf
    storage = tmp_path / "storage"
    storage.mkdir()

    seen = []
    real_connect = sqlite3.connect

    def traced_connect(*a, **kw):
        conn = real_connect(*a, **kw)
        conn.set_trace_callback(seen.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", traced_connect)
    _run(mod, fixture_db, dest, storage)

    assert seen, "expected SQL to be traced"
    for sql in seen:
        norm = " ".join(sql.lower().split())
        assert not (
            norm.startswith("update") and "linkmode" in norm
        ), f"template must never UPDATE linkMode: {sql!r}"


def test_generated_keys_use_zotero_alphabet(fixture_db):
    """Keys must never contain 0/1/O — those wedge sync with 'not a valid item key'."""
    mod = _load_template()
    conn = sqlite3.connect(fixture_db)
    c = conn.cursor()
    forbidden = set("01O")
    for _ in range(2000):
        k = mod._random_key(c)
        assert len(k) == 8
        assert set(k) <= set(mod.ZOTERO_KEY_ALPHABET)
        assert not (set(k) & forbidden), f"generated forbidden char in key: {k}"
    conn.close()


def test_attached_key_is_valid(fixture_db, sample_pdf, tmp_path):
    """The actual attachment row's key must be a valid Zotero key."""
    mod = _load_template()
    dest, _ = sample_pdf
    storage = tmp_path / "storage"
    storage.mkdir()
    _run(mod, fixture_db, dest, storage)
    conn = sqlite3.connect(fixture_db)
    key = conn.execute(
        "SELECT i.key FROM items i JOIN itemAttachments ia ON i.itemID=ia.itemID "
        "WHERE ia.parentItemID=1"
    ).fetchone()[0]
    conn.close()
    assert not (set(key) & set("01O")), f"attachment key {key} has forbidden char"


def test_skips_when_already_attached(fixture_db, sample_pdf, tmp_path):
    mod = _load_template()
    dest, _ = sample_pdf
    storage = tmp_path / "storage"
    storage.mkdir()

    _run(mod, fixture_db, dest, storage)
    results = _run(mod, fixture_db, dest, storage)
    assert results["skipped"] == ["smith-2007-procrastination.pdf"]
    assert results["success"] == []

    conn = sqlite3.connect(fixture_db)
    n = conn.execute("SELECT COUNT(*) FROM itemAttachments").fetchone()[0]
    conn.close()
    assert n == 1, "must not create a duplicate attachment row"
