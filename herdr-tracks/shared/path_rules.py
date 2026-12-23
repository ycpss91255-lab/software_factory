import os
import re
import tomllib

TEST_RX = re.compile(r"(?:^|/)(?:tests?/|test_[^/]*$|[^/]*_test\.[a-z]+$)")


def configured_paths():
    config = os.environ.get("HERDR_TRACKS_CONFIG")
    if not config:
        return {}
    with open(config, "rb") as stream:
        return tomllib.load(stream)


def not_tests(cfg):
    section = (cfg or {}).get("test")
    dirs = section.get("not_tests", []) if isinstance(section, dict) else []
    if not isinstance(dirs, list) or any(
        not isinstance(d, str) or not d.endswith("/") or re.search(r"[\\:*?\[\]\x00-\x1f]", d)
        or any(part in ("", ".", "..") for part in d[:-1].split("/")) for d in dirs
    ):
        raise ValueError("test.not_tests 須為以 / 結尾的 repo 相對目錄清單，不可含空段、.、.. 或萬用字元")
    return dirs


REGULAR_MODES = ("100644", "100755")


def change_mode(before, after):
    if before not in REGULAR_MODES and before != "000000":
        return before
    return before if after == "000000" else after


def is_test_path(path, cfg=None, root=None, *, refactor=False, mode=None):
    parts = path.split("/")
    name = parts[-1]
    dirs = not_tests(cfg)
    if dirs and path.startswith(tuple(dirs)):
        if any(part in ("", ".", "..") for part in parts) or "\\" in path:
            return True
        if not root and mode not in REGULAR_MODES:
            return True
        if root:
            base = os.path.realpath(root)
            full = os.path.join(base, path)
            if os.path.realpath(full) != full or os.path.islink(full):
                return True
        return bool(re.fullmatch(r"test_.*|.*_test\..+|.*\.bats", name, re.I | re.S))
    if refactor:
        return any(p in {"tests", "test", "__tests__"} for p in parts[:-1]) or bool(
            re.fullmatch(r"test_.*|.*_test\.[A-Za-z0-9]+|.*\.(test|spec)\.[A-Za-z0-9]+|.*\.bats", name))
    return bool(TEST_RX.search(path))


def merge_test_paths(paths, locked, cfg=None, root=None, *, modes=None):
    return {p for p in paths if p in locked or is_test_path(p, cfg, root, mode=(modes or {}).get(p))}
