"""Sandbox agent image (#281, parent #154): wraps one layer on top of the user-specified [sandbox] base_image and adds the claude, codex and agy CLIs
at the versions pinned in sandbox/versions.toml. The image is shared by all issues: it carries herdr-tracks.shared=1 and never herdr-tracks.issue=<n>.
Skeleton only (interface); behavior is implemented in the next commit.
"""
import collections
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SANDBOX_DIR = os.path.abspath(os.path.join(HERE, "..", "sandbox"))
DOCKERFILE = os.path.join(SANDBOX_DIR, "Dockerfile.agent")
VERSIONS = os.path.join(SANDBOX_DIR, "versions.toml")
CLIS = ("claude", "codex", "agy")
LABEL_SHARED = "herdr-tracks.shared"
LABEL_ISSUE = "herdr-tracks.issue"
LABEL_BASE = "herdr-tracks.base"
LABEL_RECIPE = "herdr-tracks.recipe"
LABEL_CLI = "herdr-tracks.cli."
TAG_REPO = "herdr-tracks-sandbox"
Status = collections.namedtuple("Status", "state detail")


class ImageError(Exception):
    pass


class BuildRefused(ImageError):
    pass


def load_versions(path=None):
    raise NotImplementedError


def dockerfile_problems(text):
    raise NotImplementedError


def image_tag(base_image):
    raise NotImplementedError


def expected_labels(base_image, versions, dockerfile_text):
    raise NotImplementedError


def status(ws, conf, run=None, env=None, versions=None):
    raise NotImplementedError


def build(ws, conf, run=None, env=None, fetch=None, versions=None, interactive=False, consent=False, extra_labels=None):
    raise NotImplementedError


def default_fetch(url, dest):
    raise NotImplementedError
