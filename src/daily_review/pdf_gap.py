"""PDF gap-fill (issue #5): attach a fetched PDF as a stored copy, detect
scanned PDFs, and queue paywalled failures for an interactive login session.

The stored-copy attach mirrors skills/fetch-pdfs/zotero_attach_template.py
(linkMode=0, real bytes in storage/<KEY>/, storageHash + storageModTime), but
operates on the CALLER's connection/transaction so it composes with run_pass's
single atomic batch. INSERT-only — never mutates an existing attachment row's
linkMode (that wedges data-sync, per the template's invariant).

Fetching and text extraction are injected so the routine stays testable; the
real wiring (Playwright runner + KAIST session, pdftotext) lives in nightly /
SKILL.md.
"""
import hashlib
import os
import random
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import metadata, worklist

ATTACHMENT_ITEM_TYPE_ID = 14
ZOTERO_KEY_ALPHABET = "23456789ABCDEFGHIJKLMNPQRSTUVWXYZ"  # excludes 0,1,O (sync-safe)
SCANNED_MIN_CHARS = 500  # fewer non-whitespace chars from pdftotext ⇒ image-only


def _random_key(c):
    while True:
        k = "".join(random.choices(ZOTERO_KEY_ALPHABET, k=8))
        if not c.execute("SELECT 1 FROM items WHERE key=?", (k,)).fetchone():
            return k


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def attach_stored_copy(conn, item_key, pdf_path, storage_root):
    """Attach `pdf_path` to `item_key` as a stored copy on `conn`. Returns the new
    attachment key, or None if an identical stored copy is already attached.
    Raises ValueError if the file is not a real PDF."""
    pdf_path = Path(pdf_path)
    with open(pdf_path, "rb") as f:
        if f.read(4) != b"%PDF":
            raise ValueError(f"not a valid PDF: {pdf_path}")

    c = conn.cursor()
    parent = c.execute("SELECT itemID, libraryID FROM items WHERE key=?", (item_key,)).fetchone()
    filename = pdf_path.name
    stored_path = f"storage:{filename}"

    if c.execute(
        "SELECT 1 FROM itemAttachments WHERE parentItemID=? AND linkMode=0 AND path=?",
        (parent["itemID"], stored_path),
    ).fetchone():
        return None  # already attached

    storage_root = Path(storage_root)
    new_key = _random_key(c)
    target_dir = storage_root / new_key
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / filename
    shutil.copy2(pdf_path, target_file)
    storage_hash = _md5(target_file)
    storage_modtime = int(os.path.getmtime(target_file) * 1000)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    c.execute(
        "INSERT INTO items (itemTypeID,dateAdded,dateModified,clientDateModified,"
        "libraryID,key,version,synced) VALUES (?,?,?,?,?,?,0,0)",
        (ATTACHMENT_ITEM_TYPE_ID, ts, ts, ts, parent["libraryID"], new_key),
    )
    att_id = c.lastrowid
    c.execute(
        "INSERT INTO itemAttachments (itemID,parentItemID,linkMode,contentType,"
        "charsetID,path,syncState,storageModTime,storageHash) "
        "VALUES (?,?,0,'application/pdf',NULL,?,0,?,?)",
        (att_id, parent["itemID"], stored_path, storage_modtime, storage_hash),
    )
    title_fid = c.execute("SELECT fieldID FROM fields WHERE fieldName='title'").fetchone()[0]
    base = filename[:-4] if filename.lower().endswith(".pdf") else filename
    row = c.execute("SELECT valueID FROM itemDataValues WHERE value=?", (base,)).fetchone()
    vid = row[0] if row else (c.execute("INSERT INTO itemDataValues (value) VALUES (?)", (base,)), c.lastrowid)[1]
    c.execute("INSERT INTO itemData (itemID,fieldID,valueID) VALUES (?,?,?)", (att_id, title_fid, vid))
    return new_key


def is_scanned(pdf_path, *, extract):
    """True if the PDF yields fewer than SCANNED_MIN_CHARS non-whitespace chars."""
    text = extract(pdf_path) or ""
    return len(re.sub(r"\s+", "", text)) < SCANNED_MIN_CHARS


_NL_RE = re.compile(r"^- `([^`]+)`")


def record_needs_login(path, item_key, reason, date_str):
    """Append a paywalled/not-found item to needs-login.md, deduped by item key."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = set()
    if path.exists():
        existing = {m.group(1) for m in (_NL_RE.match(ln) for ln in path.read_text().splitlines()) if m}
    if item_key in existing:
        return
    with path.open("a") as f:
        f.write(f"- `{item_key}` {reason} (queued: {date_str})\n")


def build_gap_worklist(conn, ledger, limit=None):
    """Worklist (review order) of PDF-less items that have a DOI, shaped for the
    fetch-pdfs runner: [{"zotero_key", "doi", "slug"}]. Items without a DOI are
    omitted (the runner needs a DOI to fetch); the slug is the item key so the
    output file maps back unambiguously."""
    work = []
    for w in worklist.build_worklist(conn, ledger, limit=limit):
        if metadata.has_pdf(conn, w.key):
            continue
        doi = metadata.read_item_metadata(conn, w.key).get("doi")
        if not doi:
            continue
        work.append({"zotero_key": w.key, "doi": doi, "slug": w.key})
    return work


def make_pdf_filler(fetch, storage_root, needs_login_path, date_str, extract=None):
    """Return a per-item PDF filler for run.run_pass(pdf_filler=...).

    `fetch(item_key, doi) -> pdf_path | None`; `extract(pdf_path) -> text` (for
    scanned detection). Returns {"outcome": str, "key": item_key}.
    """
    def filler(conn, item_key):
        if metadata.has_pdf(conn, item_key):
            return {"outcome": "has_pdf", "key": item_key}
        doi = metadata.read_item_metadata(conn, item_key).get("doi")
        pdf_path = fetch(item_key, doi)
        if not pdf_path:
            record_needs_login(needs_login_path, item_key, "no PDF found / paywalled", date_str)
            return {"outcome": "not_found", "key": item_key}
        if extract is not None and is_scanned(pdf_path, extract=extract):
            attach_stored_copy(conn, item_key, pdf_path, storage_root)
            return {"outcome": "scanned_unverifiable", "key": item_key}
        attach_stored_copy(conn, item_key, pdf_path, storage_root)
        return {"outcome": "attached", "key": item_key}

    return filler
