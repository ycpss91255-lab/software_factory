import io
from pathlib import Path

from init_helpers import FakeItem, WsCase, init


class InstallGuards(WsCase):
    def apply(self, item):
        return init.run(self.ws, home=self.home, registry=[item], dry_run=False, consent=True)

    def test_global_files_survive_item_writes(self):
        for rel in ("settings.json", "hooks/custom.py", "skills/other/SKILL.md"):
            with self.subTest(rel=rel):
                path = Path(self.home, ".claude", rel)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}", encoding="utf-8")
                item = FakeItem("outside").item()
                item.apply = lambda ctx: path.write_bytes(b"changed")
                self.apply(item)
                self.assertEqual(path.read_bytes(), b"{}")

    def test_direct_workspace_write_fails(self):
        item = FakeItem("direct").item()

        def write(ctx):
            path = Path(ctx.ws, ".herdr-tracks", "direct.txt")
            path.parent.mkdir(exist_ok=True)
            with path.open("w", encoding="utf-8") as stream:
                stream.write("direct")

        item.apply = write
        self.assertTrue(self.apply(item)["failed"])

    def test_changed_content_requires_higher_version(self):
        def install(content, version):
            def check(ctx):
                path = Path(ctx.ws, "content.txt")
                if path.exists() and path.read_text(encoding="utf-8") == content:
                    return init.Status("done", fingerprint=content)
                return init.Status("missing")

            def write(ctx):
                ctx.write_text(Path(ctx.ws, "content.txt"), content, overwrite=True)

            return self.apply(init.Item("content", version, check, "Install?", write))

        self.assertEqual(init.exit_code(install("first", 2)), 0)
        self.assertEqual(init.exit_code(install("first", 2)), 0)
        self.assertNotEqual(init.exit_code(install("second", 2)), 0)
        self.assertNotEqual(init.exit_code(install("second", 1)), 0)
        self.assertEqual(init.exit_code(install("second", 3)), 0)
