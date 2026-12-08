import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SELF = os.path.abspath(__file__)

PATTERNS = {
    "內網 IP": re.compile(r"\b(?:172\.(?:1[6-9]|2\d|3[01])|192\." + "168|10\\.\\d+)\\.\\d+\\.\\d+\\b"),
    "Linux 家目錄路徑": re.compile(r"/ho" + r"me/(?!<)[A-Za-z0-9_.-]+"),
    "Windows 家目錄路徑": re.compile(r"[A-Za-z]:[\\/]+Us" + r"ers[\\/]+(?!<)[A-Za-z0-9_.-]+"),
    "非 noreply 信箱": re.compile(r"[\w.+-]+@(?!users\.noreply\.github\.com)[\w-]+\.(?:com|net|org|io|tw)\b"),
    "Windows 登入名": re.compile(r"\bycp" + r"ss(?!\d)"),
    "主機名": re.compile(r"\bCY" + r"C_[A-Z]+"),
}


SKILLS = os.path.abspath(os.path.join(ROOT, "..", "skills"))


def tracked_files():
    for base, dirs, files in (x for top in (ROOT, SKILLS) for x in os.walk(top)):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
        for f in files:
            p = os.path.join(base, f)
            if p != SELF and not f.endswith(".pyc"):
                yield p


class PrivacyScan(unittest.TestCase):
    def test_scan_covers_the_skill_sources(self):
        files = [p for p in tracked_files() if p.startswith(SKILLS + os.sep)]
        self.assertTrue(any(p.endswith(os.path.join("tdd-workflow", "SKILL.md")) for p in files), SKILLS)

    def test_no_personal_info(self):
        hits = []
        for p in tracked_files():
            try:
                text = open(p, encoding="utf-8").read()
            except UnicodeDecodeError:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                for name, rx in PATTERNS.items():
                    if rx.search(line):
                        hits.append(f"{os.path.relpath(p, ROOT)}:{i} [{name}]")
        self.assertEqual(hits, [], "發現個人或環境資訊：\n" + "\n".join(hits))

    def test_patterns_catch_known_leaks(self):
        samples = {
            "內網 IP": "ssh u@172.18.1.2",
            "Linux 家目錄路徑": "/ho" + "me/alice/x",
            "Windows 家目錄路徑": "C:/Us" + "ers/alice/x",
            "非 noreply 信箱": "a@example.com",
            "Windows 登入名": "ycp" + "ss@host",
            "主機名": "CY" + "C_DESKTOP",
        }
        for name, s in samples.items():
            self.assertTrue(PATTERNS[name].search(s), name)

    def test_patterns_allow_placeholders(self):
        ok = ["/ho" + "me/<user>/x", "C:/Us" + "ers/<user>", "1+x@users.noreply.github.com", "ycpss91255", "10.x"]
        for s in ok:
            for name, rx in PATTERNS.items():
                self.assertFalse(rx.search(s), f"{name}: {s}")


if __name__ == "__main__":
    unittest.main()
