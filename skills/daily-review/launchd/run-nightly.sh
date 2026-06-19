#!/bin/bash
# daily-review nightly wrapper (issue #6) — HYBRID design.
#
# The deterministic, atomic, tested pipeline (quit Zotero -> emit gaps -> fetch
# PDFs -> backup/dry-run/live write -> relaunch) runs as plain shell. Claude is
# invoked ONLY at the end, read-only, to summarise the report + lessons — it
# never drives the destructive steps, so no --dangerously-skip-permissions over
# osascript/SQLite.
#
# Scheduled by com.yij.daily-review.plist at 23:00. Logs to
# ~/.paperproof/daily-review/launchd.log.
set -uo pipefail

REPO="/Users/yij/devel/paperproof"
STATE="$HOME/.paperproof/daily-review"
SESSION="$HOME/.paperproof/sessions/kaist"
DB="$HOME/Zotero/zotero.sqlite"
LIMIT=200                      # bound each night until a real 06:00 self-limit lands
DATE="$(date +%F)"
log() { echo "[$(date '+%F %T')] $*"; }

# Hard stop if we somehow fire outside the intended window.
H=$(date +%H)
if [ "$H" -ge 6 ] && [ "$H" -lt 22 ]; then
  log "outside 22:00–06:00 window (hour=$H) — skipping"; exit 0
fi

cd "$REPO" || { log "repo not found: $REPO"; exit 1; }
export PYTHONPATH="$REPO/src"

# 1. Quit Zotero and wait for the exclusive DB lock to release.
log "quitting Zotero"
osascript -e 'quit app "Zotero"' 2>/dev/null
for _ in $(seq 1 30); do pgrep -x zotero >/dev/null || break; sleep 1; done

# 2. Emit the PDF-gap worklist (read-only).
GAPS="/tmp/dr-gaps-$DATE.json"
log "emitting gap worklist"
python3 -m daily_review.nightly --db "$DB" --state-dir "$STATE" --date "$DATE" \
  --limit "$LIMIT" --emit-gaps "$GAPS" || log "emit-gaps failed (continuing without PDF fetch)"

# 3. Fetch PDFs via the fetch-pdfs runner, reusing the KAIST session (cookies
#    only — never credentials). Skipped if no session or no gaps.
RESULTS=""
if [ -s "$GAPS" ] && [ -d "$SESSION" ]; then
  log "running fetch-pdfs runner"
  node "$REPO/src/runner.mjs" --work "$GAPS" --out "/tmp/dr-pdfs-$DATE" \
    --recipes "$REPO/src/recipes" --session "$SESSION" \
    > "/tmp/dr-runner-$DATE.log" 2>&1 || log "runner exited non-zero (see /tmp/dr-runner-$DATE.log)"
  RESULTS="$(ls -t "$HOME"/.paperproof/runs/*/results.json 2>/dev/null | head -1)"
else
  log "no KAIST session or no gaps — skipping PDF fetch (paywalled items will queue to needs-login.md)"
fi

# 4. The pass itself: backup -> dry-run -> live (tag + metadata correction +
#    attach fetched PDFs). Atomic; rolls back on any error.
log "running daily-review pass"
if [ -n "$RESULTS" ]; then
  python3 -m daily_review.nightly --db "$DB" --state-dir "$STATE" --date "$DATE" \
    --limit "$LIMIT" --fetch-results "$RESULTS" || log "pass failed"
else
  python3 -m daily_review.nightly --db "$DB" --state-dir "$STATE" --date "$DATE" \
    --limit "$LIMIT" || log "pass failed"
fi

# 5. Relaunch Zotero.
log "relaunching Zotero"
open -a Zotero

# 6. Claude (subscription, READ-ONLY) summarises the night. OPTIONAL & non-fatal.
#    Auth: if a setup-token file exists, use it (most reliable for a background
#    job); otherwise fall back to the ambient login-keychain credentials — which
#    may or may not be readable from launchd. Either way, never API-billed
#    (no ANTHROPIC_API_KEY). If this step fails with an auth/keychain error, run
#    `claude setup-token` and drop the token in $TOKEN_FILE (see README).
TOKEN_FILE="$STATE/.claude-oauth-token"
REPORT="$STATE/reports/$DATE.md"
if [ -f "$REPORT" ]; then
  [ -f "$TOKEN_FILE" ] && export CLAUDE_CODE_OAUTH_TOKEN="$(cat "$TOKEN_FILE")"
  unset ANTHROPIC_API_KEY
  log "summarising with claude -p (subscription; token=$([ -f "$TOKEN_FILE" ] && echo yes || echo keychain))"
  # Pass the prompt via STDIN, not as a positional arg: --allowedTools accepts
  # multiple values and greedily swallows a trailing positional prompt, leaving
  # claude with no input ("Input must be provided ... when using --print").
  # Piping the prompt avoids that ambiguity entirely.
  SUMMARY_PROMPT="Read $REPORT and $STATE/lessons.md. In 3-4 sentences summarise tonight's daily-review run: \
counts (processed, corrections auto-applied, PDFs attached, items queued for review, needs-login), \
and call out anything that looks wrong or worth my attention. Output only the summary."
  printf '%s' "$SUMMARY_PROMPT" | claude -p --allowedTools "Read,Grep,Glob" \
    >> "$STATE/summaries-$DATE.md" 2>&1 \
    || log "claude summary failed (non-fatal) — if auth/keychain error, run 'claude setup-token' (README)"
fi

log "done"
