"""Tests for src/pipeline/reference.py and reconcile.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pipeline import reconcile as rc  # noqa: E402
from pipeline.reference import parse_references  # noqa: E402


DRAFT = """# Title

## Abstract
Some intro [@steel2007-procrastination].

## References
[@steel2007-procrastination]: Steel, P. (2007). The Nature of Procrastination.
  Psychological Bulletin, 133(1), 65-94. https://doi.org/10.1037/0033-2909.133.1.65
[@hutchins1995]: Hutchins, E. (1995). Cognition in the Wild. MIT Press.
"""


def test_parse_references_extracts_slug_text_doi():
    refs = parse_references(DRAFT)
    assert set(refs) == {"steel2007-procrastination", "hutchins1995"}
    assert refs["steel2007-procrastination"]["doi"] == "10.1037/0033-2909.133.1.65"
    assert "Nature of Procrastination" in refs["steel2007-procrastination"]["citation_text"]
    assert refs["hutchins1995"]["doi"] is None


def test_parse_references_no_section():
    assert parse_references("no references here") == {}


def test_extract_citation_contexts_resolves_slugs_and_keys():
    text = ("Para one cites [@steel2007] here.\n\n"
            "Para two cites [@ABCD2345] directly.\n\n"
            "Para three cites unverified [@ghost2099].")
    slug_to_key = {"steel2007": "WXYZ3456", "ghost2099": "UNVERIFIED_1"}
    citations_data = {
        "WXYZ3456": {"title": "Procrastination", "year": "2007"},
        "ABCD2345": {"title": "Direct Key Paper", "year": "2020"},
    }
    ctxs = rc.extract_citation_contexts(text, slug_to_key, citations_data)
    keys = sorted(c["zotero_key"] for c in ctxs)
    # steel slug resolved, ABCD direct key kept, ghost dropped (UNVERIFIED_)
    assert keys == ["ABCD2345", "WXYZ3456"]
    assert {c["zotero_key"]: c["title"] for c in ctxs}["WXYZ3456"] == "Procrastination"


def test_safe_parse_plain_and_fenced():
    assert rc.safe_parse('{"status": "accurate"}')["status"] == "accurate"
    fenced = '```json\n{"status": "overstated"}\n```'
    assert rc.safe_parse(fenced)["status"] == "overstated"


def test_safe_parse_garbage_returns_parse_error():
    out = rc.safe_parse("not json at all")
    assert out["status"] == "parse_error"
    assert out["evidence"] is None


def test_evidence_overlap_and_firewall():
    pdf_text = ("Procrastination is the voluntary delay of an intended course of "
                "action despite expecting to be worse off for the delay.")
    good = "voluntary delay of an intended course of action"
    bad = "quantum chromodynamics lattice gauge renormalization group flow"
    assert rc.evidence_overlap(good, pdf_text) >= 0.80
    assert rc.evidence_overlap(bad, pdf_text) < 0.80
    assert rc.evidence_overlap("", pdf_text) == 0.0
    # firewall via injected runner (no real pdftotext / file needed)
    assert rc.evidence_present_in_pdf(good, "x.pdf", runner=lambda p: pdf_text) is True
    assert rc.evidence_present_in_pdf(bad, "x.pdf", runner=lambda p: pdf_text) is False
    assert rc.evidence_present_in_pdf(None, "x.pdf", runner=lambda p: pdf_text) is False
