"""3-source metadata consensus (issue #4).

Decide, per field, whether a correction is safe to auto-apply or must be queued
for human approval. Inputs are normalized metadata dicts from Zotero, CrossRef,
and OpenAlex with keys: doi, title, year, venue, authors, volume, issue, pages
(authors is a list of (last, first) tuples).

Rules:
  - title: the PDF is the SOLE authority (external DBs share typos/truncations
    and impose their own casing). Casing/punctuation-only differences vs. Zotero
    auto-apply the PDF's verbatim form; word-level differences queue for human
    approval (extraction can misfire). No PDF title → title is left untouched.
    External CrossRef/OpenAlex never drive the title.
  - Tier A (auto-apply) for the other scalars (year, venue, volume, issue,
    pages): the item has a DOI AND CrossRef and OpenAlex agree with each other
    AND both disagree with Zotero.
  - Authors are never auto-applied (diacritics/initials/ordering are error-prone)
    — always queued when they differ.
  - Anything else that differs is queued, but only if the item has a DOI or a PDF
    (some ground truth). An item with neither a DOI nor a PDF is never touched.
"""
import re

# Scalar fields eligible for Tier-A auto-apply from external-DB consensus.
# `title` is deliberately excluded — it is PDF-authoritative (see _title_edit).
_SCALAR_FIELDS = ("year", "venue", "volume", "issue", "pages")


def _norm(value):
    """Loose comparison form: lowercase, dash-normalized, whitespace-collapsed."""
    if value is None:
        return ""
    s = str(value).replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


def _norm_authors(authors):
    return [(_norm(last), _norm(first)) for last, first in (authors or [])]


def _title_tokens(s):
    """Word tokens for title comparison: casefolded, punctuation/space-insensitive.
    "Concept of Noogenic" -> [concept, of, noogenic]; "concept ofnoogenic" differs."""
    return re.findall(r"[^\W_]+", (s or "").casefold(), flags=re.UNICODE)


def _is_allcaps(s):
    return bool(s) and s == s.upper() and s != s.lower()


def _title_edit(zot, pdf_title, auto, queue):
    """Apply the PDF-authoritative title rule (mutates auto/queue)."""
    if not pdf_title:
        return
    pt, z = pdf_title.strip(), (zot.get("title") or "").strip()
    if not pt or pt == z:
        return
    if _title_tokens(pt) == _title_tokens(z):
        # Same words, only casing/punctuation differs → take the PDF verbatim,
        # EXCEPT don't downgrade a mixed-case title to an all-caps PDF rendering.
        if _is_allcaps(pt) and not _is_allcaps(z):
            queue.append({"field": "title", "current": zot.get("title"),
                          "proposed": pt, "source": "pdf", "confidence": "pdf_allcaps"})
        else:
            auto["title"] = pt
    else:
        # Word-level difference → queue for human approval (extraction can err).
        queue.append({"field": "title", "current": zot.get("title"),
                      "proposed": pt, "source": "pdf", "confidence": "pdf_title"})


def build_corrections(zot, crossref, openalex, has_pdf, pdf_title=None):
    """Return (auto_edits, queued) for one item.

    auto_edits: {field: new_raw_value}
    queued:     [{field, current, proposed, source, confidence}, ...]
    """
    has_doi = bool(zot.get("doi"))
    auto, queue = {}, []

    # No ground truth at all → never touch this item.
    if not has_doi and not has_pdf:
        return auto, queue

    # Title is PDF-authoritative and independent of the DOI / external sources.
    _title_edit(zot, pdf_title, auto, queue)

    for field in _SCALAR_FIELDS:
        z, c, o = zot.get(field), crossref.get(field), openalex.get(field)
        if c is None and o is None:
            continue
        proposed = c if c is not None else o
        if _norm(proposed) == _norm(z):
            continue  # nothing to change for this field

        both_agree = c is not None and o is not None and _norm(c) == _norm(o)
        if has_doi and both_agree and _norm(c) != _norm(z):
            auto[field] = c  # Tier A
        else:
            source = "crossref+openalex" if both_agree else ("crossref" if c is not None and _norm(c) != _norm(z) else "openalex")
            confidence = "doi_match" if has_doi else "no_doi_title_match"
            queue.append({"field": field, "current": z, "proposed": proposed,
                          "source": source, "confidence": confidence})

    # Authors: never auto; queue if either source disagrees with Zotero.
    z_auth = _norm_authors(zot.get("authors"))
    c_auth, o_auth = _norm_authors(crossref.get("authors")), _norm_authors(openalex.get("authors"))
    proposed_auth = crossref.get("authors") if c_auth else openalex.get("authors")
    if proposed_auth and (c_auth or o_auth) and ((c_auth and c_auth != z_auth) or (o_auth and o_auth != z_auth)):
        both_agree = bool(c_auth) and bool(o_auth) and c_auth == o_auth
        queue.append({
            "field": "authors",
            "current": zot.get("authors"),
            "proposed": proposed_auth,
            "source": "crossref+openalex" if both_agree else ("crossref" if c_auth else "openalex"),
            "confidence": "doi_match" if has_doi else "no_doi_title_match",
        })

    return auto, queue
