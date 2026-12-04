"""init item sandbox-image (#281): builds the shared sandbox agent image (the user-specified [sandbox] base_image plus the pinned claude, codex and agy CLIs).

check is read-only: done when the image exists, carries herdr-tracks.shared=1 and matches the pins in sandbox/versions.toml; missing when it is absent or outdated;
conflict when its labels are wrong (an issue label, or no shared label) or docker cannot be queried. It is done without calling docker when there is no config file, the sandbox is
not enabled, or the repo has no devel stage ("not applicable"). Updating the pinned versions is a decision: the item turns missing and the user rebuilds in interactive mode; nothing rebuilds automatically.
Enforcement of "build only after the user consents in init interactive mode":
  - the Item is interactive_only: init.run never applies it unless init.interact passes it in apply_only, so --apply --yes (and run(consent=True)) refuse with a stated reason;
  - apply re-checks that consent is True, that the interactive marker is set (only init.interact sets it) and that this is not an agent environment;
  - interact itself refuses agent environments and non-TTY input before anything is read or written, and the item is explicit_consent (Enter does not count).
The image is shared by all issues (herdr-tracks.shared=1, never herdr-tracks.issue); no issue cleanup removes it and nothing here removes an image.
"""
import os
import sys

import guided
import init
import init_contract
import init_sandbox

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # shared code (#287)
import dockerenv  # noqa: E402
import sandbox_image  # noqa: E402
from init_i18n import tr  # noqa: E402

NAME = "sandbox-image"
STATE = {"ok": "done", "not-applicable": "done", "missing": "missing", "outdated": "missing", "bad-labels": "conflict"}


def check(ctx):
    try:
        conf = init_sandbox._config()
    except (OSError, ValueError) as e:
        return init.Status("conflict", tr("sbx_item.bad_config", error=e))
    if conf is None:
        return init.Status("done", tr("img_item.no_config"))
    if not conf["enabled"]:
        return init.Status("done", tr("img_item.disabled"))
    try:
        st = sandbox_image.status(ctx.ws, conf)
    except (dockerenv.DockerError, sandbox_image.ImageError, ValueError, OSError) as e:
        return init.Status("conflict", tr("img_item.unknown", error=e))
    detail = st.detail
    if st.state == "bad-labels":
        detail += tr("img_item.bad_labels_tail")
    elif st.state in ("missing", "outdated"):
        detail += tr("img_item.rebuild_tail")
    return init.Status(STATE[st.state], detail)


def apply(ctx):
    """Build the image. Refuses unless init.interact called it (consent True plus the interactive marker) and this is not an agent environment."""
    if ctx.consent is not True or ctx.options.get("interactive") is not True:
        raise init.InitError(tr("img_item.not_interactive"))
    if guided.is_agent():
        raise init.InitError(tr("img_item.agent", env=guided.AGENT_ENV))
    conf = init_sandbox._config()
    if conf is None:
        raise init.InitError(tr("img_item.no_config_build"))
    try:
        sandbox_image.build(ctx.ws, conf, interactive=True, consent=True)
    except (sandbox_image.ImageError, dockerenv.DockerError, ValueError, OSError) as e:
        raise init.InitError(str(e)) from e


def sandbox_image_items():
    return [init.Item(NAME, init_contract.REQUIRED_ITEMS[NAME], check, tr("img_item.question"), apply, explicit_consent=True, interactive_only=True)]
