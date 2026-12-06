"""沙箱預檢的文件與範例設定（#280）：config.md、config.example.toml、init-settings.md、preflight.md 記錄 [sandbox] 各鍵、預設、
硬規則（預檢失敗不降級、同意只能經 init 互動模式、agent 容器不取得 docker socket、不設資源上限）與結束碼 7。"""
import os
import re
import tomllib
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import sandbox  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REF = os.path.join(ROOT, "..", ".agents", "skills", "tdd-workflow", "references")
INIT_REF = os.path.join(ROOT, "..", ".agents", "skills", "tdd-workflow-init", "references")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def section(text, heading):
    m = re.search(rf"^## {re.escape(heading)}.*?(?=^## |\Z)", text, re.S | re.M)
    assert m, heading
    return m.group(0)


class ConfigDocTest(unittest.TestCase):
    def setUp(self):
        self.doc = read(REF, "config.md")
        self.sec = section(self.doc, "沙箱")

    def test_every_key_and_its_default_is_documented(self):
        for key in sandbox.ALLOWED_KEYS:
            self.assertIn(f"`{key}`", self.sec)
        self.assertIn("預設 `false`", self.sec)
        self.assertIn("[sandbox]", self.sec)

    def test_hard_rules_are_stated(self):
        for word in ("不降級", "結束碼 7", "docker socket", "不設資源上限", "glibc", "路徑一致", "rootless", "init 互動模式", sandbox.PHRASE,
                     "未知鍵", "blocked"):
            self.assertIn(word, self.sec, word)

    def test_scope_and_non_goals(self):
        for word in ("builder", "tester", "reviewer", "researcher", "lead", "coordinator", "Windows", "WSL"):
            self.assertIn(word, self.sec, word)

    def test_no_token_in_section(self):
        self.assertNotRegex(self.sec, r"(?i)gh[po]_[A-Za-z0-9]{10,}")


class ExampleConfigTest(unittest.TestCase):
    def setUp(self):
        self.text = read(ROOT, "config.example.toml")

    def test_example_documents_the_section_commented_out_and_still_parses(self):
        self.assertIn("# [sandbox]", self.text)
        for key in sandbox.ALLOWED_KEYS:
            self.assertRegex(self.text, rf"(?m)^# {key}\s*=")
        cfg = tomllib.loads(self.text)
        self.assertNotIn("sandbox", cfg)                  # 範例預設不啟用
        self.assertEqual(sandbox.load_config(cfg)["enabled"], False)

    def test_uncommented_example_values_validate(self):
        block = re.search(r"(?m)^# \[sandbox\]\n((?:# .*\n)+)", self.text).group(0)
        body = "\n".join(re.sub(r"^# ?", "", ln) for ln in block.splitlines())
        body = "\n".join(ln.split("#")[0].rstrip() if not ln.startswith("[") else ln for ln in body.splitlines())
        cfg = tomllib.loads(body)
        sandbox.load_config(dict(cfg, sandbox=dict(cfg["sandbox"], enabled=True)))


class InitAndPreflightDocTest(unittest.TestCase):
    def test_init_settings_documents_the_consent_item(self):
        text = read(INIT_REF, "init-settings.md")
        sec = section(text, "沙箱同意 sandbox-consent（#280）")
        for word in ("sandbox-consent", sandbox.PHRASE, "TTY", "--config", "不是 rootless", "綁定", "重跑 init", "0.2.0", "agent 不得"):
            self.assertIn(word, sec, word)

    def test_preflight_documents_each_check_and_the_exit_code(self):
        sec = section(read(REF, "preflight.md"), "沙箱預檢（#280）")
        for word in ("devel stage", "docker 可連", "rootless", "glibc", "--pull=never", "探針", "結束碼 7", "不降級", "gate"):
            self.assertIn(word, sec, word)
        for name in sandbox.CHECK_NAMES:
            self.assertIn(name, sec, name)

    def test_boundaries_states_the_residual_limits(self):
        sec = section(read(REF, "boundaries.md"), "docker 沙箱的邊界與限制（#280）")
        for word in ("docker socket", "同一個使用者", "偽造", "guard_args", "#282", "不含容器啟動"):
            self.assertIn(word, sec, word)


if __name__ == "__main__":
    unittest.main()
