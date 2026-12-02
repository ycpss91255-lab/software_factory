"""測試用：模擬 `herdr --machine <label> pane list/split/run/read/close` 與遠端 PowerShell 的標記輸出（#103）。

遠端 gh 檢查改在互動 pane 內執行（Windows 的 gh 把 token 放在 keyring，SSH 非互動 session 讀不到）。
FakePanes 解析預檢送進 pane 的那行指令，回傳含 <<B:nonce>> / <<E:nonce:rc>> 標記的輸出；
pane 內回顯的指令行裡標記被拆成 '<<'+'B:..'，不會被誤認為輸出。"""
import json
import re

NOT_LOGGED_IN = 90


class FakePanes:
    def __init__(self, gh, logged_out=(), status="", split_fail=False, never_end=False, garble=False):
        self.gh, self.logged_out, self.status = gh, set(logged_out), status
        self.split_fail, self.never_end, self.garble = split_fail, never_end, garble
        self.opened, self.closed, self.scripts, self.buf = [], [], [], {}

    def handle(self, cmd):
        sub = cmd[4:]
        if sub[:1] == ["list"]:
            return 0, json.dumps({"result": {"panes": [{"pane_id": "w1:p1"}]}}), ""
        if sub[:1] == ["split"]:
            if self.split_fail:
                return 1, "", "no server"
            pid = f"w1:p{9 + len(self.opened)}"
            self.opened.append(pid)
            self.buf[pid] = ""
            return 0, json.dumps({"result": {"pane": {"pane_id": pid}}}), ""
        if sub[:1] == ["close"]:
            self.closed.append(sub[1])
            return 0, json.dumps({"result": {"type": "ok"}}), ""
        if sub[:1] == ["run"]:
            self._run(sub[1], sub[2])
            return 0, "{}", ""
        if sub[:1] == ["read"]:
            return 0, self.buf.get(sub[1], ""), ""
        return 1, "", "unknown"

    def _run(self, pid, script):
        self.scripts.append(script)
        n = re.search(r"E:(\w+):", script).group(1)
        echo = script.replace("'<<'+'", "<<'+'")   # 回顯行：標記被拆開
        rc, out = 0, ""
        user = re.search(r"--user '([^']*)'", script)
        if user and user.group(1) in self.logged_out:
            rc = NOT_LOGGED_IN
        elif "$env:GH_TOKEN=$t" in script:
            m = re.search(r"\$o=\(gh((?: '(?:[^']|'')*')*) 2>&1", script)
            args = [a.replace("''", "'") for a in re.findall(r"'((?:[^']|'')*)'", m.group(1))]
            rc, out, _ = self.gh(args, user.group(1))
        elif "gh auth status" in script:
            out = self.status
        text = f"PS> {echo}\n"
        if self.never_end:
            self.buf[pid] += text
            return
        if self.garble:
            self.buf[pid] += text + "garbled output\n"
            return
        self.buf[pid] += text + f"<<B:{n}>>\n{out}\n<<E:{n}:{rc}>>\nPS> \n"
