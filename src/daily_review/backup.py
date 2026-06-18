"""Back up the Zotero DB before a write batch.

Uses `VACUUM INTO`, which is WAL-agnostic and produces a clean, fully
checkpointed standalone copy (see CLAUDE.md — Zotero 10+ runs WAL mode, so a
raw `cp` can miss the -wal file).
"""
import sqlite3
from pathlib import Path


def backup_db(src, dest):
    """Write a clean independent copy of `src` to `dest` via VACUUM INTO."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()  # VACUUM INTO requires the target not exist
    conn = sqlite3.connect(str(src))
    try:
        conn.execute("VACUUM INTO ?", (str(dest),))
    finally:
        conn.close()
    return dest
