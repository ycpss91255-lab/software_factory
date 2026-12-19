from init_helpers import WsCase
import test_ws_code_names as base


class TestWriterNames(WsCase):
    def test_second_writer_cycle_gets_round_suffix(self):
        runner = base.RoleNames.runner(self, "sf")
        self.assertEqual([step["name"] for step in runner.writer_steps(cycle=1)], ["sf-i680-test-writer"])
        self.assertEqual([step["name"] for step in runner.writer_steps(cycle=2)], ["sf-i680-test-writer-r2"])
