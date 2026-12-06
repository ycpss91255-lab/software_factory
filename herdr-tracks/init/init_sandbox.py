import os
import sys
import tomllib

import guided
import init
import init_contract

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import dockerenv  # noqa: E402
import sandbox  # noqa: E402
from init_i18n import tr  # noqa: E402

NAME = "sandbox-consent"



def prompt():
    return tr("sbx_item.prompt", phrase=sandbox.PHRASE)


def help_text():
    return tr("sbx_item.help", phrase=sandbox.PHRASE)


def _config():
    path = os.environ.get("HERDR_TRACKS_CONFIG")
    if not path:
        return None
    with open(path, "rb") as f:
        return sandbox.load_config(tomllib.load(f))


def check(ctx):
    try:
        conf = _config()
    except (OSError, ValueError) as e:
        return init.Status("conflict", tr("sbx_item.bad_config", error=e))
    if conf is None:
        return init.Status("done", tr("sbx_item.no_config"))
    if not conf["enabled"]:
        return init.Status("done", tr("sbx_item.disabled"))
    try:
        info = dockerenv.info()
    except dockerenv.DockerError as e:
        return init.Status("conflict", tr("sbx_item.docker_unknown", error=e))
    if dockerenv.is_rootless(info):
        return init.Status("done", tr("sbx_item.rootless"))
    state = sandbox.read_consent(ctx.ws)[0]
    why = sandbox.consent_problem(ctx.ws, info)
    if why is None:
        return init.Status("done", tr("sbx_item.consented"))
    if state == "absent":
        return init.Status("missing", tr("sbx_item.needs_consent", reason=why))
    return init.Status("conflict", tr("sbx_item.bad_record", reason=why))


def _no_apply(ctx):
    raise init.InitError(tr("sbx_item.no_apply"))


def sandbox_items():
    q = guided.Question("sandbox-rootless-consent", sandbox.CONSENT_KEY, prompt(), help_text(), lambda raw: sandbox.validate_consent_answer(raw),
                       explicit_consent=True)
    return [init.Item(NAME, init_contract.REQUIRED_ITEMS[NAME], check,
                      tr("sbx_item.question"), _no_apply, questions=(q,), explicit_consent=True)]
