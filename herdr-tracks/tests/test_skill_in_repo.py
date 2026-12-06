"""skill 裝在 repo（#388，#382 owner 修正決定）：skill 的實際檔案放在 repo 的 .agents/skills/<名稱>/（跨 agent 共用位置），
.claude/skills 是已 commit 的相對符號連結，整個資料夾指向 ../.agents/skills，讓 claude 讀得到。
全域（個人）skill 優先於 repo，所以全域留有同名 skill 時預檢與 use 預檢（dispatch、lead_run 共用的 gate）都失敗。

強制：skill_links.check_repo_links（source 缺少或不是實際資料夾、.claude/skills 缺少、不是連結、絕對路徑、指向 repo 外或指錯都列為問題）、
preflight.check_global_skills 與 use_check.gate（全域有同名 skill 即擋，含壞掉的連結；CLAUDE_CONFIG_DIR 有設定時看它底下的 skills/）。
繞過測試：全域殘留舊版、連結指向 repo 外、連結指錯、連結缺少、以複製代替連結，皆預期失敗。"""
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401,E402  (shared、init、use 加入 sys.path，#287)
import preflight  # noqa: E402
import skill_links  # noqa: E402
import test_preflight as tp  # noqa: E402
import use_check  # noqa: E402
from init_helpers import CHAIN_CFG, WsCase, complete_marker  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def fake_repo():
    """臨時 repo 根：.agents/skills/<名稱>/SKILL.md 與空的 .claude/，尚未建立連結。"""
    root = _paths.tmpdir()
    for n in skill_links.SKILLS:
        d = os.path.join(root, ".agents", "skills", n)
        os.makedirs(d)
        with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(f"---\nname: {n}\n---\n")
    os.makedirs(os.path.join(root, ".claude"))
    return root


def link(root, target=os.path.join("..", ".agents", "skills")):
    p = os.path.join(root, ".claude", "skills")
    os.symlink(target, p)
    return p


def rows(home, env=None):
    out = []
    preflight.check_global_skills(lambda ok, name, detail="", fix="": out.append((ok, name, detail, fix)), home, env or {})
    return out


class RepoLayoutTest(unittest.TestCase):
    def test_sf_checkout_is_valid(self):
        self.assertEqual([], skill_links.check_repo_links(REPO))

    def test_claude_skills_is_one_relative_link_to_agents_skills(self):
        p = os.path.join(REPO, ".claude", "skills")
        self.assertTrue(os.path.islink(p))
        self.assertEqual(os.path.join("..", ".agents", "skills"), os.readlink(p))

    def test_sources_are_real_directories_under_agents_skills(self):
        for n in skill_links.SKILLS:
            d = os.path.join(REPO, ".agents", "skills", n)
            self.assertTrue(os.path.isdir(d) and not os.path.islink(d), d)
            self.assertTrue(os.path.isfile(os.path.join(d, "SKILL.md")))

    def test_old_source_location_is_gone(self):
        self.assertFalse(os.path.lexists(os.path.join(REPO, "herdr-tracks", "skills")))

    def test_fake_repo_with_good_link_passes(self):
        root = fake_repo()
        link(root)
        self.assertEqual([], skill_links.check_repo_links(root))

    def test_missing_link_fails(self):
        probs = skill_links.check_repo_links(fake_repo())
        self.assertEqual(1, len(probs))
        self.assertIn("missing", probs[0])

    def test_link_outside_repo_fails(self):
        root, outside = fake_repo(), fake_repo()     # 另一個資料夾，內容完全相同，但在 repo 外
        link(root, os.path.relpath(os.path.join(outside, ".agents", "skills"), os.path.join(root, ".claude")))
        probs = skill_links.check_repo_links(root)
        self.assertEqual(1, len(probs))
        self.assertIn("outside", probs[0])

    def test_absolute_link_fails(self):
        root = fake_repo()
        link(root, os.path.join(root, ".agents", "skills"))
        self.assertEqual(1, len(skill_links.check_repo_links(root)))

    def test_link_to_wrong_directory_fails(self):
        root = fake_repo()
        os.makedirs(os.path.join(root, "herdr-tracks", "skills"))
        link(root, os.path.join("..", "herdr-tracks", "skills"))
        self.assertEqual(1, len(skill_links.check_repo_links(root)))

    def test_copy_instead_of_link_fails(self):
        root = fake_repo()
        os.makedirs(os.path.join(root, ".claude", "skills"))
        self.assertEqual(1, len(skill_links.check_repo_links(root)))

    def test_missing_source_skill_fails(self):
        root = fake_repo()
        link(root)
        os.unlink(os.path.join(root, ".agents", "skills", "tdd-workflow-init", "SKILL.md"))
        probs = skill_links.check_repo_links(root)
        self.assertEqual(1, len(probs))
        self.assertIn("tdd-workflow-init", probs[0])

    def test_source_skill_as_symlink_fails(self):
        root = fake_repo()
        link(root)
        real = os.path.join(root, "elsewhere")
        os.rename(os.path.join(root, ".agents", "skills", "tdd-workflow"), real)
        os.symlink(os.path.join("..", "..", "elsewhere"), os.path.join(root, ".agents", "skills", "tdd-workflow"))
        self.assertEqual(1, len(skill_links.check_repo_links(root)))


class GlobalSkillPreflightTest(unittest.TestCase):
    def test_clean_home_passes(self):
        r = rows(_paths.tmpdir())
        self.assertTrue(r and all(x[0] for x in r), r)

    def test_stale_global_copy_fails(self):
        home = _paths.tmpdir()
        os.makedirs(os.path.join(home, ".claude", "skills", "tdd-workflow"))
        r = rows(home)
        self.assertFalse(all(x[0] for x in r))
        bad = [x for x in r if not x[0]]
        self.assertIn("tdd-workflow", bad[0][2])
        self.assertIn("rm -r", bad[0][3])
        self.assertTrue(os.path.isdir(os.path.join(home, ".claude", "skills", "tdd-workflow")))   # 預檢不刪

    def test_broken_global_symlink_fails(self):
        home = _paths.tmpdir()
        os.makedirs(os.path.join(home, ".claude", "skills"))
        os.symlink(os.path.join(home, "gone"), os.path.join(home, ".claude", "skills", "tdd-workflow-init"))
        self.assertFalse(all(x[0] for x in rows(home)))

    def test_other_global_skills_are_fine(self):
        home = _paths.tmpdir()
        os.makedirs(os.path.join(home, ".claude", "skills", "my-own-skill"))
        self.assertTrue(all(x[0] for x in rows(home)))

    def test_claude_config_dir_is_checked(self):
        home, cfgdir = _paths.tmpdir(), _paths.tmpdir()
        os.makedirs(os.path.join(cfgdir, "skills", "tdd-workflow"))
        self.assertFalse(all(x[0] for x in rows(home, {"CLAUDE_CONFIG_DIR": cfgdir})))

    def test_collect_includes_global_skill_row(self):
        names = [r[1] for r in preflight.collect({"roles": {"coding": "claude"}}, run=tp.fake_run(),
                                                 which=lambda c: "/bin/" + c)]
        self.assertIn(preflight.GLOBAL_SKILL_ROW, names)


class GlobalSkillUseGateTest(WsCase):
    """dispatch 與 lead_run 共用的 use 預檢 gate 也擋全域同名 skill（不只 preflight.py）。"""

    def test_clean_home_lets_complete_marker_through(self):
        complete_marker(self.ws)
        rc, res = use_check.gate(self.ws, CHAIN_CFG, err=io.StringIO(), home=_paths.tmpdir(), env={})
        self.assertIsNone(rc, res)

    def test_stale_global_copy_blocks_even_with_complete_marker(self):
        complete_marker(self.ws)
        home = _paths.tmpdir()
        os.makedirs(os.path.join(home, ".claude", "skills", "tdd-workflow"))
        rc, res = use_check.gate(self.ws, CHAIN_CFG, err=io.StringIO(), home=home, env={})
        self.assertEqual(use_check.USE_BLOCKED_EXIT, rc)
        self.assertTrue(any("tdd-workflow" in p for p in res["problems"]), res["problems"])
        self.assertTrue(os.path.isdir(os.path.join(home, ".claude", "skills", "tdd-workflow")))   # 不刪

    def test_claude_config_dir_global_copy_blocks(self):
        complete_marker(self.ws)
        cfgdir = _paths.tmpdir()
        os.makedirs(os.path.join(cfgdir, "skills", "tdd-workflow-init"))
        rc, _ = use_check.gate(self.ws, CHAIN_CFG, err=io.StringIO(), home=_paths.tmpdir(), env={"CLAUDE_CONFIG_DIR": cfgdir})
        self.assertEqual(use_check.USE_BLOCKED_EXIT, rc)


if __name__ == "__main__":
    unittest.main()
