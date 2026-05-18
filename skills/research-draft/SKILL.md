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

```python
import sqlite3, random, string

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()

def rand_key():
    chars = string.ascii_uppercase + string.digits
    while True:
        k = ''.join(random.choices(chars, k=8))
        if not c.execute("SELECT 1 FROM items WHERE key=?", (k,)).fetchone():
            if not c.execute("SELECT 1 FROM collections WHERE key=?", (k,)).fetchone():
                return k

def get_or_create_collection(c, name):
    row = c.execute(
        "SELECT collectionID, key FROM collections WHERE collectionName=?",
        (name,)
    ).fetchone()
    if row:
        print(f"Collection EXISTS: name={name!r} id={row['collectionID']} key={row['key']}")
        return row['collectionID'], row['key']
    key = rand_key()
    c.execute(
        "INSERT INTO collections (collectionName, key, parentCollectionID, version, synced) "
        "VALUES (?,?,NULL,0,0)",
        (name[:255], key)
    )
    cid = c.lastrowid
    print(f"Collection CREATED: name={name!r} id={cid} key={key}")
    return cid, key

collection_id, col_key = get_or_create_collection(c, TOPIC_RAW)
conn.commit()
```

### 2b'. Index existing items in the collection (dedupe scaffolding)

Build two lookup indices over items **already in this collection** so Stage 2g
can decide between *match-and-merge* and *insert-new* per reference.

```python
import re, unicodedata

def normalize_title(s):
    if not s: return ""
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode('ascii').lower()
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9]+', ' ', s)).strip()

def index_collection(c, collection_id):
    """Returns (by_doi, by_tay, items) where:
       by_doi: doi_lower -> {'item_id', 'key', 'fields', 'authors'}
       by_tay: (norm_title, first_author_last_lower, year_prefix) -> same
    """
    rows = c.execute("""
        SELECT i.itemID, i.key
          FROM items i
          JOIN collectionItems ci ON i.itemID = ci.itemID
         WHERE ci.collectionID = ?
           AND i.itemTypeID NOT IN (
               SELECT itemTypeID FROM itemTypes WHERE typeName IN ('attachment','note'))
    """, (collection_id,)).fetchall()

    by_doi, by_tay = {}, {}
    items = []
    for r in rows:
        fields = {fr['fieldName']: fr['value'] for fr in c.execute("""
            SELECT f.fieldName, idv.value
              FROM itemData id
              JOIN fields f ON id.fieldID = f.fieldID
              JOIN itemDataValues idv ON id.valueID = idv.valueID
             WHERE id.itemID = ?""", (r['itemID'],)).fetchall()}
        authors = [(ar['lastName'], ar['firstName']) for ar in c.execute("""
            SELECT cr.firstName, cr.lastName
              FROM itemCreators ic JOIN creators cr ON ic.creatorID = cr.creatorID
             WHERE ic.itemID = ? ORDER BY ic.orderIndex""", (r['itemID'],)).fetchall()]
        rec = {'item_id': r['itemID'], 'key': r['key'],
               'fields': fields, 'authors': authors}
        items.append(rec)
        doi = (fields.get('DOI') or '').lower().strip()
        if doi:
            by_doi[doi] = rec
        ntitle = normalize_title(fields.get('title', ''))
        first_last = authors[0][0].lower() if authors else ''
        year_prefix = (fields.get('date', '') or '')[:4]
        if ntitle and first_last:
            by_tay[(ntitle, first_last, year_prefix)] = rec
    return by_doi, by_tay, items

existing_by_doi, existing_by_tay, existing_items = index_collection(c, collection_id)
print(f"Collection has {len(existing_items)} existing items "
      f"({len(existing_by_doi)} indexed by DOI, {len(existing_by_tay)} by title+author+year)")
```

### 2c. Parse the reference list

```python
import re, json

with open(paper_path) as f:
    text = f.read()

ref_section = re.search(r'## References\n(.*)', text, re.DOTALL)
ref_block = ref_section.group(1) if ref_section else ""

REFS = {}
for m in re.finditer(r'\[@([^\]]+)\]:\s*(.+?)(?=\n\[@|\Z)', ref_block, re.DOTALL):
    slug = m.group(1).strip()
    citation_text = ' '.join(m.group(2).split())
    doi_match = re.search(r'10\.\d{4,}/\S+', citation_text)
    doi = doi_match.group(0).rstrip('.,)') if doi_match else None
    REFS[slug] = {'citation_text': citation_text, 'doi': doi}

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
import urllib.request

UA = "research-draft/1.0 (mailto:yijisoo@gmail.com)"

def crossref_by_doi(doi):
    req = urllib.request.Request(f"https://api.crossref.org/works/{doi}")
    req.add_header("User-Agent", UA)
    return json.loads(urllib.request.urlopen(req, timeout=10).read())['message']

def crossref_by_title(title_words):
    import urllib.parse
    q = urllib.parse.quote(title_words)
    req = urllib.request.Request(
        f"https://api.crossref.org/works?query={q}&rows=3"
    )
    req.add_header("User-Agent", UA)
    results = json.loads(urllib.request.urlopen(req, timeout=10).read())
    return results['message']['items']
```

**Confidence threshold for title-search fallback:** accept a result only if:
- First author last name matches (case-insensitive, within the slug or citation text)
- Year matches (±1 year)
- Title Jaccard similarity ≥ 0.65 (token overlap)

```python
STOPWORDS = {'a','an','the','of','in','and','or','for','to','on','with','by',
             'from','is','are','was','were','this','that','be','as','at'}

def jaccard(a, b):
    """Token Jaccard similarity — lowercase, stopwords removed, punctuation stripped."""
    def tokens(s):
        return {w for w in re.findall(r'[a-z0-9]+', s.lower()) if w not in STOPWORDS}
    sa, sb = tokens(a), tokens(b)
    return len(sa & sb) / len(sa | sb) if (sa | sb) else 0.0

def author_matches(slug, crossref_authors):
    # slug format: author-year-keyword; first token is last name
    slug_author = slug.split('-')[0].lower()
    for a in crossref_authors:
        if slug_author in a.get('family', '').lower():
            return True
    return False

def year_matches(slug, crossref_year):
    try:
        slug_year = int(slug.split('-')[1])
        return abs(slug_year - crossref_year) <= 1
    except (IndexError, ValueError):
        return True  # no year in slug — don't filter
```

### 2e. Map CrossRef item type to Zotero item type

```python
CROSSREF_TO_ZOTERO_TYPE = {
    "journal-article":     "journalArticle",
    "proceedings-article": "conferencePaper",
    "book-chapter":        "bookSection",
    "posted-content":      "preprint",
    "book":                "book",
    "dissertation":        "thesis",
    "report":              "report",
    "dataset":             "dataset",
}
ZOTERO_FIELD_IDS = {
    "journalArticle":   {'title':110,'publicationTitle':12,'DOI':26,'volume':4,'issue':5,'pages':10,'date':14},
    "conferencePaper":  {'title':110,'proceedingsTitle':93,'DOI':26,'place':7,'date':14},
    "bookSection":      {'title':110,'bookTitle':86,'DOI':26,'publisher':8,'date':14},
    "preprint":         {'title':110,'repository':116,'DOI':26,'date':14},
    "book":             {'title':110,'publisher':8,'place':7,'date':14,'ISBN':11},
    "thesis":           {'title':110,'university':184,'date':14},
    "report":           {'title':110,'institution':184,'date':14},
    "dataset":          {'title':110,'DOI':26,'date':14},
}
# fallback for unknown types
DEFAULT_FIELD_IDS = {'title':110,'DOI':26,'date':14}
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

```python
def upsert_value(c, val):
    if not val: return None
    val = str(val)
    row = c.execute("SELECT valueID FROM itemDataValues WHERE value=?", (val,)).fetchone()
    if row: return row['valueID']
    c.execute("INSERT INTO itemDataValues (value) VALUES (?)", (val,))
    return c.lastrowid

def field_id_for(c, item_type, field_name):
    """Look up a field's ID, verifying it's valid for the item type."""
    f = c.execute("SELECT fieldID FROM fields WHERE fieldName=?", (field_name,)).fetchone()
    if not f: return None
    fid = f['fieldID']
    type_id = c.execute("SELECT itemTypeID FROM itemTypes WHERE typeName=?", (item_type,)).fetchone()['itemTypeID']
    valid = c.execute("SELECT 1 FROM itemTypeFields WHERE itemTypeID=? AND fieldID=?",
                      (type_id, fid)).fetchone()
    return fid if valid else None

def set_field_if_empty(c, item_id, field_name, value):
    """Insert field value only if not already present on the item."""
    if not value: return False
    type_name = c.execute("SELECT it.typeName FROM items i JOIN itemTypes it ON i.itemTypeID=it.itemTypeID WHERE i.itemID=?",
                          (item_id,)).fetchone()['typeName']
    fid = field_id_for(c, type_name, field_name)
    if not fid: return False
    existing = c.execute("SELECT 1 FROM itemData WHERE itemID=? AND fieldID=?",
                         (item_id, fid)).fetchone()
    if existing: return False  # don't overwrite user data
    vid = upsert_value(c, value)
    c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)",
              (item_id, fid, vid))
    return True

def merge_into_existing(c, existing_rec, new_record):
    """Update existing Zotero item with metadata it lacks. Never overwrites."""
    item_id = existing_rec['item_id']
    changes = []
    mapping = {
        'DOI': new_record.get('doi'),
        'ISBN': new_record.get('isbn'),
        'url': new_record.get('url'),
        'volume': new_record.get('volume'),
        'issue': new_record.get('issue'),
        'pages': new_record.get('pages'),
        'date': new_record.get('year'),
        'publicationTitle': new_record.get('journal'),
        'proceedingsTitle': new_record.get('proceedingsTitle'),
        'bookTitle': new_record.get('bookTitle'),
        'publisher': new_record.get('publisher'),
        'place': new_record.get('place'),
    }
    for field_name, value in mapping.items():
        if set_field_if_empty(c, item_id, field_name, value):
            changes.append(field_name)
    if changes:
        c.execute("UPDATE items SET dateModified=datetime('now'), clientDateModified=datetime('now') WHERE itemID=?",
                  (item_id,))
    return changes

def find_existing(rec, by_doi, by_tay):
    doi = (rec.get('doi') or '').lower().strip()
    if doi and doi in by_doi:
        return by_doi[doi], 'doi'
    ntitle = normalize_title(rec.get('title', ''))
    first_last = rec['authors'][0]['last'].lower() if rec.get('authors') else ''
    year_prefix = (rec.get('year') or '')[:4]
    key = (ntitle, first_last, year_prefix)
    if ntitle and first_last and key in by_tay:
        return by_tay[key], 'tay'
    return None, None

def insert_zotero_item(c, r, collection_id, rand_key_fn):
    """Always inserts a new item. Used when no match is found."""
    item_key = rand_key_fn()
    type_id = c.execute(
        "SELECT itemTypeID FROM itemTypes WHERE typeName=?", (r['item_type'],)
    ).fetchone()['itemTypeID']
    c.execute(
        "INSERT INTO items (itemTypeID, key, dateAdded, dateModified, "
        "clientDateModified, libraryID, synced) "
        "VALUES (?,?,datetime('now'),datetime('now'),datetime('now'),1,0)",
        (type_id, item_key)
    )
    item_id = c.lastrowid

    field_ids = ZOTERO_FIELD_IDS.get(r['item_type'], DEFAULT_FIELD_IDS)
    for field_name, fid in field_ids.items():
        value = r.get(field_name) or r.get(field_name.lower())
        if not value: continue
        # Verify field is valid for this type
        valid = c.execute("SELECT 1 FROM itemTypeFields WHERE itemTypeID=? AND fieldID=?",
                          (type_id, fid)).fetchone()
        if not valid: continue
        vid = upsert_value(c, str(value))
        c.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)",
                  (item_id, fid, vid))

    atype = c.execute("SELECT creatorTypeID FROM creatorTypes WHERE creatorType='author'").fetchone()['creatorTypeID']
    for order, a in enumerate(r.get('authors', [])):
        first, last = a.get('first', ''), a.get('last', '')
        ex = c.execute(
            "SELECT creatorID FROM creators WHERE firstName=? AND lastName=? AND fieldMode=0",
            (first, last)
        ).fetchone()
        if ex:
            cid = ex['creatorID']
        else:
            c.execute("INSERT INTO creators (firstName, lastName, fieldMode) VALUES (?,?,0)",
                      (first, last))
            cid = c.lastrowid
        c.execute(
            "INSERT INTO itemCreators (itemID, creatorID, creatorTypeID, orderIndex) "
            "VALUES (?,?,?,?)", (item_id, cid, atype, order)
        )

    c.execute(
        "INSERT INTO collectionItems (collectionID, itemID, orderIndex) VALUES (?,?,?)",
        (collection_id, item_id, item_id)
    )
    return item_key

# Main loop: match-or-insert
SLUG_TO_KEY = {}
match_log = []
for slug, rec in citations_data.items():
    existing, how = find_existing(rec, existing_by_doi, existing_by_tay)
    if existing:
        # Match: merge net-new metadata, reuse existing key
        changes = merge_into_existing(c, existing, rec)
        SLUG_TO_KEY[slug] = existing['key']
        match_log.append((slug, 'matched-' + how, existing['key'], changes))
        print(f"  [match {how}] {slug} → {existing['key']}"
              + (f" (+ merged: {', '.join(changes)})" if changes else ""))
    else:
        new_key = insert_zotero_item(c, rec, collection_id, rand_key)
        SLUG_TO_KEY[slug] = new_key
        match_log.append((slug, 'inserted', new_key, []))
        print(f"  [insert]      {slug} → {new_key}")
```

Credential stripping from CrossRef `given` field (e.g. `"PhD, Jennifer N."`):
```python
import re
def clean_given(given):
    return re.sub(r'^[A-Z][a-z]+\.,?\s*', '', given).strip()
```

### 2f'. Normalize newly-inserted titles to Title Case

CrossRef returns mixed casing (some sentence case, some title case). Apply
Chicago-style Title Case to titles of items we just inserted (not to
pre-existing items — those are user-curated). Lowercase set is articles +
conjunctions + all common prepositions; preserve all-caps acronyms (≥ 2
letters), preserve internal-cap words (ChatGPT, McAdams, LLMs), preserve
possessives.

```python
LOWERCASE_TITLE_WORDS = {
    'a','an','the',
    'and','or','but','nor','so','yet','as','if','when','while',
    'because','although','though','unless','until',
    'about','above','across','after','against','along','among',
    'around','at','before','behind','below','beneath','beside',
    'between','beyond','by','despite','down','during','except',
    'for','from','in','inside','into','like','near','of','off',
    'on','onto','out','outside','over','past','per','since','than',
    'through','throughout','to','toward','towards','under',
    'underneath','until','up','upon','via','vs','with','within','without',
}

def _cap_first_alpha(word):
    out, seen = [], False
    for ch in word:
        if ch.isalpha():
            out.append(ch.upper() if not seen else ch.lower()); seen = True
        else:
            out.append(ch)
    return ''.join(out)

def _lower_alpha_only(word):
    return ''.join(c.lower() if c.isalpha() else c for c in word)

def capitalize_word(word, force_cap=False):
    if not word: return word
    bare = re.sub(r'[^A-Za-z]', '', word)
    if not bare: return word
    m_ord = re.match(r'^(\d+)(st|nd|rd|th)([^\w]*)$', word, re.IGNORECASE)
    if m_ord: return m_ord.group(1) + m_ord.group(2).lower() + m_ord.group(3)
    if bare.isupper() and len(bare) >= 2: return word
    if '-' in word:
        return '-'.join(capitalize_word(p, force_cap=(i == 0 and force_cap))
                        for i, p in enumerate(word.split('-')))
    if any(c.isupper() for c in bare[1:]): return word  # ChatGPT, McAdams
    if "'" in word:
        m = re.match(r"^([A-Za-z])'([A-Za-z]+)$", word)
        if m and m.group(1).isupper() and m.group(2)[0].isupper(): return word
        parts = word.split("'", 1)
        head = _cap_first_alpha(parts[0]) if parts[0] else ''
        tail = parts[1].lower() if len(parts) > 1 else ''
        return head + "'" + tail
    if bare.lower() in LOWERCASE_TITLE_WORDS and not force_cap:
        return _lower_alpha_only(word)
    return _cap_first_alpha(word)

def title_case(s):
    if not s: return s
    out = []
    for seg in re.split(r'(\s*[:—–?!]\s*)', s):
        if re.match(r'\s*[:—–?!]\s*', seg) or not seg.strip():
            out.append(seg); continue
        words = re.split(r'(\s+)', seg)
        content_idx = [i for i, w in enumerate(words) if w.strip()]
        first = content_idx[0] if content_idx else -1
        new = [capitalize_word(w, force_cap=(i == first)) if w.strip() else w
               for i, w in enumerate(words)]
        out.append(''.join(new))
    return ''.join(out)

# Apply title case to titles of items we just inserted
title_fid = c.execute("SELECT fieldID FROM fields WHERE fieldName='title'").fetchone()['fieldID']
for slug, status, zkey, _ in match_log:
    if status != 'inserted': continue  # don't touch user-curated titles on matched items
    row = c.execute("""SELECT i.itemID, idv.value, idv.valueID
                         FROM items i
                         JOIN itemData id ON i.itemID = id.itemID
                         JOIN itemDataValues idv ON id.valueID = idv.valueID
                        WHERE i.key = ? AND id.fieldID = ?""", (zkey, title_fid)).fetchone()
    if not row: continue
    new_title = title_case(row['value'])
    if new_title != row['value']:
        new_vid = upsert_value(c, new_title)
        c.execute("UPDATE itemData SET valueID=? WHERE itemID=? AND fieldID=?",
                  (new_vid, row['itemID'], title_fid))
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
paragraphs = [p.strip() for p in text.split('\n\n') if p.strip()]

CITATION_CONTEXTS = []
for para in paragraphs:
    # Match both [@slug] and [@ZOTERO_KEY] anchors
    keys_in_para = re.findall(r'@([A-Z0-9]{8}|[a-z][a-z0-9-]+)', para)
    # Resolve slugs to keys via slug-to-key.json
    resolved_keys = []
    for k in set(keys_in_para):
        if len(k) == 8 and k.isupper():
            resolved_keys.append(k)
        else:
            zk = SLUG_TO_KEY.get(k)
            if zk and not zk.startswith('UNVERIFIED_'):
                resolved_keys.append(zk)

    for key in resolved_keys:
        CITATION_CONTEXTS.append({
            'zotero_key':  key,
            'paragraph':   para,
            'title':       citations_data[key].get('title', ''),
            'authors':     citations_data[key].get('authors', []),
            'year':        citations_data[key].get('year', ''),
            'doi':         citations_data[key].get('doi', ''),
            'pdf_path':    citations_data[key].get('pdf_path'),
            'pdf_text_chars': citations_data[key].get('pdf_text_chars', 0),
            'scan_only':   citations_data[key].get('scan_only', False),
        })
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

```python
import json as _json

def safe_parse(raw):
    """Parse JSON from subagent output, strip markdown fences if present."""
    raw = raw.strip()
    if raw.startswith('```'):
        raw = re.sub(r'^```[a-z]*\n?', '', raw)
        raw = re.sub(r'\n?```$', '', raw)
    try:
        return _json.loads(raw)
    except _json.JSONDecodeError:
        return {'zotero_key': '?', 'status': 'parse_error',
                'explanation': raw[:100], 'evidence': None,
                'proposed_rewrite': None}
```

**Verify evidence is real** (post-processing):
```python
def evidence_present_in_pdf(evidence, pdf_path):
    """Check that the quoted evidence actually appears in the extracted text."""
    if not evidence or not pdf_path:
        return False
    import subprocess, unicodedata, re as _re

    raw = subprocess.run(
        ['pdftotext', pdf_path, '-'],
        capture_output=True, text=True, errors='replace'
    ).stdout

    def normalize(s):
        # Normalize unicode (ligatures, accents), lowercase, strip punctuation
        s = unicodedata.normalize('NFKD', s)
        s = s.encode('ascii', 'ignore').decode('ascii')
        return set(_re.findall(r'[a-z0-9]+', s.lower())) - STOPWORDS

    ev_words = normalize(evidence)
    text_words = normalize(raw)
    if not ev_words:
        return False
    overlap = len(ev_words & text_words) / len(ev_words)
    return overlap >= 0.80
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
(21st, not 21St). See `capitalize_word()` in Stage 2f' for the canonical
implementation.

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
