from test_init_role_chain import CHAIN
from test_role_switch import SwitchCase


class ReviseTest(SwitchCase):
    def test_init_edit_after_switch_takes_effect(self):
        self.cfg = self.config('[roles]\ncoding="codex"\n')
        rc, out = self.invoke(dict(code_review="claude"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.current()["code_review"], "claude")
        self.interact("codex,claude\nclaude\nagy\nclaude\ny\n", [CHAIN])
        self.assertEqual(self.current()["code_review"], "agy")
