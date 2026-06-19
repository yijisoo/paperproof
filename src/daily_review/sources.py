"""Fetch + normalize metadata from CrossRef and OpenAlex into the common shape
the consensus engine compares (issue #4).

Normalized shape: {title, year, venue, authors:[(last, first)], volume, issue,
pages}. Both fetchers accept an injectable `opener` (default urllib) so tests
run without network — same pattern as pipeline/crossref.py.
"""
import json
import urllib.request

from pipeline.crossref import UA, crossref_by_doi


def _split_name(display_name):
    parts = display_name.split()
    if len(parts) == 1:
        return (parts[0], "")
    return (parts[-1], " ".join(parts[:-1]))


def crossref_meta(doi, *, timeout=10, opener=urllib.request.urlopen):
    msg = crossref_by_doi(doi, timeout=timeout, opener=opener)
    title = (msg.get("title") or [None])[0]
    venue = (msg.get("container-title") or [None])[0]
    year = None
    parts = (msg.get("issued") or {}).get("date-parts") or []
    if parts and parts[0]:
        year = str(parts[0][0])
    authors = [(a.get("family", ""), a.get("given", "")) for a in msg.get("author", [])]
    return {
        "title": title, "year": year, "venue": venue, "authors": authors,
        "volume": msg.get("volume"), "issue": msg.get("issue"), "pages": msg.get("page"),
    }


def openalex_meta(doi, *, timeout=10, opener=urllib.request.urlopen):
    req = urllib.request.Request(f"https://api.openalex.org/works/doi:{doi}")
    req.add_header("User-Agent", UA)
    work = json.loads(opener(req, timeout=timeout).read())

    venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name")
    year = work.get("publication_year")
    biblio = work.get("biblio") or {}
    fp, lp = biblio.get("first_page"), biblio.get("last_page")
    pages = f"{fp}-{lp}" if fp and lp else (fp or None)
    authors = [
        _split_name(a["author"]["display_name"])
        for a in work.get("authorships", [])
        if a.get("author", {}).get("display_name")
    ]
    return {
        "title": work.get("display_name"),
        "year": str(year) if year is not None else None,
        "venue": venue, "authors": authors,
        "volume": biblio.get("volume"), "issue": biblio.get("issue"), "pages": pages,
    }
