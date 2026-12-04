#!/usr/bin/env bash
# 從最新的預設分支建立 <name>_ws/worktree/<issue>/<slug>（#238；結構對齊 agent_harness，取代舊的 <name>_ws/.worktree/<分支>，#35、#26）
# 用法：worktree-add.sh <name_ws 目錄> <branch> [--issue <編號|用途名>] [--slug <名稱>]
#       worktree-add.sh <name_ws 目錄> --pr <編號> [--issue ..] [--slug ..]   審查他人 PR（需 GH_TOKEN，見 #99）
#       worktree-add.sh <name_ws 目錄> --check-path <路徑>                    只檢查路徑是否符合佈局（不建立任何東西）
# 佈局（硬規則，程式強制）：路徑必須是 <name_ws>/worktree/<issue>/<slug>，兩層固定（slug 這層即使只有一棵也要有）。
#   第一層是 issue 編號（沒有 issue 時用用途名，如 adr-0010）；第二層 slug 取分支描述的部分：
#   分支 fix/1073-review → worktree/1073/review；fix/42（沒有描述）→ worktree/42/fix；描述中的 / 轉為 -。
#   分支不含編號時必須明確給 --issue（可再給 --slug）；不符合規則的值一律拒絕。同 issue 的多棵 worktree 共用第一層資料夾。
#   WT_DIR_NAME 不再能改目錄名（設成 worktree 以外的值會被拒絕）。與 <name_ws>/.box 並存。
# 結束碼：0 成功；1 用法或前置條件錯誤；2 目錄名或分支衝突（含舊位置 .worktree/<分支> 已有同分支的 worktree）；
#         3 本機預設分支落後遠端；4 路徑或 issue／slug 不符合佈局
# 預設分支：WT_BASE 優先，否則取 src 的 origin/HEAD，取不到就報錯（不寫死 main，#185）。
# 本腳本不修改 src 的預設分支，也不使用 --force。
# 信任（#168）：設定環境變數 HERDR_TRACKS_CONFIG（設定檔路徑）時，建好 worktree 後呼叫 trust.py --auto-config；
# 是否真的寫入由設定檔 [trust] auto_worktrees 決定（預設不寫）。trust.py 位置可用 TRUST_PY 覆寫。失敗只警告，不影響建立。
set -u

die() { local code=$1; shift; echo "worktree-add: $*" >&2; exit "$code"; }

NAME_RE='^[A-Za-z0-9][A-Za-z0-9._-]*$'
EXAMPLE="正確例：<name>_ws/worktree/<issue>/<slug>，例如分支 fix/1073-review 對應 <name>_ws/worktree/1073/review"
layout_die() { die 4 "$1（路徑必須是 <name>_ws/worktree/<issue>/<slug> 兩層；$EXAMPLE）"; }

# 路徑是否符合佈局：<WS>/worktree/<issue>/<slug>，兩層、名稱僅限英數與 . _ -，不含 ..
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

# issue 與 slug：明確給的值優先（須合法）；否則由分支 <type>/<編號>[-<描述>] 推得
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
  T=$(printf '%s' "${BRANCH##*/}" | tr -c 'A-Za-z0-9._\n-' '-')   # 有 --issue 但分支不含編號：slug 取分支最後一段
fi
[ -n "$G" ] || [ "$ISSUE_SET" = 1 ] || die 1 "分支 '$BRANCH' 不含 issue 編號（期望 <type>/<編號>-<描述>）：請加 --issue <編號或用途名>（可再加 --slug <名稱>）；路徑會是 <name>_ws/worktree/<issue>/<slug>"
printf '%s' "$G" | grep -Eq "$NAME_RE" && printf '%s' "$T" | grep -Eq "$NAME_RE" || layout_die "issue '$G' 或 slug '$T' 不合法（僅限英數與 . _ -，且不可為空、不含 / 與 ..）"
TARGET="$WS/worktree/$G/$T"
check_layout "$TARGET"

# 基於最新的預設分支：本機落後遠端時中止（不替使用者改 src）
git -C "$SRC" fetch -q origin "$BASE" 2>/dev/null || die 1 "無法 fetch origin/$BASE"
BEHIND=$(git -C "$SRC" rev-list --count "$BASE..origin/$BASE" 2>/dev/null) || die 1 "找不到本機 $BASE 或 origin/$BASE（可用 WT_BASE 指定）"
if [ "$BEHIND" -gt 0 ]; then
  die 3 "src 的本機 $BASE 落後 origin/$BASE 共 $BEHIND 個提交；請先在 src 執行 git pull --ff-only 再重試"
fi

# 衝突：同名目錄已存在，一律報錯，不自動處理
if [ -e "$TARGET" ]; then
  die 2 "目錄名衝突：$TARGET 已存在（issue '$G' 的 slug '$T' 已被使用，請改用 --slug 指定另一個名稱）"
fi
# 過渡期：舊位置 <ws>/.worktree/<分支> 已有同分支的 worktree 時不重複建立
LEGACY="$WS/.worktree/${BRANCH//\//-}"
if [ -e "$LEGACY" ]; then
  die 2 "舊位置 $LEGACY 已有該分支的 worktree；請沿用或先以 worktree-prune.sh 清掉，新建一律使用 $TARGET"
fi
if [ -z "$PR" ] && git -C "$SRC" show-ref --verify --quiet "refs/heads/$BRANCH"; then
  die 2 "分支衝突：本機已有分支 '$BRANCH'"
fi

# 失敗時只移除自己新建的空 issue 資料夾（rmdir 非遞迴：已有其他 worktree 的資料夾不會被動到）
ISSUE_DIR="$WS/worktree/$G"
mkdir -p "$ISSUE_DIR"
fail() { rmdir "$ISSUE_DIR" 2>/dev/null; die "$@"; }
if [ -z "$PR" ]; then
  git -C "$SRC" worktree add -q -b "$BRANCH" "$TARGET" "$BASE" || fail 1 "建立 worktree 失敗"
else
  git -C "$SRC" worktree add -q --detach "$TARGET" "$BASE" || fail 1 "建立 worktree 失敗"
  (cd "$TARGET" && gh pr checkout "$PR") || { git -C "$SRC" worktree remove "$TARGET" 2>/dev/null; fail 1 "gh pr checkout $PR 失敗，已移除暫時的 worktree"; }
fi
if [ -n "${HERDR_TRACKS_CONFIG:-}" ]; then
  TRUST_PY="${TRUST_PY:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../herdr-tracks/shared/trust.py}"
  python3 "$TRUST_PY" --path "$TARGET" --role lead --auto-config "$HERDR_TRACKS_CONFIG" >&2 \
    || echo "worktree-add: 警告：trust 處理失敗（$TARGET 可能尚未信任，agent 第一次啟動會卡在信任提示）" >&2
fi
echo "$TARGET"
