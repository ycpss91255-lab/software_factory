"""init item sandbox-consent (#280): the user's consent to the docker sandbox on a non-rootless docker.

Needed only when "the config file enables [sandbox]" and "docker is not rootless"; in other cases (no config file given, not enabled, rootless) it counts as done without calling docker.
Consent is a guided question: the answer can only be typed by the user, by hand, as the consent phrase (sandbox.PHRASE) in init interactive mode (TTY); there is no default and neither Enter nor y counts;
init.run and --apply --yes never write it (a guided item's apply always refuses); agent environments and non-TTY input are refused before any read or write.
The record is <ws>/.herdr-tracks/settings/sandbox_rootless_consent.json, whose content is bound to the docker daemon at that time; the sandbox preflight (before use starts) reads and verifies it itself,
and does not trust init.json's done. The config file comes from the environment variable HERDR_TRACKS_CONFIG (init.py --config sets it), consistent with the other read-only queries.
"""
import os
import sys
import tomllib

import guided
import init
import init_contract

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # shared code (#287)
import dockerenv  # noqa: E402
import sandbox  # noqa: E402
from init_i18n import tr  # noqa: E402

NAME = "sandbox-consent"



def prompt():
    return tr("sbx_item.prompt", phrase=sandbox.PHRASE)


def help_text():
    return tr("sbx_item.help", phrase=sandbox.PHRASE)


def _config():
    """[sandbox] of the config file named by the environment variable HERDR_TRACKS_CONFIG; None if not set; raises OSError/ValueError if it cannot be read or is invalid."""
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
