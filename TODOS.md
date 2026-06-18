# TODOS

## Ecosystem / dependency watch (added 2026-06-18)

- [ ] **Verify the pipeline against Zotero 8's local API.** paperproof's PDF-attach and metadata-correction steps depend on Zotero's local HTTP API (`http://localhost:23119/api/`). Zotero 8 shipped a local-API bug fix in **8.0.1**, and the web-API docs (which the local API mirrors) were refreshed **2026-06-07**. Importantly, **full write support for the local API is still only "planned," not shipped** — paperproof's attach/correct steps are writes, so confirm exactly what mechanism the pipeline uses to write to Zotero and that it still works under Zotero 8. **Action:** run `/fetch-pdfs` + the Zotero attach/metadata path end-to-end against a Zotero 8 install; if it relies on a behavior the local API doesn't formally support yet, document the supported version range in SETUP.md. **Verify against Zotero's primary docs/forums before relying on these summaries.** **Files:** Zotero integration in `src/`, `SETUP.md`, `README.md`. Sources: [Zotero forums — local API issue on Zotero 8](https://forums.zotero.org/discussion/129225/issue-with-local-api-zotero-8), [Zotero Web API docs](https://www.zotero.org/support/dev/web_api/v3/basics). (added 2026-06-18)

## Ecosystem / dependency watch (added 2026-06-19)

- [ ] **Re-validate the pipeline against Zotero 9 — the prior note pins Zotero 8.** Zotero moved onto a faster release cycle: **9.0 shipped 2026-04-10** and **9.0.5 on 2026-06-10**, so the 2026-06-18 "verify against Zotero 8" item is already a version behind. paperproof's PDF-attach and metadata-correction steps are *writes* to Zotero's local HTTP API, and **local-API write support still appears unshipped** — Zotero 7's local API was read-only/GET-only and the 9.x release notes surfaced no local-API write capability (they highlight Read Aloud and word-processor annotation features, not the local API). **Action:** run `/fetch-pdfs` + the attach/metadata path end-to-end against a Zotero 9.0.5 install; if writes rely on a mechanism the local API doesn't formally support, document the supported version range in SETUP.md. **Verify against Zotero's primary changelog/forums before relying on these summaries.** **Files:** Zotero integration in `src/`, `SETUP.md`, `README.md`. Sources: [Zotero changelog](https://www.zotero.org/support/changelog), [Zotero 9 blog](https://www.zotero.org/blog/zotero-9/). (added 2026-06-19)

## Rename: "paperproof" → a Zotero-centric name (added 2026-06-19)

- [ ] **Rename the project away from "paperproof."** The user considers "paperproof" an old name. Decided for *now*: keep the `~/.paperproof/` infra dir (KAIST session at `~/.paperproof/sessions/`, publisher recipes at `~/.paperproof/recipes/`) so `/fetch-pdfs` keeps working, and the new `daily-review` routine writes its state under `~/.paperproof/daily-review/`. **Next step (this TODO):** decide the project's permanent name, then migrate the plugin name (`.claude-plugin/plugin.json`), the `~/.paperproof/` infra dir, skill names, and all path references in one deliberate pass. **Files:** `.claude-plugin/plugin.json`, `~/.paperproof/**`, `skills/**`, `CLAUDE.md`, `README.md`, `SETUP.md`. (added 2026-06-19)

## CONTRIBUTING.md — after first external contributor

Write from observed friction, not assumptions. The first contributor PR will reveal what's actually hard to explain: auth scheme variations, Zotero local API edge cases, publisher-specific download logic. Writing CONTRIBUTING.md before that data exists produces generic boilerplate.

**Start here:** When the first external contributor opens a PR or issue, read what confused them and write CONTRIBUTING.md to answer that specifically.
