"""CrossRef resolution + match-confidence helpers (CITE stage 2d).

Extracted verbatim from research-draft/SKILL.md. Network calls go through the
CrossRef polite pool via the mailto User-Agent (kept as-is). The pure matcher
functions (jaccard / author_matches / year_matches) encode the title-search
acceptance policy: accept a title-search hit only if first-author surname
matches, year is within ±1, and title Jaccard ≥ 0.65 (the threshold lives with
the caller, as in SKILL.md).
"""
import json
import re
import urllib.parse
import urllib.request

UA = "research-draft/1.0 (mailto:yijisoo@gmail.com)"

STOPWORDS = {
    "a", "an", "the", "of", "in", "and", "or", "for", "to", "on", "with", "by",
    "from", "is", "are", "was", "were", "this", "that", "be", "as", "at",
}


def crossref_by_doi(doi, *, timeout=10, opener=urllib.request.urlopen):
    req = urllib.request.Request(f"https://api.crossref.org/works/{doi}")
    req.add_header("User-Agent", UA)
    return json.loads(opener(req, timeout=timeout).read())["message"]


def crossref_by_title(title_words, *, timeout=10, opener=urllib.request.urlopen):
    q = urllib.parse.quote(title_words)
    req = urllib.request.Request(f"https://api.crossref.org/works?query={q}&rows=3")
    req.add_header("User-Agent", UA)
    results = json.loads(opener(req, timeout=timeout).read())
    return results["message"]["items"]


def jaccard(a, b):
    """Token Jaccard similarity — lowercase, stopwords removed, punctuation stripped."""
    def tokens(s):
        return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOPWORDS}
    sa, sb = tokens(a), tokens(b)
    return len(sa & sb) / len(sa | sb) if (sa | sb) else 0.0


def author_matches(slug, crossref_authors):
    # slug format: author-year-keyword; first token is last name
    slug_author = slug.split("-")[0].lower()
    for a in crossref_authors:
        if slug_author in a.get("family", "").lower():
            return True
    return False


def year_matches(slug, crossref_year):
    try:
        slug_year = int(slug.split("-")[1])
        return abs(slug_year - crossref_year) <= 1
    except (IndexError, ValueError):
        return True  # no year in slug — don't filter
