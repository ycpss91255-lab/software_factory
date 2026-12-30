import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


CLI = Path(__file__).resolve().parents[1] / "use/merge_pretest.py"

GH = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
root = Path(__file__).parent
args = sys.argv[1:]
if args[:2] == ['auth', 'token']:
    print(args[args.index('--user') + 1] if '--user' in args else os.environ['GH_TOKEN'])
elif args[:2] == ['api', 'user']:
    login = os.environ['GH_TOKEN']
    print(login if '--jq' in args else json.dumps(dict(login=login)))
elif args[:2] == ['pr', 'view']:
    number = next(arg for arg in args if arg.isdigit())
    row = json.loads((root / number).read_text())
    row['baseRefOid'] = (root / 'base').read_text()
    if (root / 'changed').exists() and number == '2':
        row['headRefOid'] = (root / 'changed').read_text()
    print(json.dumps(row))
elif any('/branches/' in arg for arg in args):
    tip = (root / 'base').read_text()
    print(tip if '--jq' in args else json.dumps(dict(commit=dict(sha=tip))))
elif args[:2] == ['issue', 'view']:
    print(json.dumps(dict(body='', labels=[], comments=[])))
elif args[:2] == ['issue', 'comment']:
    source = args[args.index('--body-file') + 1]
    body = sys.stdin.read() if source == '-' else Path(source).read_text()
    with (root / '.box' / 'comments.jsonl').open('a') as log:
        print(json.dumps([int(args[2]), body]), file=log)
    print(f'https://github.com/demo/project/issues/{args[2]}#issuecomment-123')
elif any(arg.endswith('/comments') for arg in args):
    print('{}')
elif any('/statuses' in arg for arg in args):
    print('[[]]')
else:
    sys.exit(1)
"""

SUITE = """import json, os, time, unittest
from pathlib import Path
root = Path({root!r})

class Check(unittest.TestCase):
    def test_candidate(self):
        files = sorted(p.name for p in Path('.').glob('item*'))
        start = time.monotonic_ns()
        if (root / 'advance').exists() and files == ['item1']:
            os.replace(root / 'advance', root / 'base')
        if (root / 'change').exists() and 'item2' in files:
            (root / 'changed').write_text((root / 'base').read_text())
        time.sleep(0.6)
        event = [start, time.monotonic_ns(), files]
        (root / 'events' / str(os.getpid())).write_text(json.dumps(event))
        self.assertFalse(Path('item1').exists() and (root / 'fail').exists())

unittest.main()
"""

WAITER = """import socket, sys
sys.path.insert(0, sys.argv[1])
import final_queue
key, box, issue, pr, head = sys.argv[2:]
with socket.socket(socket.AF_UNIX) as lock:
    final_queue.acquire(lock, key, box, int(issue), int(pr), head)
    sys.stdin.read()
"""


class MergePretest(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.src, text=True).strip()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / 'src'
        self.src.mkdir()
        (self.root / 'events').mkdir()
        (self.root / '.box').mkdir()
        gh = self.root / 'gh'
        gh.write_text(GH)
        gh.chmod(0o755)
        self.config = self.root / 'config.toml'
        self.config.write_text(f"""[workspace]
ws_dir = "{self.root}"
default_branch = "agent"
[forge]
type = "github"
repo = "demo/project"
full_suite_command = "python3 -I check.py"
[forge.accounts]
admin = "admin"
lead = "lead"
final_reviewer = "final"
""")
        self.git('init', '-b', 'agent')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        (self.src / 'check.py').write_text(SUITE.format(root=str(self.root)))
        self.git('add', '.')
        self.git('commit', '-m', 'base')
        self.base = self.git('rev-parse', 'HEAD')
        (self.root / 'base').write_text(self.base)
        self.origin = self.root / 'origin.git'
        self.git('init', '--bare', '-b', 'agent', str(self.origin))
        self.git('remote', 'add', 'origin', str(self.origin))
        self.heads = {}

    def prepare(self, conflict=False, merged=False):
        for n in (1, 2, 3):
            branch = f'feature/{n}-$special'
            self.git('checkout', '-qb', branch, 'agent')
            item = 1 if conflict and n == 2 else n
            (self.src / f'item{item}').write_text(str(n))
            self.git('add', '.')
            self.git('commit', '-m', str(n))
            self.heads[n] = self.git('rev-parse', 'HEAD')
            row = dict(number=n, headRefOid=self.heads[n], headRefName=branch,
                       baseRefName='agent', baseRefOid=self.base,
                       state='MERGED' if merged and n == 2 else 'OPEN',
                       body=f'Closes #{n}', closingIssuesReferences=[dict(number=n)],
                       url=f'https://github.com/demo/project/pull/{n}')
            (self.root / str(n)).write_text(json.dumps(row))
        self.git('checkout', '-q', 'agent')
        self.git('push', '-q', '--all', 'origin')

    def snapshot(self):
        return (self.git('show-ref', '--heads'), self.git('ls-remote', 'origin'),
                self.git('worktree', 'list', '--porcelain'), self.git('status', '--porcelain'))

    def predict(self, queue='1,2,3'):
        before = self.snapshot()
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ['PATH'],
                   HOME=str(self.root), TMPDIR=str(self.root), GH_TOKEN='fixture')
        result = subprocess.run([sys.executable, '-I', str(CLI), '--config', str(self.config),
                                 '--queue', queue, '--max-parallel', '2'],
                                env=env, cwd=self.src, capture_output=True, text=True, timeout=45)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(result.stdout.strip(), f'缺少逐筆預測 JSON，exit={result.returncode}: {result.stderr}')
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertCountEqual([r['pr'] for r in rows], [1, 2, 3])
        self.events = [json.loads(p.read_text()) for p in (self.root / 'events').iterdir()]
        self.contents = [e[2] for e in sorted(self.events)]
        self.code = result.returncode
        return {r['pr']: r for r in rows}

    def test_ignore_expired_ticket(self):
        self.prepare()
        ticket = dict(key=os.urandom(32).hex(), number=1, pr=1, head=self.heads[1])
        state = self.root / '.box' / 'lead-1.state.json'
        state.write_text(json.dumps(dict(final_ticket=ticket)))
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ['PATH'],
                   HOME=str(self.root), TMPDIR=str(self.root), GH_TOKEN='fixture')
        result = subprocess.run([sys.executable, '-I', str(CLI), '--config', str(self.config),
                                 '--max-parallel', '2'], cwd=self.src, env=env,
                                capture_output=True, text=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '')
        self.assertEqual(list((self.root / 'events').iterdir()), [])

    def enqueue(self, key, box, issue, pr, head, **options):
        proc = subprocess.Popen([sys.executable, '-I', '-c', WAITER, str(CLI.parent), key, str(box),
                                 str(issue), str(pr), head], text=True, **options)
        self.addCleanup(proc.wait, 15)
        state = box / f'lead-{issue}.state.json'
        deadline = time.monotonic() + 10
        while not state.exists() or not {'final_ticket', 'active_final'} & json.loads(state.read_text()).keys():
            self.assertLess(time.monotonic(), deadline, '等待者沒有寫入狀態檔')
            time.sleep(0.05)
        return proc

    def test_waiting_order(self):
        self.prepare()
        repo = f'demo/{self.root.name}'
        self.config.write_text(self.config.read_text().replace('demo/project', repo))
        key = hashlib.sha256(f'{repo.lower()}:agent'.encode()).hexdigest()
        box = self.root / '.box'
        other = self.root / 'other'
        other.mkdir()
        owner = self.enqueue(key, other, 90, 9, self.base, stdin=subprocess.PIPE)
        try:
            gone = self.enqueue(key, box, 20, 2, self.heads[2], stdin=subprocess.DEVNULL)
            gone.kill()
            gone.wait(15)
            for issue, pr in [(30, 3), (10, 1)]:
                self.enqueue(key, box, issue, pr, self.heads[pr], stdin=subprocess.DEVNULL)
            env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ['PATH'],
                       HOME=str(self.root), TMPDIR=str(self.root), GH_TOKEN='fixture')
            result = subprocess.run([sys.executable, '-I', str(CLI), '--config', str(self.config),
                                     '--max-parallel', '2'], cwd=self.src, env=env,
                                    capture_output=True, text=True, timeout=45)
        finally:
            owner.stdin.close()
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertCountEqual([(r['pr'], r['status']) for r in rows], [(1, 'passed'), (3, 'passed')])
        contents = [json.loads(p.read_text())[2] for p in (self.root / 'events').iterdir()]
        self.assertCountEqual(contents, [['item3'], ['item1', 'item3']])

    def test_parallel_prefixes(self):
        self.prepare()
        rows = self.predict('3,1,2')
        self.assertEqual(self.code, 0)
        for n, row in rows.items():
            self.assertEqual(row['status'], 'passed')
            self.assertEqual(row['head'], self.heads[n])
            self.assertEqual(row['base'], self.base)
            self.assertTrue(row['tree'])
        self.assertEqual(len({r['tree'] for r in rows.values()}), 3)
        self.assertCountEqual(self.contents, [['item3'], ['item1', 'item3'],
                                              ['item1', 'item2', 'item3']])
        peak = max(sum(a <= start < b for a, b, _ in self.events)
                   for start, _, _ in self.events)
        self.assertEqual(peak, 2)

    def test_exclude_failure(self):
        self.prepare()
        (self.root / 'fail').touch()
        rows = self.predict()
        self.assertEqual(rows[1]['status'], 'failed')
        self.assertIn('test_candidate', ' '.join(rows[1]['failed_tests']))
        for n, expected in [(2, ['item2']), (3, ['item2', 'item3'])]:
            self.assertEqual(rows[n]['status'], 'passed')
            self.assertIn(expected, self.contents)
        self.assertIn(['item1'], self.contents)

    def test_skip_conflict(self):
        self.prepare(conflict=True)
        rows = self.predict()
        self.assertEqual([rows[n]['status'] for n in (1, 2, 3)], ['passed', 'conflict', 'passed'])
        self.assertCountEqual(self.contents, [['item1'], ['item1', 'item3']])

    def test_notify_lead(self):
        for status, pr in [('failed', 1), ('conflict', 2)]:
            with self.subTest(status=status):
                self.setUp()
                self.prepare(conflict=status == 'conflict')
                issue = 100 + pr
                path = self.root / str(pr)
                info = json.loads(path.read_text())
                info.update(body=f'Closes #{issue}', closingIssuesReferences=[dict(number=issue)])
                path.write_text(json.dumps(info))
                if status == 'failed':
                    (self.root / 'fail').touch()
                log = self.root / '.box' / 'comments.jsonl'
                log.touch()
                rows = self.predict()
                self.assertEqual(rows[pr]['status'], status)
                comments = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertEqual([n for n, body in comments], [issue])
                self.assertRegex(comments[0][1], rf'PR\s*#?{pr}\b')
                self.assertIn(status, comments[0][1])

    def test_duplicate(self):
        self.prepare()
        rows = self.predict('1,2,1,3')
        self.assertEqual(self.code, 0)
        self.assertTrue(all(row['status'] == 'passed' for row in rows.values()))
        self.assertCountEqual(self.contents, [['item1'], ['item1', 'item2'],
                                              ['item1', 'item2', 'item3']])

    def test_invalidate_base(self):
        self.prepare()
        (self.root / 'advance').write_text(self.heads[3])
        rows = self.predict()
        self.assertEqual((self.root / 'base').read_text(), self.heads[3])
        for row in rows.values():
            self.assertEqual(row['status'], 'skipped')

    def test_invalidate_head(self):
        self.prepare()
        (self.root / 'change').touch()
        rows = self.predict()
        self.assertTrue((self.root / 'changed').exists())
        self.assertEqual(rows[1]['status'], 'passed')
        for n in (2, 3):
            self.assertEqual(rows[n]['status'], 'skipped')

    def test_tree_matches_content(self):
        self.prepare()
        rows = self.predict()
        for n in (1, 2, 3):
            (self.src / f'item{n}').write_text(str(n))
            self.git('add', '.')
            self.assertEqual(rows[n]['tree'], self.git('write-tree'))

    def test_no_leftover_copies(self):
        for name, first in (('passed', 'passed'), ('failed', 'failed'), ('conflict', 'passed')):
            with self.subTest(name):
                self.setUp()
                self.prepare(conflict=name == 'conflict')
                if name == 'failed':
                    (self.root / 'fail').touch()
                before = sorted(p.name for p in self.root.iterdir())
                rows = self.predict()
                self.assertEqual(rows[1]['status'], first)
                self.assertEqual(sorted(p.name for p in self.root.iterdir()), before)
                self.assertEqual(list(self.root.rglob('check.py')), [self.src / 'check.py'])

    def test_merged(self):
        self.prepare(merged=True)
        rows = self.predict()
        self.assertEqual([rows[n]['status'] for n in (1, 2, 3)], ['passed', 'skipped', 'passed'])
        self.assertCountEqual(self.contents, [['item1'], ['item1', 'item3']])
