---
name: research-draft
version: 1.0.0
description: |
  End-to-end research pipeline: research question → verified white paper with
  PDF-backed Zotero citations and minimized hallucination.
  Eight stages: DRAFT → CITE → ATTACH → VERIFY → EXPERT-REVIEW-1 →
  RECONCILE → EXPERT-REVIEW-2 → REPORT.
  All Zotero writes deferred to a single SQLite batch (user closes Zotero once).
  Subagent-based claim verification against actual PDFs. Iterative expert review
  with structured checklists. One Zotero collection per white paper.
  Requires: Zotero installed, pdftotext (brew install poppler), /fetch-pdfs.
triggers:
  - research draft
  - write white paper
  - literature review
  - research pipeline
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
  - Agent
  - AskUserQuestion
  - WebSearch
  - WebFetch
---

# /research-draft

End-to-end research pipeline from a research question to a verified white paper
with Zotero-backed citations and minimized hallucination.

## Ground truth hierarchy

```
PDF full text > CrossRef metadata > Zotero import > LLM prior knowledge
```

## Citation anchor convention

During drafting, citations use **human-readable slugs**: `[@smith2007-procrastination]`
(format: `author-year-keyword`). Zotero item keys (8-char, e.g. `[@225R3WG4]`) are
used only at export time. A mapping file `slug-to-key.json` tracks the translation.
This keeps the white paper readable during editing.

## Stage overview

```
Stage 1  DRAFT           web search → white-paper.md with [@slug] citations
Stage 2  CITE            CrossRef → match-or-insert into Zotero (dedupe-aware), slug-to-key.json
Stage 3  ATTACH          /fetch-pdfs DOI-list mode → PDFs + _doi_downloads.json
Stage 4  VERIFY          correct Zotero metadata from PDFs and CrossRef
Stage 5  EXPERT-REVIEW-1 checklist-based domain-expert review (max 3 rounds)
Stage 6  RECONCILE       structured-extraction subagents verify each claim vs PDF
Stage 7  EXPERT-REVIEW-2 critical reviewers from Stage 5 re-check revised paper
Stage 8  REPORT          triage summary for human review
```

Each stage commits to git. Stage state is tracked via git tags for resume support.

---

## Prerequisites

```bash
# Check required tools
pdftotext -v 2>&1 | head -1  # needs poppler: brew install poppler
pgrep -x "zotero" > /dev/null 2>&1 && echo "Zotero running" || echo "Zotero closed"
curl -s http://localhost:23119/api/users/8879/items?limit=1 \
  -H "Zotero-API-Version: 3" -o /dev/null && echo "Zotero API ok" || echo "Zotero API down"
```

If Zotero is not running: ask the user to open it before proceeding (Stages 1–4
can run with Zotero open; only SQLite writes require it closed).

---

## Step 0: Setup

### 0a. Collect inputs

```
Research question: [user input]
Git repo path:     [user input, e.g. ~/research]
```

Derive paths:
```python
import re, os
topic_raw  = "<user's topic string>"
repo_root  = os.path.expanduser("<user's repo path>")
topic_slug = re.sub(r'[^a-z0-9]+', '-', topic_raw.lower()).strip('-')
topic_dir  = os.path.join(repo_root, topic_slug)
paper_path = os.path.join(topic_dir, "white-paper.md")
cites_path = os.path.join(topic_dir, "citations.json")
s2k_path   = os.path.join(topic_dir, "slug-to-key.json")  # slug → Zotero key
os.makedirs(topic_dir, exist_ok=True)
```

### 0b. Verify git repo and check resume state

```bash
cd "$REPO_ROOT" && git status
```

If not a git repo: `git init && git commit --allow-empty -m "init"`.

**Resume detection** — check for stage sentinel tags:

```bash
for stage in draft cite attach verify expert-review-1 reconcile expert-review-2; do
  git tag "stage-$stage-complete" 2>/dev/null && echo "DONE: $stage" || echo "PENDING: $stage"
done
```

If invoked with `--resume`, skip all stages tagged `DONE` and start from the
first `PENDING` stage. Print: `Resuming from stage [N]: [name]`.

### 0c. Emit progress pings

At every stage transition, print:
```
[HH:MM] Stage N/8: STAGE-NAME starting — [brief description] ...
```
Also write the current stage to `topic_dir/.pipeline-status` so the user can
`tail -f` it in a separate terminal.

---

## Stage 1: DRAFT

**Goal:** produce `white-paper.md` with human-readable `[@slug]` citations.

### 1a. Multi-source literature search

Run **two parallel searches** to reduce sampling bias:

```
Search 1 (broad):   WebSearch("<topic> literature review meta-analysis")
Search 2 (targeted): WebSearch("<topic> empirical study randomized controlled trial")
```

For each search, capture: title, authors, year, DOI or URL, venue, and a
1-sentence summary of the finding. Aim for 15–25 distinct sources. Prefer:
- Landmark papers (high-citation reviews, meta-analyses)
- Conference proceedings (ACM, IEEE, NeurIPS, CHI) — check arXiv for preprints
- Both classic (foundational) and recent (within 5 years)

Explicitly note any gaps: "No non-English sources found" or "Conference coverage
limited to ACM DL/IEEE."

### 1b. Draft the white paper

Write `white-paper.md` in this format:

```markdown
---
title: "Comprehensive Literature on [Topic]"
date: YYYY-MM-DD
research-question: "[user's question]"
---

# [Title]

## Abstract
[2–3 sentence overview]

## [Section title]

Body text with inline citations [@author-year-keyword]. Each citation must
have a corresponding entry in the References section.
Clustered citations: [@steel-2007-procrastination; @ryan-2000-sdt].

## References

[@steel-2007-procrastination]: Steel, P. (2007). The nature of procrastination:
A meta-analytic and theoretical review. *Psychological Bulletin, 133*(1), 65–94.
DOI: 10.1037/0033-2909.133.1.65

[@ryan-2000-sdt]: Ryan, R. M., & Deci, E. L. (2000). Self-determination theory
and the facilitation of intrinsic motivation. *American Psychologist, 55*(1),
68–78. DOI: 10.1037/0003-066X.55.1.68
```

Slug format: `author-year-keyword` (first author last name, year, 1–2 topic words,
all lowercase, hyphens). Never invent page numbers or DOIs; write `DOI: unknown`
when not found.

**Slug uniqueness:** if two sources share the same author and year, append `-a`,
`-b`, `-c` suffixes: `[@steel-2007-a]`, `[@steel-2007-b]`. Apply the suffix at
drafting time; do not rely on post-hoc deduplication. Track assigned slugs in a
local set while writing the References section.

### 1c. Commit

```bash
git add white-paper.md
git commit -m "draft($TOPIC_SLUG): initial white paper with [@slug] citations"
git tag "stage-draft-complete"
```

---

## Stage 2: CITE

**Goal:** resolve each `[@slug]` to a real Zotero item; create the collection;
write `slug-to-key.json` and `citations.json`.

### 2a. Close Zotero + backup

```bash
pgrep -x "zotero" && echo "OPEN — ask user to close Zotero now" || echo "CLOSED — proceeding"
```

If open: prompt the user to close Zotero. Do not proceed until closed.

```python
import shutil
DB = "/Users/yij/Zotero/zotero.sqlite"
shutil.copy2(DB, DB + f".pre_{TOPIC_SLUG}_bak")
print("✓ Database backed up")
```

### 2b. Get-or-create the Zotero collection

**Critical**: the target collection may already exist with items in it. Do not
blindly create. Look up by name first; only create if absent. Stage 2g uses
the items already in the collection to dedupe against.

The match/insert/dedupe logic lives in the tested `pipeline` package (shipped at
`$PAPERPROOF/src/pipeline`, the same `$PAPERPROOF` root `/fetch-pdfs` uses).
Establish the import path once at the top of CITE:

```python
import sqlite3, sys, os
PAPERPROOF = os.environ.get("PAPERPROOF", os.path.expanduser("~/devel/paperproof"))
sys.path.insert(0, os.path.join(PAPERPROOF, "src"))  # tested pipeline modules
from pipeline.zotero_db import (
    get_or_create_collection, index_collection, match_or_insert,
    apply_title_case_to_inserted, clean_given,
)

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()

# get_or_create_collection mints a key with Zotero's real alphabet (no 0/1/O).
collection_id, col_key, created = get_or_create_collection(c, TOPIC_RAW)
print(f"Collection {'CREATED' if created else 'EXISTS'}: "
      f"name={TOPIC_RAW!r} id={collection_id} key={col_key}")
conn.commit()
```

### 2b'. Index existing items in the collection (dedupe scaffolding)

Build two lookup indices over items **already in this collection** so Stage 2g
can decide between *match-and-merge* and *insert-new* per reference.

`index_collection` (in `pipeline.zotero_db`) returns `(by_doi, by_tay, items)`:
`by_doi` keyed by lowercased DOI; `by_tay` keyed by
`(normalized_title, first_author_last_lower, year_prefix)`.

```python
existing_by_doi, existing_by_tay, existing_items = index_collection(c, collection_id)
print(f"Collection has {len(existing_items)} existing items "
      f"({len(existing_by_doi)} indexed by DOI, {len(existing_by_tay)} by title+author+year)")
```

### 2c. Parse the reference list

```python
import json
from pipeline.reference import parse_references

with open(paper_path) as f:
    text = f.read()                 # kept: RECONCILE (6a) re-reads `text`

REFS = parse_references(text)       # {slug: {'citation_text', 'doi'}}
print(f"Parsed {len(REFS)} references")
```

**Deduplication:** if two slugs resolve to the same DOI, keep only the first
and map both slugs to the same Zotero key.

```python
seen_dois = {}  # doi → first slug
```

### 2d. Resolve each reference via CrossRef

Use `mailto=yijisoo@gmail.com` in User-Agent to access CrossRef polite pool:

```python
from pipeline.crossref import (
    crossref_by_doi, crossref_by_title, jaccard, author_matches, year_matches,
)
# crossref_by_doi(doi) -> message dict; crossref_by_title(words) -> items list.
# Both use the CrossRef polite pool (mailto User-Agent).
```

**Confidence threshold for title-search fallback:** accept a result only if:
- First author last name matches (case-insensitive, within the slug or citation text)
- Year matches (±1 year)
- Title Jaccard similarity ≥ 0.65 (token overlap)

`jaccard`, `author_matches`, and `year_matches` are imported from
`pipeline.crossref` (above): token Jaccard with stopwords removed; first-author
surname containment; year within ±1 (no year in slug → don't filter).

### 2e. Map CrossRef item type to Zotero item type

```python
from pipeline.itemtype import (
    resolve_item_type, CROSSREF_TO_ZOTERO_TYPE, ZOTERO_FIELD_IDS, DEFAULT_FIELD_IDS,
)
# Use resolve_item_type(crossref_type, openalex_type=None) to pick the Zotero
# itemType. It NEVER returns 'webpage' — unknown/missing types fall back to
# journalArticle (this is what fixed the SSRN/RAND "webpage" bug).
```

### 2f. Match-or-insert items in Zotero SQLite

**Critical**: for each resolved reference, first check whether a matching
item already exists in the collection (from Stage 2b'). If yes, **merge any
net-new metadata into the existing item** and reuse its key — do not insert
a duplicate. If no match, insert.

Matching policy (in order):
1. DOI exact match (case-insensitive) → match.
2. (normalized title, first-author last name, year-prefix) match → match.
3. Otherwise → no match; insert new.

Merge policy: only overwrite a field on the existing item if the existing
field is empty AND ours has a value. Never overwrite user-curated metadata.

All match / merge / insert logic lives in `pipeline.zotero_db.match_or_insert`
(imported above). It applies the policy: DOI exact → match; else
(normalized title, first-author last, year-prefix) → match; else insert. Merges
only fill empty fields (never overwrite user-curated metadata); inserts mint a
valid-alphabet key and store year+journal (the alias fix), so title+author+year
dedup works on the next run.

```python
SLUG_TO_KEY, match_log = match_or_insert(
    c, citations_data, collection_id, existing_by_doi, existing_by_tay
)
for slug, status, key, changes in match_log:
    if status.startswith('matched'):
        merged = f" (+ merged: {', '.join(changes)})" if changes else ""
        print(f"  [{status}] {slug} -> {key}{merged}")
    else:
        print(f"  [insert]      {slug} -> {key}")
```

`clean_given` (also in `pipeline.zotero_db`, imported above) strips a leading
credential from a CrossRef `given` name (e.g. `"Prof. Jennifer N." -> "Jennifer N."`)
when building author records.

### 2f'. Normalize newly-inserted titles to Title Case

CrossRef returns mixed casing (some sentence case, some title case). Apply
Chicago-style Title Case to titles of items we just inserted (not to
pre-existing items — those are user-curated). Lowercase set is articles +
conjunctions + all common prepositions; preserve all-caps acronyms (≥ 2
letters), preserve internal-cap words (ChatGPT, McAdams, LLMs), preserve
possessives.

`apply_title_case_to_inserted` (in `pipeline.zotero_db`, imported above) applies
Chicago title-case to the titles of items we just INSERTED only (never matched /
user-curated items), preserving acronyms, internal caps, ordinals, and
possessives. Returns the list of `(key, new_title)` it changed.

```python
fixed = apply_title_case_to_inserted(c, match_log)
print(f"Title-cased {len(fixed)} newly-inserted titles")
```

### 2g. Write slug-to-key.json and citations.json atomically

```python
import os, json

def atomic_write(path, data):
    tmp = path + ".tmp"
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)  # atomic on POSIX

atomic_write(s2k_path, SLUG_TO_KEY)   # {slug: zotero_key or "UNVERIFIED_slug"}
atomic_write(cites_path, citations_data)
```

`citations_data` structure per item:
```json
{
  "ZOTERO_KEY": {
    "slug": "steel-2007-procrastination",
    "title": "...",
    "authors": [{"first": "Piers", "last": "Steel"}],
    "year": "2007",
    "journal": "Psychological Bulletin",
    "volume": "133",
    "issue": "1",
    "pages": "65-94",
    "doi": "10.1037/0033-2909.133.1.65",
    "item_type": "journalArticle",
    "pdf_path": null,
    "pdf_text_chars": null,
    "scan_only": false,
    "confidence": "doi_match"  // or "title_match" or "unverified"
  }
}
```

`confidence` values: `doi_match` (DOI resolved directly), `title_match` (title
search + threshold passed), `unverified` (not found in CrossRef).

### 2h. Commit

```bash
git add white-paper.md citations.json slug-to-key.json
git commit -m "cite($TOPIC_SLUG): CrossRef resolved, Zotero collection=$COL_KEY"
git tag "stage-cite-complete"
```

---

## Stage 3: ATTACH

**Goal:** download PDFs and write `_doi_downloads.json` via `/fetch-pdfs`
DOI-list mode.

Build the work list from `citations.json`:
```python
DOI_LIST = [
    {
        'doi':    data['doi'],
        'author': data['authors'][0]['last'] if data['authors'] else '?',
        'year':   data['year'],
        'title':  data['title'],
    }
    for zk, data in citations_data.items()
    if data['doi'] and data['confidence'] != 'unverified'
]
DEST_SLUG = TOPIC_SLUG
```

Invoke `/fetch-pdfs` in DOI-list mode, passing `DOI_LIST` and `DEST_SLUG`.

After completion, update `citations.json` with PDF paths and scan flags from
`_doi_downloads.json`:

```python
downloads = json.loads(open(f"{DEST_DIR}/_doi_downloads.json").read())
doi_to_record = {r['doi']: r for r in downloads}

for zk, data in citations_data.items():
    rec = doi_to_record.get(data.get('doi', ''))
    if rec and rec['status'] == 'ok':
        data['pdf_path']       = rec['pdf']
        data['pdf_text_chars'] = rec.get('pdf_text_chars', 0)
        data['scan_only']      = rec.get('scan_only', False)

atomic_write(cites_path, citations_data)
```

### Commit

```bash
git add citations.json
git commit -m "attach($TOPIC_SLUG): PDFs downloaded to $DEST_DIR"
git tag "stage-attach-complete"
```

---

## Stage 4: VERIFY

**Goal:** correct Zotero metadata using PDF text and CrossRef.

For each item in `citations.json` that has a PDF with `pdf_text_chars ≥ 200`:

```bash
pdftotext "$PDF_PATH" - 2>/dev/null | head -60
```

Compare extracted title, authors, journal, volume/issue/pages against
CrossRef data. Apply corrections via SQLite `upsert` (same pattern as Stage 2).

Key checks:
- Expand initials-only first names via CrossRef `author[].given`
- Verify full author list (CrossRef is authoritative, not Zotero import)
- Fill missing DOI, volume, issue, pages
- Strip credential prefixes from names (e.g. `"PhD, Jennifer N."` → `"Jennifer N."`)
- Confirm linkMode=2 for all PDF attachments

After all corrections, reopen the connection and commit.

### Commit

```bash
git add citations.json
git commit -m "verify($TOPIC_SLUG): Zotero metadata corrected"
git tag "stage-verify-complete"
```

---

## Stage 5: EXPERT-REVIEW-1

**Goal:** structured checklist review by domain experts inferred from the topic.
Maximum 3 rounds; surface remaining failures in REPORT if threshold not reached.

### 5a. Infer expert roles from topic

From the topic string, identify 3–4 relevant expert roles. Examples:
- Procrastination → cognitive psychologist, behavioral economist, clinical therapist
- Machine learning → ML researcher, statistician, software engineer
- Public health → epidemiologist, health policy researcher, biostatistician

### 5b. Expert review checklist

Each expert subagent uses this structured checklist (not a numeric score):

```
REVIEW CHECKLIST — [Expert Role]

For each section of the white paper, assess:

□ CLAIM_SUPPORTED    Every empirical claim has a citation; claims without
                     citations are clearly labeled as author's interpretation.
□ SCOPE_ACCURATE     Generalizations match the actual scope of the cited
                     evidence (sample population, time period, context).
□ CAVEATS_PRESENT    Important limitations or conflicting findings are
                     acknowledged where they exist in the literature.
□ SYNTHESIS_FAIR     When multiple papers are cited together, the synthesis
                     fairly represents all of them.
□ CURRENCY           Key claims reflect recent evidence (≤5 years) where the
                     field has advanced, OR older work is explicitly framed as
                     foundational/classic.

For each FAIL item, provide:
- Location: section title + first 10 words of the problematic sentence
- Issue: one sentence describing what's wrong
- Fix: one sentence describing the minimal change needed
```

Dispatch 3–4 expert subagents in parallel. Each receives only:
- The white paper text (not conversation history)
- Their assigned expert role
- The checklist above

### 5c. Collect results and iterate

```python
# Parse checklist results
all_pass = all(
    item['result'] == 'PASS'
    for expert_results in all_expert_results
    for item in expert_results['checklist']
)
```

If `all_pass` is False and `iteration < 3`:
1. Fix every FAIL item (apply minimal changes)
2. Re-run Step 5b with the updated white paper
3. Increment iteration count

After 3 iterations or `all_pass`, record remaining FAIL items in a list
`unresolved_review_1` for the REPORT stage.

### 5d. Record unresolved fails for REPORT

```python
unresolved_review_1 = [
    item for expert_results in all_expert_results
    for item in expert_results['checklist']
    if item['result'] == 'FAIL'
]
```

**Conflict resolution with Stage 6 (RECONCILE):** Stage 6 may later find a
verbatim PDF quote that confirms a claim which Stage 5 marked `CLAIM_SUPPORTED
FAIL`. When building the REPORT, a Stage 6 `"accurate"` verdict with valid
evidence takes precedence over a Stage 5 `CLAIM_SUPPORTED FAIL` for the same
paragraph — the claim is supported by the primary source even if it wasn't
supported by the white paper's prose alone. Record the override in the REPORT.

### Commit

```bash
git add white-paper.md
git commit -m "expert-review-1($TOPIC_SLUG): $N rounds, $FAILS remaining fails"
git tag "stage-expert-review-1-complete"
```

---

## Stage 6: RECONCILE

**Goal:** verify each citation-supported claim against the actual PDF text.
Uses structured extraction — no persona roleplay.

### 6a. Extract citation contexts

```python
import sys, os
PAPERPROOF = os.environ.get("PAPERPROOF", os.path.expanduser("~/devel/paperproof"))
sys.path.insert(0, os.path.join(PAPERPROOF, "src"))  # tested pipeline modules
from pipeline.reconcile import extract_citation_contexts, safe_parse, evidence_present_in_pdf

# text / SLUG_TO_KEY / citations_data are in scope from CITE; if running RECONCILE
# fresh, reload them from white-paper.md / slug-to-key.json / citations.json first.
# extract_citation_contexts builds one context per resolved [@anchor] per
# paragraph (8-char keys kept as-is; slugs resolved, UNVERIFIED_ dropped).
CITATION_CONTEXTS = extract_citation_contexts(text, SLUG_TO_KEY, citations_data)
```

**Multi-citation paragraphs:** when a paragraph contains N citations, create N
individual contexts (one per citation) plus one synthesis context with all N.

### 6b. Dispatch subagents in parallel

For each context, spawn one Agent with this prompt. Subagents receive no shared
conversation history.

**For items with usable PDF text (`pdf_text_chars ≥ 200`):**

```
You are verifying a citation in a research white paper.
Work independently — no prior context from any conversation.

## Paper being cited
Title:   {title}
Authors: {author_list}
Year:    {year}
DOI:     {doi}
PDF:     {pdf_path}

## White paper passage
{paragraph}

## Your task

Step 1. Extract text from the PDF:
  pdftotext "{pdf_path}" - 2>/dev/null | head -c 16000

Step 2. Search the extracted text for a passage that directly supports or
  contradicts the claim in the white paper passage above.
  Use keyword search: find the 2–3 most relevant sentences.

Step 3. Compare. Determine the status:
  - "accurate":      the claim faithfully represents what the paper says
  - "inaccurate":    the claim contradicts the paper
  - "overstated":    the claim exaggerates or omits important caveats
  - "scope_error":   the claim generalizes beyond the paper's sample/population
  - "misattributed": the finding exists but belongs to a different paper
  - "unverifiable":  the relevant content cannot be found in this PDF

Step 4. Return ONLY this JSON (no prose, no markdown fences):
{
  "zotero_key": "{zotero_key}",
  "status": "<status>",
  "explanation": "<one sentence>",
  "evidence": "<verbatim quote ≤80 words from the PDF, or null>",
  "proposed_rewrite": "<corrected paragraph making MINIMAL changes, or null if accurate/unverifiable>"
}

Rules:
- "evidence" must be a verbatim excerpt you found in the extracted text.
  Do NOT invent or paraphrase. If you cannot find an excerpt, set to null
  and use status "unverifiable".
- "proposed_rewrite" must preserve the [@anchor] and surrounding text structure.
  Change only what is inaccurate. Do not add excessive hedges.
```

**For scan-only or no-PDF items (`pdf_text_chars < 200` or `pdf_path` is null):**

Fetch the CrossRef abstract instead:
```
https://api.crossref.org/works/{doi}
```
Extract the `abstract` field. Use it instead of PDF text in Step 1. Set
status to `"unverifiable"` if no abstract either.

**For synthesis contexts** (multi-citation paragraph):

Add to the prompt: "This paragraph cites {N} papers. You are checking whether
the paragraph's overall synthesis fairly represents ALL cited papers combined.
The other papers are: {titles}. Focus on whether the synthesis creates a
misleading composite claim."

### 6c. Validate and apply rewrites

`safe_parse(raw)` (in `pipeline.reconcile`, imported in 6a) tolerantly parses a
subagent's JSON output (stripping ``` fences), returning a `parse_error` record
on failure rather than raising.

**Verify evidence is real** (post-processing): `evidence_present_in_pdf(evidence,
pdf_path)` (same module) returns True only when the quoted evidence's content-word
overlap with the PDF's `pdftotext` output is ≥ 0.80.

```python
parsed = safe_parse(subagent_output)
if not evidence_present_in_pdf(parsed.get("evidence"), context["pdf_path"]):
    parsed["status"] = "unverifiable"   # downgrade + null the evidence below
    parsed["evidence"] = None
```

If evidence fails the check, downgrade to `"unverifiable"` and null the evidence.

Apply rewrites for all statuses except `accurate` and `unverifiable`.

### 6d. Write verification report

```python
with open(os.path.join(topic_dir, "verification-report.json"), 'w') as f:
    json.dump(results_by_key, f, indent=2, ensure_ascii=False)
```

### 6e. Commit

```bash
git add white-paper.md verification-report.json
git commit -m "reconcile($TOPIC_SLUG): claim verification applied ($N rewrites)"
git tag "stage-reconcile-complete"
```

---

## Stage 7: EXPERT-REVIEW-2

**Goal:** reviewers who flagged FAIL items in Stage 5 re-check only the affected
sections of the revised paper.

- Use only the expert roles that had FAIL items in Stage 5
- Each subagent receives: only the sections that changed + their original FAIL list
- Same checklist format as Stage 5
- Max 3 rounds; surface remaining fails in REPORT

### Commit

```bash
git add white-paper.md
git commit -m "expert-review-2($TOPIC_SLUG): post-reconcile review ($N rounds)"
git tag "stage-expert-review-2-complete"
```

---

## Stage 8: REPORT

Print a **triage summary** — prioritized by required action:

```
═══════════════════════════════════════════════════════
Research Draft: "{topic_raw}"
Collection:     {col_name}  (key: {col_key})
White paper:    {paper_path}
═══════════════════════════════════════════════════════

ACTION REQUIRED
───────────────
⚠  Hallucinated citations (not found in CrossRef, no PDF):
   [@steel-2019-xyz] → UNVERIFIED — remove or find a real replacement

⚠  Inaccurate / overstated claims (rewrites proposed):
   [@ryan-2000-sdt] → "overstated" — rewrite in verification-report.json

⚠  Expert review fails not resolved after 3 rounds:
   Section "Interventions" — SCOPE_ACCURATE FAIL (cognitive psych reviewer)

REVIEW RECOMMENDED
──────────────────
◦  Unverifiable claims (no PDF, no abstract):
   [@baumgartner-2021-cbt] — pdf not downloadable (no_subscription)
   [@csikszentmihalyi-1990-flow] — book, no PDF expected

◦  Title-match citations (lower confidence):
   [@ramadhani-2025-cbm] — matched by title search (Jaccard 0.71), not DOI

◦  Scan-only PDFs (image PDFs — claims not text-verified):
   [@lee-2025-focus] — PDF is image-only, verification skipped

NO ACTION NEEDED
────────────────
✓  Verified citations: {N} / {total}
✓  Expert review: all checklist items passed in both review stages

SUMMARY
───────
{N} of {total} citations verified from PDF text
{M} PDFs downloaded  |  {K} not available (listed above)
Expert review: Stage 5 — {R1} rounds  |  Stage 7 — {R2} rounds

Next steps:
  1. Address all ACTION REQUIRED items above
  2. Review verification-report.json for proposed rewrites
     → Accept: keep as-is  |  Reject: edit white-paper.md directly
  3. For REVIEW RECOMMENDED items, decide case-by-case
  4. Export to BibTeX: slug-to-key.json maps [@slug] → Zotero key
     Pandoc: pandoc white-paper.md --bibliography=export.bib --citeproc
  5. Open Zotero to verify the new collection looks correct
═══════════════════════════════════════════════════════
```

The verification report and accuracy verdict are shown **before** any proposed
rewrites. The user confirms each finding is real before seeing the rewrite
suggestion, reducing cognitive load.

---

## Design notes

**Human-readable slugs during editing:**
`[@ryan-2000-sdt]` is readable in prose; `[@225R3WG4]` is not. The
`slug-to-key.json` file is the translation layer. Never hardcode Zotero keys
in the white paper itself during the editing workflow.

**Why one collection per white paper:**
Keeps the Zotero library clean and auditable. Collections can be reorganized
via the Zotero UI later. The collection key is committed to git so it can be
referenced across sessions.

**Why dedupe-aware insertion (Stages 2b' and 2f):**
The target collection may already contain items from earlier work on the
same topic — manual additions, prior pipeline runs, items the user has
hand-curated with attachments and tags. A naive "always-insert" Stage 2
creates duplicates that pollute the collection and force the user to
manually merge later. The match-then-merge policy (DOI exact match first,
then normalized title + first-author + year) reuses existing items by their
Zotero key, copies *only* net-new metadata into them (never overwrites
user-curated values), and emits a clean `slug-to-key.json` that points slugs
at the surviving items. Stage 2f' applies Chicago-style Title Case only to
items the pipeline *just inserted* — user-curated titles are left alone.

**Title-case convention:**
Chicago-style — lowercase all articles, conjunctions, and prepositions
regardless of length; force-cap the first word of the title and the first
word after a colon; preserve all-caps acronyms (≥ 2 letters) and any word
with internal uppercase (ChatGPT, McAdams, LLMs); preserve ordinal suffixes
(21st, not 21St). See `capitalize_word()` / `title_case()` in
`pipeline.titlecase` (applied in Stage 2f') for the canonical implementation.

**Why deferred SQLite (all writes at Stage 2, then closed):**
The Zotero local API is GET-only. `connector/saveItems` creates standalone
items, not children of existing ones. Direct SQLite modification is the only
working write path, and it requires Zotero to be closed (rollback journal, not
WAL). Close once, write everything in Stage 2, reopen — no further closures needed.

**Why structured extraction instead of first-author roleplay:**
Prompting an LLM to "be the first author" adds false authority without improving
accuracy — the model has no privileged access to authorial intent. Requiring a
verbatim PDF excerpt as evidence grounds the verification in actual text and
enables post-processing validation.

**Checklist vs. numeric scores:**
AI reviewers have well-documented positivity bias (scores cluster 7–9), making
a threshold like 9.5/10 simultaneously unreachable and meaningless. A binary
PASS/FAIL checklist with named criteria is verifiable and enables targeted fixes.

**Sampling bias disclosure:**
Web search skews toward English-language, high-citation journal work. The REPORT
stage documents this limitation explicitly. For systematic reviews requiring
comprehensive coverage, supplement with Semantic Scholar or PubMed searches.

**Ground truth hierarchy:**
```
PDF full text > CrossRef metadata > Zotero import > LLM prior knowledge
```
The pipeline enforces this: claims in the white paper are checked against PDF
text, not against the LLM's training data.
