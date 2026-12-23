import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
from agent_temp import private_dir


def git(*args):
    return subprocess.check_output(["git", "--literal-pathspecs", *args])


def move(path):
    temp = private_dir()
    root = Path(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve(strict=True)
    expected = os.environ.get("HERDR_TRACKS_WORKTREE")
    parent = Path(os.environ["HERDR_TRACKS_WS"]).resolve() / "worktree" / os.environ["HERDR_TRACKS_ISSUE"]
    if root.parent != parent or (expected and root != Path(expected).resolve()):
        raise ValueError("不在本 issue 的工作樹")
    source = path.resolve(strict=True)
    relative = source.relative_to(root)
    if path.is_symlink() or not source.is_file() or ".git" in relative.parts:
        raise ValueError("只接受一般檔案")
    others = git("-C", str(root), "ls-files", "--others", "-z", "--", str(relative))
    if others != os.fsencode(relative.as_posix()) + b"\0":
        raise ValueError("只接受未追蹤的檔案")
    temp.mkdir(parents=True, exist_ok=True)
    os.link(source, temp / source.name)
    source.unlink()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("用法：move_temp.py <未追蹤檔案>")
    try:
        move(Path(sys.argv[1]))
    except (KeyError, ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
