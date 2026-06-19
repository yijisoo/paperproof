# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
npm run sync            # Sync current code to Claude plugin cache (no version bump)
npm run release:patch   # Bump patch version, then sync
npm run release:minor   # Bump minor version, then sync
npm run release:major   # Bump major version, then sync
```

`release.sh` copies the plugin to `~/.claude/plugins/cache/local-plugins/paperproof/{VERSION}/` and updates `~/.claude/plugins/installed_plugins.json`. Tests for `src/proxy_utils.py` live in `tests/`, run with `npm test` (pytest).

## Architecture

This is a Claude Code **skill plugin** — it adds two slash commands to Claude Code by shipping SKILL.md instruction files. There is no compiled code.

### Plugin layout

```
.claude-plugin/plugin.json   # Plugin metadata (name, version, description)
skills/
  fetch-pdfs/
    SKILL.md                 # /fetch-pdfs skill instructions
    zotero_attach_template.py  # Template script injected at runtime to attach PDFs to Zotero
  research-draft/
    SKILL.md                 # /research-draft skill instructions
scripts/release.sh           # Version bump + sync to Claude plugin cache
```

### Skills

**`/fetch-pdfs`** — Downloads academic PDFs using any EZproxy institution's authentication. Two modes:
- *Collection mode*: reads a Zotero collection, finds items without PDFs, downloads, attaches.
- *DOI-list mode*: takes a JSON list of DOIs and writes a `_doi_downloads.json` result file (used programmatically by `/research-draft`).

Relies on browser automation (chrome MCP tools) to navigate publisher pages, constructs proxy URLs via the configured `proxy_prefix`, and has publisher-specific logic for Springer, Elsevier, Wiley, ACM, IEEE, JSTOR, and ScienceDirect.

**`/research-draft`** — End-to-end pipeline from a research question to a verified white paper with PDF-backed citations. Eight sequential stages, each committed to git with a sentinel tag so interrupted runs can resume:

1. **DRAFT** — Web search → `white-paper.md` with `[@slug]` human-readable citations
2. **CITE** — CrossRef resolution → Zotero collection → `slug-to-key.json` + `citations.json`
3. **ATTACH** — Calls `/fetch-pdfs` in DOI-list mode → `_doi_downloads.json`
4. **VERIFY** — Corrects Zotero metadata from PDF text and CrossRef
5. **EXPERT-REVIEW-1** — Domain-expert checklist review (up to 3 rounds, binary PASS/FAIL)
6. **RECONCILE** — Subagent-driven extraction: verifies each claim against PDF verbatim text, proposes rewrites
7. **EXPERT-REVIEW-2** — Critical re-check of affected sections (up to 3 rounds)
8. **REPORT** — Triage summary: ACTION REQUIRED / REVIEW RECOMMENDED / NO ACTION NEEDED

### Key design principles

- **Ground truth hierarchy**: PDF full text > CrossRef metadata > Zotero import > LLM prior knowledge. Never assert facts from LLM priors alone.
- **Deferred SQLite writes**: all Zotero DB modifications happen in one stage with Zotero closed; `zotero_attach_template.py` is injected as a one-shot script with substituted variables.
- **Human-readable slugs during authoring** (`[@smith2007-procrastination]`), not Zotero citekeys (`[@225R3WG4]`), keeping the draft readable.
- **Scanned PDF detection**: fewer than 500 non-whitespace chars from `pdftotext` output means the PDF is image-only and cannot be verified — flag it rather than silently skipping.
- **Binary checklists over numeric scores** in expert review rounds to avoid AI positivity bias.

## Skill routing

When the user's request matches an available skill, invoke it via the Skill tool. When in doubt, invoke the skill.

Key routing rules:
- Product ideas/brainstorming → invoke /office-hours
- Strategy/scope → invoke /plan-ceo-review
- Architecture → invoke /plan-eng-review
- Design system/plan review → invoke /design-consultation or /plan-design-review
- Full review pipeline → invoke /autoplan
- Bugs/errors → invoke /investigate
- QA/testing site behavior → invoke /qa or /qa-only
- Code review/diff check → invoke /review
- Visual polish → invoke /design-review
- Ship/deploy/PR → invoke /ship or /land-and-deploy
- Save progress → invoke /context-save
- Resume context → invoke /context-restore

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues (`github.com/yijisoo/paperproof`) via the `gh` CLI. External PRs are not a triage surface. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `CONTEXT.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.
