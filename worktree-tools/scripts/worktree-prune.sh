#!/usr/bin/env bash
# 清理已併入預設分支的 worktree 與本機分支（#36，佈局見 #26）
# 用法：worktree-prune.sh <name_ws> [--dry-run]
#       worktree-prune.sh <name_ws> --branch <分支> [--closed-unmerged] [--dry-run]
#       worktree-prune.sh <name_ws> --issue <編號> [--dry-run]
# 判斷依據：git branch --merged <預設分支>（只用 merge commit 合併，見 #8）；預設分支由 WT_BASE 或 origin/HEAD 決定，不寫死 main（#185）
#   本機預設分支常未 pull（#372）：已併入 origin/<預設分支> 也算已併入（本工具不 fetch；cleanup.py 判定前先 fetch）
# 安全條件：有未提交變更或未推送提交的 worktree 不刪，輸出警告。
# --closed-unmerged：PR 關閉但未合併時的手動清理（會用 branch -D，仍遵守上面的安全條件；另一個 -D 情形是只併入 origin/<預設分支>，#372）。
# 佈局（#238）：<name_ws>/worktree/<issue>/<slug>/（新）；過渡期也處理舊的 <name_ws>/.worktree/<分支>（舊根目錄名可用 WT_DIR_NAME 覆寫）。
#   --issue <編號>：同 issue 整個資料夾一次清理（含舊佈局中分支屬於該 issue 的 worktree）；未併入、有未提交或未推送的照樣保留。
#   --issue 也會處理該資料夾下 detached 的樹（例如 tester 的驗證樹；沒有分支可刪，仍守未提交與未推送條件）。舊結構的輸出行加註「舊結構」。
#   issue 資料夾清空後以 rmdir 移除（只移除空資料夾，不遞迴刪除；移除後驗證路徑已不存在）。
# 只處理上述兩個根目錄底下的 worktree，從不動 src 與預設分支。
# 穩健化（#161）：不用 rm、不問互動式提示；每個 git 刪除動作都有逾時（WT_TIMEOUT 秒，預設 60），逾時就保留並回報，
#   絕不無限等待；被鎖定的 worktree 不動；目錄已消失的登記直接清掉；移除前先補寫入權限（唯讀檔案不會讓刪除卡一半）。
#   順序：移除 worktree → 刪本機分支 → 最後 prune；單一 worktree 失敗不中止其餘。
set -u
export GIT_TERMINAL_PROMPT=0

NEW_DIR="worktree"                      # 新佈局的根目錄（#238），固定
LEGACY_DIR="${WT_DIR_NAME:-.worktree}"  # 舊佈局的根目錄（過渡期相容）
TMO="${WT_TIMEOUT:-60}"
# 以逾時執行；沒有 timeout 指令時直接執行。逾時的結束碼為 124。
tmo() { if command -v timeout >/dev/null 2>&1; then timeout -k 2 "$TMO" "$@"; else "$@"; fi; }
die() { local code=$1; shift; echo "worktree-prune: $*" >&2; exit "$code"; }

[ $# -ge 1 ] || die 1 "用法：worktree-prune.sh <name_ws> [--dry-run] [--branch <分支> [--closed-unmerged] | --issue <編號>]"
WS=$1; shift
DRY=0; ONLY=""; CLOSED=0; ISSUE=""; ISSUE_SET=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --branch) shift; [ $# -gt 0 ] || die 1 "--branch 需要分支名"; ONLY=$1 ;;
    --issue) shift; [ $# -gt 0 ] || die 1 "--issue 需要編號"; ISSUE=$1; ISSUE_SET=1 ;;
    --closed-unmerged) CLOSED=1 ;;
    *) die 1 "未知參數：$1" ;;
  esac
  shift
done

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
WSP="$(cd "$WS" && pwd -P)"
ROOT="$WSP/$NEW_DIR/"; LROOT="$WSP/$LEGACY_DIR/"
[ "$CLOSED" = 0 ] || [ -n "$ONLY" ] || die 1 "--closed-unmerged 必須搭配 --branch"
if [ "$ISSUE_SET" = 1 ]; then
  [ -z "$ONLY" ] || die 1 "--issue 與 --branch 不能同時使用"
  [ "$CLOSED" = 0 ] || die 1 "--closed-unmerged 只能搭配 --branch（整組清理不強刪未併入的分支）"
  # issue 資料夾名：純數字，或沒有 issue 時的用途名（小寫英數與 . _ -，不含路徑分隔）
  printf '%s' "$ISSUE" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9._-]*$' || die 1 "--issue 必須是 issue 編號或用途名（不含 / 與 ..）：'$ISSUE'"
  case "$ISSUE" in *..*) die 1 "--issue 不可含 ..：'$ISSUE'" ;; esac
fi

MERGED=$(git -C "$SRC" branch --merged "$BASE" --format='%(refname:short)')
# 已併入遠端追蹤分支 origin/<預設分支> 的分支（#372）；沒有該 ref 時為空
MERGED_ORIGIN=""
if git -C "$SRC" rev-parse --verify -q "refs/remotes/origin/$BASE" >/dev/null; then
  MERGED_ORIGIN=$(git -C "$SRC" branch --merged "refs/remotes/origin/$BASE" --format='%(refname:short)')
fi
is_merged_origin() { [ -n "$MERGED_ORIGIN" ] && printf '%s\n' "$MERGED_ORIGIN" | grep -Fxq -- "$1"; }
is_merged() { printf '%s\n' "$MERGED" | grep -Fxq -- "$1" || is_merged_origin "$1"; }

# 該 worktree 是否被 git worktree lock 鎖定；有的話輸出原因（可為空字串）並回傳 0
locked_reason() {
  git -C "$SRC" worktree list --porcelain | awk -v p="$1" '
    /^worktree / { cur=substr($0,10) }
    cur==p && /^locked/ { sub(/^locked ?/,""); print; found=1 }
    END { exit found?0:1 }'
}

# 列出新舊兩個根目錄底下的 worktree：每行「路徑<TAB>分支」；新佈局下 detached 的樹（例如 tester 的驗證樹）分支欄為空
list_wts() {
  git -C "$SRC" worktree list --porcelain | awk -v r1="$ROOT" -v r2="$LROOT" '
    function emit() { if (index(path, r1)==1 || (index(path, r2)==1 && br!="")) print path "\t" br }
    /^worktree / { path=substr($0,10); br="" }
    /^branch refs\/heads\// { br=substr($0,19) }
    /^$/ { emit(); path=""; br="" }
    END { emit() }'
}

# 該 worktree 是否屬於 --issue 指定的整組：新佈局看第一層資料夾；舊佈局看分支描述的編號（<type>/<編號>-… 或 <type>/<編號>）
in_issue() {
  case "$1" in
    "$ROOT$ISSUE"/*) return 0 ;;
    "$LROOT"*) printf '%s\n' "$2" | grep -Eq "^[^/]+/$ISSUE(-.*)?$" ;;
    *) return 1 ;;
  esac
}

# 移除已清空的 issue 資料夾（新佈局 <ws>/worktree/<issue>）：只用 rmdir（非空就不動，不遞迴刪除），移除後驗證路徑已不存在
rm_empty_issue_dir() {
  local d; d=$(dirname "$1")
  case "$d" in "$ROOT"*) ;; *) return 0 ;; esac
  [ "$d/" != "$ROOT" ] || return 0
  [ -d "$d" ] || return 0
  if [ -z "$(ls -A "$d" 2>/dev/null)" ]; then
    [ "$DRY" = 1 ] && return 0
    rmdir "$d" 2>/dev/null
    if [ -e "$d" ]; then echo "警告：空的 issue 資料夾 $d 移除後仍存在" >&2; else echo "已移除空資料夾：$d"; fi
  fi
}

removed=0; kept=0; found=0
while IFS=$'\t' read -r path branch; do
  [ -n "$path" ] || continue
  [ "$branch" != "$BASE" ] || continue
  DETACHED=0
  if [ -z "$branch" ]; then
    # detached 的樹（沒有分支可刪）：只在 --issue 整組清理、且位於該 issue 資料夾下時處理
    [ "$ISSUE_SET" = 1 ] || continue
    case "$path" in "$ROOT$ISSUE"/*) ;; *) continue ;; esac
    DETACHED=1
  fi
  # 輸出用的描述：分支（或分離 HEAD），過渡期的舊結構加註
  if [ "$DETACHED" = 1 ]; then desc="分離 HEAD"; else desc="分支 $branch"; fi
  case "$path" in "$LROOT"*) desc="$desc，舊結構" ;; esac
  if [ "$ISSUE_SET" = 1 ]; then
    if [ "$DETACHED" = 0 ]; then in_issue "$path" "$branch" || continue; fi
    found=1
    if [ "$DETACHED" = 0 ] && ! is_merged "$branch"; then
      echo "警告：$path（$desc）尚未併入 $BASE，不刪除" >&2; kept=$((kept+1)); continue
    fi
  elif [ -n "$ONLY" ]; then
    [ "$branch" = "$ONLY" ] || continue
    found=1
    if ! is_merged "$branch" && [ "$CLOSED" = 0 ]; then
      die 1 "分支 '$branch' 尚未併入 $BASE；PR 關閉未合併請加 --closed-unmerged"
    fi
  else
    is_merged "$branch" || continue
  fi

  if reason=$(locked_reason "$path"); then
    echo "警告：$path（$desc）已鎖定${reason:+（$reason）}，不刪除" >&2; kept=$((kept+1)); continue
  fi
  if [ -d "$path" ]; then
    st=$(tmo git -C "$path" status --porcelain 2>/dev/null); rc=$?
    if [ "$rc" = 124 ]; then
      echo "警告：$path（$desc）檢查狀態逾時（${TMO} 秒），保留" >&2; kept=$((kept+1)); continue
    fi
    if [ -n "$st" ]; then
      echo "警告：$path（$desc）有未提交變更，不刪除" >&2; kept=$((kept+1)); continue
    fi
  fi
  if [ "$DETACHED" = 1 ]; then
    ahead=0
    if [ -d "$path" ]; then ahead=$(git -C "$path" rev-list HEAD --not --remotes 2>/dev/null | wc -l); fi
  else
    ahead=$(git -C "$SRC" rev-list "$branch" --not --remotes | wc -l)
  fi
  if [ "$ahead" -gt 0 ]; then
    echo "警告：$path（$desc）有未推送的提交，不刪除" >&2; kept=$((kept+1)); continue
  fi

  if [ "$DRY" = 1 ]; then
    echo "將刪除：$path（$desc）"; continue
  fi
  if [ -d "$path" ]; then
    # 先補寫入權限：唯讀檔案或目錄會讓 git 刪到一半失敗，並留下半個 worktree（此時已確認無未提交與未推送內容）
    tmo chmod -R u+w "$path" 2>/dev/null
    tmo git -C "$SRC" worktree remove "$path" 2>/dev/null; rc=$?
    if [ "$rc" = 124 ]; then
      echo "警告：移除 $path 逾時（${TMO} 秒），保留（可能有程序占用該目錄）" >&2; kept=$((kept+1)); continue
    fi
    if [ "$rc" != 0 ]; then
      # 其他原因（例如含子模組）：已確認無未提交與未推送內容，以 --force 重試（仍有逾時）
      tmo git -C "$SRC" worktree remove --force "$path" 2>/dev/null; rc=$?
      if [ "$rc" = 124 ]; then
        echo "警告：移除 $path 逾時（${TMO} 秒），保留（可能有程序占用該目錄）" >&2; kept=$((kept+1)); continue
      elif [ "$rc" != 0 ]; then
        echo "警告：移除 $path 失敗（結束碼 $rc，可能被程序占用或權限不足），保留" >&2; kept=$((kept+1)); continue
      fi
    fi
  else
    tmo git -C "$SRC" worktree prune   # 目錄已消失：只清登記
  fi
  if [ "$DETACHED" = 1 ]; then
    :   # 沒有分支可刪
  elif is_merged "$branch"; then
    # 只併入 origin/<預設分支> 時，branch -d 對過期的本機 HEAD／upstream 會拒絕；已確認併入遠端且無未推送提交，改以 -D 刪除（#372）
    tmo git -C "$SRC" branch -d "$branch" >/dev/null 2>&1 \
      || { is_merged_origin "$branch" && tmo git -C "$SRC" branch -D "$branch" >/dev/null; } \
      || echo "警告：刪除本機分支 $branch 失敗" >&2
  else
    tmo git -C "$SRC" branch -D "$branch" >/dev/null || echo "警告：刪除本機分支 $branch 失敗" >&2
  fi
  echo "已刪除：$path（$desc）"; removed=$((removed+1))
  rm_empty_issue_dir "$path"
done < <(list_wts)

[ -z "$ONLY" ] || [ "$found" = 1 ] || die 1 "找不到分支 '$ONLY' 的 worktree"
[ "$ISSUE_SET" = 0 ] || [ "$found" = 1 ] || die 1 "找不到 issue '$ISSUE' 的 worktree"
[ "$DRY" = 1 ] || tmo git -C "$SRC" worktree prune
echo "完成：刪除 $removed 個，保留 $kept 個"
