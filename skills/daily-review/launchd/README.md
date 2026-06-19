# daily-review nightly scheduling (launchd) — issue #6

Runs daily-review locally on the Mac via `launchd` (Cowork is a cloud sandbox and
can't reach the local Zotero DB / app / KAIST session). **Hybrid design:** a shell
wrapper does the deterministic, atomic pipeline; `claude -p` is invoked only at the
end, read-only, to summarise — so it's billed to your Max subscription and never
drives the destructive steps.

Two agents:
- **`com.yij.kaist-login`** — 22:30, opens the headed KAIST login so you authenticate before bed.
- **`com.yij.daily-review`** — 23:00, runs the maintenance pass + Claude summary.

## One-time setup

### 1. (OPTIONAL) Subscription OAuth token for the nightly Claude summary
**Try without this first.** `claude -p` already works in your terminal by reading
your subscription login from the macOS login keychain. A `launchd` background job
*may* be able to read that same keychain item — if so, you need nothing here and
the summary just works (subscription-billed; you have no `ANTHROPIC_API_KEY`, so
it's never API credits).

The catch: a background job can't answer a keychain "allow access?" prompt, so the
summary step might fail/hang at night. If the launchd log shows an auth/keychain
error on the summary, mint a token that bypasses the keychain entirely:
```bash
claude setup-token          # states "requires Claude subscription"
mkdir -p ~/.paperproof/daily-review
printf '%s' '<paste-the-token>' > ~/.paperproof/daily-review/.claude-oauth-token
chmod 600 ~/.paperproof/daily-review/.claude-oauth-token
```
The token file is outside the repo and 600-only — never committed, never in the plist.
The maintenance pipeline (tagging, correction, PDF attach) runs regardless; only the
end-of-night AI summary depends on this.

### 2. Make the wrapper executable
```bash
chmod +x /Users/yij/devel/paperproof/skills/daily-review/launchd/run-nightly.sh
```

### 3. Install and load the two agents
```bash
cp /Users/yij/devel/paperproof/skills/daily-review/launchd/com.yij.kaist-login.plist  ~/Library/LaunchAgents/
cp /Users/yij/devel/paperproof/skills/daily-review/launchd/com.yij.daily-review.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.yij.kaist-login.plist
launchctl load ~/Library/LaunchAgents/com.yij.daily-review.plist
```

### 4. Verify
```bash
launchctl list | grep com.yij                      # both listed
claude /status                                     # confirms subscription auth (not API)
bash /Users/yij/devel/paperproof/skills/daily-review/launchd/run-nightly.sh   # dry one-off run now
tail -f ~/.paperproof/daily-review/launchd.log
```

## Keep the laptop awake 22:30–06:00
launchd won't fire while the Mac is asleep. As you already do for the 3:30am job,
keep it lid-open / on power overnight. Optional scheduled wake:
```bash
sudo pmset repeat wakeorpoweron MTWRFSU 22:25:00
```

## Notes / known boundaries
- **No hard 06:00 self-limit in code yet** — `LIMIT=200` in the wrapper bounds each
  night so it finishes well before morning. Raise it as you gain confidence.
- **First nights = backlog**: the library is cleared ~200 items/night in
  `dateModified` order; the long tail takes several nights (resumable).
- **Adjust times**: edit `Hour`/`Minute` in each plist, then
  `launchctl unload` + `load` it again.
- **Uninstall**: `launchctl unload ~/Library/LaunchAgents/com.yij.*.plist` then delete them.
- **Token rotation**: `claude setup-token` tokens last ~1 year; re-run step 1 to refresh.
