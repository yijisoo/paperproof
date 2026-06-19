"""RECONCILE stage helpers (research-draft 6a/6c), behavior-preserving.

- extract_citation_contexts: pull one context per cited key per paragraph.
- safe_parse: tolerant JSON parse of subagent output (strips ``` fences).
- evidence_overlap / evidence_present_in_pdf: the ≥0.80 word-overlap firewall
  that confirms a quoted evidence string actually appears in the PDF text.
"""
import json as _json
import re
import subprocess
import unicodedata

from .crossref import STOPWORDS

ANCHOR_RE = re.compile(r"@([A-Z0-9]{8}|[a-z][a-z0-9-]+)")
EVIDENCE_OVERLAP_THRESHOLD = 0.80


def extract_citation_contexts(text, slug_to_key, citations_data):
    """One context dict per resolved citation key per paragraph."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    contexts = []
    for para in paragraphs:
        keys_in_para = ANCHOR_RE.findall(para)
        resolved_keys = []
        for k in set(keys_in_para):
            if len(k) == 8 and k.isupper():
                resolved_keys.append(k)
            else:
                zk = slug_to_key.get(k)
                if zk and not zk.startswith("UNVERIFIED_"):
                    resolved_keys.append(zk)
        for key in resolved_keys:
            cd = citations_data[key]
            contexts.append({
                "zotero_key": key,
                "paragraph": para,
                "title": cd.get("title", ""),
                "authors": cd.get("authors", []),
                "year": cd.get("year", ""),
                "doi": cd.get("doi", ""),
                "pdf_path": cd.get("pdf_path"),
                "pdf_text_chars": cd.get("pdf_text_chars", 0),
                "scan_only": cd.get("scan_only", False),
            })
    return contexts


def safe_parse(raw):
    """Parse JSON from subagent output, stripping markdown fences if present."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw)
    try:
        return _json.loads(raw)
    except _json.JSONDecodeError:
        return {"zotero_key": "?", "status": "parse_error",
                "explanation": raw[:100], "evidence": None,
                "proposed_rewrite": None}


def _normalize(s):
    s = unicodedata.normalize("NFKD", s)
    s = s.encode("ascii", "ignore").decode("ascii")
    return set(re.findall(r"[a-z0-9]+", s.lower())) - STOPWORDS


def evidence_overlap(evidence, extracted_text):
    """Fraction of evidence content-words present in the extracted text [0,1]."""
    ev_words = _normalize(evidence or "")
    if not ev_words:
        return 0.0
    return len(ev_words & _normalize(extracted_text or "")) / len(ev_words)


def evidence_present_in_pdf(evidence, pdf_path, *, runner=None):
    """True iff the quoted evidence's word-overlap with the PDF text is ≥0.80.
    `runner` lets tests inject the pdftotext output."""
    if not evidence or not pdf_path:
        return False
    if runner is None:
        raw = subprocess.run(
            ["pdftotext", pdf_path, "-"], capture_output=True, text=True, errors="replace"
        ).stdout
    else:
        raw = runner(pdf_path)
    return evidence_overlap(evidence, raw) >= EVIDENCE_OVERLAP_THRESHOLD
