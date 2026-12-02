#!/usr/bin/env bash
# 清理已併入 main 的 worktree 與本機分支（#36，佈局見 #26）
# 用法：worktree-prune.sh <name_ws> [--dry-run]
#       worktree-prune.sh <name_ws> --branch <分支> [--closed-unmerged] [--dry-run]
# 判斷依據：git branch --merged main（只用 merge commit 合併，見 #8）
# 安全條件：有未提交變更或未推送提交的 worktree 不刪，輸出警告。
# --closed-unmerged：PR 關閉但未合併時的手動清理（唯一會用 branch -D 的情形，仍遵守上面的安全條件）。
# 只處理 <name_ws>/<WT_DIR_NAME>（預設 .worktree）底下的 worktree，從不動 src 與 main。
set -u

BASE="${WT_BASE:-main}"
WT_DIR="${WT_DIR_NAME:-.worktree}"
die() { local code=$1; shift; echo "worktree-prune: $*" >&2; exit "$code"; }

[ $# -ge 1 ] || die 1 "用法：worktree-prune.sh <name_ws> [--dry-run] [--branch <分支> [--closed-unmerged]]"
WS=$1; shift
DRY=0; ONLY=""; CLOSED=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --branch) shift; [ $# -gt 0 ] || die 1 "--branch 需要分支名"; ONLY=$1 ;;
    --closed-unmerged) CLOSED=1 ;;
    *) die 1 "未知參數：$1" ;;
  esac
  shift
done

SRC="$WS/src"
[ -e "$SRC/.git" ] || die 1 "找不到 $SRC（需要 <name>_ws/src 的 git 工作樹）"
ROOT="$(cd "$WS" && pwd -P)/$WT_DIR/"
[ "$CLOSED" = 0 ] || [ -n "$ONLY" ] || die 1 "--closed-unmerged 必須搭配 --branch"

MERGED=$(git -C "$SRC" branch --merged "$BASE" --format='%(refname:short)')
is_merged() { printf '%s\n' "$MERGED" | grep -Fxq -- "$1"; }

# 列出 .worktree 底下的 worktree：每行「路徑<TAB>分支」
list_wts() {
  git -C "$SRC" worktree list --porcelain | awk -v root="$ROOT" '
    /^worktree / { path=substr($0,10); br="" }
    /^branch refs\/heads\// { br=substr($0,19) }
    /^$/ { if (index(path, root)==1 && br!="") print path "\t" br; path=""; br="" }
    END { if (index(path, root)==1 && br!="") print path "\t" br }'
}

removed=0; kept=0; found=0
while IFS=$'\t' read -r path branch; do
  [ -n "$path" ] || continue
  [ "$branch" != "$BASE" ] || continue
  if [ -n "$ONLY" ]; then
    [ "$branch" = "$ONLY" ] || continue
    found=1
    if ! is_merged "$branch" && [ "$CLOSED" = 0 ]; then
      die 1 "分支 '$branch' 尚未併入 $BASE；PR 關閉未合併請加 --closed-unmerged"
    fi
  else
    is_merged "$branch" || continue
  fi

  if [ -n "$(git -C "$path" status --porcelain 2>/dev/null)" ]; then
    echo "警告：$path（$branch）有未提交變更，不刪除" >&2; kept=$((kept+1)); continue
  fi
  if [ "$(git -C "$SRC" rev-list "$branch" --not --remotes | wc -l)" -gt 0 ]; then
    echo "警告：$path（$branch）有未推送的提交，不刪除" >&2; kept=$((kept+1)); continue
  fi

  if [ "$DRY" = 1 ]; then
    echo "將刪除：$path（分支 $branch）"; continue
  fi
  git -C "$SRC" worktree remove "$path" || { echo "警告：移除 $path 失敗，保留" >&2; kept=$((kept+1)); continue; }
  if is_merged "$branch"; then
    git -C "$SRC" branch -d "$branch" >/dev/null || echo "警告：刪除本機分支 $branch 失敗" >&2
  else
    git -C "$SRC" branch -D "$branch" >/dev/null || echo "警告：刪除本機分支 $branch 失敗" >&2
  fi
  echo "已刪除：$path（分支 $branch）"; removed=$((removed+1))
done < <(list_wts)

[ -z "$ONLY" ] || [ "$found" = 1 ] || die 1 "找不到分支 '$ONLY' 的 worktree"
[ "$DRY" = 1 ] || git -C "$SRC" worktree prune
echo "完成：刪除 $removed 個，保留 $kept 個"
