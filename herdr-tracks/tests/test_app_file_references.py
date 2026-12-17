import ast
import os
import subprocess
import sys
import unittest

from init_helpers import WsCase, init

APP = os.path.join(".herdr-tracks", "app")
SOURCE_ONLY = {("shared/ws_harness.py", "skills"), ("shared/ws_harness.py", "skills/tdd-workflow-init/templates/ws/AGENTS.md")}
OS_PATH = {"join": os.path.join, "dirname": os.path.dirname, "abspath": os.path.abspath, "normpath": os.path.normpath}


class Unknown(Exception):
    pass


class References(ast.NodeVisitor):
    def __init__(self, path):
        self.names = {"__file__": path}
        self.found = []

    def value(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name) and node.id in self.names:
            return self.names[node.id]
        if isinstance(node, ast.Attribute) and ast.unparse(node) == "os.pardir":
            return os.pardir
        if isinstance(node, ast.Call) and ast.unparse(node.func).startswith("os.path.") and not node.keywords:
            fn = OS_PATH.get(node.func.attr)
            if fn:
                return fn(*[self.value(a) for a in node.args])
        raise Unknown

    def visit_Assign(self, node):
        if node.col_offset == 0 and isinstance(node.targets[0], ast.Name):
            try:
                self.names[node.targets[0].id] = self.value(node.value)
            except Unknown:
                pass
        self.generic_visit(node)

    def visit_Call(self, node):
        try:
            value = self.value(node)
        except Unknown:
            self.generic_visit(node)
            return
        if os.path.isabs(value):
            self.found.append(os.path.normpath(value))


def references(path):
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    refs = References(path)
    refs.visit(tree)
    return refs.found


def missing(app):
    out = set()
    for d, _, names in os.walk(app):
        for n in names:
            if n.endswith(".py"):
                path = os.path.join(d, n)
                rel = os.path.relpath(path, app)
                out |= {(rel, os.path.relpath(p, os.path.join(app, os.pardir)) if not p.startswith(app + os.sep)
                         else os.path.relpath(p, app)) for p in references(path) if not os.path.exists(p)}
    return sorted(out - SOURCE_ONLY)


class AppFileReferencesTest(WsCase):
    def setUp(self):
        super().setUp()
        plan = init.run(self.ws, home=self.home, only=["ws-harness"], dry_run=False, consent=True)
        self.assertEqual([i["state"] for i in plan["items"] if i["name"] == "ws-harness"], ["done"], plan)
        self.app = os.path.join(self.ws, APP)

    def run_in_app(self, code):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "GH_", "GITHUB_"))}
        return subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); " + code,
                               os.path.join(self.app, "shared")], cwd=self.tmp, env=dict(env, HOME=self.home),
                              capture_output=True, text=True, timeout=60)

    def test_every_file_the_installed_programs_refer_to_exists(self):
        self.assertEqual(missing(self.app), [])

    def test_a_removed_file_is_noticed(self):
        os.remove(os.path.join(self.app, "policy.default.toml"))
        self.assertIn(("shared/policy.py", "policy.default.toml"), missing(self.app))

    def test_installed_messages_are_available_in_every_language(self):
        p = self.run_in_app("import init_i18n as i; print([bool(i.tr('sandbox.docker_ok', _lang=l)) for l in i.LANGS])")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "[True, True]"), p.stderr)

    def test_installed_sandbox_image_recipe_is_readable(self):
        p = self.run_in_app("import sandbox_image as s; print(sorted(s.load_versions()), bool(s._read_dockerfile()))")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "['agy', 'claude', 'codex'] True"), p.stderr)

    def test_the_app_is_still_not_mistaken_for_the_clone(self):
        p = self.run_in_app("import tool_paths as t; print(t.source_root() != t.ROOT)")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "True"), p.stderr)


if __name__ == "__main__":
    unittest.main()
