"""#117：workflow 把各角色的 model／effort 接到 driver 指令與 builder 啟動參數；未指定不出現任何旗標。"""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import roles  # noqa: E402
import test_workflow as tw  # noqa: E402


def plan_for(agents=None):
    args = tw.base_args()
    cfg = {"forge": {"accounts": tw.ACCTS}}
    if agents:
        cfg["agents"] = agents
    args["resolved"] = roles.resolve_all(cfg)
    rc, out, err = tw.run(args)
    assert rc == 0, (out, err)
    return tw.steps(out)


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class WorkflowSettingsTest(unittest.TestCase):
    def test_unset_has_no_flags_anywhere(self):
        text = json.dumps(plan_for(), ensure_ascii=False)
        self.assertNotIn("--model", text)
        self.assertNotIn("--effort", text)
        self.assertNotIn(" -m ", text)

    def test_supervisor_and_reviewer_commands_carry_settings(self):
        s = plan_for({"supervise": {"model": "opus", "effort": "high"}, "review": {"effort": "max"}})
        self.assertIn("--model opus --effort high", s["i7-claude-supervisor"]["command"])
        rev = s["i7-claude-review-logic"]["command"]
        self.assertIn("--effort max", rev)
        self.assertNotIn("--model", rev)

    def test_builder_start_args_carry_model(self):
        s = plan_for({"coding": {"model": "m2"}})   # coding 預設是 codex：-m
        self.assertIn("-m m2", s["i7-claude-supervisor"]["task"])

    def test_driver_defaults_when_unset(self):
        # 薄驅動預設 sonnet／low，由 workflow 的 agent() 呼叫帶入；有設定才覆寫
        rc, out, _ = tw.run(dict(tw.base_args(), dryRun=True))
        self.assertEqual(rc, 0)
        self.assertEqual(out["result"]["plan"]["driver"], {"model": "sonnet", "effort": "low"})

    def test_driver_override(self):
        args = tw.base_args()
        args["resolved"] = roles.resolve_all({"forge": {"accounts": tw.ACCTS}, "agents": {"driver": {"model": "haiku", "effort": "medium"}}})
        _, out, _ = tw.run(args)
        self.assertEqual(out["result"]["plan"]["driver"], {"model": "haiku", "effort": "medium"})


if __name__ == "__main__":
    unittest.main()
