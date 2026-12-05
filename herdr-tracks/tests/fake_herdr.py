"""測試用假 herdr（#271）：以二元切割樹模擬 tab create/list/close、pane split/close/swap/resize/layout/list、agent list。

語意取自本機 herdr 0.9.5 實測：split 的 --ratio 是被切的原 pane 保留的比例；resize 的 amount 是分割比例的增量。
介面與 team_layout.Herdr 的 run(argv)->(rc, out) 相同；所有呼叫記在 calls。"""
import json


class Leaf:
    def __init__(self, pid):
        self.id = pid


class Split:
    def __init__(self, direction, ratio, a, b):
        self.direction, self.ratio, self.a, self.b = direction, ratio, a, b


class FakeHerdr:
    def __init__(self, width=200, height=60, tabs=None, fail=(), flaky=None):
        self.w, self.h = width, height
        self.tabs = {}          # tab_id -> {"label","root"}
        self.agents = []        # {"name","pane_id","tab_id"}
        self.calls, self.n_pane, self.n_tab = [], 0, 0
        self.fail = set(fail)
        self.flaky = dict(flaky or {})   # "pane close" -> 還會失敗幾次（之後恢復正常）；#247 重啟失敗重試用
        self.n_session = 0
        self.machines = {}
        self.texts = []         # pane send-text 的 (pane_id, text)；init_launch 測試（#292）用

    # ---- 建構輔助 ----
    def add_tab(self, label):
        self.n_tab += 1
        tid = f"t{self.n_tab}"
        self.tabs[tid] = {"label": label, "root": Leaf(self._pid())}
        return tid, self.tabs[tid]["root"].id

    def _pid(self):
        self.n_pane += 1
        return f"p{self.n_pane}"

    def add_agent(self, name, pane_id, started_at=None):
        """模擬 agent start：每個新 agent 有自己的 agent_session（真實 herdr 的欄位；沒有啟動時間欄位，started_at 只在測試要求時才帶）。"""
        self.n_session += 1
        a = {"name": name, "pane_id": pane_id, "tab_id": self._tab_of(pane_id), "agent_session": {"id": f"sess-{self.n_session}"}}
        if started_at is not None:
            a["started_at"] = started_at
        self.agents.append(a)

    def kill_pane(self, pane_id):   # 模擬 pane 自己消失
        self._close(pane_id)

    # ---- 樹 ----
    def _tab_of(self, pid):
        for tid, t in self.tabs.items():
            if pid in self._leaves(t["root"]):
                return tid
        return None

    def _leaves(self, node):
        return [node.id] if isinstance(node, Leaf) else self._leaves(node.a) + self._leaves(node.b)

    def _find(self, node, pid, parent=None):
        if isinstance(node, Leaf):
            return (node, parent) if node.id == pid else None
        return self._find(node.a, pid, node) or self._find(node.b, pid, node)

    def _replace(self, tid, old, new):
        t = self.tabs[tid]
        if t["root"] is old:
            t["root"] = new
            return
        stack = [t["root"]]
        while stack:
            s = stack.pop()
            if isinstance(s, Split):
                if s.a is old:
                    s.a = new
                elif s.b is old:
                    s.b = new
                else:
                    stack += [s.a, s.b]

    def _rects(self, node, x, y, w, h, panes, splits):
        if isinstance(node, Leaf):
            panes.append({"pane_id": node.id, "rect": {"x": x, "y": y, "width": w, "height": h}})
            return
        splits.append({"direction": node.direction, "ratio": node.ratio,
                       "rect": {"x": x, "y": y, "width": w, "height": h}})
        if node.direction == "right":
            wa = round(node.ratio * w)
            self._rects(node.a, x, y, wa, h, panes, splits)
            self._rects(node.b, x + wa, y, w - wa, h, panes, splits)
        else:
            ha = round(node.ratio * h)
            self._rects(node.a, x, y, w, ha, panes, splits)
            self._rects(node.b, x, y + ha, w, h - ha, panes, splits)

    def rects(self, tid):
        panes, splits = [], []
        self._rects(self.tabs[tid]["root"], 0, 0, self.w, self.h, panes, splits)
        return {p["pane_id"]: p["rect"] for p in panes}, panes, splits

    def heights(self, tid, pane_ids):
        r, _, _ = self.rects(tid)
        return [r[p]["height"] for p in pane_ids]

    def _close(self, pid):
        tid = self._tab_of(pid)
        leaf, parent = self._find(self.tabs[tid]["root"], pid)
        if parent is None:
            del self.tabs[tid]
        else:
            sibling = parent.b if parent.a is leaf else parent.a
            self._replace(tid, parent, sibling)
        self.agents = [a for a in self.agents if a["pane_id"] != pid]

    def _resize(self, pid, direction, amount):
        tid = self._tab_of(pid)
        node = self.tabs[tid]["root"]
        path = []
        def walk(n, trail):
            if isinstance(n, Leaf):
                return trail if n.id == pid else None
            return walk(n.a, trail + [(n, "a")]) or walk(n.b, trail + [(n, "b")])
        path = walk(node, []) or []
        for s, side in reversed(path):
            if s.direction == "down" and ((direction == "down" and side == "a") or (direction == "up" and side == "b")):
                s.ratio = min(0.95, max(0.05, s.ratio + (amount if direction == "down" else -amount)))
                return

    # ---- herdr 命令 ----
    def __call__(self, argv):
        if argv[:1] == ["--machine"]:
            self.machines.setdefault(argv[1], []).append(list(argv[2:]))
            argv = argv[2:]
        self.calls.append(list(argv))
        key = " ".join(argv[:2])
        if key in self.fail:
            return 1, "boom"
        if self.flaky.get(key, 0) > 0:
            self.flaky[key] -= 1
            return 1, "boom"
        opt = {}
        i = 2
        while i < len(argv):
            if argv[i].startswith("--"):
                if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                    opt.setdefault(argv[i], []).append(argv[i + 1])
                    i += 2
                    continue
                opt[argv[i]] = [True]
            i += 1
        o = lambda k, d=None: (opt.get(k) or [d])[0]
        ok = lambda r: (0, json.dumps({"result": r}))
        if key == "tab list":
            return ok({"tabs": [{"tab_id": t, "label": v["label"]} for t, v in self.tabs.items()]})
        if key == "tab create":
            tid, pid = self.add_tab(o("--label"))
            return ok({"tab": {"tab_id": tid}, "root_pane": {"pane_id": pid}})
        if key == "tab close":
            self.tabs.pop(argv[2], None)
            return ok({"type": "ok"})
        if key == "pane send-text":
            if self._tab_of(argv[2]) is None:
                return 1, "no such pane"
            self.texts.append((argv[2], argv[3]))
            return ok({"type": "ok"})
        if key in ("pane run", "pane wait-output"):   # shell 就緒等待（#363）：假 pane 立即就緒
            return ok({"type": "ok"})
        if key == "pane list":
            return ok({"panes": [{"pane_id": p, "tab_id": t} for t in self.tabs for p in self._leaves(self.tabs[t]["root"])]})
        if key == "agent list":
            return ok({"agents": [dict(a, tab_id=self._tab_of(a["pane_id"])) for a in self.agents]})
        if key == "pane split":
            pid = o("--pane")
            tid = self._tab_of(pid)
            if tid is None:
                return 1, "no such pane"
            leaf, _ = self._find(self.tabs[tid]["root"], pid)
            new = Leaf(self._pid())
            self._replace(tid, leaf, Split(o("--direction"), float(o("--ratio", 0.5)), leaf, new))
            return ok({"pane": {"pane_id": new.id}})
        if key == "pane layout":
            tid = self._tab_of(o("--pane"))
            _, panes, splits = self.rects(tid)
            return ok({"layout": {"panes": panes, "splits": splits}})
        if key == "pane close":
            if self._tab_of(argv[2]) is None:
                return 1, "no such pane"
            self._close(argv[2])
            return ok({"type": "ok"})
        if key == "pane swap":
            a, b = o("--source-pane"), o("--target-pane")
            tid = self._tab_of(a)
            la, _ = self._find(self.tabs[tid]["root"], a)
            lb, _ = self._find(self.tabs[tid]["root"], b)
            la.id, lb.id = lb.id, la.id
            return ok({"swap": {"changed": True}})
        if key == "pane resize":
            self._resize(o("--pane"), o("--direction"), float(o("--amount")))
            return ok({"resize": {"changed": True}})
        return 1, f"unknown: {argv}"

    def split_calls(self):
        return [c for c in self.calls if c[:2] == ["pane", "split"]]
