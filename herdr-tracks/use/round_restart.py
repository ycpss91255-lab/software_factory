import hashlib
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import handoff  # noqa: E402
import team_layout  # noqa: E402
import herdr_space  # noqa: E402


class RestartFailed(Exception):
    pass


class RestartUnavailable(RestartFailed):
    def __init__(self, message, slot=None):
        super().__init__(message)
        self.slot = slot


class RoundImmutable(RestartFailed):
    pass


AXES = ("spec", "standards", "tester")
FINAL = "final"
_CORE = {"spec": "review-spec", "standards": "review-standards", "tester": "tester", FINAL: "review-final"}
MARKER_RX = re.compile(r"<!--\s*herdr-tracks:review-round:(\d+)(?:\s+pr=(\d+))?((?:\s+[a-z]+=[a-z]+-r\d+)+)\s*-->")
_CLI = re.compile(r"\b(claude|codex|agy|antigravity|gemini)\b", re.I)


def _plain(text):
    return _CLI.sub("<agent>", str(text))


def layout_role(axis):
    if axis not in AXES + (FINAL,):
        raise ValueError(f"不合法的 review 面向：{axis!r}（可用：{', '.join(AXES + (FINAL,))}）")
    return "tester" if axis == "tester" else f"reviewer-{axis}"


def identity(axis, rnd):
    layout_role(axis)
    return f"{axis}-r{rnd}"


def agent_name(issue, kind, axis, rnd):
    layout_role(axis)
    base = f"i{issue}-{kind}-{_CORE[axis]}"
    return base if rnd <= 1 else f"{base}-r{rnd}"


def state_path(box, issue):
    return os.path.join(box, f"lead-{issue}.state.json")


def builder_resume_name(issue, branch):
    digest = hashlib.sha256(branch.encode("utf-8")).hexdigest()
    return f"builder-{issue}-{digest}.resume.txt"


def read_state(box, issue):
    try:
        with open(state_path(box, issue), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def update_state(box, issue, *, remove=(), **changes):
    st = read_state(box, issue)
    for key in remove:
        st.pop(key, None)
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
    out = []
    for k, v in _rounds(state).items():
        if k.isdigit() and int(k) < rnd and isinstance(v, dict):
            out.append((int(k), v))
    return sorted(out, key=lambda x: -x[0])


def _agent_records(rec):
    a = rec.get("agents") if isinstance(rec, dict) else None
    return a if isinstance(a, dict) else {}


def _stale(h, tab_id, lrole, issue, slots):
    if slots is not None:
        return [a for a in h.agents(tab_id) if a.get("pane_id") and a["pane_id"] == slots.get(lrole)]
    return [a for a in h.agents(tab_id) if team_layout.role_of_agent(a.get("name")) == lrole
            and (a.get("name") or "").startswith(f"i{issue}-")]


def _purge(h, tab_id, lrole, retries, issue, slots):
    found = [(a.get("name"), a["pane_id"]) for a in _stale(h, tab_id, lrole, issue, slots)]
    for _ in range(retries + 1):
        for a in _stale(h, tab_id, lrole, issue, slots):
            try:
                h.close(a["pane_id"])
            except team_layout.TeamLayoutError:
                pass
        if not _stale(h, tab_id, lrole, issue, slots):
            return found
    left = "、".join(f"{lrole}（pane {a['pane_id']}）" for a in _stale(h, tab_id, lrole, issue, slots))
    raise RestartUnavailable(f"舊 agent 關不掉（已重試 {retries} 次）：{left}；不派工，請處理後重跑", lrole)


def start_round(issue, tab, box, rnd, names, run, clock, workspace=None, machine=None, retries=1, target=None):
    state = read_state(box, issue)
    cur = _rounds(state).get(str(rnd))
    if isinstance(cur, dict) and cur.get("restarted"):
        return {"resumed": True, "started": cur.get("started"), "retired": [], "agents": _agent_records(cur)}
    for prnd, rec in _previous(state, rnd):
        for axis, name in names.items():
            old = _agent_records(rec).get(axis) or {}
            if old.get("name") == name:
                raise RestartFailed(f"{identity(axis, rnd)}：agent 名稱沿用第 {prnd} 輪；每輪必須是全新 agent，不派工")
    started = cur.get("started") if isinstance(cur, dict) and cur.get("started") is not None else clock()
    prev = [p for p in _previous(state, rnd) if _agent_records(p[1])]
    prev_round = prev[0][0] if prev else None
    h = team_layout.Herdr(run, machine, workspace)
    retired = []
    lrole = None
    try:
        tab_id = h.find_tab(issue, box)
        slots = None
        if herdr_space.box_code(box):
            table, _ = team_layout.load_table(box, issue)
            slots = (table or {}).get("slots", {})
        if tab_id is not None:
            for axis in names:
                lrole = layout_role(axis)
                old = [(a.get("name"), a["pane_id"]) for a in _stale(h, tab_id, lrole, issue, slots)]
                try:
                    team_layout.retire_slot(tab, lrole, box, workspace=workspace, machine=machine, run=run)
                except team_layout.TeamLayoutError:
                    pass
                for name, pane in dict.fromkeys(old + _purge(h, tab_id, lrole, retries, issue, slots)):
                    retired.append({"round": prev_round, "axis": axis, "name": name, "pane": pane, "result": "closed"})
    except team_layout.TeamLayoutError as e:
        prefix = f"{lrole}：" if lrole else ""
        raise RestartUnavailable(f"{prefix}herdr 呼叫失敗，無法確認舊 agent 已關閉：{_plain(e)[:160]}", lrole) from e
    agents = {a: {"id": identity(a, rnd), "name": nm} for a, nm in names.items()}
    rounds = dict(_rounds(state))
    rounds[str(rnd)] = {"started": started, "restarted": True, "agents": agents, "retired": retired, **(target or {})}
    changes = {"rounds": rounds}
    if target and target.get("pr") and target["pr"] == (state.get("cap") or {}).get("pr"):
        changes["cap"] = None
    update_state(box, issue, **changes)
    return {"resumed": False, "started": started, "retired": retired, "agents": agents}


def confirm_fresh(issue, tab, box, rnd, axis, name, run, workspace=None, machine=None):
    h = team_layout.Herdr(run, machine, workspace)
    try:
        tab_id = h.find_tab(issue, box)
        a = next((x for x in h.agents(tab_id) if x.get("name") == name), None) if tab_id is not None else None
    except team_layout.TeamLayoutError as e:
        raise RestartUnavailable(f"herdr 呼叫失敗，無法確認 {identity(axis, rnd)} 是新 agent：{_plain(e)[:160]}") from e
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


def record_author(issue, tab, box, role, name, run, workspace=None):
    h = team_layout.Herdr(run, None, workspace)
    tab_id = h.find_tab(issue, box)
    agent = next((x for x in h.agents(tab_id) if x.get("name") == name), None) if tab_id is not None else None
    if not agent or not agent.get("agent_session"):
        return
    session = json.dumps(agent["agent_session"], sort_keys=True, ensure_ascii=False)
    update_state(box, issue, author_sessions={**read_state(box, issue).get("author_sessions", {}), session: role})


def confirm_distinct(box, issue, rnd, axis, others):
    state = read_state(box, issue)
    agents = _agent_records(round_record(state, rnd))
    mine = (agents.get(axis) or {}).get("session")
    if not mine:
        return
    author = state.get("author_sessions", {}).get(mine)
    if author:
        raise RestartFailed(f"{identity(axis, rnd)} 的 session 與本 PR 的 {author} 相同，"
                            "沿用了參與本 PR 的 agent；最後把關必須是全新的 agent，不採用這個結果")
    for other in others:
        if other != axis and (agents.get(other) or {}).get("session") == mine:
            raise RestartFailed(f"{identity(axis, rnd)} 的 session 與本輪的 {identity(other, rnd)} 相同，"
                                "沿用了第一段的 agent；最後把關必須是全新的 agent，不採用這個結果")


def sequence_problems(state):
    probs = []
    keys = sorted(int(k) for k in _rounds(state) if k.isdigit())
    for a, b in zip(keys, keys[1:]):
        ra, rb = _agent_records(_rounds(state)[str(a)]), _agent_records(_rounds(state)[str(b)])
        for axis in rb:
            old, new = ra.get(axis) or {}, rb[axis] or {}
            for field, label in (("name", "名稱"), ("id", "識別"), ("session", "session")):
                if old.get(field) and old.get(field) == new.get(field):
                    probs.append(f"第 {b} 輪的 {axis} {label}與第 {a} 輪相同；每輪必須是全新 agent")
    return probs


def round_marker(rnd, axes, pr=None):
    pr_part = f" pr={pr}" if pr else ""
    return f"<!-- herdr-tracks:review-round:{rnd}{pr_part} " + " ".join(f"{a}={identity(a, rnd)}" for a in axes) + " -->"


def parse_markers(comments):
    out = []
    for c in comments or []:
        for m in MARKER_RX.finditer(c or ""):
            out.append((int(m.group(1)), dict(p.split("=", 1) for p in m.group(3).split()), int(m.group(2)) if m.group(2) else None))
    return out


def latest_round(markers, pr):
    return max((m[0] for m in markers if m[2] == pr), default=0)


def marker_problems(markers, pr=None):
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
    lines = [f"結論：第 {rnd} 輪審查：reviewer 與 tester 以全新 agent 啟動（不沿用上一輪的對話），builder 沿用同一個 agent。", "", "本輪新 agent："]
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


def _git(cwd, *args, data=None):
    kw = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(["git", "-C", cwd, *args], capture_output=True, check=True, timeout=120, **kw).stdout


def patch_id(cwd, base_ref, head="HEAD"):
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
    if not pid:
        return None
    for prnd, rec in _previous(state, rnd):
        verdict = rec.get("verdict")
        if prnd == rnd - 1 and verdict is None and (rec.get("stages") or {}).get("code_review") == "pass":
            verdict = {"review": "pending_final"}
            first = rec["stages"].get("first_stage") or {}
            for key in ("suggestions", "pre_existing"):
                if first.get(key):
                    verdict[key] = first[key]
        elif not isinstance(verdict, dict):
            continue
        if (rec.get("pr") == pr and rec.get("patch_id") == pid and rec.get("decision") == decision
                and verdict_trusted(state, prnd) and verdict.get("review") in ("pass", "return", "pending_final")):
            return prnd, verdict
        return None
    return None


def verdict_trusted(state, rnd):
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


OWNER_DECISION_PREFIX = "owner-"
EXTERNAL_DECISION_PREFIXES = (OWNER_DECISION_PREFIX, "coordinator-")


def decision_key(found):
    owner = [(d, body) for _, d, body in found or () if str(d).startswith(EXTERNAL_DECISION_PREFIXES)]
    if not owner:
        return None
    text = "\n\0".join(f"{d}\n{body}" for d, body in owner)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def round_record(state, rnd):
    rec = _rounds(state).get(str(rnd))
    return rec if isinstance(rec, dict) else {}


_TARGET_KEYS = ("pr", "head", "patch_id", "decision")


def cause_key(reason):
    return "".join(reason.split()).casefold().rstrip("。.!！?？,，;；")


def _problem_key(problem):
    return (*problem[:-1], cause_key(problem[-1]))


def _verdict_source(rec):
    if "final" not in rec.get("stages", {}):
        return rec.get("reused_from")
    return None


def repeated_problems(state, rnd, previous_review=None):
    current = round_record(state, rnd)
    problems = current.get("problems", [])
    if not problems or _verdict_source(current) is not None:
        return []
    fixed = set()
    for number, previous in _previous(state, rnd):
        if (previous.get("fix") or {}).get("done"):
            fixed.add(number)
        source = _verdict_source(previous)
        if source is not None:
            if number in fixed:
                fixed.add(source)
            continue
        if previous.get("pr") != current.get("pr") or previous.get("decision") != current.get("decision"):
            continue
        if number in fixed:
            earlier = {_problem_key(p) for p in previous.get("problems", [])}
            common = [p for p in problems if _problem_key(p) in earlier
                      and (len(p) == 2 or number == previous_review)]
            if common:
                return common
    return []


def record_verdict(box, issue, rnd, pr, pid, passed, feedback, reused_from=None, suggestions=(), pre_existing=(), head=None,
                   decision=None, problems=(), writer_first=False, dispatch_decision=None, review_items=None,
                   needs_decision=None):
    state = read_state(box, issue)
    rounds = dict(_rounds(state))
    rec = dict(round_record(state, rnd))
    new = {"pr": pr, "patch_id": pid,
           "verdict": {"review": "pass" if passed else "return", "feedback": feedback or "",
                       "suggestions": list(suggestions), "pre_existing": list(pre_existing)}}
    if review_items:
        new["review_items"] = review_items
    if needs_decision:
        new["verdict"]["needs_decision"] = list(needs_decision)
    if writer_first:
        new["verdict"]["role"] = "test_writer"
    if problems:
        new["problems"] = list(problems)
    if head:
        new["head"] = head
    if decision:
        new["decision"] = decision
    if dispatch_decision:
        new["dispatch_decision"] = dispatch_decision
    if reused_from is not None:
        new["reused_from"] = reused_from
    if isinstance(rec.get("verdict"), dict):
        changed = sorted(k for k in set(new) | {k for k in _TARGET_KEYS + ("reused_from", "problems") if k in rec}
                         if rec.get(k) != new.get(k))
    else:
        changed = sorted(k for k in new if k in rec and rec[k] != new[k])
    if changed:
        raise RoundImmutable(f"第 {rnd} 輪的記錄已存在，不得改寫（{'、'.join(changed)}）；每輪的審查對象與結果寫入後不可變")
    rec.update(new)
    rounds[str(rnd)] = rec
    update_state(box, issue, rounds=rounds)
    return rec


def record_target(box, issue, rnd, target):
    state = read_state(box, issue)
    rounds = dict(_rounds(state))
    rec = dict(round_record(state, rnd))
    changed = sorted(k for k in target if k in rec and rec[k] != target[k])
    if changed:
        raise RoundImmutable(f"第 {rnd} 輪的審查對象已存在，不得改寫（{'、'.join(changed)}）")
    rec.update(target)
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


def review_chain(state, head=None):
    done = sorted((int(k) for k, v in _rounds(state).items()
                   if k.isdigit() and isinstance(v, dict) and isinstance(v.get("verdict"), dict)), reverse=True)
    if head:
        done = [k for k in done if round_record(state, k).get("head") == head]
    chain = {}
    rnd = done[0] if done else None
    while rnd is not None and rnd not in chain:
        chain[rnd] = round_record(state, rnd)
        rnd = _verdict_source(chain[rnd])
    return list(chain.items())


def same_diff(rec, head, pid):
    saved = rec.get("patch_id")
    if rec.get("head") == head and not (saved and pid):
        return True
    return bool(pid) and saved == pid


def two_stage_problem(state, head=None):
    chain = review_chain(state, head)
    if not chain:
        return f"沒有 head {str(head or '')[:12]} 的審查紀錄，第一段與最後把關都未通過，不合併"
    rnd, rec = chain[-1]
    st = rec.get("stages") if isinstance(rec.get("stages"), dict) else {}
    if (rec.get("verdict") or {}).get("review") == "pass" and st.get("code_review") == "pass" and st.get("final") == "pass":
        return None
    return (f"第 {rnd} 輪缺兩段審查的 pass 紀錄（第一段 {st.get('code_review') or '無'}、"
            f"最後把關 {st.get('final') or '無'}），不合併")


def reuse_comment(issue, rnd, prev, pid, verdict, pr=None, head=""):
    if verdict.get("review") == "pending_final":
        lines = [f"結論：第 {rnd} 輪沿用第 {prev} 輪已通過的第一段審查，"
                 f"patch-id 相同（{pid[:12]}），在新 head 重跑完整測試與最後把關。"]
    else:
        result = "通過" if verdict.get("review") == "pass" else "退回修正"
        lines = [f"結論：第 {rnd} 輪審查沿用第 {prev} 輪的結果：PR diff（merge-base..head）的 patch-id 與第 {prev} 輪相同"
                 f"（{pid[:12]}），內容沒有改變（例如只 merge 了基底分支或只改了 commit 訊息），不重開 reviewer 與 tester。",
                 "", f"沿用的結果：{result}。內容一有變動，下一輪就照每輪重啟以全新 agent 重審。"]
    lines.extend(["", f"<!-- herdr-tracks:review-reuse:{rnd} pr={pr or 0} from={prev} patch={pid} -->"])
    block = {"phase": "review", "role": "supervisor", "issue": issue, "pr": pr, "head_sha": head or "", "status": "ok",
             "decisions": [], "blockers": [], "next": "沿用的審查結果依閘門判斷", "task_hash": f"review-reuse-{rnd}"}
    return handoff.render("\n".join(lines), block)


def last_round(state):
    keys = [int(k) for k, v in _rounds(state).items() if k.isdigit() and isinstance(v, dict)]
    return (max(keys), _rounds(state)[str(max(keys))]) if keys else (0, {})


def same_target(rec, pr, head, pid, decision=None):
    return (bool(head) and rec.get("head") == head and rec.get("pr") in (None, pr) and rec.get("patch_id") == pid
            and rec.get("decision") == decision)


def mark_fix(box, issue, rnd, feedback, done, *, writer_cycle=None, check_sync=False, synced=False):
    state = read_state(box, issue)
    rounds = dict(_rounds(state))
    rec = dict(round_record(state, rnd))
    rec["fix"] = {"feedback": feedback or "", "done": bool(done)}
    if check_sync:
        rec["fix"]["check_sync"] = True
    rounds[str(rnd)] = rec
    changes = {}
    if synced:
        changes["fix_rounds"] = max(0, state.get("fix_rounds", 0) - 1)
    if writer_cycle is not None:
        changes["writer_base"] = writer_cycle
        if rec["verdict"].get("role") == "test_writer":
            changes.update(writer_cycle=writer_cycle + 1, writer_feedback=feedback)
    update_state(box, issue, rounds=rounds, **changes)
    return rec
