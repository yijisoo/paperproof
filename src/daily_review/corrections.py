"""Apply Tier-A auto-edits to the Zotero DB and append queued corrections to the
human-review file (issue #4).

Auto-edits overwrite an existing field value (unlike the additive
set_field_if_empty in pipeline/zotero_db.py) — but only the high-confidence
Tier-A set decided by consensus.py ever reaches here. `year` is written into the
`date` field while preserving any month/day already present.
"""
import re

from pipeline import zotero_db as zdb

# Normalized field key -> Zotero field name (year is handled specially via date).
_NORM_TO_ZOTERO = {
    "title": "title", "venue": "publicationTitle",
    "volume": "volume", "issue": "issue", "pages": "pages",
}


def _get_value(conn, item_id, field_id):
    row = conn.execute(
        "SELECT idv.value FROM itemData id JOIN itemDataValues idv ON id.valueID=idv.valueID "
        "WHERE id.itemID=? AND id.fieldID=?", (item_id, field_id)).fetchone()
    return row[0] if row else None


def _set_field(conn, item_id, item_type, zfield, value):
    """Overwrite (or insert) a field value. Returns the old value (or None)."""
    c = conn.cursor()
    fid = zdb.field_id_for(c, item_type, zfield)
    if not fid:
        return None
    old = _get_value(conn, item_id, fid)
    vid = zdb.upsert_value(c, value)
    if old is not None:
        c.execute("UPDATE itemData SET valueID=? WHERE itemID=? AND fieldID=?", (vid, item_id, fid))
    else:
        c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)", (item_id, fid, vid))
    return old


def apply_auto_edits(conn, item_id, item_type, auto_edits):
    """Apply each auto-edit; return [(field, old_value, new_value), ...]."""
    changes = []
    for field, new in auto_edits.items():
        if field == "year":
            date_fid = zdb.field_id_for(conn.cursor(), item_type, "date")
            current = _get_value(conn, item_id, date_fid) if date_fid else None
            new_val = new + (current[4:] if current else "")
            zfield = "date"
        else:
            zfield = _NORM_TO_ZOTERO.get(field)
            new_val = new
        if not zfield:
            continue
        old = _set_field(conn, item_id, item_type, zfield, new_val)
        changes.append((field, old, new_val))
    return changes


# ── queued corrections file ─────────────────────────────────────────────────────
_ENTRY_RE = re.compile(r"^- \[ \] `([^`]+)` `([^`]+)`")


def _existing_pairs(text):
    return {(m.group(1), m.group(2)) for m in (_ENTRY_RE.match(ln) for ln in text.splitlines()) if m}


def append_to_queue(path, date_str, item_key, queued):
    """Append queued corrections, skipping (item, field) pairs already present."""
    from pathlib import Path
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _existing_pairs(path.read_text()) if path.exists() else set()

    new_lines = []
    for q in queued:
        if (item_key, q["field"]) in existing:
            continue
        existing.add((item_key, q["field"]))
        new_lines.append(
            f'- [ ] `{item_key}` `{q["field"]}`: "{q["proposed"]}" — was "{q["current"]}" '
            f'(source: {q["source"]}, confidence: {q["confidence"]}, queued: {date_str})'
        )
    if new_lines:
        with path.open("a") as f:
            f.write("\n".join(new_lines) + "\n")
