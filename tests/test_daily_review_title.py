"""Tests for PDF-authoritative title handling.

Two layers:
  - consensus._title_edit: casing/punctuation-only diffs auto-apply the PDF's
    verbatim title; word-level diffs queue; all-caps PDF never downgrades a
    mixed-case title; works regardless of DOI.
  - pdf_title.title_from_bbox: font-size-aware extraction from pdftotext -bbox,
    joining wrapped lines, fixing ligatures, and returning None when not confident.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from daily_review import consensus, pdf_title  # noqa: E402


def meta(doi=None, title=None):
    return {"doi": doi, "title": title, "year": None, "venue": None,
            "authors": [], "volume": None, "issue": None, "pages": None}


# ── consensus title rule ────────────────────────────────────────────────────────

def test_casing_only_difference_auto_applies_pdf_verbatim():
    zot = meta(doi="10.1/x", title="the meaning in life questionnaire")
    auto, queue = consensus.build_corrections(
        zot, {}, {}, has_pdf=True, pdf_title="The Meaning in Life Questionnaire")
    assert auto["title"] == "The Meaning in Life Questionnaire"
    assert not any(q["field"] == "title" for q in queue)


def test_word_level_difference_is_queued_not_auto_applied():
    # the ofnoogenic regression: a real word change must NOT auto-apply
    zot = meta(doi="10.1/x", title="...Concept of Noogenic Neurosis")
    auto, queue = consensus.build_corrections(
        zot, {}, {}, has_pdf=True, pdf_title="...Concept ofnoogenic Neurosis")
    assert "title" not in auto
    q = next(q for q in queue if q["field"] == "title")
    assert q["proposed"] == "...Concept ofnoogenic Neurosis"
    assert q["source"] == "pdf"


def test_identical_title_produces_no_change():
    zot = meta(doi="10.1/x", title="Exact Same Title")
    auto, queue = consensus.build_corrections(
        zot, {}, {}, has_pdf=True, pdf_title="Exact Same Title")
    assert auto == {} and not any(q["field"] == "title" for q in queue)


def test_no_pdf_title_leaves_title_untouched():
    zot = meta(doi="10.1/x", title="whatever the title is")
    auto, queue = consensus.build_corrections(zot, {}, {}, has_pdf=True, pdf_title=None)
    assert "title" not in auto and not any(q["field"] == "title" for q in queue)


def test_allcaps_pdf_does_not_downgrade_mixed_case_title():
    zot = meta(doi="10.1/x", title="The Role of Shared Mental Models")
    auto, queue = consensus.build_corrections(
        zot, {}, {}, has_pdf=True, pdf_title="THE ROLE OF SHARED MENTAL MODELS")
    assert "title" not in auto
    q = next(q for q in queue if q["field"] == "title")
    assert q["confidence"] == "pdf_allcaps"


def test_pdf_title_applies_without_doi():
    zot = meta(doi=None, title="a casing variant title")
    auto, _ = consensus.build_corrections(
        zot, {}, {}, has_pdf=True, pdf_title="A Casing Variant Title")
    assert auto["title"] == "A Casing Variant Title"


# ── bbox font-size extraction ───────────────────────────────────────────────────

def _word(text, ymin, ymax, xmin=10.0):
    xmax = xmin + 30.0
    return (f'<word xMin="{xmin:.1f}" yMin="{ymin:.1f}" '
            f'xMax="{xmax:.1f}" yMax="{ymax:.1f}">{text}</word>')


def _page(*words):
    return "<doc><page>" + "".join(words) + "</page></doc>"


def test_extracts_largest_font_block_skipping_banner_and_joining_lines():
    xml = _page(
        # small-font journal banner (h=8)
        _word("JOURNAL", 2, 10, 10), _word("NAME", 2, 10, 45),
        # body text — most words at h=8 (the body font)
        _word("abstract", 80, 88, 10), _word("body", 80, 88, 45),
        _word("more", 90, 98, 10), _word("text", 90, 98, 45), _word("here", 90, 98, 80),
        # title in large font (h=20), wrapped across two lines
        _word("Implicit", 20, 40, 10), _word("Learning", 20, 40, 45),
        _word("in", 50, 70, 10), _word("Practice", 50, 70, 45),
    )
    assert pdf_title.title_from_bbox(xml) == "Implicit Learning in Practice"


def test_fixes_ligatures():
    xml = _page(
        _word("body", 80, 88, 10), _word("alpha", 80, 88, 45),
        _word("Eﬀective", 20, 40, 10), _word("Tutoring", 20, 40, 45),  # ﬀ ligature
    )
    assert pdf_title.title_from_bbox(xml) == "Effective Tutoring"


def test_returns_none_when_no_dominant_font():
    xml = _page(_word("all", 10, 18, 10), _word("same", 10, 18, 45),
                _word("size", 10, 18, 80))
    assert pdf_title.title_from_bbox(xml) is None


def test_returns_none_on_empty():
    assert pdf_title.title_from_bbox("") is None
    assert pdf_title.title_from_bbox(_page()) is None
