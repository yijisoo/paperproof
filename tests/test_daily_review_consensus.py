"""Tests for the 3-source metadata consensus engine (issue #4).

Pure logic, no network: given normalized metadata from Zotero, CrossRef, and
OpenAlex, decide which fields to auto-apply (Tier A) and which to queue for
human approval. Tier A = DOI-matched AND CrossRef and OpenAlex agree with each
other AND both disagree with Zotero. Authors are never auto-applied. Items with
neither a DOI nor a PDF are never touched.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from daily_review import consensus  # noqa: E402


def meta(doi=None, title=None, year=None, venue=None, authors=None,
         volume=None, issue=None, pages=None):
    return {"doi": doi, "title": title, "year": year, "venue": venue,
            "authors": authors or [], "volume": volume, "issue": issue, "pages": pages}


def test_tier_a_auto_applies_when_doi_and_both_sources_agree_against_zotero():
    zot = meta(doi="10.1/x", title="the nature of procrastnation")
    cr = meta(title="The Nature of Procrastination")
    oa = meta(title="The Nature of Procrastination")
    auto, queue = consensus.build_corrections(zot, cr, oa, has_pdf=False)
    assert auto["title"] == "The Nature of Procrastination"
    assert queue == []


def test_single_source_disagreement_is_queued_not_auto_applied():
    zot = meta(doi="10.1/x", title="Real Title")
    cr = meta(title="Different Title")   # CrossRef differs
    oa = meta(title="Real Title")        # OpenAlex agrees with Zotero
    auto, queue = consensus.build_corrections(zot, cr, oa, has_pdf=False)
    assert "title" not in auto
    assert any(q["field"] == "title" and q["proposed"] == "Different Title" for q in queue)


def test_author_corrections_are_never_auto_applied_only_queued():
    zot = meta(doi="10.1/x", authors=[("steele", "p")])
    cr = meta(authors=[("Steel", "Piers")])
    oa = meta(authors=[("Steel", "Piers")])
    auto, queue = consensus.build_corrections(zot, cr, oa, has_pdf=False)
    assert "authors" not in auto
    assert any(q["field"] == "authors" for q in queue)


def test_no_doi_with_pdf_queues_instead_of_auto_applying():
    zot = meta(doi=None, title="old title")  # no DOI
    cr = meta(title="New Title")
    oa = meta(title="New Title")             # consensus, but no DOI
    auto, queue = consensus.build_corrections(zot, cr, oa, has_pdf=True)
    assert auto == {}
    assert any(q["field"] == "title" and q["proposed"] == "New Title" for q in queue)


def test_no_doi_and_no_pdf_is_never_touched():
    zot = meta(doi=None, title="old title")
    cr = meta(title="New Title")
    oa = meta(title="New Title")
    auto, queue = consensus.build_corrections(zot, cr, oa, has_pdf=False)
    assert auto == {} and queue == []


def test_full_agreement_produces_no_changes():
    zot = meta(doi="10.1/x", title="Same Title", year="2007")
    cr = meta(title="Same Title", year="2007")
    oa = meta(title="Same Title", year="2007")
    auto, queue = consensus.build_corrections(zot, cr, oa, has_pdf=False)
    assert auto == {} and queue == []


def test_mixed_fields_split_between_auto_and_queue():
    zot = meta(doi="10.1/x", title="wrong title", year="2006", venue="Jrnl")
    cr = meta(title="Right Title", year="2007", venue="Journal of X")
    oa = meta(title="Right Title", year="2007", venue="Different Venue")
    auto, queue = consensus.build_corrections(zot, cr, oa, has_pdf=False)
    # title & year: cr==oa != zot with DOI → auto
    assert auto["title"] == "Right Title" and auto["year"] == "2007"
    # venue: cr != oa → queued, not auto
    assert "venue" not in auto
    assert any(q["field"] == "venue" for q in queue)


def test_queue_entries_carry_current_proposed_and_confidence():
    zot = meta(doi="10.1/x", venue="Old")
    cr = meta(venue="New A")
    oa = meta(venue="Old")  # agrees with zot → only cr differs → single-source queue
    _, queue = consensus.build_corrections(zot, cr, oa, has_pdf=False)
    q = next(q for q in queue if q["field"] == "venue")
    assert q["current"] == "Old" and q["proposed"] == "New A"
    assert "confidence" in q and "source" in q
