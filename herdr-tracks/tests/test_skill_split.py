"""skill 拆分（#287）：init 與 use 兩個獨立 skill，共用程式只有一份，use 不含寫設定的程式，版本不一致由程式擋下。"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SKILLS = {"tdd-workflow-init": os.path.join(ROOT, "..", ".agents", "skills", "tdd-workflow-init"),
          "tdd-workflow": os.path.join(ROOT, "..", ".agents", "skills", "tdd-workflow")}
CODE_DIRS = {n: os.path.join(ROOT, n) for n in ("init", "use", "shared")}
INIT_SIDE = ("init", "init_items", "init_templates", "guided")
# use 與 shared 的原始碼不得出現的名稱：寫標記、寫設定、套用 init 項目
WRITE_NAMES = ("write_marker", "apply_item", "require_consent", "question_item", "_next_marker")


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def py_files(d):
    return sorted(f for f in os.listdir(d) if f.endswith(".py"))


def own_text(skill_dir):
    """SKILL.md 內容，去掉指向另一個 skill 的引用（「<skill> skill 的 `references/x.md`」）。"""
    return re.sub(r"tdd-workflow(?:-init)? skill 的 `references/[\w.-]+`", "", read(os.path.join(skill_dir, "SKILL.md")))


def frontmatter(path):
    m = re.match(r"^---\n(.*?)\n---\n", read(path), re.S)
    assert m, f"{path} 缺 frontmatter"
    out = {}
    for ln in m.group(1).splitlines():
        k, _, v = ln.partition(":")
        out[k.strip()] = v.strip()
    return out


class SkillDirsTest(unittest.TestCase):
    def test_each_skill_dir_is_complete(self):
        for name, d in SKILLS.items():
            self.assertTrue(os.path.isfile(os.path.join(d, "SKILL.md")), name)
            self.assertTrue(os.path.isdir(os.path.join(d, "references")), name)
            self.assertFalse(os.path.exists(os.path.join(d, "tools")), f"{name} 不放程式（程式在 init／use／shared）")

    def test_frontmatter_is_valid_and_versions_match(self):
        version = read(os.path.join(ROOT, "VERSION")).strip()
        descs = {}
        for name, d in SKILLS.items():
            fm = frontmatter(os.path.join(d, "SKILL.md"))
            self.assertEqual(fm.get("name"), name)
            self.assertTrue(0 < len(fm.get("description", "")) <= 1024, name)
            self.assertEqual(fm.get("version"), version, f"{name} 的 version 必須等於 herdr-tracks/VERSION")
            descs[name] = fm["description"]
        self.assertIn("第一次設定", descs["tdd-workflow-init"])
        self.assertIn("設定缺項", descs["tdd-workflow-init"])
        self.assertIn("平行跑 issue", descs["tdd-workflow"])
        self.assertNotIn("平行跑 issue", descs["tdd-workflow-init"])
        self.assertNotIn("第一次設定", descs["tdd-workflow"])

    def test_trigger_words_are_mutually_exclusive(self):
        trig = {}
        for name, d in SKILLS.items():
            desc = frontmatter(os.path.join(d, "SKILL.md"))["description"]
            self.assertEqual(desc.count("觸發情境："), 1, name)
            words = {w.strip().lower() for w in re.split(r"[、，,]", desc.split("觸發情境：")[1].rstrip("。"))}
            self.assertGreaterEqual(len(words), 3, name)
            trig[name] = words
        self.assertEqual(trig["tdd-workflow-init"] & trig["tdd-workflow"], set())
        self.assertTrue({"第一次設定", "設定缺項"} <= trig["tdd-workflow-init"])
        self.assertTrue({"平行跑 issue", "派工"} <= trig["tdd-workflow"])
        use_desc = frontmatter(os.path.join(SKILLS["tdd-workflow"], "SKILL.md"))["description"]
        self.assertIn("先到 tdd-workflow-init", use_desc)

    def test_exactly_two_skills_and_shared_is_not_a_skill(self):
        self.assertEqual(sorted(os.listdir(os.path.join(ROOT, "..", ".agents", "skills"))), sorted(SKILLS))
        for d in CODE_DIRS.values():
            self.assertFalse(os.path.exists(os.path.join(d, "SKILL.md")), d)

    def test_references_named_in_skill_md_exist(self):
        for name, d in SKILLS.items():
            for ref in set(re.findall(r"`references/([\w.-]+\.md)`", own_text(d))):
                self.assertTrue(os.path.isfile(os.path.join(d, "references", ref)), f"{name}: {ref}")

    def test_every_reference_is_indexed_by_its_own_skill(self):
        for name, d in SKILLS.items():
            text = own_text(d)
            for ref in os.listdir(os.path.join(d, "references")):
                self.assertIn(f"references/{ref}", text, f"{name} 的 SKILL.md 沒列出 {ref}")

    def test_old_single_skill_layout_is_gone(self):
        self.assertFalse(os.path.exists(os.path.join(ROOT, "skill")))
        tools = os.path.join(ROOT, "tools")
        if os.path.isdir(tools):
            self.assertLessEqual(set(os.listdir(tools)) - {"__pycache__"}, {"accept.py"})


class NoDuplicateTest(unittest.TestCase):
    def test_code_files_exist_once(self):
        seen = {}
        for side, d in CODE_DIRS.items():
            for f in py_files(d):
                self.assertNotIn(f, seen, f"{f} 同時在 {seen.get(f)} 與 {side}")
                seen[f] = side
        self.assertEqual(seen["init_contract.py"], "shared")
        for f in ("policy.py", "trust.py", "wtlayout.py"):
            self.assertEqual(seen[f], "shared")

    def test_references_and_templates_exist_once(self):
        for sub in ("references", "templates"):
            seen = {}
            for name, d in SKILLS.items():
                base = os.path.join(d, sub)
                for dp, _, fs in os.walk(base):
                    for f in fs:
                        rel = os.path.relpath(os.path.join(dp, f), base)
                        self.assertNotIn(rel, seen, f"{sub}/{rel} 同時在 {seen.get(rel)} 與 {name}")
                        seen[rel] = name

    def test_no_file_content_copy_between_code_dirs(self):
        sums = {}
        for side, d in CODE_DIRS.items():
            for f in py_files(d):
                body = read(os.path.join(d, f))
                self.assertNotIn(body, sums, f"{side}/{f} 與 {sums.get(body)} 內容相同")
                sums[body] = f"{side}/{f}"


class UseHasNoWriteSettingsTest(unittest.TestCase):
    def sources(self):
        for side in ("use", "shared"):
            for f in py_files(CODE_DIRS[side]):
                yield f"{side}/{f}", read(os.path.join(CODE_DIRS[side], f))

    def test_no_import_of_init_side_modules(self):
        rx = re.compile(r"^\s*(?:import|from)\s+(" + "|".join(INIT_SIDE) + r")\b", re.M)
        for rel, src in self.sources():
            self.assertIsNone(rx.search(src), f"{rel} 不得 import init 側模組")

    def test_no_marker_or_settings_writers(self):
        for rel, src in self.sources():
            for n in WRITE_NAMES:
                self.assertNotIn(n, src, f"{rel} 不得含 {n}")

    def test_init_contract_is_read_only(self):
        src = read(os.path.join(CODE_DIRS["shared"], "init_contract.py"))
        for bad in ("os.replace", "write_text", "makedirs", "os.rename", "shutil", "tempfile", "'w'", '"w"', '"a"', '"x"', "'wb'", '"wb"'):
            self.assertNotIn(bad, src, f"init_contract.py 必須唯讀，不得含 {bad}")

    def test_use_skill_md_has_no_init_instructions(self):
        text = read(os.path.join(SKILLS["tdd-workflow"], "SKILL.md"))
        self.assertNotIn("--apply", text)
        self.assertIn("tdd-workflow-init", text)


CHAIN_TOML = ('[forge.accounts]\nlead = "lead-acct"\nbuilder = "bld"\ntest_writer = "tw"\nacceptance = "acc"\n'
              'final_reviewer = "fin"\n')


class VersionMismatchBlocksTest(unittest.TestCase):
    def run_gate(self, marker_version, outdated):
        with tempfile.TemporaryDirectory() as tmp:
            ws = os.path.join(tmp, "demo_ws")
            os.makedirs(os.path.join(ws, ".herdr-tracks"))
            sys.path.insert(0, os.path.join(ROOT, "shared"))
            try:
                import init_contract
            finally:
                sys.path.pop(0)
            items = {n: {"version": v, "state": "done", "completed_at": "2026-01-01T00:00:00+00:00"}
                     for n, v in init_contract.REQUIRED_ITEMS.items()}
            with open(os.path.join(ws, ".herdr-tracks", "init.json"), "w", encoding="utf-8") as f:
                json.dump({"schema": init_contract.SCHEMA, "skill_version": marker_version, "items": items}, f)
            cfg = os.path.join(tmp, "c.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[init]\noutdated = "{outdated}"\n' + CHAIN_TOML)
            gh = os.path.join(tmp, "bin", "gh")
            os.makedirs(os.path.dirname(gh))
            with open(gh, "w", encoding="utf-8") as f:
                f.write('#!/bin/sh\nif [ "$1 $2" = "auth token" ]; then echo fake-token; exit 0; fi\nexit 1\n')
            os.chmod(gh, 0o755)
            env = dict(os.environ, PATH=os.path.dirname(gh) + os.pathsep + os.environ.get("PATH", ""))
            return subprocess.run([sys.executable, "-I", os.path.join(ROOT, "use", "use_check.py"), "--ws", ws, "--config", cfg],
                                  capture_output=True, text=True, env=env)

    def test_older_marker_is_blocked_with_init_skill_hint(self):
        r = self.run_gate("0.0.1", "block")
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertIn("tdd-workflow-init", out["hint"])
        self.assertIn("interactive mode", out["hint"])

    def test_older_marker_only_warns_by_default(self):
        r = self.run_gate("0.0.1", "warn")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("tdd-workflow-init", r.stderr)

    def test_current_marker_passes(self):
        r = self.run_gate(read(os.path.join(ROOT, "VERSION")).strip(), "block")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
