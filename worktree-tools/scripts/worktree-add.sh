#!/usr/bin/env bash
set -u

die() { local code=$1; shift; echo "worktree-add: $*" >&2; exit "$code"; }

NAME_RE='^[A-Za-z0-9][A-Za-z0-9._-]*$'
EXAMPLE="正確例：<name>_ws/worktree/<issue>/<slug>，例如分支 fix/1073-review 對應 <name>_ws/worktree/1073/review"
layout_die() { die 4 "$1（路徑必須是 <name>_ws/worktree/<issue>/<slug> 兩層；$EXAMPLE）"; }

check_layout() {
  local path=$1 rest g s
  case "$path" in "$WS/worktree/"*) ;; *) layout_die "路徑 '$path' 不在 $WS/worktree/ 底下" ;; esac
  rest=${path#"$WS/worktree/"}
  g=${rest%%/*}
  [ "$g" != "$rest" ] || layout_die "路徑 '$path' 只有一層（缺少 slug 這一層）"
  s=${rest#*/}
  case "$s" in */*) layout_die "路徑 '$path' 超過兩層" ;; esac
  printf '%s' "$g" | grep -Eq "$NAME_RE" && [ "$g" != "." ] && [ "$g" != ".." ] || layout_die "路徑 '$path' 的 issue 層 '$g' 不合法"
  printf '%s' "$s" | grep -Eq "$NAME_RE" && [ "$s" != ".." ] || layout_die "路徑 '$path' 的 slug 層 '$s' 不合法"
  case "$g$s" in *..*) layout_die "路徑 '$path' 含 .." ;; esac
}

[ $# -ge 2 ] || die 1 "用法：worktree-add.sh <name_ws> <branch> [--issue N] [--slug S] | --pr <編號> | --check-path <路徑>"
WS=$1; shift
WS=${WS%/}
if [ "${WT_DIR_NAME:-worktree}" != "worktree" ]; then
  layout_die "不支援以 WT_DIR_NAME='$WT_DIR_NAME' 改目錄名"
fi

if [ "$1" = "--check-path" ]; then
  [ $# -eq 2 ] || die 1 "--check-path 需要一個路徑"
  check_layout "$2"
  exit 0
fi

TGT_REC="$WS/.herdr-tracks/settings/target_dir.json"
if [ -e "$TGT_REC" ]; then
  TGT=$(python3 -I -c 'import json,sys
d=json.load(open(sys.argv[1], encoding="utf-8"))
print(d["value"] if isinstance(d, dict) and d.get("key") == "target_dir" and isinstance(d.get("value"), str) else "")' "$TGT_REC" 2>/dev/null) \
    || die 1 "讀不到目標 repo 紀錄 $TGT_REC"
else
  TGT=src
fi
case "$TGT" in worktree|.worktree|.box|.herdr-tracks|.agents|.claude|.codex|.github|*..*) TGT="" ;; esac
printf '%s' "$TGT" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9._-]*$' || die 1 "目標 repo 紀錄不合法：$TGT_REC"
SRC="$WS/$TGT"
[ -e "$SRC/.git" ] || die 1 "找不到 $SRC（需要 <name>_ws 底下目標 repo 的 git 工作樹，見 $TGT_REC）"
resolve_base() {
  if [ -n "${WT_BASE:-}" ]; then printf '%s\n' "$WT_BASE"; return 0; fi
  local ref
  ref=$(git -C "$SRC" symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null) || return 1
  [ -n "$ref" ] || return 1
  printf '%s\n' "${ref#origin/}"
}
BASE_HINT="無法判定預設分支：請設定環境變數 WT_BASE=<分支>，或在 src 執行 git remote set-head origin -a"
BASE=$(resolve_base) || die 1 "$BASE_HINT"

PR=""; BRANCH=""; ISSUE_SET=0; ISSUE=""; SLUG_SET=0; SLUG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --pr) shift; [ $# -gt 0 ] || die 1 "--pr 需要 PR 編號"; PR=$1 ;;
    --issue) shift; [ $# -gt 0 ] || die 1 "--issue 需要值"; ISSUE=$1; ISSUE_SET=1 ;;
    --slug) shift; [ $# -gt 0 ] || die 1 "--slug 需要值"; SLUG=$1; SLUG_SET=1 ;;
    -*) die 1 "未知參數：$1" ;;
    *) [ -z "$BRANCH" ] || die 1 "多餘的參數：$1"; BRANCH=$1 ;;
  esac
  shift
done

if [ -n "$PR" ]; then
  [ -z "$BRANCH" ] || die 1 "--pr 不能同時指定分支"
  [ -n "${GH_TOKEN:-}" ] || die 1 "--pr 需要明確帳號：請先設定 GH_TOKEN=\$(gh auth token --user <帳號>)"
  BRANCH=$(cd "$SRC" && gh pr view "$PR" --json headRefName --jq .headRefName) || die 1 "取不到 PR $PR 的分支名"
  [ -n "$BRANCH" ] || die 1 "PR $PR 沒有分支名"
else
  [ -n "$BRANCH" ] || die 1 "需要分支名"
fi

D_ISSUE=""; D_SLUG=""
if [[ "$BRANCH" =~ ^([^/]+)/([0-9]+)(-(.+))?$ ]]; then
  D_ISSUE=${BASH_REMATCH[2]}
  D_SLUG=${BASH_REMATCH[4]:-${BASH_REMATCH[1]}}
  D_SLUG=${D_SLUG//\//-}
  D_SLUG=$(printf '%s' "$D_SLUG" | tr -c 'A-Za-z0-9._\n-' '-')
fi
if [ "$ISSUE_SET" = 1 ]; then G=$ISSUE; else G=$D_ISSUE; fi
if [ "$SLUG_SET" = 1 ]; then T=$SLUG; elif [ -n "$D_SLUG" ]; then T=$D_SLUG
else
  T=$(printf '%s' "${BRANCH##*/}" | tr -c 'A-Za-z0-9._\n-' '-')
fi
[ -n "$G" ] || [ "$ISSUE_SET" = 1 ] || die 1 "分支 '$BRANCH' 不含 issue 編號（期望 <type>/<編號>-<描述>）：請加 --issue <編號或用途名>（可再加 --slug <名稱>）；路徑會是 <name>_ws/worktree/<issue>/<slug>"
printf '%s' "$G" | grep -Eq "$NAME_RE" && printf '%s' "$T" | grep -Eq "$NAME_RE" || layout_die "issue '$G' 或 slug '$T' 不合法（僅限英數與 . _ -，且不可為空、不含 / 與 ..）"
TARGET="$WS/worktree/$G/$T"
check_layout "$TARGET"

for attempt in 1 2 3; do
  error=$(git -C "$SRC" fetch -q origin "$BASE" 2>&1) && break
  [[ "$error" == *"fetching ref refs/remotes/origin/$BASE failed: incorrect old value provided"* ]] || die 1 "無法 fetch origin/$BASE"
  (( attempt < 3 )) || die 1 "無法 fetch origin/$BASE：$error"
  sleep 1
done
BEHIND=$(git -C "$SRC" rev-list --count "$BASE..origin/$BASE" 2>/dev/null) || die 1 "找不到本機 $BASE 或 origin/$BASE（可用 WT_BASE 指定）"
START=$BASE
if [ "$BEHIND" -gt 0 ]; then
  START="origin/$BASE"
  echo "worktree-add: 警告：src 的本機 $BASE 落後 origin/$BASE 共 $BEHIND 個提交；改從 origin/$BASE 建立，src 不變動" >&2
fi

if [ -e "$TARGET" ]; then
  die 2 "目錄名衝突：$TARGET 已存在（issue '$G' 的 slug '$T' 已被使用，請改用 --slug 指定另一個名稱）"
fi
LEGACY="$WS/.worktree/${BRANCH//\//-}"
if [ -e "$LEGACY" ]; then
  die 2 "舊位置 $LEGACY 已有該分支的 worktree；請沿用或先以 worktree-prune.sh 清掉，新建一律使用 $TARGET"
fi
if [ -z "$PR" ] && git -C "$SRC" show-ref --verify --quiet "refs/heads/$BRANCH"; then
  die 2 "分支衝突：本機已有分支 '$BRANCH'"
fi

ISSUE_DIR="$WS/worktree/$G"
mkdir -p "$ISSUE_DIR"
fail() { rmdir "$ISSUE_DIR" 2>/dev/null; die "$@"; }
if [ -z "$PR" ]; then
  git -C "$SRC" worktree add -q --no-track -b "$BRANCH" "$TARGET" "$START" || fail 1 "建立 worktree 失敗"
else
  git -C "$SRC" worktree add -q --detach "$TARGET" "$START" || fail 1 "建立 worktree 失敗"
  (cd "$TARGET" && gh pr checkout "$PR") || { git -C "$SRC" worktree remove "$TARGET" 2>/dev/null; fail 1 "gh pr checkout $PR 失敗，已移除暫時的 worktree"; }
fi
if [ -n "${HERDR_TRACKS_CONFIG:-}" ]; then
  if [ -z "${TRUST_PY:-}" ]; then
    TOOLS_PARENT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
    TRUST_PY="$TOOLS_PARENT/herdr-tracks/shared/trust.py"
    [ -f "$TRUST_PY" ] || TRUST_PY="$TOOLS_PARENT/shared/trust.py"
  fi
  python3 "$TRUST_PY" --path "$TARGET" --role lead --auto-config "$HERDR_TRACKS_CONFIG" >&2 \
    || echo "worktree-add: 警告：trust 處理失敗（$TARGET 可能尚未信任，agent 第一次啟動會卡在信任提示）" >&2
fi
echo "$TARGET"
