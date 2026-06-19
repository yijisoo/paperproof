"""Nightly orchestration: backup → dry-run on a copy → live run.

This is the file-level wrapper around `run.run_pass`. It assumes Zotero is
already CLOSED — quitting and relaunching Zotero (`osascript`) is done by the
surrounding Cowork wrapper documented in SKILL.md, which has standing
permission for it. Keeping the osascript out of here keeps this orchestration
unit-testable.

Order, per the binding rules in CLAUDE.md:
  1. VACUUM INTO backup of the live DB.
  2. Dry-run the pass against a throwaway copy (catch errors before mutating live).
  3. Run the pass for real against the live DB (single atomic transaction).
"""
import argparse
import shutil
import sqlite3
import tempfile
from pathlib import Path

from . import backup as backup_mod
from . import corrector as corrector_mod
from . import ledger as ledger_mod
from . import run, sources


def _default_corrector():
    """Corrector wired to live CrossRef + OpenAlex (DOI lookups)."""
    return corrector_mod.make_corrector(sources.crossref_meta, sources.openalex_meta)


def _connect(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def dry_run(db_path, ledger, date_str, limit=None):
    """Run the pass against a disposable copy of the DB to prove it succeeds.
    Never touches the live DB or any real state files."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        db_copy = tmp / "dry.sqlite"
        shutil.copy(db_path, db_copy)
        conn = _connect(db_copy)
        try:
            return run.run_pass(
                conn,
                ledger=dict(ledger),  # copy — dry-run mutates its own ledger only
                ledger_path=tmp / "ledger.json",
                reports_dir=tmp / "reports",
                lessons_path=tmp / "lessons.md",
                date_str=date_str,
                limit=limit,
            )
        finally:
            conn.close()


def run_nightly(db_path, state_dir, date_str, limit=None):
    """Back up, dry-run, then run the pass live. Returns the live summary."""
    db_path = Path(db_path)
    state_dir = Path(state_dir)

    backup_mod.backup_db(db_path, state_dir / "backups" / f"zotero-{date_str}.sqlite")

    ledger = ledger_mod.load_ledger(state_dir / "review-ledger.json")
    dry_run(db_path, ledger, date_str, limit=limit)  # raises → abort before live

    conn = _connect(db_path)
    try:
        return run.run_pass(
            conn,
            ledger=ledger,
            ledger_path=state_dir / "review-ledger.json",
            reports_dir=state_dir / "reports",
            lessons_path=state_dir / "lessons.md",
            pending_path=state_dir / "pending-corrections.md",
            corrector=_default_corrector(),
            date_str=date_str,
            limit=limit,
        )
    finally:
        conn.close()


def main(argv=None):
    """CLI entry for the Cowork wrapper: it quits Zotero, calls this, relaunches.
    `--date` is passed in (never derived here) so it stays deterministic."""
    parser = argparse.ArgumentParser(prog="daily-review-nightly", description=__doc__)
    parser.add_argument("--db", required=True, help="path to zotero.sqlite (Zotero must be closed)")
    parser.add_argument("--state-dir", required=True, help="daily-review state dir")
    parser.add_argument("--date", required=True, help="run date, YYYY-MM-DD")
    parser.add_argument("--limit", type=int, default=None, help="cap items this run")
    args = parser.parse_args(argv)

    summary = run_nightly(args.db, args.state_dir, args.date, limit=args.limit)
    print(f"daily-review {args.date}: processed {summary['processed']} item(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
