import json
import shutil
import subprocess
import sys
from pathlib import Path

from init_helpers import WsCase

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = Path("skills/tdd-workflow-init/templates/github")
BUG = "ISSUE_TEMPLATE/02-bug.yml"
RESEARCH = "ISSUE_TEMPLATE/03-research.yml"
FEATURE = "ISSUE_TEMPLATE/01-feature.yml"
ITEM = "issue-pr-templates"

LEGACY_BUG = 'name: 錯誤修正\ndescription: 現況與預期不符的問題\ntitle: "[修正] "\nlabels: ["bug"]\nbody:\n  - type: textarea\n    id: goal\n    attributes:\n      label: 任務目標\n      description: 現象與預期，一句話說完；附可重現的步驟或指令。\n    validations:\n      required: true\n  - type: textarea\n    id: content\n    attributes:\n      label: 內容\n      description: 做什麼；大型 issue 改開 parent／sub-issue（見 issue-scope）。\n    validations:\n      required: true\n  - type: textarea\n    id: seams\n    attributes:\n      label: Test seams\n      description: 寫程式之前先約定要測的公開介面；每個 seam 一行，格式「介面｜抓得到：…｜抓不到：…」，三個欄位都必填。\n      placeholder: "- demo.cli --json｜抓得到：參數解析與結束碼｜抓不到：與實際檔案系統的互動"\n    validations:\n      required: true\n  - type: textarea\n    id: acceptance\n    attributes:\n      label: 驗收標準\n      description: 每行一個可驗證的條件；第一條通常是「重現案例先紅後綠」。\n      placeholder: "- [ ] <可驗證的條件>"\n    validations:\n      required: true\n  - type: textarea\n    id: related\n    attributes:\n      label: 相關\n      description: 一定要寫上層 issue，例如「- 上層：#141」。\n      placeholder: "- 上層：#<parent>"\n    validations:\n      required: true\n'
LEGACY_RESEARCH = 'name: 研究\ndescription: 只調查與記錄，不實作（結論記在 issue）\ntitle: "[研究] "\nlabels: ["research"]\nbody:\n  - type: textarea\n    id: goal\n    attributes:\n      label: 任務目標\n      description: 要回答什麼問題。\n    validations:\n      required: true\n  - type: textarea\n    id: content\n    attributes:\n      label: 內容\n      description: 做什麼；大型 issue 改開 parent／sub-issue（見 issue-scope）。\n    validations:\n      required: true\n  - type: textarea\n    id: seams\n    attributes:\n      label: Test seams\n      description: 研究類不改行為，免填。若有要約定的介面，每個 seam 一行，格式「介面｜抓得到：…｜抓不到：…」。\n      placeholder: "免填（研究類，沒有行為變更）"\n    validations:\n      required: false\n  - type: textarea\n    id: acceptance\n    attributes:\n      label: 驗收標準\n      description: 要產出的結論或決定，每行一個。\n      placeholder: "- [ ] <結論或決定>"\n    validations:\n      required: true\n  - type: textarea\n    id: related\n    attributes:\n      label: 相關\n      description: 一定要寫上層 issue，例如「- 上層：#141」。\n      placeholder: "- 上層：#<parent>"\n    validations:\n      required: true\n'


class TemplateLegacyCoverageTest(WsCase):
    def setUp(self):
        super().setUp()
        self.target = Path(self.ws) / ".github"
        shutil.copytree(ROOT / TEMPLATES, self.target)

    def apply_templates(self, expected=0):
        result = subprocess.run(
            [sys.executable, "-I", ROOT / "herdr-tracks/init/init.py",
             "--ws", self.ws, "--home", self.home, "--only", ITEM, "--apply", "--yes", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return json.loads(result.stdout)["items"][0]

    def test_upgrade_unrecorded_bug_and_research_templates(self):
        (self.target / BUG).write_text(LEGACY_BUG, encoding="utf-8")
        (self.target / RESEARCH).write_text(LEGACY_RESEARCH, encoding="utf-8")
        self.assertEqual(self.apply_templates()["state"], "done")
        for name in (BUG, RESEARCH):
            self.assertEqual((self.target / name).read_bytes(), (ROOT / TEMPLATES / name).read_bytes())

    def test_unrecorded_edit_listed_while_other_files_not_flagged(self):
        mine = LEGACY_RESEARCH.replace("name: 研究", "name: 我的研究").encode("utf-8")
        (self.target / BUG).write_text(LEGACY_BUG, encoding="utf-8")
        (self.target / RESEARCH).write_bytes(mine)
        conflict = self.apply_templates(expected=3)
        self.assertEqual(conflict["state"], "conflict")
        self.assertIn(RESEARCH, conflict["diff"])
        self.assertNotIn(BUG, conflict["diff"])
        self.assertEqual((self.target / RESEARCH).read_bytes(), mine)
