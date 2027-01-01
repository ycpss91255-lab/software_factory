from test_role_switch import SwitchCase


class PolicyTest(SwitchCase):
    def reject(self, changes, pattern, actor="coordinator"):
        before = self.current()
        rc, message = self.invoke(changes, actor)
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.current(), before)
        self.assertRegex(message, pattern)

    def test_refuse_unauthorized_batch(self):
        for actor in ("lead", "builder", "tester", "reviewer"):
            with self.subTest(actor=actor):
                self.reject(dict(coding="agy"), "coordinator", actor)
        self.quota["codex"] = 70
        with self.subTest("final"):
            self.reject(dict(coding="agy", final_review="agy"), "final_review")
        with self.subTest("writers"):
            self.reject(dict(acceptance="codex", test_writers=["codex"]), "test_writers")
        self.reject(dict(coding="agy", code_review="agy"), "使用者|user")
        self.quota["agy"] = 15
        self.reject(dict(acceptance="codex", coding="agy"), "使用者|user")
        self.quota["agy"] = 70
        record = self.root / "settings/role_switch.json"
        record.write_text("{")
        self.reject(dict(coding="agy"), "使用者|user")
        record.unlink()
        self.reject(dict(coding="agy"), "使用者|user")
