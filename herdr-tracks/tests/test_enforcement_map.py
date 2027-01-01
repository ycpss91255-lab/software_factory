import ast
import os
import re
import shutil
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MAP_REL = "../skills/tdd-workflow/references/enforcement-map.md"
LEVELS = ("硬性", "未強制", "非規則")
HEADER = ("ID", "規則", "錨點", "等級", "強制機制", "繞過測試", "後續")
MARKER = "強制"
LINE_MARKERS = ("強制", "政策 deny")
TABLE_MARKERS = ("強制", "禁止")
NONE = ("", "—", "-")
LAST_SERIAL = 140
RESERVED_SERIALS = {
    "R141": ("cmd 拒絕分號（#1049）",),
    "R142": ("遠端暫存須在 cwd 下層（#1049）",),
    "R143": ("遠端暫存須在 Git 工作樹外（#1049）",),
    "R160": ("目標 repo 含 harness 的 hook 時 init 預檢提出警告（#1053）",),
    "R161": ("init 只把模板寫進工作區，目標 repo 含隨附模板時預檢提出警告（#1053）",),
    "R162": ("init 不修改全域設定、全域 hook 與其他 skill（#1053）",),
    "R163": ("未設定 model 與 effort 時，init 互動模式主動詢問並提供建議（#1053）",),
    "R164": ("項目內容改變而未升版時 init 失敗，`ws-harness` 除外（#1053）",),
    "R165": ("項目寫入工作區檔案須用 `ctx.write_text`（#1053）",),
    "R104801": ("派工與重跑須通過預檢（#1048）",),
    "R104802": ("新團隊只能由 dispatch 啟動（#1048）",),
    "R104803": ("先顯示同參數計畫（#1048）",),
    "R104804": ("共用狀態檔（#1048）",),
    "R104805": ("放棄前須有記錄（#1048）",),
    "R104806": ("重跑沿用原派工參數（#1048）",),
    "R104807": ("拒絕無關的同名舊 PR（#1048）",),
}
ID_FORMAT = "R<issue 編號>-<序號>"


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def doc_paths(root):
    out = {}
    for skill in ("tdd-workflow", "tdd-workflow-init"):
        base = os.path.join(root, "..", "skills", skill)
        if os.path.isfile(os.path.join(base, "SKILL.md")):
            out[f"{skill}/SKILL.md"] = os.path.join(base, "SKILL.md")
        ref = os.path.join(base, "references")
        if os.path.isdir(ref):
            for f in sorted(os.listdir(ref)):
                if f.endswith(".md") and os.path.join(ref, f) != os.path.join(root, MAP_REL):
                    out[f] = os.path.join(ref, f)
    return out


def _cells(line):
    s = line.strip()
    if not (s.startswith("|") and s.endswith("|")):
        return None
    return [c.strip() for c in s[1:-1].split("|")]


def _is_sep(cells):
    return cells is not None and all(re.fullmatch(r":?-{3,}:?", c) for c in cells)


def parse_map(text):
    lines = text.splitlines()
    rows, errors = [], []
    for i, ln in enumerate(lines):
        if _cells(ln) == list(HEADER) and i + 1 < len(lines) and _is_sep(_cells(lines[i + 1])):
            for j in range(i + 2, len(lines)):
                c = _cells(lines[j])
                if c is None:
                    break
                if len(c) != len(HEADER):
                    errors.append(f"第 {j + 1} 行欄位數 {len(c)}，應為 {len(HEADER)}（錨點與說明不可含 |）")
                    continue
                rid, rule, anchors, level, mech, tests, follow = c
                rows.append({
                    "line": j + 1, "id": rid, "rule": rule, "level": level,
                    "anchors": re.findall(r"`([^`「」]+)`「([^「」]+)」", anchors),
                    "anchor_cell": anchors,
                    "mechanisms": re.findall(r"`([^`]+)`", mech),
                    "mech_cell": mech,
                    "tests": re.findall(r"`([^`]+)`", tests),
                    "tests_cell": tests,
                    "follow": follow,
                })
    if not rows and not errors:
        errors.append("找不到對照表（表頭須為 | " + " | ".join(HEADER) + " |）")
    return rows, errors


def missing_test_error(root, ref):
    parts = ref.split("::")
    if len(parts) != 3:
        return f"測試名稱格式應為 <檔案>::<類別>::<方法>：{ref}"
    path, cls, meth = parts
    full = os.path.normpath(os.path.join(root, path))
    if not os.path.isfile(full):
        return f"測試檔不存在：{path}"
    tree = ast.parse(read(full))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == meth:
                    return None
            return f"測試方法不存在：{ref}"
    return f"測試類別不存在：{path}::{cls}"


def mechanism_error(root, ref):
    path, _, needle = ref.partition("#")
    full = os.path.normpath(os.path.join(root, path))
    if not os.path.exists(full):
        return f"強制機制的檔案不存在：{path}"
    if needle and (not os.path.isfile(full) or needle not in read(full)):
        return f"強制機制的檔案 {path} 找不到「{needle}」"
    return None


def check_rows(rows, root, docs):
    errors, seen = [], set()
    for r in rows:
        where = f"{r['id'] or '?'}（第 {r['line']} 行）"
        serial = re.fullmatch(r"R([1-9][0-9]*)", r["id"])
        by_issue = re.fullmatch(r"R[1-9][0-9]*-[1-9][0-9]*", r["id"])
        reserved = r["rule"] in RESERVED_SERIALS.get(r["id"], ())
        if not by_issue and not reserved and not (serial and int(serial[1]) <= LAST_SERIAL):
            errors.append(f"{where}：新增規則的 ID 應為 {ID_FORMAT}，例如 R1050-1")
        if r["id"] in seen:
            errors.append(f"{where}：ID 重複")
        seen.add(r["id"])
        if r["level"] not in LEVELS:
            errors.append(f"{where}：等級只能是 {'、'.join(LEVELS)}")
        if not r["anchors"]:
            errors.append(f"{where}：缺錨點（格式 `檔名`「原文」）")
        for name, text in r["anchors"]:
            if name not in docs:
                errors.append(f"{where}：錨點的文件不存在：{name}")
            elif not any(text in ln for ln in read(docs[name]).splitlines()):
                errors.append(f"{where}：{name} 找不到錨點原文「{text}」（規則被改寫？請同步更新對照表）")
        if r["level"] == "硬性":
            if not r["mechanisms"]:
                errors.append(f"{where}：硬性規則缺強制機制")
            if not r["tests"]:
                errors.append(f"{where}：硬性規則缺繞過測試")
            if r["follow"] not in NONE:
                errors.append(f"{where}：硬性規則不應有後續 issue（已強制）")
        elif r["level"] == "未強制":
            if not re.fullmatch(r"#\d+", r["follow"]):
                errors.append(f"{where}：未強制的規則必須列出後續 issue（#<編號>）")
        elif r["level"] == "非規則":
            if r["mech_cell"] not in NONE or r["tests_cell"] not in NONE:
                errors.append(f"{where}：非規則不列強制機制與測試")
        for m in r["mechanisms"]:
            e = mechanism_error(root, m)
            if e:
                errors.append(f"{where}：{e}")
        for t in r["tests"]:
            e = missing_test_error(root, t)
            if e:
                errors.append(f"{where}：{e}")
    return errors


def marked_lines(text):
    lines = text.splitlines()
    out, in_fence = [], False
    heading_level, heading_marked = 0, False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"(#+)\s", ln)
        if m:
            lvl = len(m.group(1))
            if heading_marked and lvl <= heading_level:
                heading_marked = False
            if not heading_marked and MARKER in ln:
                heading_level, heading_marked = lvl, True
            continue
        if not ln.strip():
            continue
        cells = _cells(ln)
        if cells is not None:
            if _is_sep(cells) or (i + 1 < len(lines) and _is_sep(_cells(lines[i + 1]))):
                continue
            k = i
            while k > 0 and _cells(lines[k - 1]) is not None:
                k -= 1
            before = next((lines[p] for p in range(k - 1, -1, -1) if lines[p].strip()), "")
            if any(t in lines[k] or t in before for t in TABLE_MARKERS) or any(t in ln for t in LINE_MARKERS) or heading_marked:
                out.append((i + 1, ln))
            continue
        if any(t in ln for t in LINE_MARKERS) or heading_marked:
            out.append((i + 1, ln))
    return out


def coverage_errors(rows, docs):
    anchors = {}
    for r in rows:
        for name, text in r["anchors"]:
            anchors.setdefault(name, []).append(text)
    errors = []
    for name, path in docs.items():
        for no, ln in marked_lines(read(path)):
            if not any(a in ln for a in anchors.get(name, [])):
                errors.append(f"{name}:{no} 標為硬性規則卻不在對照表：{ln.strip()[:80]}")
    return errors


def check(root):
    path = os.path.join(root, MAP_REL)
    if not os.path.isfile(path):
        return [f"對照表不存在：{MAP_REL}"]
    rows, errors = parse_map(read(path))
    docs = doc_paths(root)
    return errors + check_rows(rows, root, docs) + coverage_errors(rows, docs)


class RepoMapTest(unittest.TestCase):
    def assert_classified(self, name, topic, obsolete=None):
        docs = doc_paths(ROOT)
        content = read(docs[name])
        if obsolete:
            for line in content.splitlines():
                if re.search(obsolete, line, re.I):
                    self.fail(f"{name} 仍有矛盾說法：{line[:60]}")
        rows, _ = parse_map(read(os.path.join(ROOT, MAP_REL)))
        anchors = {
            anchor for row in rows if row["level"] in LEVELS
            for doc, anchor in row["anchors"] if doc == name
            and re.search(topic, row["rule"] + " " + anchor, re.I)
        }
        self.assertTrue(
            any(re.search(topic, line, re.I) and any(a in line for a in anchors)
                for line in content.splitlines()),
            f"{name} 缺少對應分類錨點：{topic}",
        )

    def test_classified_background(self):
        self.assert_classified(
            "tdd-workflow/SKILL.md", "背景|subagent",
        )

    def test_classified_commit_language(self):
        self.assert_classified(
            "rules.md", "commit.*(?:語言|中文|zh-TW)",
        )

    def test_classified_forge_language(self):
        self.assert_classified(
            "rules.md", "(?:PR|留言).*(?:英文|語言|中文|zh-TW)",
        )

    def test_classified_exit_status(self):
        self.assert_classified(
            "rules.md", "pipefail|(?:退出|結束)碼.*測試|測試.*(?:退出|結束)碼",
        )

    def test_classified_forwarding(self):
        self.assert_classified(
            "coordinator.md", "轉傳|轉發",
        )

    def test_classified_decision_length(self):
        self.assert_classified(
            "decisions.md", "冗長|精簡|長篇|篇幅|簡短",
        )

    def test_classified_sandbox_report(self):
        self.assert_classified(
            "lead.md", "(?:7|沙箱).*report|report.*(?:7|沙箱)",
        )

    def test_classified_language_config(self):
        self.assert_classified(
            "config.md", "language|產出語言",
        )

    def test_classified_container_roles(self):
        self.assert_classified(
            "config.md", "(?:lead|coordinator).{0,20}容器|容器.{0,20}(?:lead|coordinator)",
        )

    def test_classified_worktree_layout(self):
        self.assert_classified(
            "preflight.md", "worktree.*(?:slug|目錄|路徑)",
            "目錄名.*分支名一致|目錄名必須是分支名",
        )

    def test_classified_docker_tests(self):
        self.assert_classified(
            "preflight.md", "測試.*docker|假 docker",
        )

    def test_classified_trust_writer(self):
        self.assert_classified(
            "init-settings.md", "hook.*信任|trusted_hash",
        )

    def test_classified_trust_check(self):
        self.assert_classified(
            "preflight.md", "hook.*(?:擋|阻|失敗|結束碼 6|不放行)",
            "^(?!.*(?:擋下|阻擋|不放行|結束碼 6)).*hook.*(?:仍放行|只警告)",
        )

    def test_classified_templates(self):
        self.assert_classified(
            "init-settings.md", "<ws>/[.]github",
            "模板.*(?<!不)在[^，。；]*目標 repo[^，。；]*建立|模板經 PR 進 repo|init_templates.py.*--target <ws>/src",
        )
        self.assert_classified(
            "install.md", "<ws>/[.]github",
            "模板.*(?<!不)在[^，。；]*目標 repo[^，。；]*建立|模板經 PR 進 repo|init_templates.py.*--target <ws>/src",
        )
        self.assert_classified(
            "templates.md", "<ws>/[.]github",
            "模板.*(?<!不)在[^，。；]*目標 repo[^，。；]*建立|模板經 PR 進 repo|init_templates.py.*--target <ws>/src",
        )

    def test_classified_launch(self):
        self.assert_classified(
            "install.md", "(?:ws|工作區).*啟動",
            "(?<!不)在 [^，。；（]*<ws>/src[^，。；]*啟動 Claude",
        )

    def test_classified_create_issue(self):
        self.assert_classified(
            "decisions.md", "開.*issue|建立.*issue|issue.*admin",
            "^(?!.*admin).*沒有相關 issue 就新開",
        )

    def test_classified_escalation_order(self):
        self.assert_classified(
            "escalation.md", "留言.*(?:加|套用).*標籤",
            "^1[.] (?!.*留言.*標籤).*加標籤",
        )

    def test_classified_leak(self):
        self.assert_classified(
            "privacy.md", "留言.*(?:刪|上報|通報)|(?:上報|通報|禁止刪除).*留言",
            "^(?!.*(?:不得|禁止|不可|不能)).*(?:留言.*刪除|刪除.*留言)",
        )

    def test_classified_identity(self):
        self.assert_classified(
            "pitfalls.md", "commit_tdd|git -c user|提交身分",
            "^(?!.*(?:不得|禁止|不可|不能)).*git -c user",
        )

    def test_classified_codex_guard(self):
        self.assert_classified(
            "boundaries.md", "codex.*(?:hook|PreToolUse|edit_scope_guard)",
            "codex builder 沒有.*hook|在 codex 上未強制",
        )

    def test_classified_cleanup(self):
        self.assert_classified(
            "worktree.md", "自動.*(?:清理|執行|收尾)|close_team",
            "目前沒有自動觸發|merge 後手動執行",
        )

    def assert_no_claim(self, claim):
        docs = dict(doc_paths(ROOT))
        docs["enforcement-map.md"] = os.path.join(ROOT, MAP_REL)
        found = [
            f"{name}:{no} {line.strip()[:60]}"
            for name, path in docs.items()
            for no, line in enumerate(read(path).splitlines(), 1)
            if re.search(claim, line, re.I)
        ]
        self.assertEqual(found, [], "仍有矛盾說法：" + "；".join(found))

    def test_single_claim_templates(self):
        self.assert_no_claim("init 只寫到[^，。；]*目標 repo|init 建立到目標 repo|只有經 PR 進 repo|待以 PR 提交")

    def test_single_claim_template_files(self):
        skills = os.path.join(ROOT, "..", "skills")
        found = [
            f"{os.path.relpath(os.path.join(base, name), skills)}:{no}"
            for skill in ("tdd-workflow", "tdd-workflow-init")
            for base, _, names in os.walk(os.path.join(skills, skill, "templates"))
            for name in sorted(names) if name.endswith(".md")
            for no, line in enumerate(read(os.path.join(base, name)).splitlines(), 1)
            if re.search("(?<!不)(?<!不會)(?<!不得)建立到[^，。；]*目標 repo", line)
        ]
        self.assertEqual(found, [], "仍有矛盾說法：" + "；".join(found))

    def test_single_claim_identity(self):
        self.assert_no_claim("^(?!.*(?:不得|禁止|不可|不能)).*git -c user")

    def test_single_claim_cleanup(self):
        self.assert_no_claim("實作後[^，。；]*自動")

    def test_single_claim_create_issue(self):
        self.assert_no_claim("^(?!.*admin).*(?:查無紀錄|沒有相關 issue)[^，。；]*(?:新開|另開)")

    def test_single_claim_codex_guard(self):
        self.assert_no_claim("codex.*沒有[^，。；]*hook 強制點")

    def test_single_claim_trust_writer(self):
        self.assert_no_claim("init 與 agent 都不寫")

    def test_single_claim_trust_check(self):
        self.assert_no_claim("(?<!資料夾)信任[^，。；|]*只[^，。；|]*警告")

    def test_blocked_report_is_not_sent_via_sendmessage(self):
        self.assert_no_claim("blocked #[^；。]*(?<!不)(?<!不得)(?<!禁止)以 SendMessage")

    def test_requires_receiver_docs(self):
        docs = doc_paths(ROOT)
        for name in ("coordinator.md", "lead.md"):
            with self.subTest(document=name):
                self.assertRegex(
                    read(docs[name]),
                    r"收到[^\n。]*session message[^\n。]*先[^\n。]*session_message\.py\s+verify",
                    f"{name} 須指示收到 session message 先執行 session_message.py verify",
                )

    def test_every_hard_rule_has_a_mechanism_and_an_existing_bypass_test(self):
        errors = check(ROOT)
        self.assertEqual(errors, [], "\n".join(errors))

    def test_map_states_how_new_rules_are_numbered(self):
        intro, _, _ = read(os.path.join(ROOT, MAP_REL)).partition("\n## 對照表\n")
        for needle in ("R<issue 編號>-<序號>", "R140"):
            with self.subTest(needle=needle):
                self.assertTrue(needle in intro, f"對照表的欄位說明缺少取號規則：{needle}")

    def test_map_states_that_open_branches_may_keep_taken_serials(self):
        intro, _, _ = read(os.path.join(ROOT, MAP_REL)).partition("\n## 對照表\n")
        self.assertTrue(
            re.search(r"進行中的分支[^。；|\n]*沿用[^。；|\n]*流水號", intro),
            "對照表的欄位說明缺少過渡規則：進行中的分支可以沿用已取的流水號",
        )

    def test_unenforced_rules_are_listed_with_follow_up_issues(self):
        path = os.path.join(ROOT, MAP_REL)
        self.assertTrue(os.path.isfile(path), f"對照表不存在：{MAP_REL}")
        rows, _ = parse_map(read(path))
        self.assertTrue(any(r["level"] == "硬性" for r in rows))
        for r in rows:
            if r["level"] == "未強制":
                self.assertRegex(r["follow"], r"^#\d+$", r["id"])


FIXTURE_DOC = """# 規則

- 一般說明，不是規則。
- 不得直接推送 main（政策強制）。

禁止：

| 指令 | 理由 |
|---|---|
| `git push --force` | 禁止 force push |
"""

FIXTURE_TEST = """import unittest
class GuardTest(unittest.TestCase):
    def test_force_push_denied(self):
        pass
    def test_main_push_denied(self):
        pass
"""

FIXTURE_MAP = """# 對照表

| ID | 規則 | 錨點 | 等級 | 強制機制 | 繞過測試 | 後續 |
|---|---|---|---|---|---|---|
| R1 | 不直接推 main | `rules.md`「不得直接推送 main」 | 硬性 | `policy.toml#push main` | `tests/test_guard.py::GuardTest::test_main_push_denied` | — |
| R2 | 禁止 force push | `rules.md`「禁止 force push」 | 硬性 | `policy.toml` | `tests/test_guard.py::GuardTest::test_force_push_denied` | — |
"""


class CheckerBypassTest(unittest.TestCase):
    def setUp(self):
        top = tempfile.mkdtemp(prefix="enfmap-")
        self.addCleanup(shutil.rmtree, top, True)
        self.root = os.path.join(top, "herdr-tracks")
        os.makedirs(self.root)
        self.write("../skills/tdd-workflow/SKILL.md", "# skill\n")
        self.write("../skills/tdd-workflow/references/rules.md", FIXTURE_DOC)
        self.write("tests/test_guard.py", FIXTURE_TEST)
        self.write("policy.toml", "deny = 'push main'\n")
        self.write(MAP_REL, FIXTURE_MAP)

    def write(self, rel, text):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)

    def edit(self, rel, old, new):
        p = os.path.join(self.root, rel)
        text = read(p)
        self.assertIn(old, text)
        self.write(rel, text.replace(old, new))

    def assertFails(self, needle):
        errors = check(self.root)
        self.assertTrue(any(needle in e for e in errors), errors)

    def test_fixture_passes(self):
        self.assertEqual(check(self.root), [])

    def test_merged_issue_rule_ids(self):
        row = FIXTURE_MAP.splitlines()[-1]
        for ids, expected in (
            (("R1050-1", "R1044-1", "R1050-2"), None),
            (("R1050-1", "R1050-1"), "ID 重複"),
            (("R0-1",), "R0-1"),
            (("Rabc-1",), "Rabc-1"),
            (("R1050-0",), "R1050-0"),
        ):
            with self.subTest(ids=ids):
                additions = "".join(row.replace("| R2 |", f"| {rid} |") + "\n" for rid in ids)
                self.write(MAP_REL, FIXTURE_MAP.replace("| R2 |", "| R140 |") + additions)
                if expected is None:
                    self.assertEqual(check(self.root), [])
                else:
                    self.assertFails(expected)

    def test_in_progress_serial_is_reserved_for_its_original_rule(self):
        rules = (
            "目標 repo 含 harness 的 hook 時 init 預檢提出警告（#1053）",
            "init 只把模板寫進工作區，目標 repo 含隨附模板時預檢提出警告（#1053）",
            "init 不修改全域設定、全域 hook 與其他 skill（#1053）",
            "未設定 model 與 effort 時，init 互動模式主動詢問並提供建議（#1053）",
            "項目內容改變而未升版時 init 失敗，`ws-harness` 除外（#1053）",
            "項目寫入工作區檔案須用 `ctx.write_text`（#1053）",
        )
        row = FIXTURE_MAP.splitlines()[-1] + "\n"
        for number, rule in enumerate(rules, 160):
            with self.subTest(number=number):
                reserved = row.replace("| R2 | 禁止 force push |", f"| R{number} | {rule} |")
                self.write(MAP_REL, FIXTURE_MAP + reserved)
                self.assertEqual(check(self.root), [])
                self.write(MAP_REL, FIXTURE_MAP + reserved * 2)
                self.assertFails("ID 重複")
                self.write(MAP_REL, FIXTURE_MAP + reserved.replace(rule, "另一條規則（#1053）"))
                self.assertFails(f"R{number}")
        for number, rule in enumerate(rules[2:], 141):
            with self.subTest(retired=number):
                retired = row.replace("| R2 | 禁止 force push |", f"| R{number} | {rule} |")
                self.write(MAP_REL, FIXTURE_MAP + retired)
                self.assertFails(f"R{number}")

    def test_serials_taken_by_other_open_branches_are_kept(self):
        taken = (
            ("R141", "cmd 拒絕分號（#1049）"),
            ("R142", "遠端暫存須在 cwd 下層（#1049）"),
            ("R143", "遠端暫存須在 Git 工作樹外（#1049）"),
            ("R104801", "派工與重跑須通過預檢（#1048）"),
            ("R104802", "新團隊只能由 dispatch 啟動（#1048）"),
            ("R104803", "先顯示同參數計畫（#1048）"),
            ("R104804", "共用狀態檔（#1048）"),
            ("R104805", "放棄前須有記錄（#1048）"),
            ("R104806", "重跑沿用原派工參數（#1048）"),
            ("R104807", "拒絕無關的同名舊 PR（#1048）"),
        )
        row = FIXTURE_MAP.splitlines()[-1] + "\n"
        for rid, rule in taken:
            with self.subTest(rid=rid):
                kept = row.replace("| R2 | 禁止 force push |", f"| {rid} | {rule} |")
                self.write(MAP_REL, FIXTURE_MAP + kept)
                self.assertEqual(check(self.root), [])
                self.write(MAP_REL, FIXTURE_MAP + kept.replace(rule, "另一條規則（#1049）"))
                self.assertFails("R1050-1")

    def test_new_serial_requires_issue_format(self):
        for rid in ("R141", "R1050"):
            with self.subTest(rid=rid):
                self.write(MAP_REL, FIXTURE_MAP.replace("| R2 |", f"| {rid} |"))
                errors = check(self.root)
                self.assertRegex("\n".join(errors), r"R(?:<[^>]+>|[1-9][0-9]*)-(?:<[^>]+>|[1-9][0-9]*)")

    def test_reworded_rule_fails(self):
        self.edit("../skills/tdd-workflow/references/rules.md", "不得直接推送 main", "請勿直接推送 main")
        self.assertFails("找不到錨點原文")

    def test_misspelled_test_name_fails(self):
        self.edit(MAP_REL, "test_main_push_denied", "test_main_push_deny")
        self.assertFails("測試方法不存在")

    def test_misspelled_test_class_or_file_fails(self):
        self.edit(MAP_REL, "GuardTest::test_force", "GaurdTest::test_force")
        self.assertFails("測試類別不存在")
        self.edit(MAP_REL, "tests/test_guard.py::GuardTest::test_main", "tests/test_gaurd.py::GuardTest::test_main")
        self.assertFails("測試檔不存在")

    def test_hard_rule_without_mechanism_fails(self):
        self.edit(MAP_REL, "| `policy.toml` |", "| — |")
        self.assertFails("硬性規則缺強制機制")

    def test_hard_rule_without_bypass_test_fails(self):
        self.edit(MAP_REL, "| `tests/test_guard.py::GuardTest::test_force_push_denied` |", "| — |")
        self.assertFails("硬性規則缺繞過測試")

    def test_mechanism_file_or_needle_missing_fails(self):
        self.edit("policy.toml", "push main", "push")
        self.assertFails("找不到「push main」")
        os.remove(os.path.join(self.root, "policy.toml"))
        self.assertFails("強制機制的檔案不存在")

    def test_new_hard_rule_missing_from_the_map_fails(self):
        self.edit("../skills/tdd-workflow/references/rules.md", "- 一般說明，不是規則。",
                  "- 一般說明，不是規則。\n- 不得刪除分支（程式強制）。")
        self.assertFails("標為硬性規則卻不在對照表")

    def test_new_row_in_a_forbidden_table_missing_from_the_map_fails(self):
        self.edit("../skills/tdd-workflow/references/rules.md", "| 禁止 force push |",
                  "| 禁止 force push |\n| `git branch -D` | 不刪分支 |")
        self.assertFails("標為硬性規則卻不在對照表")

    def test_section_under_an_enforcement_heading_is_marked(self):
        self.assertEqual(marked_lines("## 強制方式\n說明一\n\n## 其他\n說明二\n"), [(2, "說明一")])

    def test_policy_deny_line_is_marked(self):
        self.assertEqual(marked_lines("一般說明\n不得開 issue（政策 deny）\n"), [(2, "不得開 issue（政策 deny）")])

    def test_unenforced_rule_needs_a_follow_up_issue(self):
        self.edit(MAP_REL, "| 硬性 | `policy.toml` | `tests/test_guard.py::GuardTest::test_force_push_denied` | — |",
                  "| 未強制 | — | — | — |")
        self.assertFails("必須列出後續 issue")

    def test_unknown_level_and_duplicate_id_fail(self):
        self.edit(MAP_REL, "| R2 |", "| R1 |")
        self.assertFails("ID 重複")
        self.edit(MAP_REL, "| 硬性 | `policy.toml` |", "| 建議 | `policy.toml` |")
        self.assertFails("等級只能是")

    def test_missing_map_fails(self):
        os.remove(os.path.join(self.root, MAP_REL))
        self.assertFails("對照表不存在")


if __name__ == "__main__":
    unittest.main()
