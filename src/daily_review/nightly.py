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
import json
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from . import backup as backup_mod
from . import corrector as corrector_mod
from . import ledger as ledger_mod
from . import metadata, pdf_gap, pdf_title, run, sources


def _default_corrector(db_path):
    """Corrector wired to live CrossRef + OpenAlex (DOI lookups) plus a
    PDF-authoritative title extractor (font-aware, reads the stored PDF)."""
    storage_root = Path(db_path).resolve().parent / "storage"

    def extract_title(conn, item_key):
        p = metadata.pdf_path(conn, item_key, storage_root)
        return pdf_title.extract_pdf_title(p) if p and Path(p).exists() else None

    return corrector_mod.make_corrector(
        sources.crossref_meta, sources.openalex_meta, pdf_title_extractor=extract_title
    )


def _pdftotext(pdf_path):
    """Extract text via poppler's pdftotext. Returns "" on any failure (a missing
    binary or unreadable PDF then reads as scanned/unverifiable, not a crash)."""
    try:
        out = subprocess.run(["pdftotext", str(pdf_path), "-"],
                             capture_output=True, timeout=60)
        return out.stdout.decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return ""


def emit_gaps(db_path, state_dir, out_path, limit=None):
    """Write the fetch-pdfs runner worklist of PDF-less items (read-only)."""
    state_dir, out_path = Path(state_dir), Path(out_path)
    conn = _connect(db_path)
    try:
        ledger = ledger_mod.load_ledger(state_dir / "review-ledger.json")
        work = pdf_gap.build_gap_worklist(conn, ledger, limit=limit)
    finally:
        conn.close()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(work, indent=2))
    return work


def load_fetch_results(results_path):
    """Map {zotero_key: pdf_path} for the runner's successful downloads."""
    entries = json.loads(Path(results_path).read_text())
    return {e["zotero_key"]: e["pdf"] for e in entries
            if e.get("status") == "ok" and e.get("pdf") and e.get("zotero_key")}


def _make_pdf_filler(db_path, state_dir, results_path, date_str):
    results = load_fetch_results(results_path)
    storage_root = Path(db_path).resolve().parent / "storage"
    return pdf_gap.make_pdf_filler(
        fetch=lambda key, doi: results.get(key),
        extract=_pdftotext,
        storage_root=storage_root,
        needs_login_path=Path(state_dir) / "needs-login.md",
        date_str=date_str,
    )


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


def run_nightly(db_path, state_dir, date_str, limit=None, pdf_filler=None):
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
            corrector=_default_corrector(db_path),
            pdf_filler=pdf_filler,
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
    parser.add_argument("--emit-gaps", metavar="PATH",
                        help="write the fetch-pdfs runner worklist of PDF-less items and exit (read-only)")
    parser.add_argument("--fetch-results", metavar="PATH",
                        help="attach PDFs from a completed runner results.json")
    args = parser.parse_args(argv)

    if args.emit_gaps:
        work = emit_gaps(args.db, args.state_dir, args.emit_gaps, limit=args.limit)
        print(f"daily-review {args.date}: {len(work)} PDF-less item(s) → {args.emit_gaps}")
        return 0

    pdf_filler = None
    if args.fetch_results:
        pdf_filler = _make_pdf_filler(args.db, args.state_dir, args.fetch_results, args.date)

    summary = run_nightly(args.db, args.state_dir, args.date, limit=args.limit, pdf_filler=pdf_filler)
    print(f"daily-review {args.date}: processed {summary['processed']} item(s), "
          f"{summary.get('pdf_attached', 0)} PDF(s) attached")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
