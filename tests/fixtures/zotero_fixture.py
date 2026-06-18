"""A minimal in-memory/file Zotero SQLite fixture.

Covers the subset of the real schema the pipeline touches: items, collections,
collectionItems, itemData/itemDataValues, fields, itemTypes, itemTypeFields,
creators/itemCreators/creatorTypes, itemAttachments. Enough to exercise
zotero_db.py and the attach template without a real Zotero DB.
"""
import sqlite3

SCHEMA = """
CREATE TABLE items (
    itemID INTEGER PRIMARY KEY, itemTypeID INT NOT NULL,
    dateAdded TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    dateModified TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    clientDateModified TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    libraryID INT NOT NULL DEFAULT 1, key TEXT NOT NULL,
    version INT NOT NULL DEFAULT 0, synced INT NOT NULL DEFAULT 0,
    UNIQUE (libraryID, key));
CREATE TABLE collections (
    collectionID INTEGER PRIMARY KEY, collectionName TEXT NOT NULL,
    parentCollectionID INT, key TEXT NOT NULL,
    version INT NOT NULL DEFAULT 0, synced INT NOT NULL DEFAULT 0);
CREATE TABLE collectionItems (
    collectionID INT, itemID INT, orderIndex INT DEFAULT 0,
    PRIMARY KEY (collectionID, itemID));
CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value);
CREATE TABLE itemData (itemID INT, fieldID INT, valueID INT,
    PRIMARY KEY (itemID, fieldID));
CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT);
CREATE TABLE itemTypeFields (itemTypeID INT, fieldID INT, orderIndex INT,
    PRIMARY KEY (itemTypeID, fieldID));
CREATE TABLE creators (creatorID INTEGER PRIMARY KEY, firstName TEXT,
    lastName TEXT, fieldMode INT DEFAULT 0);
CREATE TABLE itemCreators (itemID INT, creatorID INT, creatorTypeID INT,
    orderIndex INT DEFAULT 0, PRIMARY KEY (itemID, creatorID, orderIndex));
CREATE TABLE creatorTypes (creatorTypeID INTEGER PRIMARY KEY, creatorType TEXT);
CREATE TABLE itemAttachments (
    itemID INTEGER PRIMARY KEY, parentItemID INT, linkMode INT,
    contentType TEXT, charsetID INT, path TEXT, syncState INT DEFAULT 0,
    storageModTime INT, storageHash TEXT, lastProcessedModificationTime INT);
CREATE TABLE tags (tagID INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE itemTags (itemID INT, tagID INT, type INT DEFAULT 0,
    PRIMARY KEY (itemID, tagID));
"""

# fieldName -> fieldID (mirrors the real Zotero IDs used in itemtype.py)
FIELDS = {
    "title": 110, "publicationTitle": 12, "DOI": 26, "volume": 4, "issue": 5,
    "pages": 10, "date": 14, "ISBN": 11, "url": 1, "proceedingsTitle": 93,
    "bookTitle": 86, "publisher": 8, "place": 7, "repository": 116,
    "university": 184, "institution": 184,
}
ITEM_TYPES = {"note": 1, "journalArticle": 4, "attachment": 14, "preprint": 39}


def make_db(path):
    """Create a populated fixture DB at `path` and return a connection."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for name, fid in FIELDS.items():
        conn.execute("INSERT OR IGNORE INTO fields (fieldID, fieldName) VALUES (?,?)", (fid, name))
    for name, tid in ITEM_TYPES.items():
        conn.execute("INSERT INTO itemTypes (itemTypeID, typeName) VALUES (?,?)", (tid, name))
    # journalArticle valid fields
    for fname in ("title", "publicationTitle", "DOI", "volume", "issue", "pages", "date", "url"):
        conn.execute("INSERT INTO itemTypeFields (itemTypeID, fieldID, orderIndex) VALUES (4,?,0)",
                     (FIELDS[fname],))
    # preprint valid fields
    for fname in ("title", "repository", "DOI", "date", "url"):
        conn.execute("INSERT INTO itemTypeFields (itemTypeID, fieldID, orderIndex) VALUES (39,?,0)",
                     (FIELDS[fname],))
    conn.execute("INSERT INTO creatorTypes (creatorTypeID, creatorType) VALUES (1,'author')")
    conn.commit()
    return conn
