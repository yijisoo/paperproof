"""The corrector: per-item metadata verification + Tier-A application (issue #4).

`make_corrector(crossref_fetch, openalex_fetch)` returns a callable suitable for
`run.run_pass(corrector=...)`. For each item it reads current Zotero metadata,
fetches CrossRef + OpenAlex by DOI, runs consensus, and applies the Tier-A
auto-edits inside the caller's transaction. Returns (applied, queued).

Robustness: items without a DOI are skipped (no reliable lookup — title-search
matching is a deferred follow-up). A per-item fetch failure is recorded on
`corrector.errors` and the item is skipped (still tagged by run_pass) rather
than aborting the whole nightly batch.
"""
from . import consensus, corrections, metadata


def make_corrector(crossref_fetch, openalex_fetch):
    errors = []

    def corrector(conn, item_key):
        meta = metadata.read_item_metadata(conn, item_key)
        doi = meta.get("doi")
        if not doi:
            return [], []
        try:
            cr = crossref_fetch(doi)
            oa = openalex_fetch(doi)
        except Exception as e:  # noqa: BLE001 — one bad lookup must not kill the batch
            errors.append((item_key, f"metadata fetch failed: {e}"))
            return [], []
        auto, queued = consensus.build_corrections(
            meta, cr, oa, has_pdf=metadata.has_pdf(conn, item_key)
        )
        applied = corrections.apply_auto_edits(conn, meta["item_id"], meta["item_type"], auto)
        return applied, queued

    corrector.errors = errors
    return corrector
