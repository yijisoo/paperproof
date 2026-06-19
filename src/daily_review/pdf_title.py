"""Extract a paper's title from its PDF, font-size aware.

The PDF is the authority for an item's title (external DBs share typos and
truncations and impose their own casing — see the "ofnoogenic" regression where
CrossRef and OpenAlex carried the identical typo). The title is, on essentially
every academic paper, the largest-font text block on page 1. We recover it with
poppler's `pdftotext -bbox` (word bounding boxes; box height is a font-size
proxy) — dependency-free, since poppler is already required.

`title_from_bbox` is a pure parser (unit-testable with synthetic XML). It returns
None when extraction is NOT confident (scanned PDF, no dominant font block,
implausible length) so callers fall back to queueing rather than auto-applying a
mis-extracted title.
"""
import html
import re
import subprocess
from collections import defaultdict

# pdftotext sometimes emits typographic ligatures as single glyphs.
_LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "ft", "ﬆ": "st"}
_WORD_RE = re.compile(
    r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>'
)


def _fix_ligatures(s):
    for a, b in _LIGATURES.items():
        s = s.replace(a, b)
    return s


def title_from_bbox(xml, *, min_words=2, min_chars=6, max_chars=400):
    """Return the largest-font text line(s) on page 1, joined in reading order.

    None if not confident: no words, no multi-word font cluster, the largest
    cluster isn't strictly bigger than the body font, or the result is an
    implausible length / has no letters.
    """
    words = []
    for m in _WORD_RE.finditer(xml or ""):
        ymin, ymax, xmin, w = float(m[2]), float(m[4]), float(m[1]), html.unescape(m[5])
        words.append((round(ymax - ymin, 1), ymin, xmin, w))
    if not words:
        return None

    by_height = defaultdict(list)
    for h, y, x, w in words:
        by_height[h].append((y, x, w))

    # Titles span >= min_words at one font size; ignore lone large glyphs (drop caps).
    candidates = [h for h, ws in by_height.items() if len(ws) >= min_words]
    if not candidates:
        return None
    h = max(candidates)

    # Confidence: the title font must be strictly larger than the body font
    # (the height shared by the most words). Otherwise we can't tell title from body.
    body_h = max(by_height, key=lambda k: len(by_height[k]))
    if h <= body_h:
        return None

    # Collect the title cluster (within 0.6pt of h to absorb rounding), then read
    # top-to-bottom, left-to-right and join wrapped lines into one title.
    block = [
        (y, x, w)
        for hh, ws in by_height.items() if abs(hh - h) <= 0.6
        for (y, x, w) in ws
    ]
    block.sort(key=lambda t: (round(t[0]), t[1]))
    title = re.sub(r"\s+", " ", _fix_ligatures(" ".join(w for _, _, w in block))).strip()

    if not (min_chars <= len(title) <= max_chars):
        return None
    if not re.search(r"[^\W\d_]", title):  # must contain at least one letter
        return None
    return title


def _run_bbox(pdf_path):
    out = subprocess.run(
        ["pdftotext", "-bbox", "-f", "1", "-l", "1", str(pdf_path), "-"],
        capture_output=True, timeout=60,
    )
    return out.stdout.decode("utf-8", "ignore")


def extract_pdf_title(pdf_path, *, run_bbox=None):
    """Best-effort verbatim title from page 1; None on any failure."""
    run_bbox = run_bbox or _run_bbox
    try:
        return title_from_bbox(run_bbox(pdf_path))
    except Exception:  # noqa: BLE001 — extraction must never break the nightly batch
        return None
