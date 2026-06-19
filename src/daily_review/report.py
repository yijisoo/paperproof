"""Write the dated nightly report under ~/.paperproof/daily-review/reports/."""
from pathlib import Path


def write_report(reports_dir, date_str, processed, errors=None, edits=None, pdf_outcomes=None):
    """Write `<date_str>.md` summarising the run and return its path.

    `processed` is a list of (item_key, title, action); `errors` is a list of
    (item_key, message); `edits` is a list of (item_key, field, old, new)
    auto-applied corrections; `pdf_outcomes` is a list of (item_key, outcome).
    """
    errors = errors or []
    edits = edits or []
    pdf_outcomes = pdf_outcomes or []
    reports_dir = Path(reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / f"{date_str}.md"

    attached = sum(1 for _, o in pdf_outcomes if o == "attached")
    lines = [
        f"# daily-review report — {date_str}",
        "",
        f"- Processed: {len(processed)}",
        f"- Auto-applied corrections: {len(edits)}",
        f"- PDFs attached: {attached}",
        f"- Errors: {len(errors)}",
        "",
        "## Processed",
        "",
    ]
    for key, title, action in processed:
        lines.append(f"- `{key}` {action}: {title}")
    if edits:
        lines += ["", "## Auto-applied corrections", ""]
        for key, field, old, new in edits:
            lines.append(f'- `{key}` `{field}`: "{old}" → "{new}"')
    if pdf_outcomes:
        lines += ["", "## PDF gap-fill", ""]
        for key, outcome in pdf_outcomes:
            lines.append(f"- `{key}`: {outcome}")
    if errors:
        lines += ["", "## Errors", ""]
        for key, msg in errors:
            lines.append(f"- `{key}`: {msg}")

    path.write_text("\n".join(lines) + "\n")
    return path
