"""skill 裝在 repo（#388）：SF 在 .claude/skills/ commit 兩個符號連結指向 herdr-tracks/skills/…；
全域（個人）skill 優先於 repo，所以全域留有同名 skill 時預檢失敗。

強制：skill_links.check_repo_links（連結缺少、不是連結、絕對路徑、指向 repo 外或指錯都列為問題）與
preflight.check_global_skills（全域有同名 skill 即 ✗，含壞掉的連結；CLAUDE_CONFIG_DIR 有設定時看它底下的 skills/）。
繞過測試：全域殘留舊版、連結指向 repo 外、連結指錯、連結缺少，皆預期失敗。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401,E402  (shared、init、use 加入 sys.path，#287)
import preflight  # noqa: E402
import skill_links  # noqa: E402
import test_preflight as tp  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def fake_repo():
    """臨時 repo 根：herdr-tracks/skills/<名稱>/SKILL.md，尚未建立 .claude/skills。"""
    root = _paths.tmpdir()
    for n in skill_links.SKILLS:
        d = os.path.join(root, "herdr-tracks", "skills", n)
        os.makedirs(d)
        with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(f"---\nname: {n}\n---\n")
    os.makedirs(os.path.join(root, ".claude", "skills"))
    return root


def link_all(root):
    for n in skill_links.SKILLS:
        os.symlink(os.path.join("..", "..", "herdr-tracks", "skills", n), os.path.join(root, ".claude", "skills", n))


def rows(home, env=None):
    out = []
    preflight.check_global_skills(lambda ok, name, detail="", fix="": out.append((ok, name, detail, fix)), home, env or {})
    return out


class RepoLinksTest(unittest.TestCase):
    def test_sf_checkout_has_valid_links(self):
        self.assertEqual([], skill_links.check_repo_links(REPO))

    def test_links_are_relative_symlinks_into_repo(self):
        for n in skill_links.SKILLS:
            p = os.path.join(REPO, ".claude", "skills", n)
            self.assertTrue(os.path.islink(p), p)
            self.assertFalse(os.path.isabs(os.readlink(p)))

    def test_fake_repo_with_good_links_passes(self):
        root = fake_repo()
        link_all(root)
        self.assertEqual([], skill_links.check_repo_links(root))

    def test_missing_link_fails(self):
        root = fake_repo()
        os.symlink(os.path.join("..", "..", "herdr-tracks", "skills", "tdd-workflow"),
                   os.path.join(root, ".claude", "skills", "tdd-workflow"))
        probs = skill_links.check_repo_links(root)
        self.assertEqual(1, len(probs))
        self.assertIn("tdd-workflow-init", probs[0])

    def test_link_outside_repo_fails(self):
        root = fake_repo()
        outside = fake_repo()      # 另一個資料夾，內容完全相同，但在 repo 外
        link_all(root)
        p = os.path.join(root, ".claude", "skills", "tdd-workflow")
        os.unlink(p)
        os.symlink(os.path.relpath(os.path.join(outside, "herdr-tracks", "skills", "tdd-workflow"), os.path.dirname(p)), p)
        probs = skill_links.check_repo_links(root)
        self.assertEqual(1, len(probs))
        self.assertIn("outside", probs[0])

    def test_absolute_link_fails(self):
        root = fake_repo()
        link_all(root)
        p = os.path.join(root, ".claude", "skills", "tdd-workflow")
        os.unlink(p)
        os.symlink(os.path.join(root, "herdr-tracks", "skills", "tdd-workflow"), p)
        self.assertEqual(1, len(skill_links.check_repo_links(root)))

    def test_link_to_wrong_skill_fails(self):
        root = fake_repo()
        link_all(root)
        p = os.path.join(root, ".claude", "skills", "tdd-workflow")
        os.unlink(p)
        os.symlink(os.path.join("..", "..", "herdr-tracks", "skills", "tdd-workflow-init"), p)
        self.assertEqual(1, len(skill_links.check_repo_links(root)))

    def test_copy_instead_of_link_fails(self):
        root = fake_repo()
        link_all(root)
        p = os.path.join(root, ".claude", "skills", "tdd-workflow")
        os.unlink(p)
        os.makedirs(p)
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


if __name__ == "__main__":
    unittest.main()
