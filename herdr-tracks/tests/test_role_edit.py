from test_init_role_chain import Base, CHAIN
import roles


class EditRolesTest(Base):
    def test_edit_completed_chain(self):
        cfg = self.config('[roles]\ncoding="codex"\n')
        self.interact("\n\n\n\ny\n", [CHAIN])
        before = roles.load_chain(cfg, self.ws)
        self.assertEqual(before["code_review"], "codex")
        self.interact("codex,claude\nclaude\nagy\nclaude\ny\n", [CHAIN])
        self.assertEqual(roles.load_chain(cfg, self.ws), dict(before, code_review="agy"))
