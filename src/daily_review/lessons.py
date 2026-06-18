"""The lessons file: daily-review reads it at the start of every run and
appends to it whenever something fails or surprises the routine. This is the
concrete "self-adjust over time" mechanism — not magic, just a growing log the
next run consults.
"""
from pathlib import Path


def read_lessons(path):
    """Return the lessons text, or "" if the file does not exist yet."""
    path = Path(path)
    return path.read_text() if path.exists() else ""


def ensure_seeded(path, seed_text):
    """Create the lessons file from `seed_text` if it does not exist; never clobber."""
    path = Path(path)
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(seed_text if seed_text.endswith("\n") else seed_text + "\n")


def append_lesson(path, text, date_str):
    """Append a dated lesson entry, creating the file/dir if needed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(f"\n- [{date_str}] {text}\n")
