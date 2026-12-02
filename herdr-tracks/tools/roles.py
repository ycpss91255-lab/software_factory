"""角色分配：設定檔 [roles] → 各角色由哪個 agent 負責。

支援的 agent：claude、codex、agy。預設值與現行流程一致：
codex 實作、claude 監督與 review／issue 審核、agy 研究。
"""

AGENTS = ("claude", "codex", "agy")

DEFAULT_ROLES = {
    "coding": "codex",      # 實作
    "supervise": "claude",  # 監督實作中的 agent
    "review": "claude",     # PR review
    "triage": "claude",     # issue／PR 審核
    "research": "agy",      # 研究查詢
}


def load_roles(cfg):
    """合併設定檔的 [roles] 與預設值；不支援的角色或 agent 丟 ValueError。"""
    given = (cfg or {}).get("roles", {})
    roles = dict(DEFAULT_ROLES)
    for role, agent in given.items():
        if role not in DEFAULT_ROLES:
            raise ValueError(f"未知的角色 {role!r}；可用角色：{', '.join(DEFAULT_ROLES)}")
        if agent not in AGENTS:
            raise ValueError(f"角色 {role} 的 agent {agent!r} 不支援；可用：{', '.join(AGENTS)}")
        roles[role] = agent
    return roles


def kind_for(role, roles):
    """角色 → herdr agent kind。"""
    if role not in roles:
        raise ValueError(f"未知的角色 {role!r}；可用角色：{', '.join(roles)}")
    return roles[role]
