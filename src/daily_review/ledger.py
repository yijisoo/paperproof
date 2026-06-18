"""The review ledger: the authoritative record of which Zotero items
daily-review has processed.

Maps `itemKey -> {reviewed_date, dateModified_snapshot}`. The snapshot is the
item's `dateModified` captured *after* the routine's own write, so a later
user edit (which bumps dateModified) is detectable and triggers re-review.
Lives at ~/.paperproof/daily-review/review-ledger.json (kept under
~/.paperproof/ for now; see TODOS.md for the planned rename).
"""
import json
from pathlib import Path

DEFAULT_LEDGER_PATH = Path.home() / ".paperproof" / "daily-review" / "review-ledger.json"


def load_ledger(path=DEFAULT_LEDGER_PATH):
    """Return the ledger dict, or {} if the file does not exist yet."""
    path = Path(path)
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def save_ledger(ledger, path=DEFAULT_LEDGER_PATH):
    """Write the ledger as JSON, creating the parent directory if missing."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ledger, indent=2, sort_keys=True))


def mark_reviewed(ledger, item_key, date_modified_snapshot, reviewed_date):
    """Upsert a reviewed entry into the (in-memory) ledger dict and return it."""
    ledger[item_key] = {
        "reviewed_date": reviewed_date,
        "dateModified_snapshot": date_modified_snapshot,
    }
    return ledger
