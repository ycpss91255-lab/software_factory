#!/usr/bin/env bash
# 從最新 main 建立 <name>_ws/.worktree/<branch>（#35，佈局見 #26；目錄名依 owner 決定為 .worktree）
# 目錄名可用環境變數 WT_DIR_NAME 覆寫（預設 .worktree）
# 用法：worktree-add.sh <name_ws 目錄> <branch>
#       worktree-add.sh <name_ws 目錄> --pr <編號>   審查他人 PR（需 GH_TOKEN，見 #99）
# 結束碼：0 成功；1 用法或前置條件錯誤；2 目錄名或分支衝突；3 本機 main 落後遠端
# 本腳本不修改 src 的 main，也不使用 --force。
set -u

BASE="${WT_BASE:-main}"
WT_DIR="${WT_DIR_NAME:-.worktree}"
die() { local code=$1; shift; echo "worktree-add: $*" >&2; exit "$code"; }

[ $# -ge 2 ] || die 1 "用法：worktree-add.sh <name_ws> <branch> | --pr <編號>"
WS=$1; shift
SRC="$WS/src"
[ -e "$SRC/.git" ] || die 1 "找不到 $SRC（需要 <name>_ws/src 的 git 工作樹）"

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

# 基於最新 main：本機 main 落後遠端時中止（不替使用者改 src）
git -C "$SRC" fetch -q origin "$BASE" 2>/dev/null || die 1 "無法 fetch origin/$BASE"
BEHIND=$(git -C "$SRC" rev-list --count "$BASE..origin/$BASE" 2>/dev/null) || die 1 "找不到本機 $BASE 或 origin/$BASE"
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
echo "$TARGET"
