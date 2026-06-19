"""CrossRef → Zotero item-type resolution.

Extracted from research-draft/SKILL.md Stage 2e (behavior-preserving) plus the
roadmap's fix: a multi-signal resolver that NEVER defaults to ``webpage`` (the
type that produced the broken SSRN/RAND entries via the Zotero-MCP add_by_url
path). Unknown/missing types fall back to ``journalArticle`` — by far the most
common reference type — never to ``webpage``.
"""

# CrossRef "type" → Zotero itemType. Mirrors SKILL.md 2e exactly.
CROSSREF_TO_ZOTERO_TYPE = {
    "journal-article": "journalArticle",
    "proceedings-article": "conferencePaper",
    "book-chapter": "bookSection",
    "posted-content": "preprint",
    "book": "book",
    "dissertation": "thesis",
    "report": "report",
    "report-component": "report",
    "dataset": "dataset",
    "monograph": "book",
    "reference-book": "book",
    "edited-book": "book",
    "standard": "report",
    "peer-review": "journalArticle",
}

# OpenAlex "type" → Zotero itemType (OpenAlex uses its own vocabulary). Used as a
# corroborating/secondary signal. Note: OpenAlex's `type` for SSRN/working papers
# is often "article"; prefer its `type_crossref` when present (handled by caller).
OPENALEX_TO_ZOTERO_TYPE = {
    "article": "journalArticle",
    "preprint": "preprint",
    "book": "book",
    "book-chapter": "bookSection",
    "dissertation": "thesis",
    "report": "report",
    "dataset": "dataset",
    "proceedings-article": "conferencePaper",
    "paratext": "journalArticle",
}

# Never resolve to these — they are the symptom the roadmap calls out.
_BANNED_FALLBACKS = {"webpage", "document"}

DEFAULT_ITEM_TYPE = "journalArticle"

ZOTERO_FIELD_IDS = {
    "journalArticle": {"title": 110, "publicationTitle": 12, "DOI": 26, "volume": 4, "issue": 5, "pages": 10, "date": 14},
    "conferencePaper": {"title": 110, "proceedingsTitle": 93, "DOI": 26, "place": 7, "date": 14},
    "bookSection": {"title": 110, "bookTitle": 86, "DOI": 26, "publisher": 8, "date": 14},
    "preprint": {"title": 110, "repository": 116, "DOI": 26, "date": 14},
    "book": {"title": 110, "publisher": 8, "place": 7, "date": 14, "ISBN": 11},
    "thesis": {"title": 110, "university": 184, "date": 14},
    "report": {"title": 110, "institution": 184, "date": 14},
    "dataset": {"title": 110, "DOI": 26, "date": 14},
}
DEFAULT_FIELD_IDS = {"title": 110, "DOI": 26, "date": 14}


def resolve_item_type(crossref_type=None, openalex_type=None, has_doi=True):
    """Resolve a Zotero itemType from available signals.

    Priority: CrossRef type (authoritative) → OpenAlex type (corroborating) →
    ``journalArticle`` default. Never returns ``webpage``/``document``.

    A ``posted-content`` item without a DOI is still a preprint; a recognized
    CrossRef type always wins over OpenAlex.
    """
    if crossref_type:
        mapped = CROSSREF_TO_ZOTERO_TYPE.get(crossref_type.strip().lower())
        if mapped and mapped not in _BANNED_FALLBACKS:
            return mapped

    if openalex_type:
        mapped = OPENALEX_TO_ZOTERO_TYPE.get(openalex_type.strip().lower())
        if mapped and mapped not in _BANNED_FALLBACKS:
            return mapped

    return DEFAULT_ITEM_TYPE


def field_ids_for(item_type):
    """Field-id map for an item type, falling back to the minimal default set."""
    return ZOTERO_FIELD_IDS.get(item_type, DEFAULT_FIELD_IDS)
