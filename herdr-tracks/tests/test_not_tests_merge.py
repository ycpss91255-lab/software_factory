from test_merge_base import GREEN_MSG, RED_MSG, Repo


DOC = "doc/test/unit.md"


class DeclaredMerge(Repo):
    def declare(self):
        with open(self.cfg, "a", encoding="utf-8") as stream:
            stream.write('[test]\nnot_tests = ["doc/test/"]\n')

    def prepare(self, path, message):
        self.advance_base(path, "first\nmiddle\nlast\n")
        self.git(self.wt, "merge", "--no-edit", "origin/agent")
        self.put(self.wt, path, "feature\nmiddle\nlast\n")
        self.commit(self.wt, message)

    def test_green_doc_merges_base_edit(self):
        self.declare()
        self.prepare(DOC, GREEN_MSG)
        self.advance_base(DOC, "first\nmiddle\nbase\n")
        rc, result, output = self.main()
        self.assertEqual((rc, result["status"]), (0, "merged"), output)
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + DOC), "feature\nmiddle\nbase")

    def test_green_doc_conflict_stays_with_builder(self):
        self.declare()
        self.prepare(DOC, GREEN_MSG)
        self.advance_base(DOC, "base\nmiddle\nlast\n")
        rc, result, output = self.main()
        self.assertEqual((rc, result["status"], result.get("files")), (3, "conflicts", [DOC]), output)

    def check_locked(self, path):
        self.advance_base(path, "first\nmiddle\nbase\n")
        before = self.head()
        rc, result, output = self.main()
        self.assertEqual((rc, result["status"]), (2, "refused"), output)
        self.assertIn(path, result["reason"])
        self.assertEqual(self.head(), before)

    def test_pre_declaration_red_doc_stays_locked(self):
        self.prepare(DOC, RED_MSG)
        self.declare()
        self.check_locked(DOC)

    def test_red_test_under_declared_directory_stays_locked(self):
        self.declare()
        path = "doc/test/test_unit.py"
        self.prepare(path, RED_MSG)
        self.check_locked(path)
