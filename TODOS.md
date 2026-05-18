# TODOS

## research-draft: full KAIST cleanup

**What:** Remove remaining KAIST-specific text from `skills/research-draft/SKILL.md` — failure messages, internal variable names, and any hardcoded paths that still reference KAIST infrastructure.

**Why:** The current PR updates the `/kaist-fetch-pdfs` → `/fetch-pdfs` trigger references and the `kaist_no_subscription` failure code in the example triage report, but research-draft/SKILL.md may still contain KAIST-flavored language in other places (descriptions, expected outputs, failure narratives). External users will see KAIST-specific text in the report output.

**Context:** This was deferred from the fetch-pdfs generalization PR (main, 2026-05-18) because research-draft is a separate skill with its own scope. The proxy generalization in fetch-pdfs is the prerequisite — once fetch-pdfs is generic, research-draft's remaining KAIST references become the only institution-specific artifacts left.

**Start here:** `grep -n -i "kaist" skills/research-draft/SKILL.md` to find remaining occurrences.

**Depends on:** fetch-pdfs generalization PR merged.
