"""每輪 review 重啟（#247）：tester、reviewer-spec、reviewer-standards 每一輪都是全新 agent，builder 沿用。

強制在 lead_run 的程式裡，沒有「續用上一輪 reviewer」的路徑：
- start_round（重啟檢查）：每輪派工前呼叫。先經 team_layout.retire_slot 關掉舊的，再依 agent list 把該角色殘留的 agent 以 pane id 逐一關閉
  （失敗重試一次，仍有殘留就丟 RestartFailed，不派工）；舊 agent 還在、名稱沿用上一輪、狀態記錄不一致一律不派工。
  關完後新 agent 由 herdr_drive 以 team_layout.ensure_slot 補回同一個位置（位置表順序不變）。
- confirm_fresh：派工後確認新 agent 的 session 不同於上一輪（herdr 沒有啟動時間欄位時只比 session；有 started_at 就一併比對本輪開始時間）。
- 輪次與 agent 識別記在 `<box>/lead-<n>.state.json` 的 rounds，並以交接留言（含機器標記）寫入 issue；
  sequence_problems／marker_problems 檢查「輪次與 agent 識別不得與上一輪相同」。
識別（spec-r2 這種）不含 agent CLI 名稱（#24）；第 1 輪沿用原本的名稱 i<n>-<cli>-review-spec，第 2 輪起名稱加 -r<輪次>。
herdr 以注入的 run(argv)->(rc, out) 呼叫（argv 不含 herdr 本身），測試用假的。
"""
import hashlib
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 不含腳本目錄
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import handoff  # noqa: E402
import team_layout  # noqa: E402


class RestartFailed(Exception):
    """舊 agent 關不掉、或偵測到沿用上一輪：不派工，由 lead 上報 needs-coordinator（#367）。"""


class RoundImmutable(RestartFailed):
    """試圖改寫既有輪次的審查對象（PR、head、patch-id、決定）或已記錄的結果（#358）：不寫入，由 lead 上報。"""


AXES = ("spec", "standards", "tester")
FINAL = "final"
_CORE = {"spec": "review-spec", "standards": "review-standards", "tester": "tester", FINAL: "review-final"}
MARKER_RX = re.compile(r"<!--\s*herdr-tracks:review-round:(\d+)(?:\s+pr=(\d+))?((?:\s+[a-z]+=[a-z]+-r\d+)+)\s*-->")
_CLI = re.compile(r"\b(claude|codex|agy|antigravity|gemini)\b", re.I)


def _plain(text):
    """上報訊息會進交接區塊，不得含 agent 或模型名稱（#24）：herdr 的錯誤輸出裡若有就遮掉。"""
    return _CLI.sub("<agent>", str(text))


def layout_role(axis):
    if axis not in AXES + (FINAL,):
        raise ValueError(f"不合法的 review 面向：{axis!r}（可用：{', '.join(AXES + (FINAL,))}）")
    return "tester" if axis == "tester" else f"reviewer-{axis}"


def identity(axis, rnd):
    layout_role(axis)
    return f"{axis}-r{rnd}"


def agent_name(issue, kind, axis, rnd):
    """第 1 輪沿用原名 i<n>-<cli>-review-spec；第 2 輪起加 -r<輪次>，名稱不會與上一輪相同。"""
    layout_role(axis)
    base = f"i{issue}-{kind}-{_CORE[axis]}"
    return base if rnd <= 1 else f"{base}-r{rnd}"


# ---- 狀態檔（與 lead_run 的 fix_rounds 同一個檔，合併寫入）----
def state_path(box, issue):
    return os.path.join(box, f"lead-{issue}.state.json")


def read_state(box, issue):
    try:
        with open(state_path(box, issue), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def update_state(box, issue, **changes):
    """讀出整個狀態檔、只更新指定的鍵、原子寫回；其他鍵（例如 fix_rounds）原樣保留。"""
    st = read_state(box, issue)
    st.update(changes)
    os.makedirs(box, exist_ok=True)
    tmp = state_path(box, issue) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, state_path(box, issue))
    return st


def _rounds(state):
    r = state.get("rounds")
    return r if isinstance(r, dict) else {}


def _previous(state, rnd):
    """比 rnd 小的輪次記錄，由新到舊：[(輪次, 記錄)]。"""
    out = []
    for k, v in _rounds(state).items():
        if k.isdigit() and int(k) < rnd and isinstance(v, dict):
            out.append((int(k), v))
    return sorted(out, key=lambda x: -x[0])


def _agent_records(rec):
    a = rec.get("agents") if isinstance(rec, dict) else None
    return a if isinstance(a, dict) else {}


# ---- 重啟檢查 ----
def _stale(h, tab_id, lrole):
    return [a for a in h.agents(tab_id) if team_layout.role_of_agent(a.get("name")) == lrole]


def _purge(h, tab_id, lrole, retries):
    """關閉該角色在 tab 內所有 agent 與 pane（以 pane id，不靠位置表），驗證無殘留；回傳被關閉的 [(名稱, pane)]。"""
    found = [(a.get("name"), a["pane_id"]) for a in _stale(h, tab_id, lrole)]
    for _ in range(retries + 1):
        for a in _stale(h, tab_id, lrole):
            try:
                h.close(a["pane_id"])
            except team_layout.TeamLayoutError:
                pass
        if not _stale(h, tab_id, lrole):
            return found
    left = "、".join(f"{lrole}（pane {a['pane_id']}）" for a in _stale(h, tab_id, lrole))   # 只寫角色與 pane，完整名稱留在狀態檔
    raise RestartFailed(f"舊 agent 關不掉（已重試 {retries} 次）：{left}；不派工，請人工處理後重跑")


def start_round(issue, tab, box, rnd, names, run, clock, workspace=None, machine=None, retries=1, target=None):
    """每輪 review 派工前的重啟檢查。names：{面向: 本輪 agent 名稱}（只含本輪要用的面向）。
    回傳 {"resumed": bool, "started": 本輪開始時間, "retired": [{"round","axis","name","pane","result"}], "agents": {...}}。
    本輪已重啟過（重跑、等待後接續）就不再動任何 agent；否則關舊的、驗證無殘留、寫入本輪記錄。
    target：本輪審查對象 {"pr", "head", "patch_id"}（#355），一併寫入本輪記錄，重跑時據以判斷是否仍是同一個 head。"""
    state = read_state(box, issue)
    cur = _rounds(state).get(str(rnd))
    if isinstance(cur, dict) and cur.get("restarted"):
        return {"resumed": True, "started": cur.get("started"), "retired": [], "agents": _agent_records(cur)}
    for prnd, rec in _previous(state, rnd):   # 名稱沿用上一輪：一律不派工（在碰任何 agent 之前就擋下）
        for axis, name in names.items():
            old = _agent_records(rec).get(axis) or {}
            if old.get("name") == name:
                raise RestartFailed(f"{identity(axis, rnd)}：agent 名稱沿用第 {prnd} 輪；每輪必須是全新 agent，不派工")
    started = cur.get("started") if isinstance(cur, dict) and cur.get("started") is not None else clock()
    prev = [p for p in _previous(state, rnd) if _agent_records(p[1])]   # 沿用結果的輪次（#307）沒有啟動 agent，不算
    prev_round = prev[0][0] if prev else None
    h = team_layout.Herdr(run, machine, workspace)
    retired = []
    try:
        tab_id = h.find_tab(issue)
        if tab_id is not None:
            for axis in names:
                lrole = layout_role(axis)
                old = [(a.get("name"), a["pane_id"]) for a in _stale(h, tab_id, lrole)]   # 先記下舊的，retire 之後 agent list 就看不到了
                try:
                    team_layout.retire_slot(tab, lrole, box, workspace=workspace, machine=machine, run=run)
                except team_layout.TeamLayoutError:
                    pass   # 位置表或關閉失敗：下面依 agent list 與 pane id 再關一次並驗證
                for name, pane in dict.fromkeys(old + _purge(h, tab_id, lrole, retries)):
                    retired.append({"round": prev_round, "axis": axis, "name": name, "pane": pane, "result": "closed"})
    except team_layout.TeamLayoutError as e:   # herdr 呼叫失敗：不派工，由 lead 上報，不當成未預期的例外
        raise RestartFailed(f"herdr 呼叫失敗，無法確認舊 agent 已關閉：{_plain(e)[:160]}") from e
    agents = {a: {"id": identity(a, rnd), "name": nm} for a, nm in names.items()}
    rounds = dict(_rounds(state))
    rounds[str(rnd)] = {"started": started, "restarted": True, "agents": agents, "retired": retired, **(target or {})}
    update_state(box, issue, rounds=rounds)
    return {"resumed": False, "started": started, "retired": retired, "agents": agents}


def confirm_fresh(issue, tab, box, rnd, axis, name, run, workspace=None, machine=None):
    """派工後確認這個 agent 是本輪才啟動的新 agent：session 不得出現在先前任何一輪；有 started_at 時不得早於本輪開始。
    通過就把 pane 與 session 記入該輪記錄並回傳；列表裡找不到（agent 已不在）回傳 {}。"""
    h = team_layout.Herdr(run, machine, workspace)
    try:
        tab_id = h.find_tab(issue)
        a = next((x for x in h.agents(tab_id) if x.get("name") == name), None) if tab_id is not None else None
    except team_layout.TeamLayoutError as e:
        raise RestartFailed(f"herdr 呼叫失敗，無法確認 {identity(axis, rnd)} 是新 agent：{_plain(e)[:160]}") from e
    if a is None:
        return {}
    state = read_state(box, issue)
    sess = a.get("agent_session")
    session = json.dumps(sess, sort_keys=True, ensure_ascii=False) if sess else None
    if session:
        for prnd, rec in _previous(state, rnd):
            if (_agent_records(rec).get(axis) or {}).get("session") == session:
                raise RestartFailed(f"{identity(axis, rnd)} 的 session 與第 {prnd} 輪相同，沿用了上一輪的 agent；不採用這個結果")
    cur = _rounds(state).get(str(rnd)) or {}
    began, st = cur.get("started"), a.get("started_at")
    if isinstance(st, (int, float)) and isinstance(began, (int, float)) and st < began:
        raise RestartFailed(f"{identity(axis, rnd)} 的啟動時間早於本輪開始，沿用了舊的 agent；不採用這個結果")
    rounds = dict(_rounds(state))
    rec = dict(rounds.get(str(rnd)) or {})
    agents = dict(_agent_records(rec))
    agents[axis] = {**(agents.get(axis) or {"id": identity(axis, rnd), "name": name}), "pane": a["pane_id"], "session": session}
    rec["agents"] = agents
    rounds[str(rnd)] = rec
    update_state(box, issue, rounds=rounds)
    return agents[axis]


def confirm_distinct(box, issue, rnd, axis, others):
    agents = _agent_records(round_record(read_state(box, issue), rnd))
    mine = (agents.get(axis) or {}).get("session")
    if not mine:
        return
    for other in others:
        if other != axis and (agents.get(other) or {}).get("session") == mine:
            raise RestartFailed(f"{identity(axis, rnd)} 的 session 與本輪的 {identity(other, rnd)} 相同，"
                                "沿用了第一段的 agent；最後把關必須是全新的 agent，不採用這個結果")


# ---- 輪次與識別不得與上一輪相同 ----
def sequence_problems(state):
    """依狀態檔的輪次記錄檢查：相鄰兩輪同一面向的名稱、識別、session 不得相同。回傳問題清單。"""
    probs = []
    keys = sorted(int(k) for k in _rounds(state) if k.isdigit())
    for a, b in zip(keys, keys[1:]):
        ra, rb = _agent_records(_rounds(state)[str(a)]), _agent_records(_rounds(state)[str(b)])
        for axis in rb:
            old, new = ra.get(axis) or {}, rb[axis] or {}
            for field, label in (("name", "名稱"), ("id", "識別"), ("session", "session")):
                if old.get(field) and old.get(field) == new.get(field):   # 名稱含 CLI 名稱，訊息不重複它
                    probs.append(f"第 {b} 輪的 {axis} {label}與第 {a} 輪相同；每輪必須是全新 agent")
    return probs


def round_marker(rnd, axes, pr=None):
    pr_part = f" pr={pr}" if pr else ""
    return f"<!-- herdr-tracks:review-round:{rnd}{pr_part} " + " ".join(f"{a}={identity(a, rnd)}" for a in axes) + " -->"


def parse_markers(comments):
    """依留言順序取出所有輪次標記：[(輪次, {面向: 識別}, PR 編號或 None)]。"""
    out = []
    for c in comments or []:
        for m in MARKER_RX.finditer(c or ""):
            out.append((int(m.group(1)), dict(p.split("=", 1) for p in m.group(3).split()), int(m.group(2)) if m.group(2) else None))
    return out


def latest_round(markers, pr):
    """同一個 PR 在 issue 上留過的最大輪次；沒有回傳 0。狀態檔遺失時以它為輪次的下限（續跑以 GitHub 為準，#210）。"""
    return max((m[0] for m in markers if m[2] == pr), default=0)


def marker_problems(markers, pr=None):
    """只看同一個 PR 的標記（換 PR 重做時，舊 PR 的標記不算）：識別必須與輪次相符、同一輪的識別一致（同一則重貼不算）、
    輪次依序增加，不得倒退，也不得重複使用上一輪的識別。"""
    probs, seen, last = [], {}, 0
    for rnd, ids, mpr in markers:
        if mpr != pr:
            continue
        for axis, ident in ids.items():
            if ident != f"{axis}-r{rnd}":
                probs.append(f"輪次標記第 {rnd} 輪的 {axis} 識別 {ident} 與輪次不符")
        if rnd in seen:
            if seen[rnd] != ids:
                probs.append(f"第 {rnd} 輪有兩組不同的 agent 識別：{seen[rnd]} 與 {ids}")
            continue
        if rnd < last:
            probs.append(f"輪次倒退：第 {rnd} 輪的標記出現在第 {last} 輪之後（每輪的輪次與 agent 識別不得與上一輪相同）")
        seen[rnd] = ids
        last = max(last, rnd)
    return probs


def round_comment(issue, rnd, names, retired, pr=None, head=""):
    """該輪交接留言：新 agent 的識別（輪次編號）與被取代的上一輪 agent 的關閉結果，結尾附機器標記（含 PR）與交接區塊。"""
    lines = [f"第 {rnd} 輪審查：reviewer 與 tester 以全新 agent 啟動（不沿用上一輪的對話），builder 沿用同一個 agent。", "", "本輪新 agent："]
    lines += [f"- {a}（識別 {identity(a, rnd)}）：{nm}" for a, nm in names.items()]
    if retired:
        lines += ["", "被取代並已先關閉的上一輪 agent："]
        lines += [f"- 第 {r.get('round') or '?'} 輪 {r['axis']}：{r['name']}，關閉結果 {r['result']}" for r in retired]
    lines += ["", round_marker(rnd, list(names), pr)]
    if head:
        lines.insert(1, f"審查對象：PR head {head}；本輪結果只對這個 head 有效，head 改變就視為過期並開新一輪（#355）。")
    block = {"phase": "review", "role": "supervisor", "issue": issue, "pr": pr, "head_sha": head or "", "status": "ok",
             "decisions": [], "blockers": [], "next": "本輪審查結果收齊後依閘門判斷", "task_hash": f"review-round-{rnd}"}
    return handoff.render("\n".join(lines), block)


# ---- 審查結果綁定 patch-id（#307）----
def _git(cwd, *args, data=None):
    kw = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(["git", "-C", cwd, *args], capture_output=True, check=True, timeout=120, **kw).stdout


def patch_id(cwd, base_ref, head="HEAD"):
    """PR diff 的 patch-id：`git diff <merge-base>..<head> | git patch-id --verbatim`（只計算，不 rebase、不 fetch、不改任何 ref）。
    用 --verbatim（隱含 --stable）而不是只用 --stable：--stable 會忽略空白，Python 的縮排改了也算同一個 patch，不能沿用審查結果。
    commit 訊息、commit 的切法與 merge-base 都不影響結果，只看內容。
    算不出來（不是 git repo、找不到基底、diff 為空）回傳 None：一律不沿用，走每輪重啟。"""
    if not cwd or not base_ref or not os.path.isdir(cwd):
        return None
    try:
        mb = _git(cwd, "merge-base", base_ref, head).decode().strip()
        diff = _git(cwd, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--binary", f"{mb}..{head}")
        if not diff.strip():
            return None
        out = _git(cwd, "patch-id", "--verbatim", data=diff).decode().split()
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None
    return out[0] if out else None


def reusable_verdict(state, rnd, pr, pid, decision=None):
    """rnd 之前最近一輪有審查結果的記錄，PR、patch-id 與決定（decision_key）都相同就回傳 (輪次, 結果)；否則 None。
    只看最近一輪：內容改過又改回去，仍要重審。patch-id 是 None（算不出來）一律不沿用。
    與 same_target 一致（#358）：該輪記錄沒有 head（修正前寫下的）、或沿用來源一路上有缺 head 的輪次，一律不沿用。"""
    if not pid:
        return None
    for prnd, rec in _previous(state, rnd):
        verdict = rec.get("verdict")
        if not isinstance(verdict, dict):
            continue
        if (rec.get("pr") == pr and rec.get("patch_id") == pid and rec.get("decision") == decision
                and verdict_trusted(state, prnd) and verdict.get("review") in ("pass", "return")):
            return prnd, verdict
        return None
    return None


def verdict_trusted(state, rnd):
    """該輪的結果是否綁定在明確的 head 上（#358）：該輪與沿用來源（reused_from 一路往回）都要有 head。
    修正前寫下的輪次沒有 head，它的 patch-id 可能已被改寫，不能當作「內容沒有改變」的依據。"""
    seen = set()
    while True:
        rec = round_record(state, rnd)
        if not rec.get("head"):
            return False
        src = rec.get("reused_from")
        if src is None:
            return True
        if src in seen:
            return False
        seen.add(src)
        rnd = src


OWNER_DECISION_PREFIX = "owner-"   # lead_io.record_owner_decision 的標記 id 前綴
# 會重開審查的決定（#358、#377）：owner 決定與 coordinator 決定；lead 自己記錄的決定不算
EXTERNAL_DECISION_PREFIXES = (OWNER_DECISION_PREFIX, "coordinator-")


def decision_key(found):
    """owner 決定與 coordinator 決定（[decision:owner-<hash>]、[decision:coordinator-<hash>]，#377）的內容雜湊（#358）；沒有回 None。
    記入輪次記錄：決定一變，同一個 head 也要開新一輪審查；同一組決定重跑不重開。
    lead 自己記錄的決定（合併前的 approve 等）不算：否則 head 不變也會重開審查，重回空轉。"""
    owner = [(d, body) for _, d, body in found or () if str(d).startswith(EXTERNAL_DECISION_PREFIXES)]
    if not owner:
        return None
    text = "\n\0".join(f"{d}\n{body}" for d, body in owner)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def round_record(state, rnd):
    rec = _rounds(state).get(str(rnd))
    return rec if isinstance(rec, dict) else {}


_TARGET_KEYS = ("pr", "head", "patch_id", "decision")


def record_verdict(box, issue, rnd, pr, pid, passed, feedback, reused_from=None, suggestions=(), pre_existing=(), head=None,
                   decision=None):
    """把該輪的 PR、head（#355）、patch-id、決定與審查結果合併寫入狀態檔的輪次記錄（agent 記錄與 fix_rounds 原樣保留）。
    既有欄位不可變（#358）：該輪已有結果時只能寫入完全相同的內容；開輪時寫下的審查對象不得改成別的值。違反就丟 RoundImmutable、不寫入。"""
    state = read_state(box, issue)
    rounds = dict(_rounds(state))
    rec = dict(round_record(state, rnd))
    new = {"pr": pr, "patch_id": pid,
           "verdict": {"review": "pass" if passed else "return", "feedback": feedback or "",
                       "suggestions": list(suggestions), "pre_existing": list(pre_existing)}}
    if head:
        new["head"] = head
    if decision:
        new["decision"] = decision
    if reused_from is not None:
        new["reused_from"] = reused_from
    if isinstance(rec.get("verdict"), dict):
        changed = sorted(k for k in set(new) | {k for k in _TARGET_KEYS + ("reused_from",) if k in rec}
                         if rec.get(k) != new.get(k))
    else:
        changed = sorted(k for k in new if k in rec and rec[k] != new[k])
    if changed:
        raise RoundImmutable(f"第 {rnd} 輪的記錄已存在，不得改寫（{'、'.join(changed)}）；每輪的審查對象與結果寫入後不可變")
    rec.update(new)
    rounds[str(rnd)] = rec
    update_state(box, issue, rounds=rounds)
    return rec


def record_stage(box, issue, rnd, stage, result):
    state = read_state(box, issue)
    rounds = dict(_rounds(state))
    rec = dict(round_record(state, rnd))
    stages = dict(rec.get("stages") or {})
    if stages.get(stage) not in (None, result):
        raise RoundImmutable(f"第 {rnd} 輪的 {stage} 結果已是 {stages[stage]}，不得改成 {result}")
    stages[stage] = result
    rec["stages"] = stages
    rounds[str(rnd)] = rec
    update_state(box, issue, rounds=rounds)
    return rec


def two_stage_problem(state, head=None):
    done = sorted((int(k) for k, v in _rounds(state).items()
                   if k.isdigit() and isinstance(v, dict) and isinstance(v.get("verdict"), dict)), reverse=True)
    if head:
        done = [k for k in done if round_record(state, k).get("head") == head]
    if not done:
        return f"沒有 head {str(head or '')[:12]} 的審查紀錄，第一段與最後把關都未通過，不合併"
    rnd, seen = done[0], set()
    while round_record(state, rnd).get("reused_from") is not None and rnd not in seen:
        seen.add(rnd)
        rnd = round_record(state, rnd)["reused_from"]
    rec = round_record(state, rnd)
    st = rec.get("stages") if isinstance(rec.get("stages"), dict) else {}
    if (rec.get("verdict") or {}).get("review") == "pass" and st.get("code_review") == "pass" and st.get("final") == "pass":
        return None
    return (f"第 {rnd} 輪缺兩段審查的 pass 紀錄（第一段 {st.get('code_review') or '無'}、"
            f"最後把關 {st.get('final') or '無'}），不合併")


def reuse_comment(issue, rnd, prev, pid, verdict, pr=None, head=""):
    """沿用上一輪結果時的交接留言：說明 patch-id 相同、沿用哪一輪、結果為何，結尾附機器標記與交接區塊。
    標記是 review-reuse（不是 review-round）：這一輪沒有啟動 agent，不列入重啟輪次標記。"""
    result = "通過" if verdict.get("review") == "pass" else "退回修正"
    lines = [f"第 {rnd} 輪審查沿用第 {prev} 輪的結果：PR diff（merge-base..head）的 patch-id 與第 {prev} 輪相同"
             f"（{pid[:12]}），內容沒有改變（例如只 merge 了基底分支或只改了 commit 訊息），不重開 reviewer 與 tester。",
             "", f"沿用的結果：{result}。內容一有變動，下一輪就照每輪重啟以全新 agent 重審。",
             "", f"<!-- herdr-tracks:review-reuse:{rnd} pr={pr or 0} from={prev} patch={pid} -->"]
    block = {"phase": "review", "role": "supervisor", "issue": issue, "pr": pr, "head_sha": head or "", "status": "ok",
             "decisions": [], "blockers": [], "next": "沿用的審查結果依閘門判斷", "task_hash": f"review-reuse-{rnd}"}
    return handoff.render("\n".join(lines), block)


# ---- 審查結果綁定 head（#355）----
def last_round(state):
    """狀態檔裡輪次最大的記錄：(輪次, 記錄)；沒有回 (0, {})。"""
    keys = [int(k) for k, v in _rounds(state).items() if k.isdigit() and isinstance(v, dict)]
    return (max(keys), _rounds(state)[str(max(keys))]) if keys else (0, {})


def same_target(rec, pr, head, pid, decision=None):
    """該輪記錄的審查對象是否就是目前的 PR head：PR、head SHA、patch-id 與決定（decision_key，#358）都相同才算。
    記錄沒有 head（修正前寫下的狀態檔）或目前讀不到 head 一律不算，視為過期，開新一輪。"""
    return (bool(head) and rec.get("head") == head and rec.get("pr") in (None, pr) and rec.get("patch_id") == pid
            and rec.get("decision") == decision)


def mark_fix(box, issue, rnd, feedback, done):
    """記下該輪的退回已交給 builder 修正（done＝builder 已回報完成）：同一輪的退回只計一次失敗，重跑時先等 builder 修完。"""
    state = read_state(box, issue)
    rounds = dict(_rounds(state))
    rec = dict(round_record(state, rnd))
    rec["fix"] = {"feedback": feedback or "", "done": bool(done)}
    rounds[str(rnd)] = rec
    update_state(box, issue, rounds=rounds)
    return rec
