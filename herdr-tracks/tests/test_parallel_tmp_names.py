import os
import subprocess
import sys
import unittest

import _paths

TESTS = os.path.dirname(os.path.abspath(__file__))
OWN = ("HERDR_TRACKS_TEST_LANG_CONFIG", "HERDR_TRACKS_CONFIG")
RESIDUE = ("herdr-tracks-fixed-329.txt", "herdr-tracks-fixed-329.txt.d")


def start(shared_tmp):
    env = {k: v for k, v in os.environ.items() if k not in OWN}
    env.update(TMPDIR=shared_tmp, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.Popen([sys.executable, "-I", "-m", "unittest", "discover", "-s", TESTS,
                             "-p", "test_test_isolation.py"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


class ParallelResidueTest(unittest.TestCase):
    def test_two_parallel_runs_pass_with_leftovers_of_an_earlier_run(self):
        shared = _paths.tmpdir(prefix="ht-561-")
        open(os.path.join(shared, RESIDUE[0]), "w").close()
        os.mkdir(os.path.join(shared, RESIDUE[1]))
        procs = [start(shared) for _ in range(2)]
        outs = [p.communicate(timeout=600)[0] for p in procs]
        for i, (p, out) in enumerate(zip(procs, outs)):
            with self.subTest(run=i):
                self.assertEqual(p.returncode, 0, out[-3000:])
        self.assertEqual(sorted(os.listdir(shared)), sorted(RESIDUE))


if __name__ == "__main__":
    unittest.main()
