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

NAME = "sandbox-image"
QUESTION = ("Build the shared sandbox agent image now? (one layer on top of your [sandbox] base_image with the pinned claude, codex and agy CLIs; "
            "it downloads about 1 GB, is built locally with no network inside the build, is labeled herdr-tracks.shared=1 and is never removed by any issue cleanup)")
STATE = {"ok": "done", "not-applicable": "done", "missing": "missing", "outdated": "missing", "bad-labels": "conflict"}


def check(ctx):
    try:
        conf = init_sandbox._config()
    except (OSError, ValueError) as e:
        return init.Status("conflict", f"Cannot read the sandbox settings (the config file or [sandbox] is invalid): {e}")
    if conf is None:
        return init.Status("done", "No config file given (--config), so the sandbox image is not checked")
    if not conf["enabled"]:
        return init.Status("done", "The sandbox is not enabled ([sandbox] enabled is not true), so no image is needed (not applicable)")
    try:
        st = sandbox_image.status(ctx.ws, conf)
    except (dockerenv.DockerError, sandbox_image.ImageError, ValueError, OSError) as e:
        return init.Status("conflict", f"Cannot determine the state of the sandbox image: {e}")
    detail = st.detail
    if st.state == "bad-labels":
        detail += ". init does not overwrite or delete it (images are removed only by an explicit user command)"
    elif st.state in ("missing", "outdated"):
        detail += "; build it in init interactive mode (the user types y; nothing rebuilds automatically)"
    return init.Status(STATE[st.state], detail)


def apply(ctx):
    """Build the image. Refuses unless init.interact called it (consent True plus the interactive marker) and this is not an agent environment."""
    if ctx.consent is not True or ctx.options.get("interactive") is not True:
        raise init.InitError("Refusing to build the sandbox image: it is built only when the user consents in init interactive mode (a terminal); flags and non-interactive runs do not count")
    if guided.is_agent():
        raise init.InitError(f"Refusing to build the sandbox image: {guided.AGENT_ENV} detected (agent environment); only the user may consent, in a terminal")
    conf = init_sandbox._config()
    if conf is None:
        raise init.InitError("Refusing to build the sandbox image: no config file given (--config)")
    try:
        sandbox_image.build(ctx.ws, conf, interactive=True, consent=True)
    except (sandbox_image.ImageError, dockerenv.DockerError, ValueError, OSError) as e:
        raise init.InitError(str(e)) from e


def sandbox_image_items():
    return [init.Item(NAME, init_contract.REQUIRED_ITEMS[NAME], check, QUESTION, apply, explicit_consent=True, interactive_only=True)]
