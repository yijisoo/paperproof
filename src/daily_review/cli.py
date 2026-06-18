"""Dry-run CLI for the daily-review worklist.

Prints the dateModified-ordered, ledger-filtered worklist. Opens the Zotero DB
strictly read-only (sqlite URI mode=ro) so inspection can never modify the
library — actual writes happen only in the run stage (issue #3).

    python3 -m daily_review.cli --db ~/Zotero/zotero.sqlite [--limit 50]
"""
import argparse
import sqlite3

from . import ledger as ledger_mod
from . import worklist as worklist_mod


def main(argv=None):
    parser = argparse.ArgumentParser(prog="daily-review", description=__doc__)
    parser.add_argument("--db", required=True, help="path to zotero.sqlite")
    parser.add_argument(
        "--ledger",
        default=str(ledger_mod.DEFAULT_LEDGER_PATH),
        help="path to review-ledger.json",
    )
    parser.add_argument("--limit", type=int, default=None, help="cap kept items")
    args = parser.parse_args(argv)

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        ledger = ledger_mod.load_ledger(args.ledger)
        items = worklist_mod.build_worklist(conn, ledger, limit=args.limit)
    finally:
        conn.close()

    print(worklist_mod.format_worklist(items))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
