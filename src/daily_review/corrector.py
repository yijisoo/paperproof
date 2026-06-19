"""The corrector: per-item metadata verification + Tier-A application (issue #4).

`make_corrector(crossref_fetch, openalex_fetch)` returns a callable suitable for
`run.run_pass(corrector=...)`. For each item it reads current Zotero metadata,
fetches CrossRef + OpenAlex by DOI, runs consensus, and applies the Tier-A
auto-edits inside the caller's transaction. Returns (applied, queued).

Robustness: external-DB lookups need a DOI, so items without one get no
venue/year/etc. correction — but the PDF-authoritative title still applies (a
DOI-less PDF-backed item can have its title fixed). A per-item fetch failure is
recorded on `corrector.errors` and the item is otherwise processed (still tagged
by run_pass, title still considered) rather than aborting the nightly batch.

`pdf_title_extractor`, if given, is called as extractor(conn, item_key) -> str|None
and supplies the verbatim PDF title to the consensus engine.
"""
from . import consensus, corrections, metadata


def make_corrector(crossref_fetch, openalex_fetch, *, pdf_title_extractor=None):
    errors = []

    def corrector(conn, item_key):
        meta = metadata.read_item_metadata(conn, item_key)

        pdf_title = None
        if pdf_title_extractor is not None:
            try:
                pdf_title = pdf_title_extractor(conn, item_key)
            except Exception:  # noqa: BLE001 — extraction must never kill the batch
                pdf_title = None

        cr = oa = {}
        doi = meta.get("doi")
        if doi:
            try:
                cr = crossref_fetch(doi)
                oa = openalex_fetch(doi)
            except Exception as e:  # noqa: BLE001 — one bad lookup must not kill the batch
                errors.append((item_key, f"metadata fetch failed: {e}"))
                cr = oa = {}

        auto, queued = consensus.build_corrections(
            meta, cr, oa, has_pdf=metadata.has_pdf(conn, item_key), pdf_title=pdf_title
        )
        applied = corrections.apply_auto_edits(conn, meta["item_id"], meta["item_type"], auto)
        return applied, queued

    corrector.errors = errors
    return corrector
