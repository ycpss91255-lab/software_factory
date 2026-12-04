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

NAME = "sandbox-consent"

PROMPT = (f"The current docker is not rootless: the agent container runs behind a root daemon, so one container escape equals the whole machine. To keep using the sandbox, type {sandbox.PHRASE} to agree "
          "(anything else does not count as consent)")
HELP = (f"The consent phrase must be {sandbox.PHRASE} and can only be typed by you in a terminal; the record is bound to the current docker daemon (ID, name, data directory, DOCKER_HOST), "
        "so a different daemon needs fresh consent; the preflight re-verifies it every time. Switching to rootless docker (no consent needed) is recommended. The agent must not type it")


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
        return init.Status("conflict", f"Cannot read the sandbox settings (the config file or [sandbox] is invalid): {e}")
    if conf is None:
        return init.Status("done", "No config file given (--config), so the sandbox is not checked; to enable the sandbox, rerun init with --config pointing at the config file")
    if not conf["enabled"]:
        return init.Status("done", "The sandbox is not enabled ([sandbox] enabled is not true), so no consent record is needed")
    try:
        info = dockerenv.info()
    except dockerenv.DockerError as e:
        return init.Status("conflict", f"Cannot determine whether docker is rootless: {e}")
    if dockerenv.is_rootless(info):
        return init.Status("done", "docker is rootless, so no consent record is needed")
    state = sandbox.read_consent(ctx.ws)[0]
    why = sandbox.consent_problem(ctx.ws, info)
    if why is None:
        return init.Status("done", "docker is not rootless and the user has consented (the record matches the current daemon)")
    if state == "absent":
        return init.Status("missing", "docker is not rootless; the user's consent is required to use the sandbox: " + why)
    return init.Status("conflict", why + ". init does not overwrite an existing record; the user should confirm, delete that file themselves, then rerun interactive mode")


def _no_apply(ctx):
    raise init.InitError("Consent can only be typed by the user in a TTY; init does not write it")


def sandbox_items():
    q = guided.Question("sandbox-rootless-consent", sandbox.CONSENT_KEY, PROMPT, HELP, lambda raw: sandbox.validate_consent_answer(raw),
                       explicit_consent=True)
    return [init.Item(NAME, init_contract.REQUIRED_ITEMS[NAME], check,
                      "Agree to use the sandbox on a non-rootless docker? (the consent phrase must be typed by hand; not needed when docker is rootless or the sandbox is not enabled)", _no_apply, questions=(q,), explicit_consent=True)]
