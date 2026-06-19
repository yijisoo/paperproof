"""Apply the `metadata-reviewed` tag to a Zotero item (a DB write).

Tagging an item bumps its `dateModified` (and clears `synced` so data-sync
re-uploads it). The returned value is the post-write `dateModified` — the
snapshot the ledger stores so a later user edit is detectable (re-review).

Callers run this with Zotero closed, inside the single batched transaction; the
caller owns commit/rollback.
"""
MARK_TAG = "metadata-reviewed"


def _tag_id(c, name):
    row = c.execute("SELECT tagID FROM tags WHERE name=?", (name,)).fetchone()
    if row:
        return row["tagID"]
    c.execute("INSERT INTO tags (name) VALUES (?)", (name,))
    return c.lastrowid


def add_tag(conn, item_key, tag_name):
    """Tag `item_key` with `tag_name` (idempotent) and return its new dateModified."""
    c = conn.cursor()
    item_id = c.execute("SELECT itemID FROM items WHERE key=?", (item_key,)).fetchone()["itemID"]
    tag_id = _tag_id(c, tag_name)
    if not c.execute(
        "SELECT 1 FROM itemTags WHERE itemID=? AND tagID=?", (item_id, tag_id)
    ).fetchone():
        c.execute("INSERT INTO itemTags (itemID, tagID, type) VALUES (?,?,0)", (item_id, tag_id))
    c.execute(
        "UPDATE items SET dateModified=datetime('now'), "
        "clientDateModified=datetime('now'), synced=0 WHERE itemID=?",
        (item_id,),
    )
    return c.execute("SELECT dateModified FROM items WHERE itemID=?", (item_id,)).fetchone()[
        "dateModified"
    ]
