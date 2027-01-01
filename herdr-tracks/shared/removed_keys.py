REMOVED_WORKSPACE_KEYS = {
    "worktree_dir": "目錄固定為 <ws_dir>/worktree/<issue>/<slug>，新結構見 worktree-tools/README.md",
}


def removed_workspace_keys(workspace):
    return [(key, f"已不再生效：{hint}") for key, hint in REMOVED_WORKSPACE_KEYS.items() if key in workspace]
