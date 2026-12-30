#!/usr/bin/env bash
set -u
export GIT_TERMINAL_PROMPT=0

NEW_DIR="worktree"
LEGACY_DIR="${WT_DIR_NAME:-.worktree}"
TMO="${WT_TIMEOUT:-60}"
tmo() { if command -v timeout >/dev/null 2>&1; then timeout -k 2 "$TMO" "$@"; else "$@"; fi; }
die() { local code=$1; shift; echo "worktree-prune: $*" >&2; exit "$code"; }

[ $# -ge 1 ] || die 1 "用法：worktree-prune.sh <name_ws> [--dry-run] [--branch <分支> [--closed-unmerged] | --issue <編號>]"
WS=$1; shift
DRY=0; ONLY=""; CLOSED=0; ISSUE=""; ISSUE_SET=0
EXCLUDED=(); ALLOW_EMPTY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --exclude-branch) shift; [ $# -gt 0 ] || die 1 "--exclude-branch 需要分支名"; EXCLUDED+=("$1") ;;
    --allow-empty) ALLOW_EMPTY=1 ;;
    --branch) shift; [ $# -gt 0 ] || die 1 "--branch 需要分支名"; ONLY=$1 ;;
    --issue) shift; [ $# -gt 0 ] || die 1 "--issue 需要編號"; ISSUE=$1; ISSUE_SET=1 ;;
    --closed-unmerged) CLOSED=1 ;;
    *) die 1 "未知參數：$1" ;;
  esac
  shift
done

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
WSP="$(cd "$WS" && pwd -P)"
ROOT="$WSP/$NEW_DIR/"; LROOT="$WSP/$LEGACY_DIR/"
[ "$CLOSED" = 0 ] || [ -n "$ONLY" ] || die 1 "--closed-unmerged 必須搭配 --branch"
if [ "$ISSUE_SET" = 1 ]; then
  [ -z "$ONLY" ] || die 1 "--issue 與 --branch 不能同時使用"
  [ "$CLOSED" = 0 ] || die 1 "--closed-unmerged 只能搭配 --branch（整組清理不強刪未併入的分支）"
  printf '%s' "$ISSUE" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9._-]*$' || die 1 "--issue 必須是 issue 編號或用途名（不含 / 與 ..）：'$ISSUE'"
  case "$ISSUE" in *..*) die 1 "--issue 不可含 ..：'$ISSUE'" ;; esac
fi

MERGED=$(git -C "$SRC" branch --merged "$BASE" --format='%(refname:short)')
is_merged() { printf '%s\n' "$MERGED" | grep -Fxq -- "$1"; }

locked_reason() {
  git -C "$SRC" worktree list --porcelain | awk -v p="$1" '
    /^worktree / { cur=substr($0,10) }
    cur==p && /^locked/ { sub(/^locked ?/,""); print; found=1 }
    END { exit found?0:1 }'
}

list_wts() {
  git -C "$SRC" worktree list --porcelain | awk -v r1="$ROOT" -v r2="$LROOT" '
    function emit() { if (index(path, r1)==1 || (index(path, r2)==1 && br!="")) print path "\t" br }
    /^worktree / { path=substr($0,10); br="" }
    /^branch refs\/heads\// { br=substr($0,19) }
    /^$/ { emit(); path=""; br="" }
    END { emit() }'
}

in_issue() {
  case "$1" in
    "$ROOT$ISSUE"/*) return 0 ;;
    "$LROOT"*) printf '%s\n' "$2" | grep -Eq "^[^/]+/$ISSUE(-.*)?$" ;;
    *) return 1 ;;
  esac
}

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
    [ "$ISSUE_SET" = 1 ] || continue
    case "$path" in "$ROOT$ISSUE"/*) ;; *) continue ;; esac
    DETACHED=1
  fi
  if [ "$DETACHED" = 1 ]; then desc="分離 HEAD"; else desc="分支 $branch"; fi
  case "$path" in "$LROOT"*) desc="$desc，舊結構" ;; esac
  if [ "$ISSUE_SET" = 1 ]; then
    if [ "$DETACHED" = 0 ]; then in_issue "$path" "$branch" || continue; fi
    for excluded in "${EXCLUDED[@]}"; do
      [ "$branch" != "$excluded" ] || continue 2
    done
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
    tmo chmod -R u+w "$path" 2>/dev/null
    tmo git -C "$SRC" worktree remove "$path" 2>/dev/null; rc=$?
    if [ "$rc" = 124 ]; then
      echo "警告：移除 $path 逾時（${TMO} 秒），保留（可能有程序占用該目錄）" >&2; kept=$((kept+1)); continue
    fi
    if [ "$rc" != 0 ]; then
      tmo git -C "$SRC" worktree remove --force "$path" 2>/dev/null; rc=$?
      if [ "$rc" = 124 ]; then
        echo "警告：移除 $path 逾時（${TMO} 秒），保留（可能有程序占用該目錄）" >&2; kept=$((kept+1)); continue
      elif [ "$rc" != 0 ]; then
        echo "警告：移除 $path 失敗（結束碼 $rc，可能被程序占用或權限不足），保留" >&2; kept=$((kept+1)); continue
      fi
    fi
  else
    tmo git -C "$SRC" worktree prune
  fi
  if [ "$DETACHED" = 1 ]; then
    :
  elif is_merged "$branch"; then
    tmo git -C "$SRC" branch -d "$branch" >/dev/null || echo "警告：刪除本機分支 $branch 失敗" >&2
  else
    tmo git -C "$SRC" branch -D "$branch" >/dev/null || echo "警告：刪除本機分支 $branch 失敗" >&2
  fi
  echo "已刪除：$path（$desc）"; removed=$((removed+1))
  rm_empty_issue_dir "$path"
done < <(list_wts)

[ -z "$ONLY" ] || [ "$found" = 1 ] || die 1 "找不到分支 '$ONLY' 的 worktree"
[ "$ISSUE_SET" = 0 ] || [ "$found" = 1 ] || [ "$ALLOW_EMPTY" = 1 ] || die 1 "找不到 issue '$ISSUE' 的 worktree"
[ "$DRY" = 1 ] || tmo git -C "$SRC" worktree prune
echo "完成：刪除 $removed 個，保留 $kept 個"
