import os
import sys
import tomllib

import guided
import init
import init_contract

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import role_chain  # noqa: E402
from init_i18n import tr  # noqa: E402

CHAIN = "role-chain"
OVERRIDE = "same-vendor-override"
DRAFT_ENV = "HERDR_TRACKS_SAME_VENDOR_REASON_DRAFT"
TOOL_NAMES = {"claude": "Claude", "codex": "Codex", "agy": "Antigravity"}


def _table():
    path = os.environ.get("HERDR_TRACKS_CONFIG")
    if not path:
        return None
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    if "roles" not in cfg:
        return None
    t = cfg["roles"]
    if not isinstance(t, dict):
        raise ValueError("[roles]")
    return t


def _agents():
    return ", ".join(role_chain.AGENTS)


def _validate_writers(raw):
    value, problem = role_chain.parse_writers(raw)
    if problem:
        raise ValueError(tr("roles_item.bad_writers", value=raw, agents=_agents()))
    return ",".join(value)


def _validate_one(raw):
    value, problem = role_chain.parse_one(raw)
    if problem:
        raise ValueError(tr("roles_item.bad_agent", value=raw, agents=_agents()))
    return value


_SEEN = {"ws": None}


def _validate_reason(raw):
    if isinstance(raw, str) and raw.strip().startswith("{"):
        rec = role_chain.parse_record(raw)
        if rec is None:
            raise ValueError(tr("override_item.bad_stored"))
        return role_chain.format_record(rec["reason"], rec["waive"], rec["roles"])
    if role_chain.reason_problem(raw):
        raise ValueError(tr("override_item.bad_reason", n=role_chain.MIN_REASON))
    table = _table()
    ws = _SEEN["ws"]
    waive = role_chain.violation_ids(table, ws) if table is not None and ws else None
    if not waive:
        raise ValueError(tr("override_item.nothing_to_waive"))
    return role_chain.format_record(raw, waive, role_chain.roles_fingerprint(table))


def _default(key):
    def default(ws):
        table = _table()
        return None if table is None else role_chain.config_defaults(table)[key]
    return default


def _no_apply(ctx):
    raise init.InitError(tr("guided.no_apply"))


TEXT = {
    "test_writers": ("roles_item.prompt_test_writers", "roles_item.help_test_writers", "roles_item.job_test_writers"),
    "acceptance": ("roles_item.prompt_acceptance", "roles_item.help_acceptance", "roles_item.job_acceptance"),
    "code_review": ("roles_item.prompt_code_review", "roles_item.help_code_review", "roles_item.job_code_review"),
    "final_review": ("roles_item.prompt_final_review", "roles_item.help_final_review", "roles_item.job_final_review"),
}


def _explain_role(job):
    return lambda ws: tr("roles_item.explain", job=tr(job))


def _show_role(job):
    return lambda value: tr("roles_item.answer", job=tr(job), value=value)


def _questions():
    out = []
    for key in role_chain.CHAIN_KEYS:
        validate = _validate_writers if key == "test_writers" else _validate_one
        prompt, help_key, job = TEXT[key]
        out.append(guided.Question("role-" + key.replace("_", "-"), role_chain.SETTING_KEYS[key],
                                   tr(prompt), tr(help_key, agents=_agents()), validate, default=_default(key),
                                   choices=tuple(role_chain.AGENTS), explain=_explain_role(job), show=_show_role(job)))
    return tuple(out)


def _chain_check(questions):
    def check(ctx):
        try:
            table = _table()
        except (OSError, ValueError) as e:
            return init.Status("conflict", tr("roles_item.bad_config", error=e))
        if table is None:
            return init.Status("done", tr("roles_item.no_config"))
        st = guided.status(ctx, questions)
        if st.state == "missing":
            st.plain = tr("roles_item.undecided")
        if st.state != "done":
            return st
        st.plain = tr("roles_item.decided")
        clash = role_chain.record_conflicts(ctx.ws, table)
        if clash:
            return init.Status("conflict", tr("roles_item.clash", keys=", ".join(clash)))
        return st
    return check


SHARED = {
    "review": ("override_item.situation_review", "override_item.gap_review"),
    "tests": ("override_item.situation_tests", "override_item.gap_tests"),
    "both": ("override_item.situation_both", "override_item.gap_both"),
}


def _shared_jobs(ws):
    waive = role_chain.violation_ids(_table(), ws)
    if len(waive) > 1:
        return SHARED["both"]
    return SHARED["tests" if "test_writers≠coding" in waive else "review"]


def _situation(ws):
    tool = TOOL_NAMES[role_chain.canonical(_table().get("coding", "codex"))]
    return tr(_shared_jobs(ws)[0], tool=tool)


def _explain(ws):
    return tr("override_item.explain", situation=_situation(ws), gap=tr(_shared_jobs(ws)[1]))


def _reason_line(value):
    return tr("override_item.reason", reason=role_chain.parse_record(value)["reason"])


def _more(ws):
    return tr("override_item.more", waive=", ".join(role_chain.violation_ids(_table(), ws)),
              path=role_chain.override_path(ws))


def _override_check(ctx):
    _SEEN["ws"] = ctx.ws
    try:
        table = _table()
    except (OSError, ValueError) as e:
        return init.Status("conflict", tr("roles_item.bad_config", error=e))
    if table is None:
        return init.Status("done", tr("override_item.no_config"))
    if role_chain.OVERRIDE_KEY in table:
        return init.Status("conflict", tr("override_item.flag_refused"))
    if not role_chain.chain_answered(ctx.ws):
        return init.Status("done", tr("override_item.chain_first"))
    waive = role_chain.violation_ids(table, ctx.ws)
    if waive is None:
        return init.Status("conflict", tr("override_item.bad_roles"))
    if not waive:
        return init.Status("done", tr("override_item.nothing_violated"))
    state, rec = role_chain.read_override(ctx.ws)
    if state == "absent":
        return init.Status("missing", tr("override_item.needs_reason", waive=", ".join(waive)),
                           plain=tr("override_item.undecided"))
    if state == "bad":
        return init.Status("conflict", tr("override_item.bad_record", path=rec))
    if rec["roles"] != role_chain.roles_fingerprint(table) or any(v not in rec["waive"] for v in waive):
        return init.Status("conflict", tr("override_item.stale_record", waive=", ".join(waive),
                                          recorded=", ".join(rec["waive"]), path=role_chain.override_path(ctx.ws)))
    return init.Status("done", tr("override_item.confirmed", reason=rec["reason"], waive=", ".join(rec["waive"])),
                       plain=tr("override_item.allowed", situation=_situation(ctx.ws), reason=rec["reason"]))


def role_items():
    qs = _questions()
    switch = guided.Question("role-switch", "role_switch", tr("roles_item.switch_prompt"),
                             tr("roles_item.switch_help"), role_chain.switch_policy, explicit_consent=True,
                             explain=lambda ws: tr("roles_item.switch_explain"))
    reason = guided.Question("same-vendor-reason", role_chain.OVERRIDE_SETTING, tr("override_item.prompt"),
                             tr("override_item.help", n=role_chain.MIN_REASON), _validate_reason, explicit_consent=True,
                             explain=_explain, show=_reason_line, more=_more, draft_env=DRAFT_ENV)
    return [
        init.Item("role-switch", init_contract.REQUIRED_ITEMS["role-switch"],
                  lambda ctx: init.Status("done", switch.prompt), switch.prompt, _no_apply,
                  questions=(switch,), explicit_consent=True),
        init.Item(CHAIN, init_contract.REQUIRED_ITEMS[CHAIN], _chain_check(qs), tr("roles_item.question"), _no_apply,
                  questions=qs),
        init.Item(OVERRIDE, init_contract.REQUIRED_ITEMS[OVERRIDE], _override_check, tr("override_item.question"),
                  _no_apply, questions=(reason,), explicit_consent=True),
    ]
