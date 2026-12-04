"""Sandbox agent image (#281): versions.toml pin check, Dockerfile structure check, image status, build, docker build guard, preflight check.
Seams: versions.toml parsing and pin check; wrapper Dockerfile structure check; image status/build with a fake docker (labels, consent, not-applicable).
Not catchable here: the network and duration of a real build; what the upstream CLI releases contain."""
import _paths  # noqa: F401
import os

import shutil
import tempfile
import unittest
from unittest import mock

import dockerenv
import sandbox
import sandbox_image as si
from fake_docker import FakeDocker
from image_helpers import Fetcher, fake_versions, read, real_dockerfile
from sandbox_helpers import SandboxCase

CONF = {"enabled": True, "base_image": "proj:devel", "extra_packages": ()}


class VersionsTest(unittest.TestCase):
    def good(self):
        return {n: {"version": "1.2.3", "url": f"https://h.example/{n}/1.2.3/x.tgz", "sha512": "a" * 128, "member": "bin/x"} for n in si.CLIS}

    def write(self, d):
        lines = []
        for n, e in d.items():
            lines.append(f"[{n}]")
            lines += [f'{k} = "{v}"' for k, v in e.items()]
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        p = os.path.join(tmp, "versions.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return p

    def test_shipped_versions_pin_all_three_clis(self):
        v = si.load_versions()
        self.assertEqual(sorted(v), sorted(si.CLIS))
        for n, e in v.items():
            self.assertRegex(e["version"], r"^\d+\.\d+\.\d+$")
            self.assertIn(e["version"], e["url"])
            self.assertTrue(e["url"].startswith("https://"))
            self.assertRegex(e["sha512"], r"^[0-9a-f]{128}$")

    def test_a_good_file_loads(self):
        self.assertEqual(si.load_versions(self.write(self.good()))["claude"]["version"], "1.2.3")

    def test_unpinned_or_missing_entries_are_refused(self):
        cases = {}
        for label, edit in (("latest", lambda d: d["claude"].update(version="latest")), ("range", lambda d: d["codex"].update(version="^1.2.3")),
                            ("two-part", lambda d: d["agy"].update(version="1.2")), ("short hash", lambda d: d["agy"].update(sha512="abc")),
                            ("http url", lambda d: d["claude"].update(url="http://h.example/1.2.3/x.tgz")),
                            ("url without version", lambda d: d["claude"].update(url="https://h.example/latest/x.tgz")),
                            ("no member", lambda d: d["codex"].pop("member")), ("unknown key", lambda d: d["codex"].update(extra="x")),
                            ("missing cli", lambda d: d.pop("agy")), ("extra cli", lambda d: d.update(other=dict(d["codex"]))),
                            ("absolute member", lambda d: d["codex"].update(member="/etc/passwd")),
                            ("dotdot member", lambda d: d["codex"].update(member="../x"))):
            d = self.good()
            edit(d)
            cases[label] = d
        for label, d in cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                si.load_versions(self.write(d))


class DockerfileTest(unittest.TestCase):
    OK = "ARG BASE_IMAGE\nFROM ${BASE_IMAGE}\nCOPY claude codex agy /usr/local/bin/\n"

    def test_shipped_dockerfile_is_clean(self):
        self.assertEqual(si.dockerfile_problems(real_dockerfile()), [])
        self.assertEqual(si.dockerfile_problems(self.OK), [])

    def test_unsafe_dockerfiles_are_refused(self):
        bad = {
            "base is not the base_image argument": "FROM ubuntu:24.04\nCOPY claude /usr/local/bin/\n",
            "base is a devel stage name": "ARG BASE_IMAGE\nFROM ${BASE_IMAGE} AS devel\n",
            "two FROM": self.OK + "FROM ${BASE_IMAGE}\n",
            "installs docker": self.OK + "RUN apt-get install -y docker.io\n",
            "installs ssh": self.OK + "RUN apk add openssh-client\n",
            "copies a credential path": self.OK + "COPY .ssh /root/.ssh\n",
            "copies a login file": self.OK + "COPY .credentials.json /root/\n",
            "ADD from a url": self.OK + "ADD https://h.example/x /x\n",
            "token env": self.OK + "ENV GH_TOKEN=abc\n",
            "extra build arg": "ARG BASE_IMAGE\nARG API_TOKEN\nFROM ${BASE_IMAGE}\n",
            "issue label": self.OK + "LABEL herdr-tracks.issue=5\n",
            "empty": "",
        }
        for label, text in bad.items():
            with self.subTest(label):
                self.assertTrue(si.dockerfile_problems(text), label)


class TagAndLabelTest(unittest.TestCase):
    def test_tag_is_stable_per_base_and_differs_between_bases(self):
        self.assertEqual(si.image_tag("proj:devel"), si.image_tag("proj:devel"))
        self.assertNotEqual(si.image_tag("proj:devel"), si.image_tag("other:devel"))
        self.assertTrue(si.image_tag("proj:devel").startswith(si.TAG_REPO + ":"))

    def test_expected_labels_are_shared_and_never_issue(self):
        labels = si.expected_labels("proj:devel", fake_versions(), real_dockerfile())
        self.assertEqual(labels[si.LABEL_SHARED], "1")
        self.assertEqual(labels[si.LABEL_BASE], "proj:devel")
        self.assertNotIn(si.LABEL_ISSUE, labels)
        for n in si.CLIS:
            self.assertIn(si.LABEL_CLI + n, labels)

    def test_labels_change_when_a_version_or_the_dockerfile_changes(self):
        base = si.expected_labels("proj:devel", fake_versions(), real_dockerfile())
        v = fake_versions()
        v["claude"]["version"] = "9.9.9"
        self.assertNotEqual(base, si.expected_labels("proj:devel", v, real_dockerfile()))
        self.assertNotEqual(base[si.LABEL_RECIPE], si.expected_labels("proj:devel", fake_versions(), real_dockerfile() + "\n# x\n")[si.LABEL_RECIPE])


class StatusTest(SandboxCase):
    def status(self, fake, conf=None):
        return si.status(self.ws, CONF if conf is None else conf, run=fake, env={})

    def test_present_with_matching_labels_is_ok_and_repeatable(self):
        fake = FakeDocker()
        self.assertEqual(self.status(fake).state, "ok")
        self.assertEqual(self.status(fake).state, "ok")
        self.assertEqual(fake.builds(), [])

    def test_absent_is_missing(self):
        self.assertEqual(self.status(FakeDocker(agent_image="absent")).state, "missing")

    def test_lagging_version_is_outdated(self):
        self.assertEqual(self.status(FakeDocker(agent_image="outdated")).state, "outdated")

    def test_other_base_image_is_outdated_not_ok(self):
        self.assertEqual(self.status(FakeDocker(base_image="other:devel")).state, "outdated")

    def test_issue_label_or_missing_shared_label_is_bad_labels(self):
        for mode in ("issue-label", "no-shared"):
            with self.subTest(mode):
                self.assertEqual(self.status(FakeDocker(agent_image=mode)).state, "bad-labels")

    def test_not_enabled_or_no_devel_dockerfile_is_not_applicable_and_calls_no_docker(self):
        fake = FakeDocker()
        self.assertEqual(self.status(fake, {"enabled": False, "base_image": "", "extra_packages": ()}).state, "not-applicable")
        os.remove(os.path.join(self.src, "Dockerfile"))
        st = self.status(fake)
        self.assertEqual(st.state, "not-applicable")
        self.assertIn("devel", st.detail)
        self.assertEqual(fake.calls, [])

    def test_unreachable_docker_raises(self):
        with self.assertRaises(dockerenv.DockerError):
            self.status(FakeDocker(missing_binary=True))


class BuildTest(SandboxCase):
    def build(self, fake, **kw):
        kw.setdefault("versions", fake_versions())
        kw.setdefault("fetch", Fetcher())
        kw.setdefault("interactive", True)
        kw.setdefault("consent", True)
        return si.build(self.ws, CONF, run=fake, env={}, **kw)

    def test_build_uses_a_fixed_context_with_only_the_three_binaries_and_the_dockerfile(self):
        fake = FakeDocker(agent_image="absent")
        self.build(fake)
        self.assertEqual(len(fake.builds()), 1)
        self.assertEqual(fake.build_context, sorted(["Dockerfile", *si.CLIS]))
        argv = fake.builds()[0]
        self.assertEqual(argv[-1], os.path.join(self.ws, ".box", "sandbox-image"))
        self.assertIn("--pull=false", argv)
        self.assertEqual(argv[argv.index("--network") + 1], "none")
        self.assertEqual(argv[argv.index("-t") + 1], si.image_tag("proj:devel"))
        self.assertEqual([a for i, a in enumerate(argv) if argv[i - 1] == "--build-arg"], ["BASE_IMAGE=proj:devel"])
        labels = [a for i, a in enumerate(argv) if argv[i - 1] == "--label"]
        self.assertIn("herdr-tracks.shared=1", labels)
        self.assertFalse([x for x in labels if x.startswith(si.LABEL_ISSUE)])

    def test_build_args_carry_no_token_or_login_file(self):
        fake = FakeDocker(agent_image="absent")
        with mock.patch.dict(os.environ, {"GH_TOKEN": "ghp_secret", "ANTHROPIC_API_KEY": "sk-secret"}):
            self.build(fake)
        flat = " ".join(fake.builds()[0])
        for s in ("ghp_secret", "sk-secret", "TOKEN", "credentials", "auth.json"):
            self.assertNotIn(s, flat)

    def test_after_a_build_the_image_is_ok(self):
        fake = FakeDocker(agent_image="absent")
        self.build(fake)
        self.assertEqual(si.status(self.ws, CONF, run=fake, env={}, versions=fake_versions()).state, "ok")

    def test_an_image_that_is_already_ok_is_not_rebuilt(self):
        fake = FakeDocker(agent_image="absent")
        self.build(fake)
        self.build(fake)
        self.assertEqual(len(fake.builds()), 1)

    def test_a_download_with_the_wrong_hash_is_refused_before_any_build(self):
        fake = FakeDocker(agent_image="absent")
        with self.assertRaises(si.ImageError):
            self.build(fake, versions=fake_versions(tamper="codex"))
        self.assertEqual(fake.builds(), [])

    def test_a_failed_build_is_reported(self):
        with self.assertRaises(si.ImageError):
            self.build(FakeDocker(agent_image="absent", build_rc=1))

    def test_refused_without_interactive_consent_and_nothing_is_fetched_or_built(self):
        for kw in ({"interactive": False}, {"consent": False}, {"consent": None}, {"consent": "yes"}, {"interactive": 1}):
            fake, fetch = FakeDocker(agent_image="absent"), Fetcher()
            with self.subTest(kw), self.assertRaises(si.BuildRefused):
                self.build(fake, fetch=fetch, **kw)
            self.assertEqual((fake.builds(), fetch.urls), ([], []))
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".box", "sandbox-image")))

    def test_refused_when_not_applicable(self):
        os.remove(os.path.join(self.src, "Dockerfile"))
        fake = FakeDocker(agent_image="absent")
        with self.assertRaises(si.BuildRefused):
            self.build(fake)
        self.assertEqual(fake.builds(), [])
        fake2 = FakeDocker(agent_image="absent")
        with self.assertRaises(si.BuildRefused):
            si.build(self.ws, {"enabled": False, "base_image": "", "extra_packages": ()}, run=fake2, env={}, versions=fake_versions(),
                     fetch=Fetcher(), interactive=True, consent=True)
        self.assertEqual(fake2.builds(), [])

    def test_wrong_label_configuration_is_refused_and_never_reaches_docker_build(self):
        for extra in ({si.LABEL_ISSUE: "5"}, {si.LABEL_ISSUE + ".x": "1"}, {si.LABEL_SHARED: "0"}, {"herdr-tracks.shared ": "1"}):
            fake = FakeDocker(agent_image="absent")
            with self.subTest(extra), self.assertRaises((si.ImageError, dockerenv.DockerError)):
                self.build(fake, extra_labels=extra)
            self.assertEqual(fake.builds(), [])

    def test_an_image_that_comes_out_with_an_issue_label_is_refused_and_not_deleted(self):
        for bad in ({si.LABEL_ISSUE: "5"}, {si.LABEL_SHARED: "0"}):
            fake = FakeDocker(agent_image="absent", inject_labels=bad)
            with self.subTest(bad), self.assertRaises(si.ImageError) as cm:
                self.build(fake)
            self.assertIn("label", str(cm.exception).lower())
            self.assertFalse([c for c in fake.calls if c[0] in ("rmi", "image") and c[:2] != ["image", "inspect"]])


class BuildGuardTest(unittest.TestCase):
    OK = ["build", "--label", "herdr-tracks.shared=1", "--build-arg", "BASE_IMAGE=proj:devel", "-t", "t:1", "/ctx"]

    def run_guard(self, argv):
        calls = []
        dockerenv.call(lambda a: (calls.append(a), (0, "", ""))[1], argv, {})
        return calls

    def test_a_correct_build_passes(self):
        self.assertEqual(len(self.run_guard(self.OK)), 1)
        self.assertEqual(len(self.run_guard(["image", *self.OK])), 1)
        self.assertEqual(len(self.run_guard(["build", "--label=herdr-tracks.shared=1", "/ctx"])), 1)

    def test_bad_builds_are_refused_before_the_runner(self):
        bad = {
            "no shared label": ["build", "-t", "t:1", "/ctx"],
            "shared is not 1": ["build", "--label", "herdr-tracks.shared=0", "/ctx"],
            "issue label": self.OK + ["--label", "herdr-tracks.issue=5"],
            "issue label inline": ["build", "--label=herdr-tracks.shared=1", "--label=herdr-tracks.issue=5", "/ctx"],
            "issue label short flag": ["build", "--label", "herdr-tracks.shared=1", "-l", "herdr-tracks.issue=5", "/ctx"],
            "token build arg": self.OK + ["--build-arg", "GH_TOKEN=x"],
            "key build arg": self.OK + ["--build-arg=API_KEY=x"],
            "secret": self.OK + ["--secret", "id=x,src=/etc/passwd"],
            "ssh": self.OK + ["--ssh", "default"],
            "global host flag": ["-H", "tcp://x", *self.OK],
        }
        for label, argv in bad.items():
            calls = []
            with self.subTest(label), self.assertRaises(dockerenv.DockerError):
                dockerenv.call(lambda a: (calls.append(a), (0, "", ""))[1], argv, {})
            self.assertEqual(calls, [], label)

    def test_default_run_gives_a_build_more_time_than_other_calls(self):
        seen = {}

        def fake_run(cmd, **kw):
            seen[cmd[1]] = kw["timeout"]
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(dockerenv.subprocess, "run", side_effect=fake_run):
            dockerenv.default_run(["info"])
            dockerenv.default_run(list(self.OK))
        self.assertGreater(seen["build"], seen["info"])


class PreflightImageTest(SandboxCase):
    def test_check_is_listed_and_passes_when_the_image_matches(self):
        self.assertIn("agent-image", sandbox.CHECK_NAMES)
        res = self.pf(FakeDocker())
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(res["checks"][-1]["name"], "agent-image")

    def test_missing_outdated_or_wrongly_labeled_image_stops_the_sandbox(self):
        for mode, word in (("absent", "missing"), ("outdated", "outdated"), ("issue-label", "label"), ("no-shared", "label")):
            with self.subTest(mode):
                res = self.pf(FakeDocker(agent_image=mode))
                self.assertFalse(res["ok"])
                bad = [c for c in res["checks"] if not c["ok"]]
                self.assertEqual([c["name"] for c in bad], ["agent-image"])
                self.assertIn(word, bad[0]["detail"].lower())
                self.assertIn("init", bad[0]["fix"])

    def test_not_enabled_still_calls_no_docker(self):
        fake = FakeDocker()
        res = self.pf(fake, cfg={"sandbox": {"enabled": False}})
        self.assertTrue(res["skipped"])
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
