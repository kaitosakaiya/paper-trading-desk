#!/usr/bin/env bash
# Commit paper-simulation state back to main and retry push races.
# Usage: commit_state.sh cycle|daily
# Paper only. This script never reads or writes secrets.
set -euo pipefail

mode="${1:?usage: commit_state.sh cycle|daily}"
root="$(git rev-parse --show-toplevel)"
cd "$root"

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

if [[ "$mode" == "cycle" ]]; then
  git add -- \
    paper-trading/ledger.json \
    paper-trading/learn_runs.jsonl \
    paper-trading/learn_summary.json \
    paper-trading/fx_cache.json \
    paper-desk/exit-logger/trades_learn.jsonl \
    STATUS.md
  if [[ -f paper-trading/ohlc_cache.json ]]; then
    git add -- paper-trading/ohlc_cache.json
  fi
elif [[ "$mode" == "daily" ]]; then
  git add -- \
    paper-trading/learn_config.json \
    paper-trading/improve_log.md \
    reports
else
  echo "unknown mode: $mode" >&2
  exit 2
fi

if git diff --cached --quiet; then
  echo "no state changes to commit"
  exit 0
fi

if [[ "$mode" == "cycle" ]]; then
  summary="$(python3 - <<'PY'
import json
last = None
with open("paper-trading/learn_runs.jsonl", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            last = json.loads(line)
        except Exception:
            pass
if not last:
    print("paper: learn cycle")
else:
    print("paper: learn cycle %s (closed %s, opened %s, open %s)" % (
        last.get("at"), last.get("closed"), last.get("opened"), last.get("open_after")))
PY
)"
else
  day="$(TZ=Asia/Tokyo date +%F)"
  summary="paper: daily improve ${day}"
fi

git commit -m "${summary}" -m "Paper-only simulation state. No wallets, no exchange keys, no real orders."

branch="main"
for attempt in 1 2 3 4 5; do
  git fetch origin "$branch"
  if ! git rebase "origin/${branch}"; then
    git rebase --abort || true
    echo "rebase conflict on state files; not auto-resolving, so a bad merge cannot drop or duplicate trades" >&2
    exit 1
  fi
  if git push origin "HEAD:${branch}"; then
    echo "pushed on attempt ${attempt}"
    exit 0
  fi
  echo "push rejected (attempt ${attempt}), retrying" >&2
  sleep $((attempt * 5))
done

echo "failed to push state after 5 attempts" >&2
exit 1
