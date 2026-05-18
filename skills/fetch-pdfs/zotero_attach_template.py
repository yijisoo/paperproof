#!/usr/bin/env python3
"""
Zotero PDF attachment via direct SQLite modification.
Must be run while Zotero is CLOSED (database uses a rollback journal, not WAL,
so it is exclusively locked while Zotero is open).

Not invoked directly — generated per-session by the /fetch-pdfs skill
(Step 4i). The two constants below are substituted at generation time.
The DB_PATH constant is also substituted from ~/.research-tools/config.json
(zotero_db_path field) or auto-detected at generation time.
"""
import sqlite3, os, sys, shutil, random, string, subprocess, glob
from datetime import datetime, timezone

# ── Per-session config (substituted by the skill at generation time) ──────────
DEST_DIR = "REPLACE_WITH_DEST_DIR"
ATTACHMENTS = []  # REPLACE_WITH_ATTACHMENTS — list of (filename, zotero_item_key)
DB_PATH = "REPLACE_WITH_DB_PATH"  # substituted from config or auto-detected
# ─────────────────────────────────────────────────────────────────────────────


def _detect_zotero_db():
    """Auto-detect Zotero SQLite path (macOS or Linux snap)."""
    candidates = [os.path.expanduser("~/Zotero/zotero.sqlite")]
    candidates += glob.glob(os.path.expanduser("~/snap/zotero/*/Zotero/zotero.sqlite"))
    for path in candidates:
        if os.path.exists(path):
            return path
    return os.path.expanduser("~/Zotero/zotero.sqlite")


# If DB_PATH was not substituted, auto-detect at runtime
if DB_PATH == "REPLACE_WITH_DB_PATH":
    DB_PATH = _detect_zotero_db()


def check_zotero_not_running():
    result = subprocess.run(["pgrep", "-x", "zotero"], capture_output=True)
    if result.returncode == 0:
        print("ERROR: Zotero is running. Close Zotero first.")
        sys.exit(1)
    print("✓ Zotero is not running")


def random_key(cursor):
    chars = string.ascii_uppercase + string.digits
    while True:
        k = "".join(random.choices(chars, k=8))
        if not cursor.execute("SELECT 1 FROM items WHERE key=?", (k,)).fetchone():
            return k


def attach():
    check_zotero_not_running()
    shutil.copy2(DB_PATH, DB_PATH + ".pre_attach_bak")
    print("✓ Database backed up")

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    keys = [k for _, k in ATTACHMENTS]
    rows = c.execute(
        f"SELECT key, itemID, libraryID FROM items WHERE key IN ({','.join('?'*len(keys))})",
        keys,
    ).fetchall()
    key_to_row = {r["key"]: r for r in rows}
    title_fid = c.execute(
        "SELECT fieldID FROM fields WHERE fieldName='title'"
    ).fetchone()["fieldID"]

    results = {"success": [], "skipped": [], "failed": []}

    for filename, parent_key in ATTACHMENTS:
        filepath = os.path.join(DEST_DIR, filename)

        if not os.path.exists(filepath):
            print(f"  ✗ MISSING: {filename}")
            results["failed"].append((filename, "file not found"))
            continue
        if open(filepath, "rb").read(4) != b"%PDF":
            print(f"  ✗ NOT PDF: {filename}")
            results["failed"].append((filename, "not a valid PDF"))
            continue
        if parent_key not in key_to_row:
            print(f"  ✗ NO PARENT: {parent_key} for {filename}")
            results["failed"].append((filename, f"parent {parent_key} not in DB"))
            continue

        row = key_to_row[parent_key]
        # linkMode=2 (linked_file) — must match the INSERT below.
        # linkMode=3 (linked_url) would create a broken URL attachment with no path.
        existing = c.execute(
            "SELECT ia.itemID FROM itemAttachments ia JOIN items i ON ia.itemID=i.itemID "
            "WHERE ia.parentItemID=? AND ia.linkMode=2 AND ia.path LIKE ?",
            (row["itemID"], f"%{filename}"),
        ).fetchone()
        if existing:
            print(f"  ⚠ SKIP (already attached): {filename}")
            results["skipped"].append(filename)
            continue

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        new_key = random_key(c)
        try:
            c.execute(
                "INSERT INTO items (itemTypeID,dateAdded,dateModified,clientDateModified,"
                "libraryID,key,version,synced) VALUES (14,?,?,?,?,?,0,0)",
                (ts, ts, ts, row["libraryID"], new_key),
            )
            new_id = c.lastrowid
            c.execute(
                "INSERT INTO itemAttachments (itemID,parentItemID,linkMode,contentType,"
                "charsetID,path,syncState) VALUES (?,?,2,'application/pdf',NULL,?,0)",
                (new_id, row["itemID"], filepath),
            )
            val = c.execute(
                "SELECT valueID FROM itemDataValues WHERE value=?", (filename[:-4],)
            ).fetchone()
            if val:
                vid = val["valueID"]
            else:
                c.execute("INSERT INTO itemDataValues (value) VALUES (?)", (filename[:-4],))
                vid = c.lastrowid
            c.execute(
                "INSERT INTO itemData (itemID,fieldID,valueID) VALUES (?,?,?)",
                (new_id, title_fid, vid),
            )
            conn.commit()
            print(f"  ✓ ATTACHED: {filename} → {parent_key} ({new_key})")
            results["success"].append(filename)
        except Exception as e:
            conn.rollback()
            print(f"  ✗ ERROR: {filename}: {e}")
            results["failed"].append((filename, str(e)))

    conn.close()
    return results


if __name__ == "__main__":
    print("=" * 60)
    print("Zotero PDF Attachment Script")
    print("=" * 60)
    results = attach()
    print(f"\n✓ Attached: {len(results['success'])}")
    print(f"⚠ Skipped:  {len(results['skipped'])} (already attached)")
    print(f"✗ Failed:   {len(results['failed'])}")
    if results["failed"]:
        for name, reason in results["failed"]:
            print(f"  - {name}: {reason}")
    print("\nDone. Start Zotero to see the attached PDFs.")
