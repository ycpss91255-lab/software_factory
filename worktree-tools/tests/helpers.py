import os
import signal
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@users.noreply.github.com",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
}


def session_pids(sid):
    pids = []
    for name in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as f:
                state, _, _, session = f.read().rpartition(")")[2].split()[:4]
        except (FileNotFoundError, ProcessLookupError):
            continue
        if int(session) == sid and state != "Z":
            pids.append(int(name))
    return pids


def kill_session(sid, wait_s=5):
    deadline = time.monotonic() + wait_s
    while (pids := session_pids(sid)) and time.monotonic() < deadline:
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.02)


def run(cmd, cwd=None, env=None, check=True):
    e = dict(os.environ, **GIT_ENV)
    e.update(env or {})
    limit = float(os.environ.get("WT_TEST_TIMEOUT", "120"))
    with subprocess.Popen(cmd, cwd=cwd, env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          start_new_session=True) as child:
        try:
            out, err = child.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            kill_session(child.pid)
            raise RuntimeError(f"{cmd} 逾時（{limit:g} 秒），已結束它的所有子行程") from None
        except BaseException:
            kill_session(child.pid)
            raise
    p = subprocess.CompletedProcess(cmd, child.returncode, out, err)
    if check and p.returncode != 0:
        raise RuntimeError(f"{cmd} 失敗：{p.stderr}")
    return p


def git(cwd, *args, **kw):
    return run(["git", *args], cwd=cwd, **kw)


class WsCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.remote = os.path.join(self.root, "remote.git")
        self.ws = os.path.join(self.root, "demo_ws")
        self.src = os.path.join(self.ws, "src")
        run(["git", "init", "-q", "--bare", "-b", "main", self.remote])
        os.makedirs(self.ws)
        run(["git", "clone", "-q", self.remote, self.src])
        git(self.src, "checkout", "-q", "-b", "main")
        self.commit(self.src, "README", "init")
        git(self.src, "push", "-q", "-u", "origin", "main")
        git(self.src, "remote", "set-head", "origin", "main")
        os.makedirs(os.path.join(self.ws, "worktree"))

    def make_tree(self, branch, issue=None, slug=None, legacy=False):
        if legacy:
            path = os.path.join(self.ws, ".worktree", branch.replace("/", "-"))
        else:
            path = os.path.join(self.ws, "worktree", str(issue), slug)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        git(self.src, "worktree", "add", "-q", "-b", branch, path, "main")
        return path

    def commit(self, repo, name, content):
        with open(os.path.join(repo, name), "a", encoding="utf-8") as f:
            f.write(content + "\n")
        git(repo, "add", name)
        git(repo, "commit", "-q", "-m", f"c {name} {content}")

    def script(self, name, *args, env=None):
        return run(["bash", os.path.join(SCRIPTS, name), *args], env=env, check=False)

    def advance_remote(self):
        other = os.path.join(self.root, "other")
        run(["git", "clone", "-q", self.remote, other])
        self.commit(other, "NEW", "remote-ahead")
        git(other, "push", "-q", "origin", "HEAD:main")

    def worktrees(self):
        out = git(self.src, "worktree", "list", "--porcelain").stdout
        return [l.split(" ", 1)[1] for l in out.splitlines() if l.startswith("worktree ")]
