"""Build the daily-review worklist: regular library items ordered by
`dateModified` DESC ("recently touched first"), with already-reviewed items
skipped via the ledger.

Read-only against the Zotero DB. An item is:
  - "new"        — no ledger entry yet,
  - "re-review"  — has an entry but current dateModified differs from the
                   stored snapshot (the user edited it after it was reviewed),
  - excluded     — has an entry whose snapshot still matches (nothing changed).
"""
from dataclasses import dataclass

# Item types that are never reviewed on their own (they hang off a parent item).
_EXCLUDED_TYPES = ("attachment", "note")


@dataclass
class WorklistItem:
    key: str
    title: str
    date_modified: str
    reason: str  # "new" | "re-review"


def build_worklist(conn, ledger, limit=None):
    """Return the ordered, ledger-filtered worklist. `limit` caps the number of
    *kept* items (applied after exclusion), so a batch always contains real work.
    """
    rows = conn.execute(
        """
        SELECT i.key AS key, i.dateModified AS date_modified, idv.value AS title
          FROM items i
          LEFT JOIN itemData id
                 ON i.itemID = id.itemID
                AND id.fieldID = (SELECT fieldID FROM fields WHERE fieldName='title')
          LEFT JOIN itemDataValues idv ON id.valueID = idv.valueID
         WHERE i.itemTypeID NOT IN (
                   SELECT itemTypeID FROM itemTypes WHERE typeName IN (?, ?))
         ORDER BY i.dateModified DESC, i.itemID DESC
        """,
        _EXCLUDED_TYPES,
    ).fetchall()

    out = []
    for row in rows:
        entry = ledger.get(row["key"])
        if entry is None:
            reason = "new"
        elif entry.get("dateModified_snapshot") == row["date_modified"]:
            continue  # reviewed and unchanged — skip
        else:
            reason = "re-review"
        out.append(
            WorklistItem(
                key=row["key"],
                title=row["title"] or "",
                date_modified=row["date_modified"],
                reason=reason,
            )
        )
        if limit is not None and len(out) >= limit:
            break
    return out


def format_worklist(items):
    """Render the worklist as a human-readable table for dry CLI inspection."""
    if not items:
        return "(worklist empty — nothing to review)"
    lines = [f"{'KEY':<10}  {'MODIFIED':<19}  {'REASON':<9}  TITLE"]
    for w in items:
        lines.append(f"{w.key:<10}  {w.date_modified:<19}  {w.reason:<9}  {w.title}")
    return "\n".join(lines)
