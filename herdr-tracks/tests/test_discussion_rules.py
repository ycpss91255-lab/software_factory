import re
import unittest
from pathlib import Path


class DiscussionRulesTest(unittest.TestCase):
    def test_discussion_rules_cover_records_exemptions_and_examples(self):
        doc = Path(__file__).resolve().parents[2] / "skills/tdd-workflow/references/decisions.md"
        sections = re.split(r"(?m)^## ", doc.read_text(encoding="utf-8"))
        rules = "\n".join(section for section in sections if "討論" in section)
        self.assertTrue(rules, "缺少討論記錄規則")
        for topic in (
            "要求|需求", "偏好", "優先", "原話|原文", "決定|決策", "理由|原因",
            "放棄|捨棄|未採|不採", "研究|調查", "比較|評估", "結論", "網址|URL|連結",
            "更正|修正", "原本|原先|舊說法|原說法", "正確|新說法", "依據|證據",
            "疑問|提問", "缺陷|不清楚|不明確", "同一輪|同輪|當輪|本輪", "issue",
            "新開|建立|新增", "範例|例如|舉例|例：", "Stop", "限制|無法|不能",
        ):
            with self.subTest(topic=topic):
                self.assertRegex(rules, topic)
        exemptions = "\n".join(re.findall(
            r"(?:不用|無需|不需|不必|免記|不記|略過|豁免|排除)[^。]*", rules))
        for topic in ("進度", "寒暄|問候", "重複確認|再次確認"):
            with self.subTest(exemption=topic):
                self.assertRegex(exemptions, topic)

    def test_discussion_rules_cover_privacy_duplicates_and_skip_reason(self):
        doc = Path(__file__).resolve().parents[2] / "skills/tdd-workflow/references/decisions.md"
        sections = re.split(r"(?m)^## ", doc.read_text(encoding="utf-8"))
        rules = "\n".join(section for section in sections if "討論" in section)
        for topic in (
            "姓名", "信箱", "家目錄", "憑證", "新資訊", "本機檔",
            r"(?:註明|寫明|說明)[^。\n]*(?:不需|不用|無需|不必|免)[^。\n]*(?:理由|原因)"
            r"|(?:註明|寫明|說明)[^。\n]*(?:理由|原因)[^。\n]*(?:不需|不用|無需|不必|免)",
        ):
            with self.subTest(topic=topic):
                self.assertRegex(rules, topic)

    def test_discussion_rules_cover_reminder_basis_and_once_per_message(self):
        doc = Path(__file__).resolve().parents[2] / "skills/tdd-workflow/references/decisions.md"
        sections = re.split(r"(?m)^## ", doc.read_text(encoding="utf-8"))
        rules = "\n".join(section for section in sections if "討論" in section)
        for topic in (
            r"(?:同一則|同則|每則|相同)[^。\n]*(?:一次|不再|不重複|不會再|不會重複)",
            r"(?:結果|輸出)[^。\n]*(?:網址|URL|連結)|(?:網址|URL|連結)[^。\n]*(?:結果|輸出)",
            r"origin",
        ):
            with self.subTest(topic=topic):
                self.assertRegex(rules, topic)
