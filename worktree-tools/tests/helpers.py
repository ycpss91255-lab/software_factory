"""測試輔助：在臨時目錄建立假的 <name>_ws（src 為 main 的 clone）與本機 bare remote，不連 GitHub。"""
import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@users.noreply.github.com",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
}


def run(cmd, cwd=None, env=None, check=True):
    e = dict(os.environ, **GIT_ENV)
    e.update(env or {})
    p = subprocess.run(cmd, cwd=cwd, env=e, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"{cmd} 失敗：{p.stderr}")
    return p


def git(cwd, *args, **kw):
    return run(["git", *args], cwd=cwd, **kw)


class WsCase(unittest.TestCase):
    """setUp 建立：remote.git（bare）、demo_ws/src（main 的 clone）、demo_ws/worktree/（空）。"""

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
        git(self.src, "remote", "set-head", "origin", "main")   # 預設分支由 origin/HEAD 決定（#185）
        os.makedirs(os.path.join(self.ws, "worktree"))

    def make_tree(self, branch, issue=None, slug=None, legacy=False):
        """直接以 git 在指定佈局建立 worktree（不經 worktree-add.sh）。新佈局 <ws>/worktree/<issue>/<slug>，
        舊佈局 <ws>/.worktree/<分支 / 換成 ->。回傳路徑。"""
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
        """另一個 clone 對 remote 的 main 推一個新 commit，讓 src 的本機 main 落後。"""
        other = os.path.join(self.root, "other")
        run(["git", "clone", "-q", self.remote, other])
        self.commit(other, "NEW", "remote-ahead")
        git(other, "push", "-q", "origin", "HEAD:main")

    def worktrees(self):
        out = git(self.src, "worktree", "list", "--porcelain").stdout
        return [l.split(" ", 1)[1] for l in out.splitlines() if l.startswith("worktree ")]
