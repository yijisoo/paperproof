#!/usr/bin/env python3
"""Find papers already in the Zotero library (any collection) that match
items in the target collection but don't have PDFs there.

For each match where the duplicate has a PDF attachment, optionally link
that PDF to the target-collection item (linkMode=2 — same file path,
both items reference it).

Usage:
    python3 find_existing.py \\
        --collection-name "whytree.io" \\
        --worklist /path/to/worklist.json \\
        --action link        # or 'report-only'
        --out /path/to/updated_worklist.json

Strategy:
    Phase 1 (read): scan the whole library for items matching by DOI
                    (case-insensitive exact) or by normalized
                    (title, first-author-last, year) tuple.
    Phase 2 (write): for matches with PDFs, create a linkMode=2 attachment
                     on the target item pointing to the existing PDF's path.

    Both phases run with Zotero CLOSED (requires SQLite write).

Idempotent: if the target item already has a PDF attachment, skip it.
Backups: a timestamped copy of zotero.sqlite is made before any write.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import sqlite3
import string
import subprocess
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

DB = Path(os.path.expanduser("~/Zotero/zotero.sqlite"))


def normalize_title(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode('ascii').lower()
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9]+', ' ', s)).strip()


def get_fields(c, item_id):
    return {r['fieldName']: r['value'] for r in c.execute("""
        SELECT f.fieldName, idv.value
          FROM itemData id
          JOIN fields f ON id.fieldID = f.fieldID
          JOIN itemDataValues idv ON id.valueID = idv.valueID
         WHERE id.itemID = ?""", (item_id,)).fetchall()}


def get_authors(c, item_id):
    return [(r['lastName'], r['firstName']) for r in c.execute("""
        SELECT cr.firstName, cr.lastName
          FROM itemCreators ic JOIN creators cr ON ic.creatorID = cr.creatorID
         WHERE ic.itemID = ? ORDER BY ic.orderIndex""", (item_id,)).fetchall()]


def get_pdf_attachments(c, parent_item_id):
    """Return list of (attachment_item_id, path, linkMode, contentType) for PDF
    children of the given parent."""
    out = []
    rows = c.execute("""
        SELECT ia.itemID, ia.path, ia.linkMode, ia.contentType
          FROM itemAttachments ia
         WHERE ia.parentItemID = ?
           AND ia.contentType = 'application/pdf'
    """, (parent_item_id,)).fetchall()
    for r in rows:
        out.append({
            'item_id': r['itemID'],
            'path': r['path'],
            'linkMode': r['linkMode'],
            'contentType': r['contentType']
        })
    return out


def resolve_attachment_path(c, attachment_item_id, path_field):
    """Convert a Zotero attachment's stored path into an absolute filesystem
    path. linkMode=2 (linked_file) stores absolute path directly.
    linkMode=0/1 (imported_file/url) stores 'storage:filename.pdf'; the actual
    file lives in ~/Zotero/storage/<itemKey>/filename.pdf.
    """
    if not path_field:
        return None
    if path_field.startswith('/') or path_field.startswith('~'):
        return os.path.expanduser(path_field)
    if path_field.startswith('storage:'):
        # imported file in Zotero storage
        key_row = c.execute("SELECT key FROM items WHERE itemID=?", (attachment_item_id,)).fetchone()
        if not key_row:
            return None
        zotero_dir = os.path.expanduser("~/Zotero")
        return os.path.join(zotero_dir, 'storage', key_row['key'], path_field[len('storage:'):])
    return path_field


def rand_key(c):
    chars = string.ascii_uppercase + string.digits
    while True:
        k = ''.join(random.choices(chars, k=8))
        if not c.execute("SELECT 1 FROM items WHERE key=?", (k,)).fetchone():
            return k


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--collection-name', required=True, help="Name of the target Zotero collection")
    ap.add_argument('--worklist', help="Input worklist JSON (will be filtered if --out is provided)")
    ap.add_argument('--action', choices=['link', 'report-only'], default='link',
                    help="link: attach the existing PDF to the target item (recommended). report-only: scan + report, no Zotero writes.")
    ap.add_argument('--out', help="Path to write filtered worklist JSON (rescued items removed)")
    ap.add_argument('--report', help="Path to write detailed report JSON", default=None)
    args = ap.parse_args()

    if subprocess.run(['pgrep', '-x', 'zotero'], capture_output=True).returncode == 0:
        print("ERROR: Zotero is open. Close it first.")
        sys.exit(1)

    if args.action == 'link':
        backup = DB.with_suffix(f".sqlite.pre_findexisting_{datetime.now().strftime('%Y%m%d_%H%M%S')}_bak")
        shutil.copy2(DB, backup)
        print(f"✓ backup → {backup}")

    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    # Resolve collection
    coll = c.execute("SELECT collectionID FROM collections WHERE collectionName=?",
                     (args.collection_name,)).fetchone()
    if not coll:
        print(f"Collection {args.collection_name!r} not found"); sys.exit(1)
    coll_id = coll['collectionID']
    print(f"Target collection: {args.collection_name!r} (id={coll_id})")

    # Phase 1: scan library — build DOI and TAY indices for all items with PDFs
    print("\nPhase 1: indexing library...")
    all_items_q = c.execute("""
        SELECT i.itemID, i.key
          FROM items i
         WHERE i.itemTypeID NOT IN (
               SELECT itemTypeID FROM itemTypes WHERE typeName IN ('attachment','note'))
    """).fetchall()

    by_doi = {}     # doi_lower -> (item_id, key, pdfs)
    by_tay = {}     # (norm_title, first_last, year_prefix) -> (item_id, key, pdfs)
    n_indexed_with_pdf = 0
    for r in all_items_q:
        pdfs = get_pdf_attachments(c, r['itemID'])
        if not pdfs:
            continue
        n_indexed_with_pdf += 1
        f = get_fields(c, r['itemID'])
        doi = (f.get('DOI') or '').lower().strip()
        ntitle = normalize_title(f.get('title', ''))
        authors = get_authors(c, r['itemID'])
        first_last = authors[0][0].lower() if authors else ''
        year_prefix = (f.get('date', '') or '')[:4]
        rec = {'item_id': r['itemID'], 'key': r['key'],
               'title': f.get('title', ''), 'doi': doi, 'authors': authors,
               'year': year_prefix, 'pdfs': pdfs}
        if doi:
            by_doi[doi] = rec
        if ntitle and first_last:
            by_tay[(ntitle, first_last, year_prefix)] = rec

    print(f"  Indexed {n_indexed_with_pdf} library items that have PDF attachments")

    # Phase 2: find items in target collection missing PDFs, look them up
    target_items_q = c.execute("""
        SELECT i.itemID, i.key
          FROM items i
          JOIN collectionItems ci ON i.itemID = ci.itemID
         WHERE ci.collectionID = ?
           AND i.itemTypeID NOT IN (
               SELECT itemTypeID FROM itemTypes WHERE typeName IN ('attachment','note','book'))
    """, (coll_id,)).fetchall()

    matches = []          # rescued items
    no_match = []         # items without library duplicates
    already_have_pdf = [] # items in target collection that already have PDFs

    for ti in target_items_q:
        # Skip if target item already has a PDF
        if get_pdf_attachments(c, ti['itemID']):
            already_have_pdf.append(ti['key'])
            continue
        f = get_fields(c, ti['itemID'])
        doi = (f.get('DOI') or '').lower().strip()
        ntitle = normalize_title(f.get('title', ''))
        authors = get_authors(c, ti['itemID'])
        first_last = authors[0][0].lower() if authors else ''
        year_prefix = (f.get('date', '') or '')[:4]

        existing = None
        match_how = None
        if doi and doi in by_doi:
            existing = by_doi[doi]
            match_how = 'doi'
        elif ntitle and first_last:
            key = (ntitle, first_last, year_prefix)
            if key in by_tay:
                existing = by_tay[key]
                match_how = 'tay'

        if not existing:
            no_match.append({
                'target_key': ti['key'],
                'title': f.get('title', '')[:80],
                'doi': doi
            })
            continue

        # Don't match an item to itself (target already in some other coll
        # but same item — collectionItems can have many-to-many).
        if existing['item_id'] == ti['itemID']:
            no_match.append({
                'target_key': ti['key'],
                'title': f.get('title', '')[:80],
                'doi': doi,
                'note': 'item is its own match (already in multiple collections)'
            })
            continue

        # Found a duplicate with a PDF
        matches.append({
            'target_key': ti['key'],
            'target_item_id': ti['itemID'],
            'target_title': f.get('title', '')[:80],
            'matched_key': existing['key'],
            'matched_item_id': existing['item_id'],
            'matched_title': existing['title'][:80],
            'match_how': match_how,
            'doi': doi,
            'existing_pdfs': existing['pdfs'],
        })

    print(f"\nResults:")
    print(f"  Target items already with PDF: {len(already_have_pdf)}")
    print(f"  Target items rescued (found PDF elsewhere): {len(matches)}")
    print(f"  Target items with no library duplicate: {len(no_match)}")

    for m in matches:
        n_pdfs = len(m['existing_pdfs'])
        print(f"\n  [match-{m['match_how']}] {m['target_key']} ({m['target_title']})")
        print(f"    → existing {m['matched_key']} ({m['matched_title']})")
        for p in m['existing_pdfs']:
            abs_path = resolve_attachment_path(c, p['item_id'], p['path'])
            exists = os.path.exists(abs_path) if abs_path else False
            print(f"      pdf: linkMode={p['linkMode']} path={p['path']} resolved={abs_path} exists={exists}")

    # Phase 3: link PDFs to target items (if action=link)
    if args.action == 'link' and matches:
        print(f"\nPhase 3: linking PDFs to target items...")
        att_type = c.execute("SELECT itemTypeID FROM itemTypes WHERE typeName='attachment'").fetchone()[0]
        title_fid = c.execute("SELECT fieldID FROM fields WHERE fieldName='title'").fetchone()[0]
        n_linked = 0
        for m in matches:
            for p in m['existing_pdfs']:
                abs_path = resolve_attachment_path(c, p['item_id'], p['path'])
                if not abs_path or not os.path.exists(abs_path):
                    print(f"  [skip] {m['target_key']}: file missing ({abs_path})")
                    continue

                # Create a new linkMode=2 attachment on the target item pointing at the same path
                new_key = rand_key(c)
                c.execute(
                    "INSERT INTO items (itemTypeID, key, dateAdded, dateModified, "
                    "clientDateModified, libraryID, synced) "
                    "VALUES (?,?,datetime('now'),datetime('now'),datetime('now'),1,0)",
                    (att_type, new_key))
                att_id = c.lastrowid
                c.execute(
                    "INSERT INTO itemAttachments (itemID, parentItemID, linkMode, contentType, charsetID, path) "
                    "VALUES (?,?,?,?,?,?)",
                    (att_id, m['target_item_id'], 2, 'application/pdf', None, abs_path))
                title_val = os.path.basename(abs_path)
                ex = c.execute("SELECT valueID FROM itemDataValues WHERE value=?", (title_val,)).fetchone()
                if ex:
                    vid = ex['valueID']
                else:
                    c.execute("INSERT INTO itemDataValues (value) VALUES (?)", (title_val,))
                    vid = c.lastrowid
                c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)",
                          (att_id, title_fid, vid))
                print(f"  [linked] {m['target_key']} → {abs_path}  (from {m['matched_key']})")
                n_linked += 1
                break  # only link one PDF per target item
        conn.commit()
        print(f"\n✓ linked {n_linked} PDFs across collections")

    conn.close()

    # Write report
    report = {
        'target_collection': args.collection_name,
        'already_had_pdf': already_have_pdf,
        'matches': matches,
        'no_match': no_match,
    }
    report_path = args.report or os.path.expanduser(f"~/.paperproof/runs/find_existing_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    os.makedirs(os.path.dirname(report_path), exist_ok=True)
    with open(report_path, 'w') as f:
        json.dump(report, f, indent=2, default=str)
    print(f"\nReport: {report_path}")

    # Filter worklist if requested
    if args.worklist and args.out:
        rescued_keys = {m['target_key'] for m in matches}
        wl = json.loads(Path(args.worklist).read_text())
        filtered = [item for item in wl
                    if (item.get('zotero_key') or '').upper() not in rescued_keys]
        Path(args.out).write_text(json.dumps(filtered, indent=2))
        print(f"Worklist: {len(wl)} → {len(filtered)} after removing rescued items")
        print(f"Filtered worklist written to: {args.out}")


if __name__ == "__main__":
    main()
