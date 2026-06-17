#!/usr/bin/env python3
"""
Zotero PDF attachment via direct SQLite modification — STORED-COPY mode.

Attaches each PDF exactly like a manual drag-and-drop into Zotero:
imported_file (linkMode=0), real bytes copied into
~/Zotero/storage/<ATTACHMENT_KEY>/<clean-name>.pdf, with path='storage:<name>.pdf',
storageHash (md5) and storageModTime (mtime in ms).

Why stored copies and NOT linked files (linkMode=2):
  The user runs Zotero with data-sync ON / file-sync OFF. A linked-file
  attachment carries an absolute path, which Zotero's sync cannot round-trip:
  it silently mangles "/Users/.../x.pdf" into a broken "storage:_Users_..._x.pdf"
  reference -> recurring "File Not Found". Stored copies sync cleanly because
  the path is just "storage:<name>".

Immutable-linkMode invariant:
  linkMode is immutable on a synced attachment row. This script therefore ONLY
  ever INSERTs new attachment rows (with a fresh key). It must NEVER run
  `UPDATE ... SET linkMode` on an existing row — doing so wedges data-sync with
  a 400. Repairing a bad attachment = delete it via the Zotero UI, then attach
  a fresh stored copy with this script.

Must be run while Zotero is CLOSED (rollback-journal DB → exclusively locked
while Zotero is open).

Not invoked directly — generated per-session by the /fetch-pdfs skill (Step 4i).
The three constants below are substituted at generation time; DB_PATH is also
substituted from ~/.paperproof/config.json (zotero_db_path) or auto-detected.
"""
import argparse
import glob
import hashlib
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

# ── Per-session config (substituted by the skill at generation time) ──────────
DEST_DIR = "REPLACE_WITH_DEST_DIR"
ATTACHMENTS = []  # REPLACE_WITH_ATTACHMENTS — list of (filename, zotero_item_key)
DB_PATH = "REPLACE_WITH_DB_PATH"  # substituted from config or auto-detected
# ─────────────────────────────────────────────────────────────────────────────

ATTACHMENT_ITEM_TYPE_ID = 14  # 'attachment' in Zotero's itemTypes

# Zotero's object-key alphabet. NOT A–Z0–9: it EXCLUDES 0, 1, and O. A key with
# any of those is rejected by the sync server as "not a valid item key" and
# wedges the whole library's sync. (Verified empirically against the user's
# synced keys.)
ZOTERO_KEY_ALPHABET = "23456789ABCDEFGHIJKLMNPQRSTUVWXYZ"


def _detect_zotero_db():
    """Auto-detect Zotero SQLite path (macOS or Linux snap)."""
    candidates = [os.path.expanduser("~/Zotero/zotero.sqlite")]
    candidates += glob.glob(os.path.expanduser("~/snap/zotero/*/Zotero/zotero.sqlite"))
    for path in candidates:
        if os.path.exists(path):
            return path
    return os.path.expanduser("~/Zotero/zotero.sqlite")


def _default_storage_root(db_path):
    """Zotero's storage dir sits next to zotero.sqlite."""
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), "storage")


def check_zotero_not_running():
    result = subprocess.run(["pgrep", "-x", "zotero"], capture_output=True)
    if result.returncode == 0:
        print("ERROR: Zotero is running. Close Zotero first.")
        sys.exit(1)
    print("✓ Zotero is not running")


def _random_key(cursor):
    while True:
        k = "".join(random.choices(ZOTERO_KEY_ALPHABET, k=8))
        if not cursor.execute("SELECT 1 FROM items WHERE key=?", (k,)).fetchone():
            return k


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _process(c, attachments, dest_dir, storage_root, created_dirs):
    """Core attach logic. INSERT-only — never mutates an existing row's linkMode.

    `created_dirs` collects storage dirs we create so the caller can roll them
    back on failure. Returns a results dict.
    """
    keys = [k for _, k in attachments]
    rows = c.execute(
        f"SELECT key, itemID, libraryID FROM items WHERE key IN ({','.join('?' * len(keys))})",
        keys,
    ).fetchall()
    key_to_row = {r["key"]: r for r in rows}
    title_fid = c.execute(
        "SELECT fieldID FROM fields WHERE fieldName='title'"
    ).fetchone()["fieldID"]

    results = {"success": [], "skipped": [], "failed": []}

    for filename, parent_key in attachments:
        filepath = os.path.join(dest_dir, filename)

        if not os.path.exists(filepath):
            print(f"  ✗ MISSING: {filename}")
            results["failed"].append((filename, "file not found"))
            continue
        with open(filepath, "rb") as f:
            if f.read(4) != b"%PDF":
                print(f"  ✗ NOT PDF: {filename}")
                results["failed"].append((filename, "not a valid PDF"))
                continue
        if parent_key not in key_to_row:
            print(f"  ✗ NO PARENT: {parent_key} for {filename}")
            results["failed"].append((filename, f"parent {parent_key} not in DB"))
            continue

        row = key_to_row[parent_key]
        stored_path = f"storage:{filename}"
        # Dedup: same parent already has a stored copy with this filename?
        existing = c.execute(
            "SELECT ia.itemID FROM itemAttachments ia "
            "WHERE ia.parentItemID=? AND ia.linkMode=0 AND ia.path=?",
            (row["itemID"], stored_path),
        ).fetchone()
        if existing:
            print(f"  ⚠ SKIP (already attached): {filename}")
            results["skipped"].append(filename)
            continue

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        new_key = _random_key(c)
        try:
            # 1) Copy bytes into storage/<ATTACHMENT_KEY>/<filename>
            target_dir = os.path.join(storage_root, new_key)
            os.makedirs(target_dir, exist_ok=True)
            created_dirs.append(target_dir)
            target_file = os.path.join(target_dir, filename)
            shutil.copy2(filepath, target_file)
            storage_hash = _md5(target_file)
            storage_modtime = int(os.path.getmtime(target_file) * 1000)  # ms

            # 2) Parent attachment item (synced=0, version=0 → local-only new item)
            c.execute(
                "INSERT INTO items (itemTypeID,dateAdded,dateModified,clientDateModified,"
                "libraryID,key,version,synced) VALUES (?,?,?,?,?,?,0,0)",
                (ATTACHMENT_ITEM_TYPE_ID, ts, ts, ts, row["libraryID"], new_key),
            )
            new_id = c.lastrowid

            # 3) The attachment row — STORED COPY (linkMode=0), storage: path,
            #    storageHash + storageModTime so Zotero treats it as in-sync bytes.
            c.execute(
                "INSERT INTO itemAttachments (itemID,parentItemID,linkMode,contentType,"
                "charsetID,path,syncState,storageModTime,storageHash) "
                "VALUES (?,?,0,'application/pdf',NULL,?,0,?,?)",
                (new_id, row["itemID"], stored_path, storage_modtime, storage_hash),
            )

            # 4) Title = filename without extension
            base = filename[:-4] if filename.lower().endswith(".pdf") else filename
            val = c.execute(
                "SELECT valueID FROM itemDataValues WHERE value=?", (base,)
            ).fetchone()
            if val:
                vid = val["valueID"]
            else:
                c.execute("INSERT INTO itemDataValues (value) VALUES (?)", (base,))
                vid = c.lastrowid
            c.execute(
                "INSERT INTO itemData (itemID,fieldID,valueID) VALUES (?,?,?)",
                (new_id, title_fid, vid),
            )
            print(f"  ✓ ATTACHED: {filename} → {parent_key} ({new_key})")
            results["success"].append(filename)
        except Exception as e:
            print(f"  ✗ ERROR: {filename}: {e}")
            results["failed"].append((filename, str(e)))
            raise  # bubble up so the whole transaction rolls back atomically

    return results


def attach(
    attachments,
    dest_dir,
    db_path,
    storage_root=None,
    dry_run=False,
    check_running=True,
):
    """Attach PDFs as stored copies inside a single transaction.

    dry_run=True rehearses the whole thing against a COPY of the DB and a
    throwaway storage dir, then discards both — the real library is untouched.
    On any error the transaction rolls back AND any storage dirs created this
    run are removed, so a failure leaves nothing behind.
    """
    if check_running:
        check_zotero_not_running()
    if storage_root is None:
        storage_root = _default_storage_root(db_path)

    if dry_run:
        work_db = db_path + ".dryrun_tmp"
        shutil.copy2(db_path, work_db)
        work_storage = tempfile.mkdtemp(prefix="zattach_dryrun_")
    else:
        backup = db_path + ".pre_attach_bak"
        shutil.copy2(db_path, backup)
        print(f"✓ Database backed up → {backup}")
        work_db = db_path
        work_storage = storage_root

    created_dirs = []
    # isolation_level=None → we drive BEGIN/COMMIT/ROLLBACK explicitly.
    conn = sqlite3.connect(work_db, isolation_level=None)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    try:
        c.execute("BEGIN IMMEDIATE")
        results = _process(c, attachments, dest_dir, work_storage, created_dirs)
        integrity = c.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"integrity_check failed: {integrity}")
        if dry_run:
            conn.execute("ROLLBACK")
            print("✓ Dry-run OK — rolled back, no changes written")
        else:
            conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        for d in created_dirs:
            shutil.rmtree(d, ignore_errors=True)
        conn.close()
        if dry_run:
            os.remove(work_db)
            shutil.rmtree(work_storage, ignore_errors=True)
        raise
    finally:
        if conn:
            try:
                conn.close()
            except sqlite3.ProgrammingError:
                pass

    if dry_run:
        # Discard the rehearsal artifacts.
        if os.path.exists(work_db):
            os.remove(work_db)
        shutil.rmtree(work_storage, ignore_errors=True)

    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Attach PDFs to Zotero as stored copies.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Rehearse against a DB copy and discard — make no real changes.",
    )
    args = parser.parse_args()

    if DB_PATH == "REPLACE_WITH_DB_PATH":
        DB_PATH = _detect_zotero_db()

    print("=" * 60)
    print("Zotero PDF Attachment Script (stored-copy mode)")
    if args.dry_run:
        print("                      *** DRY RUN ***")
    print("=" * 60)
    results = attach(
        ATTACHMENTS, DEST_DIR, DB_PATH, dry_run=args.dry_run
    )
    print(f"\n✓ Attached: {len(results['success'])}")
    print(f"⚠ Skipped:  {len(results['skipped'])} (already attached)")
    print(f"✗ Failed:   {len(results['failed'])}")
    if results["failed"]:
        for name, reason in results["failed"]:
            print(f"  - {name}: {reason}")
    if not args.dry_run:
        print("\nDone. Start Zotero to see the attached PDFs.")
