import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from textwrap import indent
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import idle_pane
import herdr_drive as drive
from idle_screens import COMPOSER, RULE
from test_claude_add_dir_prompt import DIALOG, NARROW_DIALOG

LOGIN = {
    "claude": """Welcome to Claude Code v2.1.358
..........................................................

 Claude Code can be used with your Claude subscription or billed based on API usage through your Console
 account.

 Select login method:

 ❯ 1. Claude account with subscription · Individual, Team, or Enterprise
   2. Anthropic Console account · API usage billing
   3. 3rd-party platform · Bedrock, Microsoft Foundry, Google Vertex AI""",
    "codex": """  Welcome to Codex, OpenAI's command-line coding agent

  Choose how you want to use Codex.

> 1. Sign in with ChatGPT
     Usage included with Plus, Pro, Business, and Enterprise plans

  2. Sign in with Device Code
     Sign in from another device with a one-time code

  3. Sign in another way
     Use an API key or another provider

  Press enter to continue""",
    "agy": """     ▄▀▀▄
    ▀▀▀▀▀▀
   ▀▀▀▀▀▀▀▀
  ▄▀▀    ▀▀▄
 ▄▀▀      ▀▀▄

 Welcome to the Antigravity CLI. You are currently not signed in.

 Select login method:
 > 1. Continue with Google
   2. Use enterprise SSO

   ↑/↓ Navigate · enter Select""",
}
TRUST = f"""{RULE}
 Trust this folder?

 /w/demo

 Files here can run code without asking. Learn more: https://code.claude.com/docs/en/permissions

 ❯ No, exit
   Yes, I trust this folder

 enter to confirm · esc to cancel"""
OUTSIDE = """Read file

  Read(/etc/hostname)

Allow this read outside the working directories?
❯ 1. Yes, allow reading from this directory (always)
  2. No, and don't ask again
  3. No, ask again next time
  4. Yes, but ask again next time"""
PROMPTS = [*((kind, frame, "login_required") for kind, frame in LOGIN.items()),
           ("claude", TRUST, "trust_folder"), ("claude", OUTSIDE, "outside_cwd")]
AGY_IDLE = """      ▄▀▀▄        Antigravity CLI 1.6.6
     ▀▀▀▀▀▀       <帳號> (Google AI Ultra)
    ▀▀▀▀▀▀▀▀      Gemini Neon (High)
   ▄▀▀    ▀▀▄     ~/sf_ws
  ▄▀▀      ▀▀▄
 ┃ Introducing Gemini Helium
 ┃ The next evolution of Gemini models for efficient, fast tasks.
 ┃ esc to dismiss
────────────────────────────────────────
> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)
────────────────────────────────────────
Gemini Neon (High) | Ctx 0% | Usage: 7d 100% ↻ 5d
~/sf_ws"""


def conversation(kind, frame, activity=""):
    return f"● 停住時的畫面如下：\n\n{indent(frame, '  ')}\n\n{activity}{COMPOSER[kind]}"


class LoginScreenTest(unittest.TestCase):
    def drive(self, kind, *frames, finish=False, resume=False, initial_screen=None):
        box = Path(_paths.tmpdir())
        if initial_screen is None:
            initial_screen = AGY_IDLE if kind == "agy" else COMPOSER[kind]
        task = box / "task.md"
        schema = box / "schema.json"
        task.write_text("task")
        schema.write_text('{"type":"object"}')
        argv = ["herdr_drive.py", "--name", "n", "--kind", kind, "--use-pane", "p",
                "--gh-user", "u", "--cwd", str(box), "--box", str(box),
                "--task-file", str(task), "--schema-file", str(schema), "--poll-s", "10"]
        reads = []
        self.inputs = []
        self.pauses = []
        result_path = None
        blocked = False
        worker = None
        started = False
        flags = []

        def herdr(args, **kwargs):
            nonlocal result_path, blocked, started, flags
            self.assertEqual(args[0], "herdr")
            op = args[1:3]
            if op == ["agent", "start"]:
                started = True
                flags = args[args.index("--") + 1:]
            if op == ["pane", "process-info"] and not started:
                return subprocess.CompletedProcess(args, 0, json.dumps(idle_pane()), "")
            if op == ["pane", "process-info"] and worker:
                info = {"foreground_processes": [{"pid": worker.pid, "name": kind}]}
                return subprocess.CompletedProcess(args, 0, json.dumps({"result": {"process_info": info}}), "")
            if op == ["agent", "get"] and result_path is None:
                return subprocess.CompletedProcess(args, 1, "", "missing")
            output = ""
            if initial_screen is not None and started:
                if args[2] == "read":
                    output = initial_screen() if callable(initial_screen) else initial_screen
                if args[2] in ("send", "send-keys", "prompt", "run"):
                    self.inputs.append(args[2])
            if op == ["agent", "prompt"]:
                result_path = Path(args[4].split("JSON 寫到 ", 1)[1].split("（", 1)[0])
            if op in (["agent", "wait"], ["agent", "get"]):
                blocked = True
                done = finish and len(reads) >= len(frames)
                if done:
                    result_path.write_text('{"value":42}')
                output = json.dumps({"result": {"agent": {"agent_status": "done" if done else "blocked", "pane_id": "p"}}})
            if blocked:
                self.assertNotIn(args[2], ("send", "send-keys", "prompt", "run"))
                if args[2] == "read":
                    if frames:
                        output = frames[min(len(reads), len(frames) - 1)]
                    reads.append(output)
                    self.assertLess(len(reads), 12)
            return subprocess.CompletedProcess(args, 0, output, "")

        def call(argv):
            out = io.StringIO()
            with mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(drive.bounded_run, "run", side_effect=herdr), \
                    mock.patch.object(drive.time, "sleep", side_effect=lambda s: self.pauses.append((len(reads), s))), \
                    redirect_stdout(out), self.assertRaises(SystemExit) as exit_info:
                drive.main()
            return exit_info.exception.code, json.loads(out.getvalue()), reads

        if not resume:
            return call(argv)
        code, data, _ = call([*argv[:-1], "0"])
        self.assertEqual((code, data["status"]), (5, "running"), data)
        with subprocess.Popen([kind, "-c", "import sys; sys.stdin.read()", *flags], executable=sys.executable,
                              stdin=subprocess.PIPE, env={"GH_TOKEN": "dummy", "HERDR_TRACKS_AGENT": "1"}) as worker:
            return call(argv)

    def test_agy_idle_screen_dispatches_once(self):
        code, data, _ = self.drive("agy", finish=True, initial_screen=AGY_IDLE)
        self.assertEqual((code, data["status"], self.inputs), (0, "ok", ["prompt"]), data)
        self.assertEqual(data["result"], {"value": 42})

    def test_agy_unrecognized_screens_before_dispatch(self):
        lines = AGY_IDLE.splitlines()
        top, bottom = (i for i, line in enumerate(lines) if line.startswith("─"))
        frames = {"loading": "Antigravity CLI 1.6.6\nLoading",
                  "no_rules": "\n".join(line for line in lines if not line.startswith("─")),
                  "top_rule_only": "\n".join(lines[:bottom]),
                  "bottom_rule_only": "\n".join(lines[:top] + lines[top + 1:])}
        for stage, frame in frames.items():
            with self.subTest(stage=stage):
                code, data, _ = self.drive("agy", frame, initial_screen=frame)
                self.assertEqual((code, data["status"], data["reason"], self.inputs), (3, "blocked", "unknown", []))

    def test_agy_submits_only_after_the_composer_is_drawn(self):
        screens = iter(["Loading A", "Loading B"])
        before_input = []

        def read():
            frame = next(screens, AGY_IDLE)
            if not self.inputs:
                before_input.append(frame)
                self.assertLess(len(before_input), 12)
            return frame

        code, data, _ = self.drive("agy", finish=True, initial_screen=read)
        self.assertEqual((code, data["status"], self.inputs), (0, "ok", ["prompt"]), data)
        self.assertIn(AGY_IDLE, before_input)

    def test_project_trust_before_dispatch(self):
        title = "Quick safety check: Is this a project you created or one you trust?"
        numbered = "❯ 1. Yes, I trust this folder\n  2. No, exit"
        plain = "❯ No, exit\n  Yes, I trust this folder"
        lowercase = title.replace("Is this", "is this")
        for heading, options in ((title, numbered), (lowercase, numbered), (title, plain), (lowercase, plain)):
            with self.subTest(lower=heading == lowercase, numbered=options == numbered):
                frame = f"{heading}\n{options}"
                code, data, _ = self.drive("claude", frame, initial_screen=frame)
                self.assertEqual((code, data["status"], data["reason"], self.inputs),
                                 (3, "blocked", "trust_folder", []))

    def test_wrapped_project_trust_before_dispatch(self):
        title = "Quick safety check: Is this a project you created or one you trust?"
        numbered = "❯ 1. Yes, I trust this folder\n  2. No, exit"
        plain = "❯ No, exit\n  Yes, I trust this folder"
        for width in (58, 60):
            split = title.rindex(" ", 0, width + 1)
            for options in (numbered, plain):
                with self.subTest(width=width, numbered=options == numbered):
                    frame = f"{title[:split]}\n{title[split + 1:]}\n{options}"
                    code, data, _ = self.drive("claude", frame, initial_screen=frame)
                    self.assertEqual((code, data["status"], data["reason"], self.inputs),
                                     (3, "blocked", "trust_folder", []))

    def test_partly_drawn_project_trust_before_dispatch(self):
        frame = "Quick safety check: Is this a project you created or one you trust?"
        code, data, _ = self.drive("claude", frame, initial_screen=frame)
        self.assertEqual((code, data["status"], self.inputs), (3, "blocked", []))

    def test_incomplete_trust_screens_before_dispatch(self):
        title = "Quick safety check: Is this a project you created or one you trust?"
        first = "❯ No, exit"
        frames = {
            "wrapped_title": title.replace("one you", "one\nyou"),
            "first_option": f"{title}\n{first}",
            "folder_first_option": TRUST.split(first, 1)[0] + first,
        }
        for stage, frame in frames.items():
            with self.subTest(stage=stage):
                code, data, _ = self.drive("claude", frame, initial_screen=frame)
                self.assertEqual((code, data["status"], self.inputs), (3, "blocked", []))

    def test_every_drawing_stage_of_trust_screens_before_dispatch(self):
        home = (TRUST.replace("Trust this folder?", "Trust this repository and your home folder?")
                .replace("I trust this folder", "I trust this repository and my home folder"))
        wrapped = "Quick safety check: Is this a project you created or one you\ntrust?\n❯ No, exit\n  Yes, I trust this folder"
        screens = {"folder": (TRUST, "Trust this"), "home": (home, "Trust this"), "wrapped_project": (wrapped, "trust?"),
                   "add_directory": (DIALOG, "Adding a new"), "narrow_add_directory": (NARROW_DIALOG, "directory:")}
        for name, (frame, title) in screens.items():
            lines = frame.rstrip().splitlines()
            start = next(i for i, line in enumerate(lines) if line.strip().startswith(title))
            for end in range(start + 1, len(lines)):
                last = lines[end - 1].strip()
                if last and (name, last) != ("folder", "❯ No, exit"):
                    with self.subTest(screen=name, last=last[:40]):
                        partial = "\n".join(lines[:end])
                        code, data, _ = self.drive("claude", partial, initial_screen=partial)
                        self.assertEqual((code, data["status"], self.inputs), (3, "blocked", []))

    def test_changing_unknown_before_dispatch_waits_for_stable_screen(self):
        screens = iter(["Loading A", "Loading B", "Loading C"])
        seen = []

        def read():
            seen.append(next(screens, "Loading C"))
            self.assertLess(len(seen), 12)
            return seen[-1]

        code, data, _ = self.drive("claude", initial_screen=read)
        self.assertEqual(self.inputs, [])
        self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", "unknown"))
        self.assertEqual(data["screen"], "Loading C")
        self.assertGreaterEqual(len(seen), 4)

    def test_changing_screen_before_dispatch_is_reread_after_a_pause(self):
        screens = iter(["Loading A", "Loading B", "Loading C"])
        paused = []

        def read():
            paused.append(sum(s for _, s in self.pauses))
            self.assertLess(len(paused), 12)
            return next(screens, "Loading C")

        code, data, _ = self.drive("claude", initial_screen=read)
        self.assertEqual((code, data["status"], self.inputs), (3, "blocked", []))
        self.assertGreater(paused[1], paused[0])
        self.assertGreater(paused[2], paused[1])

    def test_changing_screen_before_dispatch_reports_the_prompt_once_drawn(self):
        for frame, reason in ((LOGIN["claude"], "login_required"), (TRUST, "trust_folder")):
            with self.subTest(reason=reason):
                screens = iter(["Loading A", "Loading B"])
                code, data, _ = self.drive("claude", initial_screen=lambda: next(screens, frame))
                self.assertEqual((code, data["status"], data["reason"], self.inputs), (3, "blocked", reason, []))

    def test_changing_screen_before_dispatch_submits_once_the_composer_is_drawn(self):
        screens = iter(["Loading A", "Loading B"])
        code, data, _ = self.drive("claude", finish=True, initial_screen=lambda: next(screens, COMPOSER["claude"]))
        self.assertEqual((code, data["status"], self.inputs), (0, "ok", ["prompt"]), data)
        self.assertEqual(data["result"], {"value": 42})

    def test_blank_screen_before_dispatch_gets_no_input(self):
        for kind in LOGIN:
            with self.subTest(kind=kind):
                code, data, _ = self.drive(kind, initial_screen="")
                self.assertEqual(self.inputs, [])
                self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", "unknown"))

    def test_blank_screen_before_dispatch_waits_for_the_composer(self):
        for kind, composer in (*COMPOSER.items(), ("agy", AGY_IDLE)):
            with self.subTest(kind=kind):
                before_input = []

                def read():
                    frame = composer if self.pauses else ""
                    if not self.inputs:
                        before_input.append(frame)
                        self.assertLess(len(before_input), 12)
                    return frame

                code, data, _ = self.drive(kind, finish=True, initial_screen=read)
                self.assertEqual((code, data["status"], self.inputs), (0, "ok", ["prompt"]), data)
                self.assertEqual(before_input[-1], composer)

    def test_codex_and_agy_prompts_before_dispatch(self):
        codex = """  Folder access
  /w/demo
  Trust this folder? Codex can read, edit, and run files
  here, subject to your permission settings. Folder
  settings can run code automatically, even without a
  model request. Continue only if you trust these files.
  Your trust decision will be saved.
› 1. Trust and continue
  2. Back to Agent Command Center
  enter continue · esc back · ^c quit"""
        agy = """Accessing workspace:

/w/demo

Do you trust the contents of this project?

Antigravity CLI requires permission to read, edit, and execute files here.

> Yes, I trust this folder
  No, exit

  ↑/↓ Navigate · enter Confirm"""
        partial = {"codex": codex.split("› 1.", 1)[0].rstrip(), "agy": agy.split("Antigravity", 1)[0].rstrip()}
        for kind, trust in (("codex", codex), ("agy", agy)):
            for stage, frame, reasons in (("login", LOGIN[kind], ("login_required",)),
                                          ("trust", trust, ("trust_folder",)),
                                          ("partial_trust", partial[kind], ("trust_folder", "unknown"))):
                with self.subTest(kind=kind, stage=stage):
                    code, data, _ = self.drive(kind, frame, initial_screen=frame)
                    self.assertEqual((code, data["status"], self.inputs), (3, "blocked", []))
                    self.assertIn(data["reason"], reasons)

    def test_codex_submits_only_after_the_unruled_composer_is_drawn(self):
        composer = ("› Ask Codex to do anything\n\n"
                    "  GPT-6.3-Astra low · Context 5% used · weekly 68% left · ~/proj\n"
                    "  ← for agents · ? for shortcuts")
        for name, drawing in (("ready", []), ("drawing", ["Loading A", "Loading B"])):
            with self.subTest(screen=name):
                screens = iter(drawing)
                before_input = []

                def read():
                    frame = next(screens, composer)
                    if not self.inputs:
                        before_input.append(frame)
                        self.assertLess(len(before_input), 12)
                    return frame

                code, data, _ = self.drive("codex", finish=True, initial_screen=read)
                self.assertEqual((code, data["status"], self.inputs), (0, "ok", ["prompt"]), data)
                self.assertIn(composer, before_input)

    def test_codex_idle_with_login_in_a_wrapped_status_line_dispatches_once(self):
        frame = ("› Ask Codex to do anything\n\n"
                 "  GPT-6.3 Astra low · Context 25% used · weekly 48% left · ~/proj/worktree/926/login-screen ·\n"
                 "  fix/926-login-screen · +946 -61\n"
                 "  ← for agents · ? for shortcuts")
        code, data, _ = self.drive("codex", finish=True, initial_screen=frame)
        self.assertEqual((code, data["status"], self.inputs), (0, "ok", ["prompt"]), data)
        self.assertEqual(data["result"], {"value": 42})

    def test_codex_working_above_unruled_composer_until_result(self):
        tip = "\n  └ Tip: Press ^o to copy the latest agent response as Markdown."
        for elapsed, used, left, extra, path in (
            ("16s", 5, 68, "", "~/proj"),
            ("14s", 6, 97, "", "~/proj"),
            ("1m 00s", 22, 83, tip, "~/proj/worktree/926/login-screen ·\n  fix/926-login-screen"),
        ):
            with self.subTest(elapsed=elapsed):
                frame = (f"• Working ({elapsed} • esc to interrupt){extra}\n\n\n"
                         "› Ask Codex to do anything\n\n"
                         f"  GPT-6.3-Astra low · Context {used}% used · weekly {left}% left · {path}\n"
                         "  ← for agents · ? for shortcuts")
                code, data, reads = self.drive("codex", frame, frame, finish=True)
                self.assertEqual((code, data["status"]), (0, "ok"), data)
                self.assertEqual(reads[:2], [frame, frame])
                self.assertEqual(data["result"], {"value": 42})

    def test_codex_unruled_composer_only_counts_the_live_working_line(self):
        working = "• Working (16s • esc to interrupt)"
        composer = ("\n\n\n› Ask Codex to do anything\n\n"
                    "  GPT-6.3-Astra low · Context 5% used · weekly 68% left · ~/proj\n"
                    "  ← for agents · ? for shortcuts")
        live = f"• 登入畫面如下：\n\n{indent(LOGIN['codex'], '  ')}\n\n{working}{composer}"
        quoted = f"• 工作中的畫面如下：\n\n  {working}\n\n  以上是說明文字。{composer}"
        for name, frame, finish, expected in (("live", live, True, (0, "ok", None)),
                                              ("quoted", quoted, False, (3, "blocked", "unknown"))):
            with self.subTest(screen=name):
                code, data, reads = self.drive("codex", frame, frame, finish=finish)
                self.assertEqual((code, data["status"], data.get("reason")), expected)
                self.assertEqual(reads[:2], [frame, frame])

    def test_working_until_result(self):
        for field in ("login", "name"):
            with self.subTest(field=field):
                frame = f'115 - if c.get("{field}") == user\n• Working (1m 34s • esc to interrupt)'
                code, data, _ = self.drive("codex", frame, frame, finish=True)
                self.assertEqual((code, data["status"]), (0, "ok"), data)
                self.assertEqual(data["result"], {"value": 42})

    def test_resumed_drive_waits_while_working(self):
        frame = '115 - if c.get("login") == user\n• Working (1m 34s • esc to interrupt)'
        code, data, _ = self.drive("codex", frame, frame, finish=True, resume=True)
        self.assertEqual((code, data["status"]), (0, "ok"), data)

    def test_working_below_a_quoted_prompt_until_result(self):
        activity = {"claude": "✽ Misting… (8m 4s · ↓ 14.7k tokens · thought for 2s)\n\n",
                    "codex": "• Working (1m 34s • esc to interrupt)\n\n"}
        for kind, quoted, reason in PROMPTS:
            if kind in COMPOSER:
                with self.subTest(kind=kind, reason=reason):
                    frame = conversation(kind, quoted, activity[kind]).replace(
                        "auto mode on", "auto mode on (shift+tab to cycle) · esc to interrupt · ← 1 agent")
                    code, data, _ = self.drive(kind, frame, frame, finish=True)
                    self.assertEqual((code, data["status"]), (0, "ok"), data)

    def test_prompt_and_quotation(self):
        for kind, frame, reason in PROMPTS:
            with self.subTest(kind=kind, reason=reason):
                code, data, reads = self.drive(kind, frame)
                self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", reason))
                if reason == "login_required":
                    self.assertEqual(reads, [frame])
                quote = f"文件中的畫面範例：\n```text\n{frame}\n```\n以上是說明文字。"
                code, data, _ = self.drive(kind, quote)
                expected = "approval_prompt" if (kind, reason) == ("claude", "outside_cwd") else "unknown"
                self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", expected))

    def test_login_screens_wrapped_in_a_narrow_pane(self):
        wrapped = {"claude": [("Team, or Enterprise", "Team,\n      or Enterprise"),
                              ("Microsoft Foundry, Google", "Microsoft Foundry,\n      Google")],
                   "codex": [("Enterprise plans", "Enterprise\nplans")],
                   "agy": [("not signed in.", "not\n signed in.")]}
        for kind, breaks in wrapped.items():
            frame = LOGIN[kind]
            for wide, narrow in breaks:
                self.assertIn(wide, frame)
                frame = frame.replace(wide, narrow)
            quote = f"文件中的畫面範例：\n```text\n{frame}\n```\n以上是說明文字。"
            for screen, reason in ((frame, "login_required"), (quote, "unknown")):
                with self.subTest(kind=kind, reason=reason):
                    code, data, reads = self.drive(kind, screen)
                    self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", reason))
                    if reason == "login_required":
                        self.assertEqual(reads, [frame])

    def test_claude_login_wraps_at_other_words_as_the_pane_widens(self):
        frames = {64: """ Select login method:

 ❯ 1. Claude account with subscription · Individual, Team, or
      Enterprise
   2. Anthropic Console account · API usage billing
   3. 3rd-party platform · Bedrock, Microsoft Foundry, Google
      Vertex AI""",
                  70: """ Select login method:

 ❯ 1. Claude account with subscription · Individual, Team, or
      Enterprise
   2. Anthropic Console account · API usage billing
   3. 3rd-party platform · Bedrock, Microsoft Foundry, Google Vertex
      AI"""}
        for columns, frame in frames.items():
            quote = f"文件中的畫面範例：\n```text\n{frame}\n```\n以上是說明文字。"
            for screen, reason in ((frame, "login_required"), (quote, "unknown")):
                with self.subTest(columns=columns, reason=reason):
                    code, data, reads = self.drive("claude", screen)
                    self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", reason))
                    if reason == "login_required":
                        self.assertEqual(reads, [frame])

    def test_removal_confirmation_is_not_login(self):
        frame = ("Bash command\n\n"
                 "  rm -r <workdir>/login-home <workdir>/login-trust\n\n"
                 "  rm_guard.py 要求確認刪除暫存資料夾\n\n"
                 "  Do you want to proceed?\n"
                 "  ❯ 1. Yes\n"
                 "    2. No")
        code, data, _ = self.drive("claude", frame)
        self.assertEqual((code, data["status"]), (3, "blocked"))
        self.assertNotEqual(data["reason"], "login_required")

    def test_trust_screen_for_repository_and_home(self):
        frame = (TRUST.replace("Trust this folder?", "Trust this repository and your home folder?")
                 .replace(" /w/demo\n", " /w\n Opened from /w/demo\n")
                 .replace("I trust this folder", "I trust this repository and my home folder"))
        code, data, _ = self.drive("claude", frame)
        self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", "trust_folder"))

    def test_codex_and_agy_trust_screens(self):
        codex = """  Folder access
  /w/demo

  Trust this folder? Codex can read, edit, and run files here, subject to your permission settings. Folder
  settings can run code automatically, even without a model request. Continue only if you trust these files.
  Your trust decision will be saved.

› 1. Trust and continue
  2. Back to Agent Command Center

  enter continue · esc back · ^c quit"""
        narrow = """  Folder access
  /w/demo
  Trust this folder? Codex can read, edit, and run files
  here, subject to your permission settings. Folder
  settings can run code automatically, even without a
  model request. Continue only if you trust these files.
  Your trust decision will be saved.
› 1. Trust and continue
  2. Back to Agent Command Center
  enter continue · esc back · ^c quit"""
        agy = f"""Accessing workspace:

/w/demo

Do you trust the contents of this project?

Antigravity CLI requires permission to read, edit, and execute files here.

> Yes, I trust this folder
  No, exit

  ↑/↓ Navigate · enter Confirm
{"auto · Gemini 3.1 Pro":>110}"""
        for layout, kind, frame in (("wide", "codex", codex), ("narrow", "codex", narrow), ("wide", "agy", agy)):
            quote = f"文件中的畫面範例：\n```text\n{frame}\n```\n以上是說明文字。"
            for screen, reason in ((frame, "trust_folder"), (quote, "unknown")):
                with self.subTest(kind=kind, layout=layout, reason=reason):
                    code, data, _ = self.drive(kind, screen)
                    self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", reason))

    def test_quotation_above_the_composer(self):
        for kind, frame, reason in PROMPTS:
            if kind in COMPOSER:
                with self.subTest(kind=kind, reason=reason):
                    code, data, _ = self.drive(kind, conversation(kind, frame))
                    self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", "unknown"))

    def test_changing_screen_is_reread_after_a_pause_until_result(self):
        frames = ["畫面更新 1", "畫面更新 2", "• Working (2s • esc to interrupt)"]
        code, data, reads = self.drive("codex", *frames, finish=True)
        self.assertEqual((code, data["status"]), (0, "ok"), data)
        self.assertEqual(reads[:3], frames)
        for count in (1, 2):
            self.assertGreater(sum(s for n, s in self.pauses if n == count), 0)

    def test_prompt_completing_below_quoted_activity(self):
        quote = "● 工作中的畫面如下：\n\n  • Working (1m 34s • esc to interrupt)\n\n以上是說明文字。\n\n"
        approval = ("  Would you like to run the following command?\n\n  $ git add a.py\n\n"
                    "› 1. Yes, proceed (y)\n  2. No, and tell Codex what to do differently (esc)")
        titles = ("Select login", "Choose how", "Select login", "Trust this", "Allow this", "Would you like")
        for (kind, frame, reason), title in zip([*PROMPTS, ("codex", approval, "approval_prompt")], titles, strict=True):
            with self.subTest(kind=kind, reason=reason):
                partial = frame[:frame.index(title) + len(title)]
                frames = [quote + partial, quote + frame]
                code, data, reads = self.drive(kind, *frames)
                self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", reason))
                self.assertEqual(reads[:2], frames)

    def test_reread_until_stable_or_complete(self):
        partial = "  Would you like to run the"
        complete = (partial + " following command?\n\n  $ python3 -m unittest\n\n› 1. Yes, proceed (y)\n"
                    "  2. Yes, and don't ask again for commands that start with `python3` (p)\n"
                    "  3. No, and tell Codex what to do differently (esc)")
        for final, reason in ((partial, "unknown"), (complete, "approval_prompt")):
            with self.subTest(reason=reason):
                frames = ["  Would you like", partial, final]
                code, data, reads = self.drive("codex", *frames)
                self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", reason))
                self.assertEqual(reads[:3], frames)
                self.assertEqual(data["screen"].rstrip(), final)
