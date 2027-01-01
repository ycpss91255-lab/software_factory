from test_lead_writer_single import WriterCase


class MixedWriterTest(WriterCase):
    def test_replace_only_low_writer_when_other_is_unknown(self):
        chosen = self.writers(["codex", "agy"], codex=None, agy=14, claude=80)
        self.assertEqual(sorted(chosen), ["claude", "codex"])
