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

### 1. Mint a subscription-tied OAuth token (so the headless job bills your Max plan)
A scheduled job can't do an interactive browser login. Generate a long-lived token
(this uses your subscription, NOT API credits — you have no `ANTHROPIC_API_KEY` set,
which is correct):
```bash
claude setup-token
mkdir -p ~/.paperproof/daily-review
printf '%s' '<paste-the-token>' > ~/.paperproof/daily-review/.claude-oauth-token
chmod 600 ~/.paperproof/daily-review/.claude-oauth-token
```
The token file is outside the repo and 600-only — never committed, never in the plist.
(Skip this step if you don't want the nightly Claude summary; the pipeline still runs.)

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
