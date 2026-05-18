#!/usr/bin/env bash
# release.sh — version-aware sync from plugin source to Claude cache
# Usage: bash scripts/release.sh [--bump patch|minor|major]
set -euo pipefail

PLUGIN_JSON=".claude-plugin/plugin.json"
INSTALLED_JSON="$HOME/.claude/plugins/installed_plugins.json"
CACHE_BASE="$HOME/.claude/plugins/cache/local-plugins"
PLUGIN_NAME=$(python3 -c "import json; print(json.load(open('$PLUGIN_JSON'))['name'])")
VERSION=$(python3 -c "import json; print(json.load(open('$PLUGIN_JSON'))['version'])")

BUMPED=false

# Optional version bump
if [ "${1:-}" = "--bump" ]; then
  BUMPED=true
  BUMP="${2:-patch}"
  IFS='.' read -r MAJOR MINOR PATCH <<< "$VERSION"
  case "$BUMP" in
    major) MAJOR=$((MAJOR+1)); MINOR=0; PATCH=0 ;;
    minor) MINOR=$((MINOR+1)); PATCH=0 ;;
    patch) PATCH=$((PATCH+1)) ;;
    *) echo "Unknown bump type: $BUMP (use patch|minor|major)"; exit 1 ;;
  esac
  VERSION="$MAJOR.$MINOR.$PATCH"
  # Update plugin.json and package.json
  python3 - << PYEOF
import json, re
for path in ["$PLUGIN_JSON", "package.json"]:
    d = json.load(open(path))
    d["version"] = "$VERSION"
    json.dump(d, open(path, "w"), indent=2)
    print(f"  bumped {path} → $VERSION")
PYEOF
  git add package.json "$PLUGIN_JSON"
  git commit -m "chore: release v${VERSION}"
fi

DEST="$CACHE_BASE/$PLUGIN_NAME/$VERSION"
echo "Syncing $PLUGIN_NAME v$VERSION → $DEST"
mkdir -p "$DEST"
rsync -av --delete \
  --exclude=.git \
  --exclude=node_modules \
  --exclude=scripts \
  ./ "$DEST/"

# Update installed_plugins.json
GIT_SHA=$(git rev-parse --short HEAD 2>/dev/null || echo "local")
NOW=$(date -u +%Y-%m-%dT%H:%M:%S.000Z)
python3 - << PYEOF
import json, os

path = os.path.expanduser("$INSTALLED_JSON")
data = json.load(open(path))
key = "${PLUGIN_NAME}@local-plugins"
data["plugins"][key] = [{
    "scope": "user",
    "installPath": "$DEST",
    "version": "$VERSION",
    "installedAt": data["plugins"].get(key, [{}])[0].get("installedAt", "$NOW"),
    "lastUpdated": "$NOW",
    "gitCommitSha": "$GIT_SHA",
}]
tmp = path + ".tmp"
json.dump(data, open(tmp, "w"), indent=4)
os.replace(tmp, path)
print(f"  updated installed_plugins.json: {key} → $VERSION")
PYEOF

echo "✓ Done. Restart Claude Code to pick up changes."

if [ "$BUMPED" = "true" ]; then
  if git remote get-url origin &>/dev/null && git ls-remote --tags origin "refs/tags/v$VERSION" | grep -q .; then
    echo "ERROR: tag v$VERSION already exists on remote." >&2
    exit 1
  fi
  git tag "v$VERSION"
  echo "  tagged v$VERSION"
  if git remote get-url origin &>/dev/null; then
    git push origin "v$VERSION"
    echo "  pushed tag v$VERSION to origin"
  fi
fi
