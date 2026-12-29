import unittest

from test_go_script import run_pair


class ModuleReplay(unittest.TestCase):
    def test_module_cwd(self):
        for wrapper in (False, True):
            with self.subTest(wrapper=wrapper):
                run_pair(self, module=True, wrapper=wrapper)
