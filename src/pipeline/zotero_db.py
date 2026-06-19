"""Zotero SQLite read/write for the CITE stage.

Extracted (behavior-preserving) from research-draft/SKILL.md stages 2b, 2b', 2f,
2f'. The ONE behavior fix folded in: key generation uses Zotero's real alphabet
(no 0/1/O) — the inline `rand_key` used `ascii_uppercase + digits`, which can
mint keys the sync server rejects as "not a valid item key" (the same class of
bug that wedged the library; see itemtype/titlecase siblings and the attach
template). Field-id maps come from itemtype.py; title casing from titlecase.py.

All callers pass an open sqlite3 cursor; transaction management stays with the
caller (the CITE stage wraps the whole batch).
"""
import random
import re
import unicodedata

from .itemtype import DEFAULT_FIELD_IDS, ZOTERO_FIELD_IDS
from .titlecase import title_case

# Zotero's object-key alphabet — excludes 0, 1, O (see attach template).
ZOTERO_KEY_ALPHABET = "23456789ABCDEFGHIJKLMNPQRSTUVWXYZ"


def random_key(c, check_collections=False):
    """A fresh 8-char key valid for Zotero, unused by items (and optionally
    collections)."""
    while True:
        k = "".join(random.choices(ZOTERO_KEY_ALPHABET, k=8))
        if c.execute("SELECT 1 FROM items WHERE key=?", (k,)).fetchone():
            continue
        if check_collections and c.execute(
            "SELECT 1 FROM collections WHERE key=?", (k,)
        ).fetchone():
            continue
        return k


def normalize_title(s):
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def clean_given(given):
    """Strip a leading credential from a CrossRef `given` name (e.g. 'PhD, ')."""
    return re.sub(r"^[A-Z][a-z]+\.,?\s*", "", given).strip()


# ── collection ────────────────────────────────────────────────────────────────
def get_or_create_collection(c, name):
    row = c.execute(
        "SELECT collectionID, key FROM collections WHERE collectionName=?", (name,)
    ).fetchone()
    if row:
        return row["collectionID"], row["key"], False
    key = random_key(c, check_collections=True)
    c.execute(
        "INSERT INTO collections (collectionName, key, parentCollectionID, version, synced) "
        "VALUES (?,?,NULL,0,0)",
        (name[:255], key),
    )
    return c.lastrowid, key, True


# ── dedupe indexing ─────────────────────────────────────────────────────────────
def index_collection(c, collection_id):
    """(by_doi, by_tay, items) over the regular items already in the collection."""
    rows = c.execute(
        """SELECT i.itemID, i.key FROM items i
             JOIN collectionItems ci ON i.itemID = ci.itemID
            WHERE ci.collectionID = ?
              AND i.itemTypeID NOT IN (
                  SELECT itemTypeID FROM itemTypes WHERE typeName IN ('attachment','note'))""",
        (collection_id,),
    ).fetchall()
    by_doi, by_tay, items = {}, {}, []
    for r in rows:
        fields = {
            fr["fieldName"]: fr["value"]
            for fr in c.execute(
                """SELECT f.fieldName, idv.value FROM itemData id
                     JOIN fields f ON id.fieldID = f.fieldID
                     JOIN itemDataValues idv ON id.valueID = idv.valueID
                    WHERE id.itemID = ?""",
                (r["itemID"],),
            ).fetchall()
        }
        authors = [
            (ar["lastName"], ar["firstName"])
            for ar in c.execute(
                """SELECT cr.firstName, cr.lastName FROM itemCreators ic
                     JOIN creators cr ON ic.creatorID = cr.creatorID
                    WHERE ic.itemID = ? ORDER BY ic.orderIndex""",
                (r["itemID"],),
            ).fetchall()
        ]
        rec = {"item_id": r["itemID"], "key": r["key"], "fields": fields, "authors": authors}
        items.append(rec)
        doi = (fields.get("DOI") or "").lower().strip()
        if doi:
            by_doi[doi] = rec
        ntitle = normalize_title(fields.get("title", ""))
        first_last = authors[0][0].lower() if authors else ""
        year_prefix = (fields.get("date", "") or "")[:4]
        if ntitle and first_last:
            by_tay[(ntitle, first_last, year_prefix)] = rec
    return by_doi, by_tay, items


# ── field helpers ───────────────────────────────────────────────────────────────
def upsert_value(c, val):
    if not val:
        return None
    val = str(val)
    row = c.execute("SELECT valueID FROM itemDataValues WHERE value=?", (val,)).fetchone()
    if row:
        return row["valueID"]
    c.execute("INSERT INTO itemDataValues (value) VALUES (?)", (val,))
    return c.lastrowid


def field_id_for(c, item_type, field_name):
    f = c.execute("SELECT fieldID FROM fields WHERE fieldName=?", (field_name,)).fetchone()
    if not f:
        return None
    fid = f["fieldID"]
    tr = c.execute("SELECT itemTypeID FROM itemTypes WHERE typeName=?", (item_type,)).fetchone()
    if not tr:
        return None
    valid = c.execute(
        "SELECT 1 FROM itemTypeFields WHERE itemTypeID=? AND fieldID=?", (tr["itemTypeID"], fid)
    ).fetchone()
    return fid if valid else None


def set_field_if_empty(c, item_id, field_name, value):
    if not value:
        return False
    tn = c.execute(
        "SELECT it.typeName FROM items i JOIN itemTypes it ON i.itemTypeID=it.itemTypeID WHERE i.itemID=?",
        (item_id,),
    ).fetchone()["typeName"]
    fid = field_id_for(c, tn, field_name)
    if not fid:
        return False
    if c.execute("SELECT 1 FROM itemData WHERE itemID=? AND fieldID=?", (item_id, fid)).fetchone():
        return False  # don't overwrite user data
    vid = upsert_value(c, value)
    c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)", (item_id, fid, vid))
    return True


# ── match / merge / insert ──────────────────────────────────────────────────────
_MERGE_MAP = {
    "DOI": "doi", "ISBN": "isbn", "url": "url", "volume": "volume", "issue": "issue",
    "pages": "pages", "date": "year", "publicationTitle": "journal",
    "proceedingsTitle": "proceedingsTitle", "bookTitle": "bookTitle",
    "publisher": "publisher", "place": "place",
}


def merge_into_existing(c, existing_rec, new_record):
    item_id = existing_rec["item_id"]
    changes = []
    for field_name, src in _MERGE_MAP.items():
        if set_field_if_empty(c, item_id, field_name, new_record.get(src)):
            changes.append(field_name)
    if changes:
        c.execute(
            "UPDATE items SET dateModified=datetime('now'), clientDateModified=datetime('now') WHERE itemID=?",
            (item_id,),
        )
    return changes


def find_existing(rec, by_doi, by_tay):
    doi = (rec.get("doi") or "").lower().strip()
    if doi and doi in by_doi:
        return by_doi[doi], "doi"
    ntitle = normalize_title(rec.get("title", ""))
    first_last = rec["authors"][0]["last"].lower() if rec.get("authors") else ""
    year_prefix = (rec.get("year") or "")[:4]
    key = (ntitle, first_last, year_prefix)
    if ntitle and first_last and key in by_tay:
        return by_tay[key], "tay"
    return None, None


# Field-map key → record key, where they differ. Records (citations_data) carry
# 'year' and 'journal'; the Zotero field names are 'date' and 'publicationTitle'.
# Without these aliases a freshly inserted item drops year + journal (a latent
# bug in the original SKILL.md insert, fixed here as a labeled follow-up to the
# behavior-preserving extraction).
_RECORD_ALIASES = {"date": "year", "publicationTitle": "journal"}


def insert_zotero_item(c, r, collection_id):
    """Insert a new item (fields + authors + collection membership). Returns key."""
    item_key = random_key(c)
    type_id = c.execute(
        "SELECT itemTypeID FROM itemTypes WHERE typeName=?", (r["item_type"],)
    ).fetchone()["itemTypeID"]
    c.execute(
        "INSERT INTO items (itemTypeID, key, dateAdded, dateModified, clientDateModified, "
        "libraryID, synced) VALUES (?,?,datetime('now'),datetime('now'),datetime('now'),1,0)",
        (type_id, item_key),
    )
    item_id = c.lastrowid

    field_ids = ZOTERO_FIELD_IDS.get(r["item_type"], DEFAULT_FIELD_IDS)
    for field_name, fid in field_ids.items():
        value = (r.get(field_name) or r.get(field_name.lower())
                 or r.get(_RECORD_ALIASES.get(field_name, "")))
        if not value:
            continue
        if not c.execute(
            "SELECT 1 FROM itemTypeFields WHERE itemTypeID=? AND fieldID=?", (type_id, fid)
        ).fetchone():
            continue
        vid = upsert_value(c, str(value))
        c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)", (item_id, fid, vid))

    atype = c.execute(
        "SELECT creatorTypeID FROM creatorTypes WHERE creatorType='author'"
    ).fetchone()["creatorTypeID"]
    for order, a in enumerate(r.get("authors", [])):
        first, last = a.get("first", ""), a.get("last", "")
        ex = c.execute(
            "SELECT creatorID FROM creators WHERE firstName=? AND lastName=? AND fieldMode=0",
            (first, last),
        ).fetchone()
        if ex:
            cid = ex["creatorID"]
        else:
            c.execute("INSERT INTO creators (firstName, lastName, fieldMode) VALUES (?,?,0)", (first, last))
            cid = c.lastrowid
        c.execute(
            "INSERT INTO itemCreators (itemID, creatorID, creatorTypeID, orderIndex) VALUES (?,?,?,?)",
            (item_id, cid, atype, order),
        )

    c.execute(
        "INSERT INTO collectionItems (collectionID, itemID, orderIndex) VALUES (?,?,?)",
        (collection_id, item_id, item_id),
    )
    return item_key


def match_or_insert(c, citations_data, collection_id, by_doi, by_tay):
    """For each (slug, rec): match-and-merge an existing item or insert a new one.
    Returns (slug_to_key, match_log) where match_log entries are
    (slug, status, key, changes)."""
    slug_to_key, match_log = {}, []
    for slug, rec in citations_data.items():
        existing, how = find_existing(rec, by_doi, by_tay)
        if existing:
            changes = merge_into_existing(c, existing, rec)
            slug_to_key[slug] = existing["key"]
            match_log.append((slug, "matched-" + how, existing["key"], changes))
        else:
            new_key = insert_zotero_item(c, rec, collection_id)
            slug_to_key[slug] = new_key
            match_log.append((slug, "inserted", new_key, []))
    return slug_to_key, match_log


def apply_title_case_to_inserted(c, match_log):
    """Title-case titles of items we just INSERTED (never matched/user-curated)."""
    title_fid = c.execute("SELECT fieldID FROM fields WHERE fieldName='title'").fetchone()["fieldID"]
    fixed = []
    for slug, status, zkey, _ in match_log:
        if status != "inserted":
            continue
        row = c.execute(
            """SELECT i.itemID, idv.value FROM items i
                 JOIN itemData id ON i.itemID = id.itemID
                 JOIN itemDataValues idv ON id.valueID = idv.valueID
                WHERE i.key = ? AND id.fieldID = ?""",
            (zkey, title_fid),
        ).fetchone()
        if not row:
            continue
        new_title = title_case(row["value"])
        if new_title != row["value"]:
            new_vid = upsert_value(c, new_title)
            c.execute(
                "UPDATE itemData SET valueID=? WHERE itemID=? AND fieldID=?",
                (new_vid, row["itemID"], title_fid),
            )
            fixed.append((zkey, new_title))
    return fixed
