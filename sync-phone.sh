#!/usr/bin/env bash
set -euo pipefail
export GH_PROMPT_DISABLED=1 GIT_TERMINAL_PROMPT=0
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if [[ -n $(git status --porcelain) ]]; then
  echo '工作区有未提交变更，请先核对后再同步。' >&2
  exit 1
fi
repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
branch=$(gh repo view "$repo" --json defaultBranchRef --jq .defaultBranchRef.name)
if [[ $(git branch --show-current) != "$branch" ]]; then
  echo '请在仓库默认分支运行。' >&2
  exit 1
fi
git fetch origin "refs/heads/$branch"
git merge --ff-only FETCH_HEAD
if [[ $(git rev-parse HEAD) != $(git rev-parse FETCH_HEAD) ]]; then
  echo '本地有未推送提交，请先核对；不会自动推送无关提交。' >&2
  exit 1
fi
export KL8_CLOSED
KL8_CLOSED=$(gh variable list --repo "$repo" --json name,value --jq '.[] | select(.name == "KL8_CLOSED") | .value')
python3 -B tom.py --persist --record-sync
python3 -B tom.py --from-ledger
git add -- store
git diff --cached --check
receipt_changed=false
if ! git diff --cached --quiet -- store/receipt.json; then
  receipt_changed=true
fi
if ! git diff --cached --quiet; then
  python3 -B - <<'PY'
import json, subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

paths = subprocess.check_output(['git', 'diff', '--cached', '--name-only', '--diff-filter=A', '-z', '--', 'store/locks/'])
for raw in paths.split(b'\0'):
    if raw:
        lock = json.loads(Path(raw.decode()).read_text(encoding='utf-8'))
        if datetime.now(timezone.utc) + timedelta(minutes=1) >= datetime.fromisoformat(lock['cutoff_at']):
            raise SystemExit('临近开奖截止，停止推送新锁号；请核对本地变更后再同步。')
PY
  git commit -m 'Sync official KL8 results from authorized device'
  git push origin "HEAD:refs/heads/$branch"
fi
if [[ "$receipt_changed" == 'true' ]]; then
  echo '已推送核验回执，GitHub Actions 将自动发布。'
else
  gh workflow run pages.yml --repo "$repo" --ref "$branch" -f from_ledger=true
  echo '回执无变化，已手动触发重新发布。'
fi
printf '发布进度：https://github.com/%s/actions/workflows/pages.yml\n' "$repo"
