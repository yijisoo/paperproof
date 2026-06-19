"""3-source metadata consensus (issue #4).

Decide, per field, whether a correction is safe to auto-apply or must be queued
for human approval. Inputs are normalized metadata dicts from Zotero, CrossRef,
and OpenAlex with keys: doi, title, year, venue, authors, volume, issue, pages
(authors is a list of (last, first) tuples).

Rules:
  - Tier A (auto-apply): the item has a DOI AND CrossRef and OpenAlex agree with
    each other AND both disagree with Zotero. Scalar fields only.
  - Authors are never auto-applied (diacritics/initials/ordering are error-prone)
    — always queued when they differ.
  - Anything else that differs is queued, but only if the item has a DOI or a PDF
    (some ground truth). An item with neither a DOI nor a PDF is never touched.
"""
import re

# Scalar fields eligible for Tier-A auto-apply.
_SCALAR_FIELDS = ("title", "year", "venue", "volume", "issue", "pages")


def _norm(value):
    """Loose comparison form: lowercase, dash-normalized, whitespace-collapsed."""
    if value is None:
        return ""
    s = str(value).replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


def _norm_authors(authors):
    return [(_norm(last), _norm(first)) for last, first in (authors or [])]


def build_corrections(zot, crossref, openalex, has_pdf):
    """Return (auto_edits, queued) for one item.

    auto_edits: {field: new_raw_value}
    queued:     [{field, current, proposed, source, confidence}, ...]
    """
    has_doi = bool(zot.get("doi"))
    auto, queue = {}, []

    # No ground truth at all → never touch this item.
    if not has_doi and not has_pdf:
        return auto, queue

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
