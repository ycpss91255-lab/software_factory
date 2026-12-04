"""每輪 review 重啟（#247）：tester、reviewer-spec、reviewer-standards 每一輪都是全新 agent，builder 沿用。

介面（實作見後續 commit）：start_round（重啟檢查，先關舊的再讓 team_layout 補回原位）、confirm_fresh（派工後確認是新 session）、
sequence_problems／marker_problems（輪次與 agent 識別不得與上一輪相同）、round_comment（輪次識別的交接留言）。
"""


class RestartFailed(Exception):
    """舊 agent 關不掉、或偵測到沿用上一輪：不派工，由 lead 上報 ready-for-human。"""


AXES = ("spec", "standards", "tester")


def layout_role(axis):
    raise NotImplementedError


def identity(axis, rnd):
    raise NotImplementedError


def agent_name(issue, kind, axis, rnd):
    raise NotImplementedError


def state_path(box, issue):
    raise NotImplementedError


def read_state(box, issue):
    raise NotImplementedError


def update_state(box, issue, **changes):
    raise NotImplementedError


def start_round(issue, tab, box, rnd, names, run, clock, workspace=None, machine=None, retries=1):
    raise NotImplementedError


def confirm_fresh(issue, tab, box, rnd, axis, name, run, workspace=None, machine=None):
    raise NotImplementedError


def sequence_problems(state):
    raise NotImplementedError


def round_marker(rnd, axes):
    raise NotImplementedError


def parse_markers(comments):
    raise NotImplementedError


def marker_problems(markers):
    raise NotImplementedError


def round_comment(issue, rnd, names, retired):
    raise NotImplementedError
