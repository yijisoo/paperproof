"""Orchestrate one skeleton daily-review pass (issue #3).

For each worklist item: tag it `metadata-reviewed` and capture its post-write
dateModified. All tag writes happen in ONE all-or-nothing transaction — if any
item fails, the whole batch rolls back and the ledger is left untouched, so the
next night re-processes it cleanly (resumable across nights, atomic within a
night). The ledger + report are written only AFTER a successful commit.

This core assumes Zotero is already closed and a backup taken by the surrounding
shell wrapper (documented in SKILL.md); it owns the transaction on `conn`.
"""
from . import corrections as corrections_mod
from . import ledger as ledger_mod
from . import lessons, report, tagging, worklist

# Seeded into lessons.md on first run — the binding rules every run must honor.
LESSONS_SEED = (
    "# daily-review lessons\n\n"
    "Binding rules (from CLAUDE.md): stored copies only (never linkMode=2, "
    "never the Zotero cloud MCP); DB writes need Zotero closed + VACUUM INTO "
    "backup + dry-run; deletions go through the Zotero UI, never SQLite.\n"
)


def run_pass(conn, ledger, ledger_path, reports_dir, lessons_path, date_str,
             limit=None, tag_name=tagging.MARK_TAG, corrector=None, pending_path=None,
             pdf_filler=None):
    """Run one pass over the worklist. Returns a summary dict.

    If `corrector` is given, it is called as corrector(conn, item_key) for each
    item *inside the transaction* and returns (auto_edits_applied, queued):
      - auto_edits_applied: [(field, old, new), ...] already written to `conn`
      - queued: [{field, current, proposed, source, confidence}, ...] for review
    Queued corrections are written to `pending_path` after a successful commit.
    """
    lessons.ensure_seeded(lessons_path, LESSONS_SEED)
    lessons.read_lessons(lessons_path)  # consulted at start of every run

    items = worklist.build_worklist(conn, ledger, limit=limit)

    snapshots, processed, edits, queued_by_item, pdf_outcomes = {}, [], [], {}, []
    try:
        for w in items:
            if corrector is not None:
                applied, queued = corrector(conn, w.key)
                edits += [(w.key, f, old, new) for (f, old, new) in applied]
                if queued:
                    queued_by_item[w.key] = queued
            if pdf_filler is not None:
                pdf_outcomes.append((w.key, pdf_filler(conn, w.key)["outcome"]))
            snapshots[w.key] = tagging.add_tag(conn, w.key, tag_name)
            processed.append((w.key, w.title, "marked"))
        conn.commit()
    except Exception as e:  # noqa: BLE001 — record then re-raise; nothing half-written
        conn.rollback()
        lessons.append_lesson(lessons_path, f"run aborted, batch rolled back: {e}", date_str)
        raise

    for key, snap in snapshots.items():
        ledger_mod.mark_reviewed(ledger, key, snap, reviewed_date=date_str)
    ledger_mod.save_ledger(ledger, ledger_path)
    if pending_path is not None:
        for key, queued in queued_by_item.items():
            corrections_mod.append_to_queue(pending_path, date_str, key, queued)
    errors = list(getattr(corrector, "errors", []))
    report.write_report(reports_dir, date_str, processed, errors=errors, edits=edits,
                        pdf_outcomes=pdf_outcomes)

    return {"processed": len(processed), "auto_edits": len(edits),
            "queued": sum(len(q) for q in queued_by_item.values()), "errors": len(errors),
            "pdf_attached": sum(1 for _, o in pdf_outcomes if o == "attached")}
