#!/usr/bin/env bash
# 從最新的預設分支建立 <name>_ws/.worktree/<branch>（#35，佈局見 #26；目錄名依 owner 決定為 .worktree）
# 目錄名可用環境變數 WT_DIR_NAME 覆寫（預設 .worktree）
# 用法：worktree-add.sh <name_ws 目錄> <branch>
#       worktree-add.sh <name_ws 目錄> --pr <編號>   審查他人 PR（需 GH_TOKEN，見 #99）
# 結束碼：0 成功；1 用法或前置條件錯誤；2 目錄名或分支衝突；3 本機預設分支落後遠端
# 預設分支：WT_BASE 優先，否則取 src 的 origin/HEAD，取不到就報錯（不寫死 main，#185）。
# 本腳本不修改 src 的預設分支，也不使用 --force。
# 信任（#168）：設定環境變數 HERDR_TRACKS_CONFIG（設定檔路徑）時，建好 worktree 後呼叫 trust.py --auto-config；
# 是否真的寫入由設定檔 [trust] auto_worktrees 決定（預設不寫）。trust.py 位置可用 TRUST_PY 覆寫。失敗只警告，不影響建立。
set -u

WT_DIR="${WT_DIR_NAME:-.worktree}"
die() { local code=$1; shift; echo "worktree-add: $*" >&2; exit "$code"; }

[ $# -ge 2 ] || die 1 "用法：worktree-add.sh <name_ws> <branch> | --pr <編號>"
WS=$1; shift
SRC="$WS/src"
[ -e "$SRC/.git" ] || die 1 "找不到 $SRC（需要 <name>_ws/src 的 git 工作樹）"
# 預設分支（#185）：WT_BASE 優先；否則取 src 的 origin/HEAD；取不到就報錯，不猜 main。
resolve_base() {
  if [ -n "${WT_BASE:-}" ]; then printf '%s\n' "$WT_BASE"; return 0; fi
  local ref
  ref=$(git -C "$SRC" symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null) || return 1
  [ -n "$ref" ] || return 1
  printf '%s\n' "${ref#origin/}"
}
BASE_HINT="無法判定預設分支：請設定環境變數 WT_BASE=<分支>，或在 src 執行 git remote set-head origin -a"
BASE=$(resolve_base) || die 1 "$BASE_HINT"

PR=""
if [ "$1" = "--pr" ]; then
  [ $# -eq 2 ] || die 1 "--pr 需要 PR 編號"
  PR=$2
  [ -n "${GH_TOKEN:-}" ] || die 1 "--pr 需要明確帳號：請先設定 GH_TOKEN=\$(gh auth token --user <帳號>)"
  BRANCH=$(cd "$SRC" && gh pr view "$PR" --json headRefName --jq .headRefName) || die 1 "取不到 PR $PR 的分支名"
  [ -n "$BRANCH" ] || die 1 "PR $PR 沒有分支名"
else
  BRANCH=$1
fi

# 基於最新的預設分支：本機落後遠端時中止（不替使用者改 src）
git -C "$SRC" fetch -q origin "$BASE" 2>/dev/null || die 1 "無法 fetch origin/$BASE"
BEHIND=$(git -C "$SRC" rev-list --count "$BASE..origin/$BASE" 2>/dev/null) || die 1 "找不到本機 $BASE 或 origin/$BASE（可用 WT_BASE 指定）"
if [ "$BEHIND" -gt 0 ]; then
  die 3 "src 的本機 $BASE 落後 origin/$BASE 共 $BEHIND 個提交；請先在 src 執行 git pull --ff-only 再重試"
fi

DIRNAME=${BRANCH//\//-}
TARGET="$WS/$WT_DIR/$DIRNAME"

# 衝突：同名目錄已存在（含 feat/foo 與 feat-foo 轉換後相同），一律報錯，不自動處理
if [ -e "$TARGET" ]; then
  die 2 "目錄名衝突：$TARGET 已存在（分支名 '$BRANCH' 轉換後與既有目錄相同）"
fi
if [ -z "$PR" ] && git -C "$SRC" show-ref --verify --quiet "refs/heads/$BRANCH"; then
  die 2 "分支衝突：本機已有分支 '$BRANCH'"
fi

mkdir -p "$WS/$WT_DIR"
if [ -z "$PR" ]; then
  git -C "$SRC" worktree add -q -b "$BRANCH" "$TARGET" "$BASE" || die 1 "建立 worktree 失敗"
else
  git -C "$SRC" worktree add -q --detach "$TARGET" "$BASE" || die 1 "建立 worktree 失敗"
  (cd "$TARGET" && gh pr checkout "$PR") || { git -C "$SRC" worktree remove "$TARGET" 2>/dev/null; die 1 "gh pr checkout $PR 失敗，已移除暫時的 worktree"; }
fi
if [ -n "${HERDR_TRACKS_CONFIG:-}" ]; then
  TRUST_PY="${TRUST_PY:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../herdr-tracks/tools/trust.py}"
  python3 "$TRUST_PY" --path "$TARGET" --role lead --auto-config "$HERDR_TRACKS_CONFIG" >&2 \
    || echo "worktree-add: 警告：trust 處理失敗（$TARGET 可能尚未信任，agent 第一次啟動會卡在信任提示）" >&2
fi
echo "$TARGET"
