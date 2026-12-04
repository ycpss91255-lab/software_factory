"""gates/ 腳本從 repo 外執行不得 ImportError（#340）：python -I 不含腳本目錄，每支都要自己把目錄加入 sys.path。"""
import os
import subprocess
import sys
import tempfile
import unittest

GATES = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))


def import_failures(gates_dir):
    """以 python3 -I 從暫存目錄執行 gates_dir 下每支 .py 的 --help，回傳出現 ImportError 的 (檔名, 輸出)。"""
    bad = []
    with tempfile.TemporaryDirectory() as cwd:
        for name in sorted(f for f in os.listdir(gates_dir) if f.endswith(".py")):
            p = subprocess.run([sys.executable, "-I", os.path.join(gates_dir, name), "--help"],
                               cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               timeout=60, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            out = p.stdout + p.stderr
            if "ImportError" in out or "ModuleNotFoundError" in out:
                bad.append((name, out))
    return bad


class GatesSysPathTest(unittest.TestCase):
    def test_every_gate_script_runs_from_outside_repo(self):
        self.assertTrue([f for f in os.listdir(GATES) if f.endswith(".py")])
        self.assertEqual(import_failures(GATES), [])

    def test_bypass_script_without_syspath_is_caught(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "helper_mod.py"), "w", encoding="utf-8") as f:
                f.write("X = 1\n")
            with open(os.path.join(d, "good.py"), "w", encoding="utf-8") as f:
                f.write("import os, sys\n"
                        "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n"
                        "import helper_mod\n")
            with open(os.path.join(d, "bad.py"), "w", encoding="utf-8") as f:
                f.write("import helper_mod\n")
            self.assertEqual([n for n, _ in import_failures(d)], ["bad.py"])


if __name__ == "__main__":
    unittest.main()
