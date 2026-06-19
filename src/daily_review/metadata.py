"""Read an item's current Zotero metadata + PDF presence, in the normalized
shape the consensus engine expects (issue #4)."""
from pathlib import Path

# Zotero field names we read, mapped to the normalized metadata keys.
_FIELD_MAP = {
    "title": "title",
    "publicationTitle": "venue",
    "DOI": "doi",
    "volume": "volume",
    "issue": "issue",
    "pages": "pages",
}


def read_item_metadata(conn, item_key):
    """Return {item_id, item_type, doi, title, year, venue, authors, volume,
    issue, pages} for `item_key`. Missing fields are None; authors is a list of
    (last, first)."""
    row = conn.execute(
        "SELECT i.itemID, it.typeName FROM items i "
        "JOIN itemTypes it ON i.itemTypeID = it.itemTypeID WHERE i.key=?",
        (item_key,),
    ).fetchone()
    item_id, item_type = row["itemID"], row["typeName"]

    raw = {
        r["fieldName"]: r["value"]
        for r in conn.execute(
            """SELECT f.fieldName, idv.value FROM itemData id
                 JOIN fields f ON id.fieldID = f.fieldID
                 JOIN itemDataValues idv ON id.valueID = idv.valueID
                WHERE id.itemID = ?""",
            (item_id,),
        )
    }

    meta = {"item_id": item_id, "item_type": item_type,
            "doi": None, "title": None, "venue": None, "year": None,
            "volume": None, "issue": None, "pages": None, "authors": []}
    for zfield, key in _FIELD_MAP.items():
        if zfield in raw:
            meta[key] = raw[zfield]
    if "date" in raw and raw["date"]:
        meta["year"] = raw["date"][:4]

    meta["authors"] = [
        (r["lastName"], r["firstName"])
        for r in conn.execute(
            """SELECT cr.firstName, cr.lastName FROM itemCreators ic
                 JOIN creators cr ON ic.creatorID = cr.creatorID
                WHERE ic.itemID = ? ORDER BY ic.orderIndex""",
            (item_id,),
        )
    ]
    return meta


def has_pdf(conn, item_key):
    """True if the item has a child attachment that is a real PDF file (not a
    note/snapshot) — stored (linkMode 0) or linked (1)."""
    return conn.execute(
        """SELECT 1 FROM itemAttachments ia
             JOIN items p ON ia.parentItemID = p.itemID
            WHERE p.key = ? AND ia.linkMode IN (0,1)
              AND ia.contentType = 'application/pdf' LIMIT 1""",
        (item_key,),
    ).fetchone() is not None


def pdf_path(conn, item_key, storage_root):
    """Filesystem path of the item's PDF attachment, or None.

    Stored copies (linkMode 0) have path 'storage:<name>' under
    <storage_root>/<attachment_key>/<name>; linked files (linkMode 1) store an
    absolute path. Prefers the stored copy when both exist."""
    row = conn.execute(
        """SELECT a.key AS akey, ia.path AS path, ia.linkMode AS lm
             FROM itemAttachments ia
             JOIN items p ON ia.parentItemID = p.itemID
             JOIN items a ON ia.itemID = a.itemID
            WHERE p.key = ? AND ia.contentType = 'application/pdf'
              AND ia.linkMode IN (0, 1)
            ORDER BY ia.linkMode LIMIT 1""",
        (item_key,),
    ).fetchone()
    if not row:
        return None
    path, lm, akey = row["path"], row["lm"], row["akey"]
    if path and path.startswith("storage:"):
        return str(Path(storage_root) / akey / path[len("storage:"):])
    if lm == 1 and path:  # linked file: absolute path stored verbatim
        return path
    return None
