import argparse
import hashlib
import io
import json
import fcntl
import os
import re
import shlex
import sys
import tempfile
import time
from contextlib import contextmanager, redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import bounded_run  # noqa: E402
import evidence  # noqa: E402
import herdr_space  # noqa: E402
import name_conflicts  # noqa: E402
import team_layout  # noqa: E402
import report  # noqa: E402
import resources as host_resources  # noqa: E402
import sandbox  # noqa: E402
import use_check  # noqa: E402

BRANCH_TYPES = ("feat", "fix", "docs", "chore", "test", "refactor")
DECISION_KINDS = ("side_effect", "preference", "scope_change", "seam_change")
RELAY_ASK = {"needs-decision": "決定", "needs-info": "補充資訊", "ready-for-human": "處理"}
COORDINATOR_ASK = "需要 coordinator 依 contract 決定"
STATE_BY_STATUS = {"done": "完成", "blocked": "被擋", "needs-decision": "需要決定"}
NEEDS_COORDINATOR = "需 coordinator 決定"
NEEDS_HUMAN = "需要人處理"
STATE_BY_LABEL = {"needs-coordinator": NEEDS_COORDINATOR, "ready-for-human": NEEDS_HUMAN}
STUCK_APPROVAL = "疑似卡住（核准提示）"
NOTIFY_STATES = ("完成", "被擋", "需要決定", NEEDS_COORDINATOR, NEEDS_HUMAN, "疑似卡住", STUCK_APPROVAL, "疑似異常")
KEEP_STATES = ("被擋", "需要決定", NEEDS_COORDINATOR, NEEDS_HUMAN, "疑似卡住", STUCK_APPROVAL, "疑似異常")
QUOTA_WAIT = "等待額度"
LIVE_STATES = ("進行中", "疑似卡住", STUCK_APPROVAL, QUOTA_WAIT)
ESCALATED_STATES = ("需要決定", NEEDS_COORDINATOR, NEEDS_HUMAN)
BLOCKED = "被擋"
BLOCKED_CONFIRM_SAMPLES = 2
BLOCKED_FIELDS = ("blocked_samples", "blocked_confirmed", "blocked_without_lead", "report_settled")
STATE_BY_FORGE = {"done": "完成", "needs-decision": "需要決定", "needs-info": "需要決定", **STATE_BY_LABEL}
STATE_BY_AGENT = {"blocked": "被擋", "working": "進行中", "idle": "進行中", "unknown": "進行中"}


def lead_name(n, box=None):
    code = herdr_space.box_code(box)
    if code:
        return herdr_space.agent_name(code, n, "lead")
    return f"i{n}-claude-lead"


def _h(machine, argv):
    return (["--machine", machine] if machine else []) + list(argv)


def dispatch(n, run, cwd, machine=None, kind="claude", workspace=None, box=None):
    import herdr_drive
    import lead
    import team_layout
    cwd = lead.require_ws_cwd(cwd)
    code = herdr_space.code_for(cwd)
    if code:
        box = box or herdr_drive.default_box(cwd)
        name_conflicts.check(code, n, workspace, box, run, name_conflicts.planned(code, n), dispatch=True)
    got = team_layout.ensure_slot(f"i{n}", "lead", box or herdr_drive.default_box(None), workspace=workspace,
                                  machine=machine, cwd=cwd, run=run)
    pane = got["pane_id"]
    extra = ["--", *herdr_drive.NO_SUGGEST_ARGS] if kind == "claude" and not machine else []
    team_box = box or herdr_drive.default_box(cwd)
    def read(*args):
        rc, out = run(_h(machine, args))
        try:
            return {"error": out} if rc else json.loads(out)
        except ValueError:
            return {"raw": out}
    herdr_drive.wait_shell_ready(read, pane, lambda m: herdr_drive.shell_ready_cmd(m, bool(machine)),
                                 close=bool(got.get("created")), box=team_box)
    def start():
        rc, out = run(_h(machine, ["agent", "start", lead_name(n, box), "--kind", kind, "--pane", pane, "--timeout", "120000",
                                   *extra]))
        if rc:
            raise RuntimeError(f"herdr agent start {lead_name(n, box)} 失敗：{out}")
    herdr_drive.start_with_retry(start, new_pane=bool(got.get("created")),
                                 settle=lambda: herdr_drive.settle_shell(read, pane, remote=bool(machine),
                                                                         close=bool(got.get("created")), box=team_box),
                                 inspect_pane=lambda: herdr_drive.process_info(read, pane))
    import lead
    sent = _prompt_lead(n, f"你是 issue #{n} 的 lead，依設定檔執行該 issue 的 workflow。"
                         f"留言請遵循 references/writing.md。{lead.NO_RETURN}", run, machine, kind, box)
    if "waiting" in sent:
        raise RuntimeError(f"herdr agent prompt {lead_name(n, box)} 未送出：agent_blocked（{sent['waiting']}，#356）")


def _prompt_lead(n, text, run, machine=None, kind="claude", box=None):
    import herdr_drive

    def read():
        rc, out = run(_h(machine, ["agent", "read", lead_name(n, box), *herdr_drive.visible_args(kind)]))
        return out if rc == 0 else ""
    return herdr_drive.prompt_agent(lambda argv: run(_h(machine, argv)), read, lead_name(n, box), text, kind=kind)


def watch(n, run, machine=None, timeout_ms=600000, box=None):
    return run(_h(machine, ["agent", "wait", lead_name(n, box), "--timeout", str(timeout_ms)]))


def forward_reply(n, text, run, machine=None, box=None):
    sent = _prompt_lead(n, text, run, machine, box=box)
    return sent["result"] if "result" in sent else (1, f"agent_blocked: {sent['waiting']}（#356，未送出）")


def relay_to_user(line, question=None, lookup=None, *, decision_kind=None, is_defect=None, defect_issue=None):
    import decisions
    label, n, url = parse_escalation(line)
    if label == "needs-coordinator" and question is None:
        return f"issue #{n} {COORDINATOR_ASK}，請見 {url}"
    errs = decisions.check_lookup(question, lookup)
    if errs:
        raise ValueError("轉給使用者前須先查已決議內容（decisions.py lookup）：" + "；".join(errs))
    if decision_kind not in DECISION_KINDS and is_defect is None:
        raise ValueError("請標明決定類型 --decision-kind " + "|".join(DECISION_KINDS)
                         + " 或提供缺陷判斷 --is-defect true|false")
    fields = {"decision_kind": decision_kind, "defect_issue": defect_issue}
    if is_defect is not None:
        fields["is_defect"] = is_defect
    errs = report.defect_errors(fields)
    if errs:
        raise ValueError("；".join(errs))
    if is_defect:
        question = f"{question.strip()}（缺陷追蹤：#{defect_issue}）"
    ask = RELAY_ASK.get(label, "決定")
    return f"issue #{n} 需要你{ask}：{str(question).strip()}，請見 {url}\n{decisions.checked_line(lookup)}"


def parse_escalation(line):
    parts = (line or "").split()
    label = report.canonical_label(parts[0]) if parts else ""
    if len(parts) != 3 or label not in report.ESCALATION_LABELS or not parts[1].startswith("#") or not parts[1][1:].isdigit():
        raise ValueError(f"不是合法的上報訊息：{line!r}")
    return label, int(parts[1][1:]), parts[2]


def _notification(n, row):
    return f"#{n} {row['state']}" + (f" {row['handoff_url']}" if row.get("handoff_url") else "")


def _new_watch_report(row, message):
    key = row.get("handoff_url") or message
    if row.get("watch_report") == key:
        return False
    row["watch_report"] = key
    return True


def _new_blocked_episode(row, outcome):
    if row["state"] in ESCALATED_STATES:
        for field in BLOCKED_FIELDS:
            row.pop(field, None)
        return False
    blocked = row["state"] == BLOCKED
    if outcome not in ("alive", "skipped") or blocked == bool(row.get("blocked_confirmed")):
        if outcome in ("alive", "abnormal"):
            row.pop("blocked_samples", None)
        return False
    samples = row.get("blocked_samples", 0) + 1
    if outcome == "alive" and samples < BLOCKED_CONFIRM_SAMPLES:
        row["blocked_samples"] = samples
        return False
    row.pop("blocked_samples", None)
    row["blocked_confirmed"] = blocked
    return blocked


class StatusTable:
    def __init__(self):
        self.rows = {}
        self._pending = []

    def _set(self, n, state, now, url=None):
        row = self.rows.setdefault(n, {"state": None, "handoff_url": None, "updated": None})
        changed = row["state"] != state
        row["state"], row["updated"] = state, now
        if url:
            if state in ESCALATED_STATES and url != row.get("handoff_url"):
                changed = True
            row["handoff_url"] = url
        if changed and state in NOTIFY_STATES:
            self._pending.append(_notification(n, row))

    def dispatched(self, n, now, config=None, box=None):
        prev = self.rows.get(n) or {}
        finished = prev.get("state") == "完成" or "closed" in prev
        self._set(n, "進行中", now)
        for field in BLOCKED_FIELDS:
            self.rows[n].pop(field, None)
        if finished:
            self.rows[n].pop("closed", None)
            self.rows[n]["dispatched_at"] = now
        self.rows[n].setdefault("dispatched_at", now)
        if config:
            self.rows[n]["config"] = os.path.abspath(config)
        if box:
            self.rows[n]["box"] = os.path.abspath(box)

    def on_forge(self, n, fs, now):
        state = STATE_BY_FORGE.get((fs or {}).get("kind"))
        if not state:
            return False
        self._set(n, state, now, fs.get("handoff_url"))
        row = self.rows[n]
        if fs.get("pr"):
            row["pr"] = fs["pr"]
        if fs.get("pr_state"):
            row["pr_state"] = fs["pr_state"]
        return True

    def blocked(self, n, now):
        self._set(n, "被擋", now)
        self.rows[n]["blocked_without_lead"] = True

    def on_agent_status(self, n, agent_status, now):
        row = self.rows.get(n)
        if row:
            row.pop("blocked_without_lead", None)
        if row and row["state"] in ("完成", "需要決定", NEEDS_COORDINATOR, NEEDS_HUMAN) and agent_status != "blocked":
            return
        state = STATE_BY_AGENT.get(agent_status, "進行中")
        if row and row["state"] == "進行中" and state == "進行中" and agent_status != "working":
            return
        self._set(n, state, now)

    def on_closed(self, n, now, items, residual, done=False):
        row = self.rows.setdefault(n, {"state": None, "handoff_url": None, "updated": None})
        row["closed"] = {"at": now, "items": list(items), "residual": list(residual)}
        if done and not residual and row["state"] != "完成":
            row["state"], row["updated"] = "完成", now

    def lead_gone(self, n, now):
        self._set(n, "疑似異常", now)

    def check_stale(self, now, timeout_s):
        out = []
        for n in sorted(self.rows):
            row = self.rows[n]
            if row["state"] != "進行中":
                continue
            try:
                idle = float(now) - float(row["updated"])
            except (TypeError, ValueError):
                continue
            if idle > timeout_s:
                self._set(n, "疑似卡住", row["updated"])
                out.append(n)
        return out

    def check_stuck(self, n, obs, now, lim):
        import stuck
        row = self.rows.get(n)
        if not row or row["state"] not in LIVE_STATES:
            return None
        probe, verdict = stuck.evaluate(row.get("probe"), obs, now, lim)
        row["probe"] = probe
        if obs.get("quota_until", 0) > now and verdict != STUCK_APPROVAL:
            self._set(n, QUOTA_WAIT, now)
            return None
        if row["state"] == QUOTA_WAIT:
            self._set(n, "進行中", now)
        if verdict is None:
            if probe.get("progress") == now and "agents" in probe and probe["agents"]:
                row["updated"] = now
                if row["state"] != "進行中":
                    row["state"] = "進行中"
            return None
        row["state"] = verdict
        if probe.get("notified") != verdict:
            probe["notified"] = verdict
            self._pending.append(f"#{n} {verdict}" + (f" {row['handoff_url']}" if row["handoff_url"] else ""))
        return verdict

    def save(self, path):
        d = os.path.dirname(os.path.abspath(path))
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".status-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"rows": {str(n): r for n, r in self.rows.items()}, "pending": self._pending}, f, ensure_ascii=False)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise

    @classmethod
    def load(cls, path):
        t = cls()
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            t.rows = {int(n): r for n, r in data["rows"].items()}
            t._pending = list(data.get("pending", []))
        except (OSError, ValueError, KeyError, AttributeError):
            return cls()
        return t

    def pop_notification(self):
        return self._pending.pop(0) if self._pending else None

    @staticmethod
    def _resources(row):
        state = row["state"]
        if state in KEEP_STATES:
            return f"保留（{state}）：agent 與 tab 不關閉"
        if state == "完成":
            closed = row.get("closed")
            if not closed:
                return "待關閉"
            return f"殘留 {len(closed['residual'])} 項" if closed.get("residual") else "已關閉"
        return "-"

    def render(self, resources=None):
        lines = ["| issue | 狀態 | 最後交接留言 | 更新 | 資源 |", "|---|---|---|---|---|"]
        for n in sorted(self.rows):
            r = self.rows[n]
            resource = (resources or {}).get(n, self._resources(r))
            lines.append(f"| #{n} | {r['state']} | {r['handoff_url'] or '-'} | {r['updated']} | {resource} |")
        return "\n".join(lines) + "\n"


HERE = os.path.dirname(os.path.abspath(__file__))


def current_branch(box, n):
    try:
        with open(os.path.join(box, f"lead-{n}.state.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError):
        return None
    branch = data.get("branch") if isinstance(data, dict) else None
    return branch if isinstance(branch, str) and branch else None


def stale_final(row, fs):
    since, at = (row or {}).get("dispatched_at"), fs.get("final_at")
    return isinstance(since, (int, float)) and isinstance(at, (int, float)) and at < since


def lead_running(box, n):
    if not box:
        return False
    try:
        with open(os.path.join(box, f"lead-{n}.lock"), "rb") as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except FileNotFoundError:
        return False
    return False


def refresh(n, run, machine, table, now, forge=None, box=None, show_pending=False, resample_blocked=False):
    row = table.rows.get(n)
    if row and row["state"] == "完成":
        return "skipped"
    fs = None
    if forge is not None:
        branch = current_branch(box, n) if box else None
        try:
            fs = forge(n, current_branch=branch) if branch else forge(n)
        except Exception:  # noqa: BLE001
            return "unknown"
    if fs is not None and fs.get("kind") == "done" and stale_final(row, fs):
        fs = dict(fs, kind=None)
    if fs is not None:
        if table.on_forge(n, fs, now):
            return "reported"
        if row and row["state"] in ESCALATED_STATES:
            table._set(n, "進行中", now)
    sampled_states = LIVE_STATES + ("疑似異常",) + ((BLOCKED,) if resample_blocked else ())
    if row and row["state"] not in sampled_states:
        return "skipped"
    try:
        rc, out = run(_h(machine, ["agent", "list"]))
        agents = json.loads(out)["result"]["agents"] if rc == 0 else None
    except Exception:  # noqa: BLE001
        agents = None
    if agents is None:
        return "unknown"
    if show_pending:
        import herdr_drive
        for agent in agents:
            if agent.get("agent_status") != "blocked":
                continue
            name = agent.get("name") or ""
            if herdr_space.box_code(box):
                if not team_layout.registered(box, n, agent):
                    continue
            elif not name.startswith(f"i{n}-"):
                continue
            try:
                rc, screen = run(_h(machine, ["agent", "read", name, "--source", "visible"]))
            except Exception:  # noqa: BLE001
                continue
            prompt = herdr_drive.parse_prompt(herdr_drive.strip_input_box(screen), agent.get('kind')) if not rc else None
            if prompt and prompt.get("command"):
                print(f"#{n} {name} 等待核准：{herdr_drive.redact(prompt['command'])}")
    mine = next((a for a in agents if a.get("name") == lead_name(n, box)), None)
    if mine or lead_running(box, n):
        table.on_agent_status(n, mine.get("agent_status") if mine else "working", now)
        return "alive"
    if row and row["state"] == BLOCKED and (row.get("blocked_confirmed") or row.get("blocked_without_lead")):
        return "skipped"
    if not row or row["state"] != "疑似異常":
        table.lead_gone(n, now)
    return "abnormal"


def forge_readers(cfg_path=None, factory=None):
    cache = {}

    def build(path):
        if path not in cache:
            try:
                if factory:
                    cache[path] = factory(path)
                else:
                    import tomllib
                    import forge_state
                    with open(path, "rb") as f:
                        cache[path] = forge_state.reader(tomllib.load(f))
            except Exception as e:  # noqa: BLE001
                print(f"警告：無法建立 forge 讀取器（{type(e).__name__}: {str(e)[:120]}）；狀態只依 herdr 推導，不判完成",
                      file=sys.stderr)
                cache[path] = None
        return cache[path]

    def for_row(row):
        path = cfg_path or (row or {}).get("config")
        return build(path) if path else None
    return for_row


def warn_missing_config(rows, cfg_path=None):
    if cfg_path:
        return []
    missing = sorted(n for n, r in rows.items() if r.get("state") != "完成" and not r.get("config"))
    if missing:
        print("警告：" + "、".join(f"#{n}" for n in missing) + " 在狀態表沒有記設定檔（#371 之前派工），不讀 forge、不判完成；"
              "請加 --config <設定檔>", file=sys.stderr)
    return missing


def lead_run_command(config, issue, slug, ws, cwd, base=None, branch_type=None, no_behavior=False,
                     skip_issue_lint=None, abandon=None, decision=None, decided_by="coordinator", test_host=None):
    q = shlex.quote
    parts = ["HERDR_TRACKS_CONFIG=" + q(config), "python3", "-I", q(os.path.join(HERE, "lead_run.py")), "--config", q(config), "--issue", str(issue),
             "--slug", q(slug), "--ws", q(ws), "--cwd", q(cwd)]
    if base:
        parts += ["--base", q(base)]
    if branch_type:
        parts += ["--branch-type", q(branch_type)]
    if no_behavior:
        parts.append("--no-behavior")
    if skip_issue_lint is not None:
        parts += ["--skip-issue-lint"] + ([q(skip_issue_lint)] if skip_issue_lint else [])
    if abandon is not None:
        parts += ["--abandon", q(abandon)]
    if decision is not None:
        parts += ["--decision", q(decision)]
        if decided_by not in ("coordinator", "owner"):
            raise ValueError(f"decided_by 只能是 coordinator 或 owner：{decided_by!r}")
        if decided_by == "owner":
            parts += ["--decided-by", "owner"]
    if test_host:
        parts.append("--test-host=" + q(test_host))
    return " ".join(parts)


def decide(io, target, n, kind, basis, text, date=None, by="coordinator", acceptance="", return_target=None,
           waiver=""):
    import decisions
    import lead_io
    errs = report._scan(str(text or "")) + report._scan(str(basis or ""))
    errs += evidence.check_decision(str(text or ""), str(basis or ""))
    errs += report._scan(acceptance)
    if errs:
        raise ValueError("決定內容未通過檢查：" + "；".join(sorted(set(errs))))
    if not re.search(r"https://[\w.-]+", basis):
        cited = evidence.ISSUE.search(basis)
        repo = re.search(r"([\w.-]+/[\w.-]+)$", basis[:cited.start()], re.ASCII) if cited else None
        link = (f"https://github.com/{repo[1]}/issues/{cited[0][1:]}" if repo
                else io.issue_url(int(cited[0][1:]) if cited else n))
        basis = f"{basis} {link}"
    body = decisions.decision_comment(by, kind, basis, text, date or time.strftime("%Y-%m-%d"),
                                      acceptance=acceptance, waiver=waiver)
    if target not in ("issue", "pr"):
        raise ValueError(f"target 只能是 issue 或 pr：{target!r}")
    if target == "issue" and kind == "return" and return_target:
        body += f"退回對象：{return_target}\n"
    return lead_io.send_generated(io, n, body, pr=target == "pr")


BLOCKED_EXIT = 5
STOP_WAIT_S = 10
BLOCK_REASONS = (
    ("agent_not_ready", ("agent_not_ready", "blocked during startup"),
     "agent 啟動時被擋（常見：信任資料夾、登入或授權提示）；用 herdr pane read 看畫面，處理後重新 dispatch"),
)
GENERIC_REASON = ("launch_failed", "啟動 lead 失敗；檢查 herdr 是否在執行、設定檔與帳號，修正後重新 dispatch")


def classify_failure(message):
    low = (message or "").lower()
    for reason, needles, hint in BLOCK_REASONS:
        if any(n in low for n in needles):
            return reason, hint
    return GENERIC_REASON


def _owned_label(n, label):
    parts = (label or "").split()
    return bool(parts) and parts[-1] == f"i{n}"


def _team_survey(n, run, machine, box, code, keep_shared=False):
    table, problem = team_layout.load_table(box, n)
    if problem:
        raise RuntimeError(problem)
    if not table:
        return None
    if table.get("machine") != machine or not table.get("tab_id"):
        raise RuntimeError("位置表與目標機器或分頁不符")
    h = team_layout.Herdr(run, machine, table.get("workspace"))
    panes = h.call("pane", "list", *h._ws())["panes"]
    agents = h.call("agent", "list")["agents"]
    return table["tab_id"], team_layout.survey(herdr_space.prefix(code, n), table, agents, panes, keep_shared=keep_shared)


def _survey_targets(tab, found, keep_tabs=()):
    owned = found["recorded"] | found["team"]
    if tab not in keep_tabs and owned and not found["unknown"]:
        return [("tab", tab)]
    return [("pane", pane) for pane in sorted(owned)]


def _survey_residual(tab, found):
    names = found["names"]
    left = [f"{kind} {target}" for kind, target in _survey_targets(tab, found) if target not in found["team"]]
    left += [f"agent {names[pane]}（pane {pane}）" for pane in sorted(found["team"])]
    left += [team_layout.describe_unconfirmed(pane, names.get(pane)) for pane in sorted(found["unknown"])]
    return left + [team_layout.describe_unconfirmed(a["pane_id"], a["name"]) for a in found["stray"]]


def _live_team(n, run, machine, box, code):
    return _live_survey(n, run, machine, box, code)[:2]


def _live_survey(n, run, machine, box, code, check_panes=False):
    def listing(kind, key, *args):
        rc, out = run(_h(machine, [kind, "list", *args]))
        if rc != 0:
            raise RuntimeError(f"herdr {kind} list 失敗（結束碼 {rc}），不關閉任何 tab 或 pane")
        return json.loads(out)["result"][key]
    agents, tabs = listing("agent", "agents"), listing("tab", "tabs")
    if code:
        workspace = herdr_space.configured_id(Path(box).resolve().parent) or os.environ.get("HERDR_WORKSPACE_ID", "w1")
        tabs = [t for t in tabs if t.get("workspace_id", t["tab_id"].partition(":")[0]) == workspace]
    live_tabs = {t["tab_id"] for t in tabs}
    mine = [a for a in agents if (a.get("name") or "").startswith(herdr_space.prefix(code, n))
            and (not code or (a.get("tab_id") in live_tabs and a.get("workspace_id", workspace) == workspace))]
    labelled = [t["tab_id"] for t in tabs if _owned_label(n, t.get("label"))]
    panes = listing("pane", "panes", "--workspace", workspace) if code and check_panes and labelled else []
    team = {a.get("pane_id") for a in mine}
    owned, unknown = [], {}
    for tab in labelled:
        inside = [a for a in agents if a.get("tab_id") == tab]
        names = {a.get("pane_id"): a.get("name") for a in inside}
        others = {p["pane_id"]: names.get(p["pane_id"]) for p in panes
                  if p.get("tab_id") == tab and p["pane_id"] not in team}
        unknown.update(others)
        if others or (code and not inside) or any(a not in mine for a in inside):
            continue
        owned.append(tab)
    return mine, owned, unknown


def _dispatch_snapshot(run, machine, workspace):
    h = team_layout.Herdr(run, machine, workspace)
    tabs = {t["tab_id"] for t in h.call("tab", "list", *h._ws())["tabs"]}
    panes = h.call("pane", "list", *h._ws())["panes"]
    tabs.update(p["tab_id"] for p in panes)
    return tabs, {p["pane_id"] for p in panes}


def close_issue_resources(n, run, machine=None, box=None, *, keep_tabs=(), keep_panes=(), keep_shared=False,
                          check_panes=False):
    code = herdr_space.box_code(box)
    found = _team_survey(n, run, machine, box, code, keep_shared) if code else None
    if found:
        targets = _survey_targets(*found, keep_tabs)
    else:
        mine, tabs, _ = _live_survey(n, run, machine, box, code, check_panes)
        tabs = [tab for tab in tabs if tab not in keep_tabs]
        targets = [("tab", tab) for tab in tabs]
        targets.extend(("pane", a["pane_id"]) for a in mine if a.get("tab_id") not in tabs)
    closed = []
    for kind, target in targets:
        if kind == "pane" and target in keep_panes:
            continue
        rc, _ = run(_h(machine, [kind, "close", target]))
        if rc == 0:
            closed.append(f"{kind} {target}")
    return closed


def residual_resources(n, run, machine=None, box=None, *, keep_shared=False, check_panes=False):
    try:
        code = herdr_space.box_code(box)
        found = _team_survey(n, run, machine, box, code, keep_shared) if code else None
        if found:
            return _survey_residual(*found)
        mine, tabs, unknown = _live_survey(n, run, machine, box, code, check_panes)
        left = [f"agent {a['name']}" for a in mine] + [f"tab {tab}" for tab in tabs]
        return left + [team_layout.describe_unconfirmed(pane, unknown[pane]) for pane in sorted(unknown)]
    except RuntimeError as exc:
        return [f"無法確認：{exc}"]
    except Exception:  # noqa: BLE001
        return ["無法確認：herdr 輸出無法解析"]


def close_verified(n, run, machine=None, box=None, *, preserve_log=False, keep_shared=False, check_panes=False):
    closed = []
    mode = {"keep_shared": keep_shared, "check_panes": check_panes}
    try:
        closed += close_issue_resources(n, run, machine, box, **mode)
    except Exception:  # noqa: BLE001
        pass
    residual = residual_resources(n, run, machine, box, **mode)
    if residual:
        try:
            closed += close_issue_resources(n, run, machine, box, **mode)
        except Exception:  # noqa: BLE001
            pass
        residual = residual_resources(n, run, machine, box, **mode)
    if box and not residual:
        try:
            if preserve_log:
                Path(team_layout.table_path(box, n)).unlink(missing_ok=True)
            elif team_layout.forget(box, n):
                closed.append(f"位置表 team-{n}.layout.json")
        except OSError:
            pass
    return {"closed": closed, "residual": residual}


def close_and_record(n, run, machine, table, now, box=None, *, check_panes=False):
    row = table.rows.get(n)
    if not row or row["state"] != "完成" or _cleanly_closed(row):
        return None
    res = close_verified(n, run, machine, box, check_panes=check_panes)
    table.on_closed(n, now, res["closed"], res["residual"])
    return res


def close_summary(n, res):
    left = "；".join(res["residual"]) if res["residual"] else "無"
    done = "、".join(res["closed"]) if res["closed"] else "無"
    return f"關閉 #{n}：已關閉 {done}；殘留：{left}"


def sweep(table, run, machine=None, extra=(), box=None):
    cands = sorted({n for n, r in table.rows.items() if r["state"] == "完成"} | set(extra))
    out = []
    for n in cands:
        left = residual_resources(n, run, machine, box or table.rows.get(n, {}).get("box"))
        if left:
            out.append({"issue": n, "items": left})
    return out


def _orphan_candidates(table, run, machine):
    closed = {n for n, row in table.rows.items() if row["state"] == "完成" and _cleanly_closed(row)}
    if not closed:
        return closed
    try:
        agents = team_layout.Herdr(run, machine).call("agent", "list")["agents"]
        found = (re.match(r"[a-z0-9]{1,5}-i([0-9]+)-", a.get("name") or "") for a in agents)
        return closed & {int(m[1]) for m in found if m}
    except (team_layout.TeamLayoutError, KeyError, TypeError, AttributeError):
        return set()


def _has_orphans(n, run, machine, box):
    try:
        code = herdr_space.box_code(box)
        if not code or lead_running(box, n) or os.path.exists(team_layout.table_path(box, n)):
            return False
        return any(_live_team(n, run, machine, box, code))
    except (RuntimeError, ValueError, KeyError, TypeError, OSError):
        return False


def read_issue_screens(n, run, machine=None, lines=80, box=None):
    import herdr_drive
    try:
        rc, out = run(_h(machine, ["agent", "list"]))
        agents = json.loads(out)["result"]["agents"] if rc == 0 else []
    except Exception:  # noqa: BLE001
        return ""
    texts = []
    for a in agents:
        if not a.get("pane_id"):
            continue
        if herdr_space.box_code(box):
            if not team_layout.registered(box, n, a):
                continue
        elif not (a.get("name") or "").startswith(f"i{n}-"):
            continue
        try:
            rc, out = run(_h(machine, ["pane", "read", a["pane_id"], "--source", "visible"]))
            if rc != 0 or not (out or "").strip():
                rc, out = run(_h(machine, ["pane", "read", a["pane_id"], "--source", "recent-unwrapped", "--lines", str(lines)]))
        except Exception:  # noqa: BLE001
            continue
        if rc == 0 and out:
            texts.append(herdr_drive.redact(herdr_drive.strip_input_box(out)))
    return "\n".join(texts)


def refine_reason(n, run, machine, reason, hint, box=None):
    import herdr_drive
    text = read_issue_screens(n, run, machine, box=box)
    c = herdr_drive.classify_block(text)
    return (reason, hint) if c["reason"] == "unknown" else (c["reason"], c["hint"])


def _herdr_run(argv):
    p = bounded_run.capture(["herdr", *argv])
    if p.returncode == 0:
        return 0, p.stdout.strip()
    return p.returncode, (p.stdout + p.stderr).strip()


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def _flush_notifications(t):
    out = []
    while True:
        m = t.pop_notification()
        if m is None:
            return out
        out.append(m)


def _warn_state_in_worktree(state):
    import herdr_drive
    if herdr_drive.box_in_worktree(os.path.dirname(os.path.abspath(state))):
        print("警告：狀態表存檔位置在 git 工作樹內（src 或 worktree 會被弄髒）；"
              "請改放 <ws>/.box 之類的非 git 資料夾（--state <ws>/.box/coord/state.json）", file=sys.stderr)


def _team_box(a, row=None):
    import herdr_drive
    box = getattr(a, "box", None)
    if box:
        return box
    ws = getattr(a, "ws", None)
    if ws:
        return herdr_drive.default_box(ws)
    if row and row.get("box"):
        return row["box"]
    parent = os.path.dirname(os.path.abspath(a.state))
    return parent if os.path.basename(parent) == ".box" else None


def unresolved_team(n, run, machine, box):
    if box:
        return False
    try:
        rc, out = run(_h(machine, ["agent", "list"]))
        rows = json.loads(out)["result"]["agents"] if not rc else []
        return any(re.fullmatch(rf"[a-z0-9]{{1,5}}-i{n}-lead", row.get("name") or "") for row in rows)
    except (KeyError, TypeError, ValueError):
        return False


MACHINE_UNSUPPORTED = ("dispatch 暫不支援 --machine（#497）：lead 只會在本機啟動，遠端派工尚未實作；"
                       "請拿掉 --machine 在本機派工")

BATCH_OPTIONS = ("config", "ws", "cwd", "base", "branch_type", "machine", "workspace", "box")


def _is_dispatcher():
    return os.environ.get("HERDR_TRACKS_ROLE") == "dispatcher"


def _topic_path(a):
    return Path(_team_box(a)) / f"i{a.issue}-single-topic.json"


def _issue_data(read, repo, issue):
    return json.loads(read("issue", "view", str(issue), "-R", repo, "--json", "body,labels,comments"))


def _topic_digest(data):
    comments = [((c.get("author") or {}).get("login"), c["body"]) for c in data["comments"]]
    content = json.dumps([data["body"], comments], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def run_topic(a, gh):
    import herdr_drive
    import tomllib

    if "HERDR_TRACKS_AGENT" in os.environ and not _is_dispatcher():
        _emit({"error": "只有 coordinator 可以執行 topic"})
        return 1
    if not a.reason or a.issue <= 0:
        _emit({"error": "請提供正整數 issue 編號及非空白的判斷原因"})
        return 1
    try:
        with open(a.config, "rb") as f:
            cfg = tomllib.load(f)
        data = _issue_data(gh or _default_gh(cfg), cfg["forge"]["repo"], a.issue)
        record = {"single": a.single == "yes", "reason": a.reason, "sha256": _topic_digest(data),
                  "time": int(time.time())}
        path = _topic_path(a)
        path.parent.mkdir(parents=True, exist_ok=True)
        herdr_drive.write_json_atomic(path, record)
    except Exception as exc:  # noqa: BLE001
        _emit({"error": f"無法記錄單一事件判斷：{exc}"})
        return 1
    _emit({"issue": a.issue, "single": record["single"]})
    return 0


def _topic_problems(a, data):
    command = f"coordinator.py topic --issue {a.issue} --single yes|no --reason <原因> --config <設定檔> --ws <工作區>"
    missing = [f"請 coordinator 讀完整內文與留言，記錄單一事件判斷：{command}"]
    try:
        record = json.loads(_topic_path(a).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return missing
    if (not isinstance(record, dict) or not isinstance(record.get("single"), bool)
            or not isinstance(record.get("reason"), str) or not record["reason"].strip()
            or type(record.get("time")) is not int or record["time"] <= 0):
        return missing
    if record.get("sha256") != _topic_digest(data):
        return [f"內文或留言與紀錄不符，請重新判斷單一事件並執行 {command}"]
    if not record["single"]:
        return ["包含多件事，請 coordinator 先拆分 issue 再分別派工"]
    return []


def _started(a, read, repo):
    import single_issue
    if (Path(_team_box(a)) / f"lead-{a.issue}.state.json").is_file():
        return True
    try:
        prs = json.loads(read("pr", "list", "-R", repo, "--state", "all", "--search", f"{a.issue} in:body",
                              "--limit", "1000", "--json", "body"))
        return any(not single_issue.validate(pr, a.issue, repo) for pr in prs)
    except Exception:  # noqa: BLE001
        print(f"無法確認 #{a.issue} 是否已有 PR，依首次派工核對單一事件", file=sys.stderr)
        return False


def _dispatch_problems(a, cfg, accounts, gh):
    import lead_run
    from lead_run import body_lint

    read = gh or _default_gh(cfg)
    repo = cfg["forge"]["repo"]
    data = _issue_data(read, repo, a.issue)
    if not _started(a, read, repo):
        problems = _topic_problems(a, data)
        if problems:
            return problems
    if a.no_behavior:
        return []
    if body_lint.is_exempt(a.issue, body_lint.issue_lint_since(a.ws)):
        return []
    labels = {label["name"] for label in data["labels"]}
    trusted = {accounts[key] for key in ("lead", "admin") if accounts.get(key)}
    records = ({"author": (c.get("author") or {}).get("login"), "body": c["body"]} for c in data["comments"])
    body = lead_run.supplemented_issue(data["body"], records, trusted)
    return lead_run.issue_problems(body, a.branch_type == "fix", "research" in labels,
                                   "bug" in labels, a.skip_issue_lint is None, a.ws)


def _default_gh(cfg):
    import lead_io
    io = lead_io.LeadIO(cfg["forge"]["repo"], cfg["forge"]["accounts"]["lead"])
    return io.gh


@contextmanager
def queue_lock(state):
    import fcntl
    directory = os.open(Path(state).parent, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        yield
    finally:
        os.close(directory)


def release_idle(n, row, run, paused, machine=None):
    try:
        _release_idle(n, row, run, paused, machine)
    except (team_layout.TeamLayoutError, OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f"#{n} 無法確認回收結果，留待重試：{exc}", file=sys.stderr)


def _release_idle(n, row, run, paused, machine):
    box = row.get("box")
    if not box or row.get("closed") or lead_running(box, n):
        return
    layout, problem = team_layout.load_table(box, n)
    if problem or (layout and layout.get("machine") != machine):
        return
    workspace = layout.get("workspace") if layout else None
    if not paused:
        if layout and layout.get("finished"):
            team_layout.mark_finished(f"i{n}", box, [], workspace=workspace, machine=machine, run=run)
        return
    agents, tabs = _live_team(n, run, machine, box, herdr_space.box_code(box))
    if layout:
        h = team_layout.Herdr(run, machine, workspace)
        agents.extend(h.agents(layout["tab_id"]))
    elif not agents and not tabs:
        return
    if any(a.get("agent_status") == "working" for a in agents) or lead_running(box, n):
        return
    result = close_verified(n, run, machine, box, preserve_log=True)
    if not result["residual"]:
        names = {a.get("pane_id"): a.get("name") for a in agents}
        slots = layout["slots"] if layout else {name: pane for pane, name in names.items()}
        for role, pane in slots.items():
            team_layout.record(box, n, f"暫停釋放 {role} {names.get(pane)}（pane {pane}）")


def save_builder_resume(n, box, ws, command, cfg):
    import preflight
    import round_restart
    import wtlayout
    args = shlex.split(command)

    def option(flag, default=None):
        return args[args.index(flag) + 1] if flag in args else default

    root = f"{option('--branch-type', 'feat')}/{n}-{option('--slug')}"
    saved = round_restart.read_state(box, n).get("branch") or ""
    branch = saved if re.fullmatch(re.escape(root) + r"-r[0-9]+", saved) else root
    worktree = wtlayout.locate(ws, branch, n)
    path = Path(box) / round_restart.builder_resume_name(n, branch)
    if not (Path(worktree) / ".git").exists():
        path.unlink(missing_ok=True)
        return

    def git(*args):
        result = bounded_run.capture(["git", "-C", worktree, "--git-dir=.git", "-c", "core.quotePath=false", *args])
        if result.returncode:
            raise RuntimeError(f"無法讀取 #{n} 的 Git {args[0]}")
        return result.stdout.rstrip() or "無"

    base = option("--base") or preflight.resolve_default_branch(cfg, preflight.run)
    if not base:
        raise RuntimeError(f"無法確認 #{n} 的目標分支")
    commits = git("log", "--format=%h %B", f"origin/{base}..HEAD")
    files = git("status", "--porcelain", "--untracked-files=all")
    text = (f"【暫停後接續，以下為 Git 紀錄，僅供參考】\n分支提交與測試結果：\n{commits}\n"
            f"未提交檔案：\n{files}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=box, encoding="utf-8", delete=False) as stream:
        stream.write(text)
    os.replace(stream.name, path)


def resume_command(n, row, slug=None, branch_type=None):
    if row.get("lead_command"):
        return row["lead_command"]
    missing = [flag for flag, value in (("--slug", slug), ("--branch-type", branch_type)) if not value]
    if missing:
        raise RuntimeError(f"#{n} 派工紀錄缺少 lead_command，請在 resume 補上 {'、'.join(missing)}")
    import lead_run
    if not lead_run._SLUG.match(slug):
        raise RuntimeError(f"slug 只能是小寫英數與 -：{slug!r}")
    for field in ("config", "box"):
        if not row.get(field):
            raise RuntimeError(f"#{n} 派工紀錄缺少 {field}")
    ws = str(Path(row["box"]).resolve().parent)
    return lead_run_command(row["config"], n, slug, ws, ws, branch_type=branch_type)


def resume_problem(n, row, state):
    if not row.get("box") or row.get("closed"):
        return None
    missing = [field for field in ("config", "lead_command") if not row.get(field)]
    if not missing:
        return None
    problem = f"#{n} 派工紀錄缺少 {'、'.join(missing)}，暫停後無法接回，未暫停也未關閉隊伍"
    if "config" in missing:
        return f"{problem}。請先在狀態表補回 config（設定檔路徑）"
    command = shlex.join(["python3", "-I", str(Path(__file__).resolve()), "resume", "--state", str(state),
                          "--issue", str(n)])
    return f"{problem}。請先執行 {command} --slug <slug> --branch-type <分支類型> 補上指令，再重新暫停"


def resume_lead(n, row, launcher):
    import lead
    import roles
    import tomllib
    box = row.get("box")
    if not box or row.get("closed") or lead_running(box, n):
        return
    command = resume_command(n, row)
    if not row.get("config"):
        raise RuntimeError(f"#{n} 派工紀錄缺少 config")
    _, problem = team_layout.load_table(box, n)
    if problem:
        raise RuntimeError(problem)
    ws = str(Path(box).resolve().parent)
    with open(row["config"], "rb") as f:
        cfg = tomllib.load(f)
        resolved = roles.resolve_all(cfg, ws)
    workspace = herdr_space.configured_id(Path(ws)) or os.environ.get("HERDR_WORKSPACE_ID", "w1")
    save_builder_resume(n, box, ws, command, cfg)
    (launcher or lead.launch)(n, row["config"], workspace, ws, resolved["accounts"]["lead"],
                              cmd=command, box=box, coordinator=resolved["coordinator"])


def pause_commands(state, rows, run):
    import expand
    issues = expand.load_queue(state)["issues"]
    commands = []
    for n, row in sorted(rows.items()):
        box = row.get("box")
        if not box or row.get("closed") or expand.paused(issues.get(n, {})):
            continue
        try:
            if lead_running(box, n):
                continue
            layout, problem = team_layout.load_table(box, n)
            if problem or (layout and layout.get("machine")):
                continue
            agents, _ = _live_team(n, run, None, box, herdr_space.box_code(box))
            if layout:
                h = team_layout.Herdr(run, None, layout.get("workspace"))
                agents.extend(h.agents(layout["tab_id"]))
            if agents and all(agent.get("agent_status") in ("idle", "done") for agent in agents):
                commands.append(shlex.join(["python3", "-I", str(Path(__file__).resolve()), "pause",
                                            "--state", str(state), "--issue", str(n), "--reason", "釋放記憶體"]))
        except (team_layout.TeamLayoutError, OSError, RuntimeError, ValueError, KeyError):
            continue
    return commands


def request_stop(n, row):
    import round_restart
    box = row.get("box")
    if not box or row.get("closed"):
        return
    request = Path(round_restart.pause_path(box, n))
    if lead_running(box, n):
        request.touch()
    else:
        request.unlink(missing_ok=True)


def withdraw_stop(n, row):
    import round_restart
    box = row.get("box")
    if not box:
        return
    Path(round_restart.pause_path(box, n)).unlink(missing_ok=True)
    try:
        os.unlink(round_restart.pause_path(box, n, "stopped"))
    except FileNotFoundError:
        return
    deadline = time.monotonic() + STOP_WAIT_S
    while lead_running(box, n):
        if time.monotonic() >= deadline:
            raise RuntimeError(f"#{n} 的流程正在停下，請稍後再執行 resume")
        time.sleep(0.1)


def pause_status(n, row, run):
    box = row.get("box")
    if not box or row.get("closed"):
        return {}
    try:
        agents, _ = _live_team(n, run, None, box, herdr_space.box_code(box))
        working = [team_layout.role_of_agent(agent.get("name")) or agent.get("name") for agent in agents
                   if agent.get("agent_status") == "working"]
    except (team_layout.TeamLayoutError, OSError, RuntimeError, ValueError, KeyError):
        working = None
    if working:
        return {"status": "waiting", "detail": f"等待 {'、'.join(working)} 完成後停下"}
    if lead_running(box, n):
        return {"status": "waiting", "detail": "等待目前步驟完成後停下"}
    if working is None:
        return {"status": "unknown", "detail": "流程沒有在執行，無法確認角色是否仍在工作"}
    return {"status": "stopped", "detail": "已停下"}


def run_pause(a, run=None, launcher=None):
    import expand
    queue = expand.load_queue(a.state)
    issues = queue["issues"]
    if a.cmd == "pauses":
        rows = []
        if expand.paused(queue, queue=True):
            rows.append({"queue": True, **queue["pause"]})
        rows.extend({"issue": n, **entry["pause"]} for n, entry in sorted(issues.items()) if expand.paused(entry))
        _emit(rows)
        return 0
    if a.queue:
        target = queue
        scope = {"queue": True}
    else:
        if a.issue not in issues and a.issue not in StatusTable.load(a.state).rows:
            _emit({"error": f"狀態表與佇列都沒有 #{a.issue}"})
            return 1
        target = issues.setdefault(a.issue, {})
        scope = {"issue": a.issue}
    row = {} if a.queue else StatusTable.load(a.state).rows.get(a.issue, {})
    if a.cmd == "pause":
        pause = {"reason": a.reason.strip()}
        if a.basis.strip():
            pause["basis"] = a.basis.strip()
        target["pause"] = pause
        if not expand.paused(target, queue=a.queue):
            _emit({"error": "暫停須有原因，整個佇列暫停另須依據"})
            return 1
        problem = resume_problem(a.issue, row, a.state)
        if problem:
            _emit({"error": problem})
            return 1
        request_stop(a.issue, row)
    else:
        open_team = row.get("box") and not row.get("closed") and not expand.paused(target)
        rebuild = bool(row) and not row.get("lead_command") and bool(a.slug or a.branch_type or open_team)
        try:
            if rebuild:
                row["lead_command"] = resume_command(a.issue, row, a.slug, a.branch_type)
            withdraw_stop(a.issue, row)
            if row and expand.paused(target):
                resume_lead(a.issue, row, launcher)
        except (team_layout.TeamLayoutError, OSError, RuntimeError, ValueError, KeyError) as exc:
            problem = "重建 lead 失敗，保留暫停" if expand.paused(target) else "無法補上啟動指令"
            _emit({"error": f"{problem}：{exc}"})
            return 1
        if rebuild:
            table = StatusTable.load(a.state)
            table.rows[a.issue]["lead_command"] = row["lead_command"]
            table.save(a.state)
        target.pop("pause", None)
        if not a.queue and not target:
            del issues[a.issue]
    expand.save_queue(a.state, queue)
    status = {}
    if row and a.cmd == "pause":
        release_idle(a.issue, row, run or _herdr_run, True)
        status = pause_status(a.issue, row, run or _herdr_run)
    _emit({**scope, "pause": target.get("pause"), **status})
    return 0


def _cleanly_closed(row):
    closed = (row or {}).get("closed")
    return isinstance(closed, dict) and bool(closed) and not closed.get("residual")


def _is_live(row):
    return bool(row) and row.get("state") in LIVE_STATES and not _cleanly_closed(row)


PRIOR_QUERY = ("query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){"
               "issue(number:$number){number state closedByPullRequestsReferences(first:100){nodes{merged}}}}}")


def check_dependencies(gh, repo, n, reason):
    import expand
    current = n
    try:
        issue = expand.relations(gh, repo, n)
        body = set(expand.body_blockers(issue))
        prose = {int(x) for x in re.findall(r"#(\d+)\s*合併後再做", issue["body"])} - body - {n}
        if prose:
            print("請 coordinator 補上 Blocked by " + ", ".join(f"#{x}" for x in sorted(prose)), file=sys.stderr)
        nodes = issue["blockedBy"]["nodes"]
        if any(x["state"] not in ("OPEN", "CLOSED") for x in nodes + issue["subIssues"]["nodes"]):
            raise ValueError
        prior = {}
        for current in sorted(body | prose | {x["number"] for x in nodes}):
            prior[current] = expand.relations(gh, repo, current, PRIOR_QUERY)
            if prior[current]["state"] not in ("OPEN", "CLOSED"):
                raise ValueError
        code, ids = expand.blockers(issue, lambda x: prior[x]["state"])
        pending = set(ids)
        for current, dep in prior.items():
            if dep["state"] == "OPEN" or not any(
                    pr["merged"] for pr in dep["closedByPullRequestsReferences"]["nodes"]):
                pending.add(current)
    except Exception:  # noqa: BLE001
        _emit({"blocked": n, "reason": "relations_unavailable", "blockers": [current],
               "hint": f"讀不到 #{current} 的相依狀態，請確認後重試"})
        return False
    if pending and not reason:
        _emit({"blocked": n, "reason": code or "merge_unconfirmed", "blockers": sorted(pending),
               "hint": "前置尚未完成或無法確認 PR 已合併，請 coordinator 確認無需等待後附 --reason"})
        return False
    return True


def _lead_ran_since(box, n, since):
    import round_restart
    for path in (round_restart.state_path(box, n), os.path.join(box, f"lead-{n}.lock")):
        try:
            if os.stat(path).st_mtime >= since:
                return True
        except FileNotFoundError:
            continue
    return False


def _lead_command_running(box, n, run):
    import herdr_drive
    herdr = team_layout.Herdr(run)
    if any(x.get("name") == lead_name(n, box) for x in herdr.call("agent", "list").get("agents", [])):
        return True
    table, problem = team_layout.load_table(box, n)
    if problem:
        raise RuntimeError(f"#{n} {problem}")
    pane = ((table or {}).get("slots") or {}).get("lead")
    if not pane or all(x.get("pane_id") != pane for x in herdr.call("pane", "list").get("panes", [])):
        return False
    info = herdr.call("pane", "process-info", "--pane", pane)
    for process in herdr_drive._foreground({"result": info}):
        argv = process.get("argv") or (process.get("cmdline") or "").split()
        if any(os.path.basename(x) == "lead_run.py" for x in argv) and ("--issue", str(n)) in zip(argv, argv[1:]):
            return True
    return False


def _lead_started(launch, n, run):
    box = launch["box"]
    return lead_running(box, n) or _lead_ran_since(box, n, launch["at"]) or _lead_command_running(box, n, run)


def _unrecorded_leads(q, rows, run):
    import expand
    return {n for n, entry in q["issues"].items()
            if entry.get("status") == "queued" and not expand.paused(entry) and entry.get("launch")
            and (n not in rows or entry.get("retry")) and not _is_live(rows.get(n))
            and _lead_started(entry["launch"], n, run)}


def _record_started(state, q, skipped):
    table = StatusTable.load(state)
    started = [n for n in (x["issue"] for x in skipped if x["reason"] == "in_progress")
               if q["issues"][n].get("launch") and (n not in table.rows or q["issues"][n].get("retry"))
               and not _is_live(table.rows.get(n))]
    for n in started:
        launch = q["issues"][n]["launch"]
        table.dispatched(n, launch["at"], config=launch["config"], box=launch["box"])
        row = table.rows[n]
        row["lead_command"] = launch["lead_command"]
        if launch["test_host"]:
            row["test_host"] = launch["test_host"]
        else:
            row.pop("test_host", None)
    if started:
        table.save(state)


def expand_plan(state, gh=None, resources=None, run=None):
    import expand
    q = expand.load_queue(state)
    if expand.paused(q, queue=True) or not any(e.get("status") == "queued" for e in q["issues"].values()):
        return {"ready": [], "deferred": [], "skipped": [], "capacity": None}, q
    import tomllib
    with open(q["options"]["config"], "rb") as f:
        cfg = tomllib.load(f)
    gh = gh or _default_gh(cfg)
    rows = StatusTable.load(state).rows
    started = _unrecorded_leads(q, rows, run or _herdr_run)
    live = {n for n, r in rows.items() if _is_live(r)} | started
    cap = (resources or expand.capacity)(cfg, running=len(live), machine=q["options"].get("machine"))
    held = {n: "done" if r.get("state") == "完成" or _cleanly_closed(r)
            else "in_progress" if r.get("state") in LIVE_STATES else "kept"
            for n, r in rows.items() if r.get("state") in LIVE_STATES + KEEP_STATES + ("完成",)}
    held.update(dict.fromkeys(started, "in_progress"))
    return expand.plan(q, live, lambda n: expand.relations(gh, cfg["forge"]["repo"], n), cap, held), q


def run_expand(a, run, launcher, ts, gh, resources):
    import expand
    if a.cmd == "dispatch":
        if a.machine:
            _emit({"error": MACHINE_UNSUPPORTED})
            return 1
        try:
            specs = expand.parse_specs(a.issues)
        except ValueError as e:
            _emit({"error": str(e)})
            return 1
        q = expand.load_queue(a.state)
        expand.enqueue(q, specs, {k: getattr(a, k, None) for k in BATCH_OPTIONS})
        expand.save_queue(a.state, q)
    try:
        p, q = expand_plan(a.state, gh, resources, run)
    except Exception as e:  # noqa: BLE001
        _emit({"error": f"無法計算可展開的 issue：{str(e)[:200]}"})
        return 1
    summary = {"ready": [n for n, _, _ in p["ready"]], "dispatched": [], "failed": [], "deferred": p["deferred"],
               "skipped": p["skipped"], "capacity": p["capacity"]}
    if any(h.get("dispatch_host") and "swap" in h.get("reason", "")
           for h in (p["capacity"] or {}).get("hosts", [])):
        summary["pause_commands"] = pause_commands(a.state, StatusTable.load(a.state).rows, run or _herdr_run)
    if not getattr(a, "dry_run", False):
        _record_started(a.state, q, p["skipped"])
        for x in p["skipped"]:
            q["issues"][x["issue"]]["status"] = "closed" if x["reason"] == "closed" else "dispatched"
            q["issues"][x["issue"]].pop("launch", None)
        if p["skipped"]:
            expand.save_queue(a.state, q)
        o = q["options"]
        assignments = (name for name, count in (p["capacity"] or {}).get("test_slots", {}).items()
                       for _ in range(count))
        for n, slug, files in p["ready"]:
            argv = ["dispatch", "--config", o["config"], "--issue", str(n), "--slug", slug, "--ws", o["ws"], "--cwd", o["cwd"],
                    "--state", a.state]
            for k in ("base", "branch_type", "machine", "workspace", "box"):
                if o.get(k) is not None:
                    argv += ["--" + k.replace("_", "-"), o[k]]
            test_host = next(assignments, None)
            q["issues"][n].update(files=files, launch={
                "at": ts, "config": o["config"], "box": _team_box(argparse.Namespace(**o)), "test_host": test_host,
                "lead_command": lead_run_command(o["config"], n, slug, o["ws"], o["cwd"], o.get("base"),
                                                 o.get("branch_type"), test_host=test_host)})
            expand.save_queue(a.state, q)
            try:
                rc = main(argv, run=run, launcher=launcher, now=ts, gh=gh, test_host=test_host, from_queue=True)
            except Exception as e:  # noqa: BLE001
                _emit({"error": str(e)[:300], "blocked": n})
                rc = 1
            q["issues"][n].update(status="dispatched" if rc == 0 else "failed", files=files, retry=False)
            q["issues"][n].pop("launch")
            expand.save_queue(a.state, q)
            summary["dispatched" if rc == 0 else "failed"].append(n)
    _emit({"expand": summary})
    return 1 if summary["failed"] else 0


def _human_input(row):
    if row.get("type") != "user" or any(row.get(k) for k in (
            "isSidechain", "agentId", "isMeta", "isCompactSummary")):
        return ""
    if "origin" in row:
        origin = row["origin"]
        if not isinstance(origin, dict) or origin.get("kind") != "human":
            return ""
    message = row.get("message")
    if not isinstance(message, dict) or message.get("role") != "user":
        return ""
    text = message.get("content")
    if isinstance(text, list):
        if not all(isinstance(b, dict) and b.get("type") == "text"
                   and isinstance(b.get("text"), str) for b in text):
            return ""
        text = "\n".join(b["text"] for b in text)
    if not isinstance(text, str):
        return ""
    text = text.strip()
    if report.parse_session_message(text) or text.startswith((
            "<system-reminder", "<task-notification", "<teammate-message", "[Request interrupted by user")):
        return ""
    return text


def _owner_proof(config, basis):
    import roles
    import tomllib
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    quote = basis.partition("\n使用者原話：")[2].strip()
    if not quote or not re.fullmatch(r"[\w-]+", session):
        return False
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    project = re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd()))
    title = None
    matched = False
    try:
        with open(config, "rb") as f:
            expected = roles.coordinator_session(tomllib.load(f), os.getcwd())
        with (root / "projects" / project / f"{session}.jsonl").open(encoding="utf-8") as transcript:
            for line in transcript:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(row, dict) or row.get("sessionId") != session:
                    continue
                if row.get("type") == "custom-title":
                    title = row.get("customTitle")
                elif row.get("type") == "agent-name":
                    title = row.get("agentName")
                elif not matched and _human_input(row) == quote:
                    matched = True
    except (OSError, ValueError):
        return False
    return bool(expected and title == expected and matched)


def run_decide(a, io=None):
    try:
        if a.by == "owner" and not _owner_proof(a.config, a.basis):
            raise ValueError("主控對話查無相符輸入，請在 --basis 另起一行附上「使用者原話：」全文，或改用 --by coordinator")
        if io is None:
            import tomllib
            import lead_io
            import roles
            with open(a.config, "rb") as f:
                cfg = tomllib.load(f)
            lead = roles.resolve_accounts(cfg).get("lead")
            if not lead or not (cfg.get("forge") or {}).get("repo"):
                raise ValueError("設定缺少 forge.repo 或 lead 帳號")
            io = lead_io.LeadIO(cfg["forge"]["repo"], lead)
            io.privacy_config = a.config
        target, n = ("pr", a.pr) if a.pr is not None else ("issue", a.issue)
        return_target = None
        waiver = ""
        if a.waive_check:
            import decisions
            import lead_run
            if target != "issue" or a.kind != "approve":
                raise ValueError("--waive-check 只能搭配 --issue 與 --kind approve")
            allowed = {check for checks in lead_run.REQUIRED_CHECKS.values() for check in checks}
            refused = [check for check in a.waive_check if check not in allowed - set(lead_run.EVIDENCE_CHECKS)]
            if refused:
                raise ValueError(f"不可豁免的檢查項（證據類或不存在）：{'、'.join(refused)}")
            waiver = decisions.waiver_line(a.waive_check, io.open_return_pr(n))
        if target == "issue" and a.kind == "return":
            import decisions
            return_target = decisions.return_target(io.open_return_pr(n))
        url = decide(io, target, n, a.kind, a.basis, a.text, by=a.by, acceptance=a.acceptance,
                     return_target=return_target, waiver=waiver)
    except Exception as e:  # noqa: BLE001
        _emit({"error": f"decide 失敗：{str(e)[:300]}"})
        return 1
    _emit({"decided": n, "target": target, "by": a.by, "url": url})
    return 0


def _waiting_for_final(state):
    import final_queue
    return final_queue.position(state) is not None


def _running_suites(now):
    suites = {}
    boot = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
    ticks = os.sysconf("SC_CLK_TCK")
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = os.fsdecode(path.read_bytes()).split("\0")
            if (len(args) < 9 or args[1] != "-I" or args[3:8:2] != ["--pr", "--head", "--worktree"]
                    or not args[4].isdecimal()):
                continue
            wt = Path(args[8])
            ws = wt.parent.parent.parent
            if wt.parent.parent.name != "worktree" or Path(args[2]) != ws / ".herdr-tracks/app/use/full_suite.py":
                continue
            stat = path.with_name("stat").read_bytes().rsplit(b") ", 1)[-1].split()
            if stat[0] in (b"Z", b"X"):
                continue
            elapsed = max(0, int(now - boot - int(stat[19]) / ticks))
            key = (ws, wt.parent.name, args[4], args[6])
            suites[key] = max(elapsed, suites.get(key, 0))
        except (OSError, ValueError, IndexError):
            continue
    return suites


def _suite_elapsed(suites, box, n, reader):
    branch = current_branch(box, n)
    if not reader or not branch:
        return None
    for (ws, issue, pr, head), elapsed in suites.items():
        if ws != Path(box).resolve().parent or issue != str(n):
            continue
        try:
            data = json.loads(reader._read("pr", "view", pr, "-R", reader.repo, "--json",
                                           "state,headRefName,headRefOid"))
        except Exception as exc:
            print(f"#{n} 無法確認完整測試的 PR（{type(exc).__name__}）", file=sys.stderr)
            continue
        if (isinstance(data, dict) and data.get("state") == "OPEN"
                and data.get("headRefName") == branch and data.get("headRefOid") == head):
            return elapsed
    return None


def _stopped_by_pause(entry, box, issue):
    import expand
    import round_restart
    if not expand.paused(entry) or lead_running(box, issue):
        return False
    return not box or not os.path.exists(round_restart.pause_path(box, issue))


def _watch_suppressed(entry, box, issue):
    import round_restart
    return (_stopped_by_pause(entry, box, issue) or entry.get("status") == "queued"
            or (lead_running(box, issue) and bool(round_restart.read_state(box, issue).get("lead_active"))))


def _escalation_text(text):
    text = re.sub(r"<!--.*?-->", "", text or "", flags=re.S).strip()
    question = re.search(r"^問題：", text, re.M)
    if question and text.startswith("結論："):
        text = text[question.start():]
    return " ".join(re.sub(r"\n依據：\S+$", "", text).split())


def _main_session(a, row):
    import roles
    import tomllib
    try:
        with open(a.config or row["config"], "rb") as f:
            return roles.coordinator_session(tomllib.load(f), a.ws) or "主對話"
    except (OSError, ValueError, KeyError):
        return "主對話"


def _dispatcher_alert(a, row, message, text):
    text = _escalation_text(text)
    if row["state"] == NEEDS_COORDINATOR:
        return f"{message} {text}".rstrip()
    return f"{message} 請轉交 {_main_session(a, row)}：{text or '請見連結'}"


def _expand_ready(a, run, launcher, ts, gh, resources, last_error):
    out = io.StringIO()
    with queue_lock(a.state), redirect_stdout(out):
        run_expand(a, run, launcher, ts, gh, resources)
    text = out.getvalue().strip()
    result = json.loads(text.splitlines()[-1])
    error = result.get("error")
    summary = result.get("expand", {})
    if summary.get("dispatched") or summary.get("failed") or (error and error != last_error):
        print(text, flush=True)
    return error


def watch_all(a, run, now, git, forge, readers, launcher=None, gh=None, resources=None):
    import expand
    import full_suite
    import round_restart
    import stuck
    sessions = {}
    expand_at, expand_error = 0, None
    try:
        limits = stuck.limits(dict(stuck.parse_limit(x) for x in a.stuck_after))
        limits["approval"] = 120
    except ValueError as e:
        _emit({"error": str(e)})
        return 1
    while True:
        ts = time.time() if now is None else now
        table = StatusTable.load(a.state)
        original = {n: dict(row) for n, row in table.rows.items()}
        alerts = {}
        with queue_lock(a.state):
            issues = expand.load_queue(a.state)["issues"]
            for n, row in table.rows.items():
                if row["state"] != "完成":
                    release_idle(n, row, run, expand.paused(issues.get(n, {})), a.machine)
        active = {n: row for n, row in table.rows.items() if not row.get("closed")
                  and row["state"] != "完成" and not _watch_suppressed(issues.get(n, {}), _team_box(a, row), n)}
        if forge is None:
            import watch_remote
            reports = watch_remote.poll(a.state, active, readers, sessions,
                                        lambda n: current_branch(_team_box(a, active[n]), n))
        for n in table.rows.keys() - active.keys():
            table.rows[n].pop("blocked_samples", None)
        suites = _running_suites(ts)
        for n, row in sorted(active.items()):
            box = _team_box(a, row)
            if unresolved_team(n, run, a.machine, box):
                _emit({"error": f"#{n} 無法辨識工作區，請指定 --ws 或 --box"})
                return 1
            seen = {}
            def report(*args, **kwargs):
                found = reports.get(n) if forge is None else forge(*args, **kwargs) or {}
                seen.update(found or {})
                return found
            was_blocked = row.get("blocked_confirmed")
            outcome = refresh(n, run, a.machine, table, ts, forge=report, box=box, resample_blocked=True)
            new_blocked = _new_blocked_episode(row, outcome)
            waiting = None
            if row["state"] == BLOCKED and seen and row.get("handoff_url"):
                row["handoff_url"] = None
                row["report_settled"] = True
            if original[n]["state"] in ESCALATED_STATES and row["state"] in LIVE_STATES:
                row.pop("probe", None)
                row["handoff_url"] = None
                row["report_settled"] = True
            elif was_blocked and original[n]["state"] == BLOCKED and row["state"] in LIVE_STATES:
                row.pop("probe", None)
            elif box and _waiting_for_final(round_restart.read_state(box, n)):
                row.pop("probe", None)
            elif row["state"] in LIVE_STATES:
                elapsed = _suite_elapsed(suites, box, n, readers(row)) if suites and box else None
                obs = stuck.observe(n, run, a.machine, ws=a.ws, box=box, git=git)
                if elapsed is None:
                    table.check_stuck(n, obs, ts, limits)
                else:
                    if obs["agents"] is not None:
                        obs["agents"] = {k: v for k, v in obs["agents"].items() if v.get("approval")}
                        if not obs["agents"]:
                            row.pop("probe", None)
                    row["probe"], verdict = stuck.evaluate(row.get("probe"), obs, ts, limits)
                    if verdict == STUCK_APPROVAL:
                        row["state"] = STUCK_APPROVAL
                    elif elapsed >= full_suite.TIMEOUT:
                        row["state"] = "疑似卡住"
                    else:
                        row["state"] = "進行中"
                        waiting = elapsed
            if waiting is None and row["state"] not in NOTIFY_STATES:
                row.pop("watch_alert", None)
                continue
            message = _notification(n, row) if waiting is None else f"#{n} 等待完整測試"
            last = row.get("watch_alert", {})
            if row["state"] in ESCALATED_STATES:
                if not _new_watch_report(row, message):
                    continue
            elif row["state"] == BLOCKED:
                if not new_blocked:
                    continue
                if row.get("report_settled"):
                    message += "（agent 畫面停住，沒有待決定的上報）"
            elif last.get("message") == message and ts - last["at"] < 300:
                continue
            alerts[n] = message if waiting is None else f"{message}（已執行 {waiting} 秒）"
            if _is_dispatcher() and row["state"] in ESCALATED_STATES:
                alerts[n] = _dispatcher_alert(a, row, message, seen.get("text"))
            row["watch_alert"] = {"message": message, "at": ts}
        orphans = _orphan_candidates(table, run, a.machine)
        for n, row in table.rows.items():
            if row["state"] != "完成":
                continue
            box = _team_box(a, row)
            if _cleanly_closed(row):
                if (n in orphans and not expand.paused(issues.get(n, {})) and _has_orphans(n, run, a.machine, box)
                        and StatusTable.load(a.state).rows.get(n) == original[n]):
                    res = close_verified(n, run, a.machine, box, check_panes=True)
                    table.on_closed(n, ts, res["closed"], res["residual"])
                    alerts[n] = "掃描到已完成的 issue 有殘留，" + close_summary(n, res)
                continue
            if n not in active and _stopped_by_pause(issues.get(n, {}), box, n):
                continue
            if n not in active and unresolved_team(n, run, a.machine, box):
                _emit({"error": f"#{n} 無法辨識工作區，請指定 --ws 或 --box"})
                return 1
            if StatusTable.load(a.state).rows.get(n) != original[n]:
                continue
            res = close_and_record(n, run, a.machine, table, ts, box, check_panes=True)
            if n in alerts:
                alerts[n] += " " + close_summary(n, res)
        current = StatusTable.load(a.state)
        notices = []
        for n, row in table.rows.items():
            if current.rows.get(n) == original[n]:
                current.rows[n] = row
                if n in alerts:
                    notices.append(n)
        current.save(a.state)
        for n in notices:
            print(alerts[n], flush=True)
        if notices and all(row["state"] == "完成" for row in current.rows.values()):
            print("目前沒有進行中的派工", flush=True)
        if _is_dispatcher() and (notices or ts >= expand_at):
            expand_error = _expand_ready(a, run, launcher, ts, gh, resources, expand_error)
            expand_at = ts + 60
        if a.once:
            return 0
        time.sleep(30)


def main(argv=None, run=None, launcher=None, now=None, git=None, gh=None, resources=None, forge=None, decide_io=None,
         test_host=None, from_queue=False):
    ap = argparse.ArgumentParser(description="coordinator：派工、狀態表、轉述")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for action in ("brief", "resolve"):
        parser = sub.add_parser(action)
        parser.add_argument("--issue", type=int, required=True)
        parser.add_argument("--state", default=".box/coord/state.json")
    for action in ("pause", "resume", "pauses"):
        parser = sub.add_parser(action)
        parser.add_argument("--state", required=True)
        if action != "pauses":
            scope = parser.add_mutually_exclusive_group(required=True)
            scope.add_argument("--issue", type=int)
            scope.add_argument("--queue", action="store_true")
        if action == "pause":
            parser.add_argument("--reason", default="")
            parser.add_argument("--basis", default="")
        if action == "resume":
            parser.add_argument("--slug", help="派工紀錄缺少啟動指令時必填，已有指令時不採用")
            parser.add_argument("--branch-type", choices=BRANCH_TYPES,
                                help="派工紀錄缺少啟動指令時必填，已有指令時不採用")
    topic = sub.add_parser("topic", help="記錄首次派工的單一事件判斷")
    topic.add_argument("--config", required=True)
    topic.add_argument("--ws", type=os.path.expanduser, required=True)
    topic.add_argument("--box")
    topic.add_argument("--issue", type=int, required=True)
    topic.add_argument("--single", choices=("yes", "no"), required=True)
    topic.add_argument("--reason", type=str.strip, required=True)
    d = sub.add_parser("dispatch", help="開 i<n> tab 並啟動 lead")
    d.add_argument("--config", required=True)
    one = d.add_mutually_exclusive_group(required=True)
    one.add_argument("--issue", type=int)
    one.add_argument("--issues", help="一次派出多個 issue：<編號>[:<slug>],…；先排入佇列再 expand（#317）")
    d.add_argument("--slug", help="--issue 時必填")
    d.add_argument("--reason", type=str.strip, help="單筆派工確認無需等待前置的理由")
    d.add_argument("--ws", type=os.path.expanduser, required=True)
    d.add_argument("--cwd", required=True)
    d.add_argument("--base", default=None, help="明確指定 base 分支；沒給就由 lead_run.py 解析 repo 預設分支")
    d.add_argument("--branch-type", choices=BRANCH_TYPES,
                   help="分支類型，轉給 lead_run.py；沒給就用它的預設")
    d.add_argument("--no-behavior", action="store_true", help="只改文件、沒有行為變更：轉給 lead_run.py 略過 Test seams 檢查")
    d.add_argument("--skip-issue-lint", nargs="?", const="", default=None, metavar="REASON",
                   help="轉給 lead_run.py：明確略過 issue 格式檢查，原因會由 lead 留言記錄在 issue")
    d.add_argument("--machine")
    d.add_argument("--workspace", default=os.environ.get("HERDR_WORKSPACE_ID", "w1"))
    d.add_argument("--coordinator", dest="ignored_coordinator_name", metavar="NAME",
                   help="已不使用：有工作區代號時使用 <代號>-coordinator，無代號時使用 [coordinator] name；保留旗標只為相容（給了只警告）")
    st = sub.add_parser("status", help="印出狀態表並套用心跳逾時")
    w = sub.add_parser("watch", help="以 herdr agent wait 監控 lead 並更新狀態")
    target = w.add_mutually_exclusive_group(required=True)
    target.add_argument("--issue", type=int)
    target.add_argument("--all", action="store_true")
    w.add_argument("--stuck", action="store_true")
    w.add_argument("--stuck-after", action="append", default=[])
    w.add_argument("--once", action="store_true")
    w.add_argument("--timeout-ms", type=int, default=600000)
    w.add_argument("--machine")
    r = sub.add_parser("report", help="已移除（#371）：lead 不回傳 coordinator；狀態與整組關閉改由 status --refresh 依 forge 判定")
    r.add_argument("--line")
    r.add_argument("--machine")
    r.add_argument("--no-close", action="store_true")
    sw = sub.add_parser("sweep", help="孤兒掃描：已完成的 issue 仍存在的 agent 與 tab（預設只列出）")
    sw.add_argument("--done", default="", help="額外指定已完成的 issue（逗號分隔）；呼叫端自行確認")
    sw.add_argument("--close", action="store_true", help="關閉並記錄（預設只列出）")
    sw.add_argument("--machine")
    ex = sub.add_parser("expand", help="計算並派出佇列中所有現在能開工的 issue（相依、檔案重疊、資源；#317）")
    ex.add_argument("--dry-run", action="store_true", help="只列出會派出哪些 issue，不派工")
    for p in (d, st, w, r, sw, ex):
        p.add_argument("--state", required=True, help="狀態表存檔路徑")
    for p in (d, st, w, r, sw):
        p.add_argument("--box", help="issue team 位置表所在的 box（預設 <ws>/.box；整組關閉時刪除位置表，#271）")
    for p in (st, w, r, sw):
        p.add_argument("--ws", help="工作區根（用來推 box；dispatch 本來就有）")
    for p in (st, w):
        p.add_argument("--config", help="讀 forge 用的設定檔（#371）；沒給就用派工時記在狀態表的設定檔")
    st.add_argument("--refresh", action="store_true",
                    help="從 forge 讀狀態（交接留言、狀態標籤、PR）並以 herdr 的 lead 狀態補判進行中與異常（#187、#371）；沒給就只讀存檔")
    st.add_argument("--machine", help="與 --refresh 搭配：lead 所在的機器")
    st.add_argument("--stale-timeout", type=int, help="進行中超過這麼多秒沒更新就標成疑似卡住")
    st.add_argument("--stuck", action="store_true", help="以副作用判斷卡住（#309）：唯讀讀 i<n>- agent 的畫面、worktree 最後 commit、交接結果檔")
    st.add_argument("--stuck-after", action="append", default=[], metavar="ROLE=SEC",
                    help="與 --stuck 搭配：覆寫某角色的時限（lead、builder、tester、review、default），可重複")
    rl = sub.add_parser("relay", help="上報轉給使用者：須附 decisions.py lookup 結果（#377）")
    rl.add_argument("--line", required=True, help="`<上報標籤> #<n> <url>`")
    rl.add_argument("--question", help="要問使用者的事（needs-coordinator 沒給就只寫成 coordinator 依 contract 決定）")
    rl.add_argument("--lookup-file", help="decisions.py lookup 的輸出 JSON")
    rl.add_argument("--decision-kind", choices=DECISION_KINDS)
    rl.add_argument("--is-defect", choices=("true", "false"))
    rl.add_argument("--defect-issue", type=int)
    dc = sub.add_parser("decide", help="把 owner 或 coordinator 的決定記錄到 issue／PR（#377）")
    dc.add_argument("--config", required=True)
    tgt = dc.add_mutually_exclusive_group(required=True)
    tgt.add_argument("--issue", type=int)
    tgt.add_argument("--pr", type=int)
    dc.add_argument("--kind", required=True, help="決定類型（decisions.KINDS）")
    dc.add_argument("--basis", required=True, help="依據（規則、issue、contract 位置）")
    dc.add_argument("--acceptance", default="", help="驗收條件（未填時標示不變）")
    dc.add_argument("--by", choices=("coordinator", "owner"), default="coordinator",
                    help="實際決定者；預設 coordinator，使用者在對話中親自決定的才給 owner")
    dc.add_argument("--waive-check", action="append", default=[], metavar="檢查項",
                    help="approve 時豁免的檢查項，可重複；只對目前的 PR 與 head 有效，證據類不可豁免（#803）")
    dc.add_argument("text", help="決定")
    import dashboard
    dashboard.add_args(sub.add_parser("dashboard", help="長時間運行的只讀看板：定期刷新、狀態變化主動通知、效能指標（#324）"))
    a = ap.parse_args(argv)
    if a.cmd == "topic":
        return run_topic(a, gh)
    if a.cmd in ("brief", "resolve"):
        import escalation_digest
        try:
            row = StatusTable.load(a.state).rows.get(a.issue, {})
            return escalation_digest.execute(a, row, forge, decide_io, run, decide)
        except Exception as exc:  # noqa: BLE001
            _emit({"coordinator": str(exc)[:300]})
            return 1
    if a.cmd == "dashboard":
        return dashboard.main(a, run=run, now=now, git=git, forge=forge)
    if a.cmd == "decide":
        return run_decide(a, decide_io)
    if a.cmd == "relay":
        try:
            lk = None
            if a.lookup_file:
                with open(a.lookup_file, encoding="utf-8") as f:
                    lk = json.load(f)
            defect = None if a.is_defect is None else a.is_defect == "true"
            print(relay_to_user(a.line, a.question, lk, decision_kind=a.decision_kind,
                                is_defect=defect, defect_issue=a.defect_issue))
        except (OSError, ValueError) as e:
            _emit({"error": str(e)[:300]})
            return 1
        return 0
    import expand
    if a.cmd in ("pause", "resume", "pauses"):
        if not Path(a.state).parent.is_dir():
            _emit({"error": "找不到狀態檔所在目錄"})
            return 1
        if a.cmd == "pauses":
            return run_pause(a)
        with queue_lock(a.state):
            return run_pause(a, run, launcher)
    if a.cmd == "dispatch" and a.reason is not None and (not a.reason or a.issues):
        ap.error("--reason 只適用於單筆派工，且不得空白")
    if a.cmd == "dispatch" and a.issue is not None and not a.slug:
        ap.error("--issue 需要 --slug")
    if a.cmd == "dispatch" and a.issues and (a.no_behavior or a.skip_issue_lint is not None):
        ap.error("--no-behavior、--skip-issue-lint 只適用單一 --issue（各 issue 不同，批次不轉傳）")
    ts = now if now is not None else time.time()
    if a.cmd == "expand" or (a.cmd == "dispatch" and a.issues):
        with queue_lock(a.state):
            return run_expand(a, run, launcher, ts, gh, resources)
    if a.cmd == "report":
        _emit({"error": "report 已移除（#371）：lead 不回傳 coordinator，狀態以 forge 為準；請用 status --refresh "
                        "（從 forge 讀交接留言與狀態標籤，done 時整組關閉）"})
        return 1
    readers = forge_readers(getattr(a, "config", None))
    if a.cmd == "watch" and a.all:
        if not a.stuck:
            ap.error("watch --all 需要 --stuck")
        import fcntl
        a.state = str(Path(a.state).resolve())
        with open(a.state + ".watch.lock", "a+", encoding="ascii") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lock.seek(0)
                print(f"監看已在執行，PID {lock.read().strip()}")
                return 1
            lock.truncate(0)
            print(os.getpid(), file=lock, flush=True)
            return watch_all(a, run or _herdr_run, now, git, forge, readers, launcher, gh, resources)
    if a.cmd == "watch":
        row = StatusTable.load(a.state).rows.get(a.issue)
        if _stopped_by_pause(expand.load_queue(a.state)["issues"].get(a.issue, {}), _team_box(a, row), a.issue):
            return 0
    t = StatusTable.load(a.state)
    if forge is None and (a.cmd == "watch" or (a.cmd == "status" and a.refresh)):
        warn_missing_config({n: r for n, r in t.rows.items() if a.cmd != "watch" or n == a.issue}, getattr(a, "config", None))

    def forge_for(n):
        return forge if forge is not None else readers(t.rows.get(n))

    if a.cmd == "dispatch":
        import herdr_drive
        import roles
        if lead_running(_team_box(a), a.issue):
            _emit({"running": a.issue, "message": "lead 已在執行，不重複啟動"})
            return 0
        try:
            import tomllib
            with open(a.config, "rb") as f:
                cfg = tomllib.load(f)
            resolved = roles.resolve_all(cfg, a.ws)
            gh_user = resolved["accounts"].get("lead")
            if not gh_user:
                raise ValueError("設定缺少 lead 帳號")
            coord = roles.require_coordinator(resolved["coordinator"])
            sandbox.load_config(cfg)
        except (OSError, ValueError) as e:
            _emit({"error": f"設定檔有誤：{e}"})
            return 1
        try:
            rc, pre = use_check.gate(a.ws, cfg, logged_in=use_check.gh_logged_in, config=a.config)
        except ValueError as e:
            _emit({"error": f"設定檔有誤：{e}"})
            return 1
        if rc:
            _emit(use_check.blocked_payload(pre))
            return rc
        if a.ignored_coordinator_name is not None:
            print("警告：--coordinator 已不使用：有工作區代號時使用 <代號>-coordinator，無代號時使用 [coordinator] name，"
                  "這個旗標的值不生效", file=sys.stderr)
        rc, sbx = sandbox.gate(cfg, a.ws)
        if rc:
            t.blocked(a.issue, ts)
            notes = _flush_notifications(t)
            t.save(a.state)
            _emit(sandbox.blocked_payload(sbx, a.issue))
            for m in notes:
                print(m)
            return rc
        if a.machine:
            _emit({"error": MACHINE_UNSUPPORTED})
            return 1
        decision = {}
        if not from_queue:
            try:
                decision = host_resources.swap_decision(host_resources.local_sample(cfg), cfg)
            except host_resources.ConfigError as exc:
                _emit({"blocked": a.issue, "error": str(exc)})
                return 1
            if reason := decision.get("swap_block"):
                _emit({"blocked": a.issue, "reason": reason,
                       "pause_commands": pause_commands(a.state, t.rows, run or _herdr_run)})
                return 1
        if test_host is None:
            try:
                if expand.test_hosts(cfg):
                    running = sum(_is_live(row) for row in t.rows.values())
                    cap = (resources or expand.capacity)(cfg, running=running, machine=a.machine)
                    slots = cap["test_slots"]
                    test_host = next((name for name, count in slots.items() if count > 0), None)
                    if not cap["slots"] or test_host is None:
                        reason = "capacity" if test_host else "capacity:" + ",".join(slots)
                        _emit({"blocked": a.issue, "reason": reason})
                        return 1
            except Exception:  # noqa: BLE001
                _emit({"blocked": a.issue, "error": "無法計算名額，請檢查資源設定與取樣"})
                return 1
        try:
            problems = _dispatch_problems(a, cfg, resolved["accounts"], gh)
        except Exception as exc:  # noqa: BLE001
            _emit({"blocked": a.issue, "error": f"無法檢查 issue：{exc}"})
            return 1
        if problems:
            _emit({"blocked": a.issue, "error": "請 coordinator 補齊後重新派工", "problems": problems})
            return 1
        if not from_queue and not check_dependencies(gh or _default_gh(cfg), cfg["forge"]["repo"], a.issue, a.reason):
            return 1
        if launcher is None:
            import lead
            use_check.warn_space_fallback(pre)
            launcher = lead.launch
        _warn_state_in_worktree(a.state)
        cmd = lead_run_command(a.config, a.issue, a.slug, a.ws, a.cwd, a.base,
                               a.branch_type, a.no_behavior, skip_issue_lint=a.skip_issue_lint, test_host=test_host)
        snapshot = None
        snapshot_error = "尚未啟動 lead"
        try:
            workspace = pre.get("herdr_workspace_id", a.workspace)
            code = herdr_space.code_for(a.ws)
            if code:
                writers = len(resolved["chain"].get("test_writers") or ())
                try:
                    names = name_conflicts.planned(code, a.issue, writers=writers)
                    name_conflicts.check(code, a.issue, workspace, _team_box(a), run, names, dispatch=True)
                except (name_conflicts.Conflict, ValueError) as exc:
                    _emit({"blocked": a.issue, "error": str(exc)})
                    return name_conflicts.EXIT
            import lead_io
            io = lead_io.LeadIO(cfg["forge"]["repo"], gh_user, box=_team_box(a))
            io.branch = f"{a.branch_type or 'feat'}/{a.issue}-{a.slug}"
            try:
                error = io.first_dispatch_error(a.ws, a.issue)
            except lead_io.GhError as exc:
                error = str(exc)
            if error:
                _emit({"blocked": a.issue, "error": error})
                return 1
            try:
                snapshot = _dispatch_snapshot(run or _herdr_run, a.machine, workspace if code else None)
            except Exception as exc:  # noqa: BLE001
                snapshot_error = f"無法確認派工前的分頁與 pane，保留資源：{exc}"
            name = launcher(a.issue, a.config, workspace, a.ws, gh_user, cmd=cmd, box=_team_box(a),
                            coordinator=coord, **({"test_host": test_host} if test_host else {}))
        except Exception as e:  # noqa: BLE001
            if isinstance(e, herdr_drive.PaneBusy) and lead_running(_team_box(a), a.issue):
                _emit({"running": a.issue, "message": "lead 已在執行，不重複啟動"})
                return 0
            reason, hint = classify_failure(str(e))
            try:
                reason, hint = refine_reason(a.issue, run or _herdr_run, a.machine, reason, hint, _team_box(a))
            except Exception:  # noqa: BLE001
                pass
            result = {"error": str(e)[:300], "blocked": a.issue, "reason": reason, "hint": hint}
            try:
                if snapshot is None:
                    raise RuntimeError(snapshot_error)
                result["closed"] = close_issue_resources(a.issue, run or _herdr_run, a.machine, _team_box(a),
                                                         keep_tabs=snapshot[0], keep_panes=snapshot[1])
            except Exception as ce:  # noqa: BLE001
                result["closed"] = []
                result["cleanup_error"] = str(ce)[:200]
            t.blocked(a.issue, ts)
            notes = _flush_notifications(t)
            t.save(a.state)
            _emit(result)
            for m in notes:
                print(m)
            return BLOCKED_EXIT
        t.dispatched(a.issue, ts, config=a.config, box=_team_box(a))
        if a.reason:
            t.rows[a.issue].setdefault("dependency_overrides", []).append({"at": ts, "reason": a.reason})
        t.rows[a.issue]["lead_command"] = cmd
        if test_host:
            t.rows[a.issue]["test_host"] = test_host
        else:
            t.rows[a.issue].pop("test_host", None)
        t.save(a.state)
        _emit({"dispatched": a.issue, "agent": name, **decision})
        return 0

    if a.cmd == "sweep":
        run = run or _herdr_run
        extra = list(dict.fromkeys(int(x) for x in a.done.split(",") if x.strip().isdigit()))
        done_set = set(extra)
        found = sweep(t, run, a.machine, extra, _team_box(a))
        _emit({"orphans": found})
        if a.close:
            with queue_lock(a.state):
                issues = expand.load_queue(a.state)["issues"]
                for n, row in t.rows.items():
                    if row["state"] != "完成":
                        release_idle(n, row, run, expand.paused(issues.get(n, {})), a.machine)
            targets = [o["issue"] for o in found]
            seen = set(targets)
            targets.extend(n for n in extra if n not in seen and n in t.rows
                           and (t.rows[n].get("state") != "完成" or not _cleanly_closed(t.rows[n])))
            for n in targets:
                res = close_verified(n, run, a.machine, _team_box(a, t.rows.get(n)), keep_shared=True)
                if n in t.rows:
                    t.on_closed(n, ts, res["closed"], res["residual"], done=n in done_set)
                print(close_summary(n, res))
            t.save(a.state)
        return 0

    if a.cmd == "watch":
        run = run or _herdr_run
        box = _team_box(a, t.rows.get(a.issue))
        if _watch_suppressed(expand.load_queue(a.state)["issues"].get(a.issue, {}), box, a.issue):
            return 0
        fg = forge_for(a.issue)
        if fg is not None and unresolved_team(a.issue, run, a.machine, box):
            _emit({"error": "無法辨識工作區，請指定 --ws 或 --box"})
            return 1
        rc, out = watch(a.issue, run, a.machine, a.timeout_ms, box)
        if _watch_suppressed(expand.load_queue(a.state)["issues"].get(a.issue, {}), box, a.issue):
            return 0
        try:
            status = json.loads(out)["result"]["agent"]["agent_status"] if rc == 0 else None
        except (ValueError, KeyError, TypeError):
            status = None
        if fg is not None or not status:
            refresh(a.issue, run, a.machine, t, ts, forge=fg, box=box)
        else:
            t.on_agent_status(a.issue, status, ts)
        notes = _flush_notifications(t)
        row = t.rows.get(a.issue)
        if row and row["state"] in ESCALATED_STATES:
            message = _notification(a.issue, row)
            if message in notes and not _new_watch_report(row, message):
                notes.remove(message)
        t.save(a.state)
        _emit({"issue": a.issue, "agent_status": status})
        for m in notes:
            print(m)
        return 0

    if a.stuck:
        import stuck
        try:
            lim = stuck.limits(dict(stuck.parse_limit(x) for x in a.stuck_after))
        except ValueError as e:
            _emit({"error": str(e)})
            return 1
    if a.refresh:
        run = run or _herdr_run
        issues = expand.load_queue(a.state)["issues"]
        for n in sorted(t.rows):
            box = _team_box(a, t.rows[n])
            if t.rows[n].get("closed") or _stopped_by_pause(issues.get(n, {}), box, n):
                continue
            if unresolved_team(n, run, a.machine, box):
                _emit({"error": f"#{n} 無法辨識工作區，請指定 --ws 或 --box"})
                return 1
            refresh(n, run, a.machine, t, ts, forge=forge_for(n), box=box, show_pending=True)
        for n in sorted(t.rows):
            res = close_and_record(n, run, a.machine, t, ts, _team_box(a, t.rows[n]))
            if res is not None:
                print(close_summary(n, res))
    if a.stuck:
        run = run or _herdr_run
        for n in sorted(t.rows):
            box = _team_box(a, t.rows[n])
            if t.rows[n]["state"] in LIVE_STATES:
                t.check_stuck(n, stuck.observe(n, run, a.machine, ws=a.ws, box=box, git=git), ts, lim)
    if a.stale_timeout:
        t.check_stale(ts, a.stale_timeout)
    notes = _flush_notifications(t)
    t.save(a.state)
    import final_queue
    import round_restart
    final_status = {}
    snapshots = {}
    owners = {}
    for n, row in t.rows.items():
        box = _team_box(a, row)
        if box and row["state"] in LIVE_STATES:
            state = round_restart.read_state(box, n)
            rank = final_queue.position(state, snapshots)
            entry = state.get("final_ticket") or state.get("active_final")
            if not entry:
                continue
            key = entry["key"]
            if key not in owners:
                owners[key] = final_queue.owner(key)
            owner = owners[key]
            if rank:
                final_status[n] = f"等待把關，順位 {rank}"
                if owner:
                    final_status[n] += f"（PR #{owner} 把關中）"
            elif owner and owner == entry["pr"]:
                final_status[n] = f"PR #{owner} 把關中"
    print(t.render(final_status), end="")
    boxes = {_team_box(a, row) for row in t.rows.values()} or {_team_box(a)}
    for box in sorted(filter(None, boxes)):
        pending = sorted((Path(box) / "outbox").glob("*/*.json"), key=lambda p: p.name)
        if pending:
            oldest = pending[0].stem.split("-")[0]
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(oldest) / 1e9)) if oldest.isdigit() else "未知"
            print(f"outbox：{len(pending)} 筆，最早建立於 {stamp}")
    for m in notes:
        print(m)
    return 0


if __name__ == "__main__":
    sys.exit(main())
