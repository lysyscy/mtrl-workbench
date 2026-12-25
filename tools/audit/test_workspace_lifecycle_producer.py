"""Real producer API against disposable roots and linked worktrees; no database."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / 'backend' / 'pyproject.toml').is_file())


class ProducerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / 'project'
        self.root.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('MTRL_')}
        self.env['PYTHONPATH'] = str(ROOT)

    def run_code(self, code):
        prelude = f"from pathlib import Path; from tools.audit import workspace_paths as _w; _w.ROOT = Path({str(self.root)!r}); "
        result = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', prelude + code], cwd=ROOT,
                                env=self.env, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def runs(self):
        scratch = self.root / '.scratch'
        return sorted(scratch.glob('run-*')) if scratch.is_dir() else []

    def test_explicit_completion_keeps_report_and_releases_work(self):
        self.run_code("from tools.audit.workspace_paths import output, close_runs; "
                      "output('test.txt', kind='work', root=_w.ROOT).write_text('temporary'); "
                      "output('result.json', root=_w.ROOT).write_text('{}'); close_runs()")
        run, = self.runs()
        self.assertFalse((run / 'work').exists())
        self.assertEqual((run / 'reports/result.json').read_text(encoding='utf-8'), '{}')

    def test_exit_without_completion_and_failed_completion_preserve_work(self):
        self.run_code("from tools.audit.workspace_paths import output; "
                      "output('unclosed.txt', kind='work', root=_w.ROOT).write_text('unclosed')")
        self.run_code("from tools.audit.workspace_paths import output, finish_run; "
                      "output('failed.txt', kind='work', root=_w.ROOT).write_text('failed'); "
                      "assert finish_run(2) == 2")
        runs = self.runs()
        self.assertEqual(len(runs), 2)
        files = {p.name for run in runs for p in (run / 'work').glob('*.txt')}
        self.assertEqual(files, {'unclosed.txt', 'failed.txt'})

    def test_protect_run_keeps_work_on_success(self):
        self.run_code("from tools.audit.workspace_paths import output, protect_run, finish_run; "
                      "protect_run('schema unknown', 'verify schema exit'); "
                      "output('recovery.txt', kind='work', root=_w.ROOT).write_text('keep'); "
                      "assert finish_run(0) == 0")
        run, = self.runs()
        self.assertTrue((run / 'work/recovery.txt').is_file())

    def test_child_shares_parent_run_without_owning_closure(self):
        root_posix = self.root.as_posix()
        code = (
            "import subprocess, sys; "
            "from tools.audit.workspace_paths import output, close_runs; "
            "output('parent.txt', root=_w.ROOT).write_text('parent'); "
            "output('temp.txt', kind='work', root=_w.ROOT).write_text('temp'); "
            f"child_code = \"from pathlib import Path; from tools.audit import workspace_paths as w; w.ROOT = Path({root_posix!r}); "
            "w.output('child.txt', root=w.ROOT).write_text('child')\"; "
            "subprocess.run([sys.executable, '-B', '-c', child_code], check=True); "
            "assert (output('parent.txt', root=_w.ROOT).parent.parent / 'work/temp.txt').is_file(); "
            "close_runs()"
        )
        self.run_code(code)
        run, = self.runs()
        self.assertFalse((run / 'work').exists())
        self.assertEqual({p.name for p in (run / 'reports').glob('*.txt')}, {'parent.txt', 'child.txt'})

    def test_second_run_after_close_gets_new_identity(self):
        self.run_code("from tools.audit.workspace_paths import output, close_runs; "
                      "output('one.txt', root=_w.ROOT).write_text('one'); close_runs(); "
                      "output('two.txt', root=_w.ROOT).write_text('two'); close_runs()")
        self.assertEqual(len(self.runs()), 2)

    def test_cleanup_error_does_not_replace_success_exit(self):
        out = self.run_code(
            "from unittest.mock import patch; "
            "from tools.audit.workspace_paths import output, finish_run; "
            "output('occupied.txt', kind='work', root=_w.ROOT).write_text('occupied'); "
            "patcher = patch('tools.audit.workspace_paths.shutil.rmtree', side_effect=PermissionError('occupied')); "
            "patcher.start(); print(finish_run(0)); patcher.stop()"
        )
        self.assertEqual(out.strip(), '0')
        run, = self.runs()
        warning = json.loads((run / 'reports/cleanup.json').read_text(encoding='utf-8'))
        self.assertFalse(warning['ok'])
        self.assertEqual(warning['error'], 'PermissionError')
        self.assertTrue((run / 'work/occupied.txt').is_file())

    def test_linked_worktree_writes_into_primary_scratch(self):
        primary = Path(self.temp.name).resolve() / 'primary'
        linked = Path(self.temp.name).resolve() / 'linked'
        primary.mkdir()

        def git(*args):
            result = subprocess.run(['git', *args], cwd=primary, check=True,
                                    capture_output=True, text=True, encoding='utf-8')
            return result.stdout.strip()

        git('init', '--initial-branch=trunk')
        target = primary / 'tools/audit/workspace_paths.py'
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / 'tools/audit/workspace_paths.py', target)
        git('add', '--', 'tools/audit/workspace_paths.py')
        revision = git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                       'commit-tree', git('write-tree'), '-m', 'Producer fixture')
        git('update-ref', 'refs/heads/trunk', revision)
        git('worktree', 'add', '--detach', str(linked), revision)
        env = {**self.env, 'PYTHONPATH': str(linked)}
        code = """
import subprocess
import sys
from tools.audit.workspace_paths import close_runs, output, owned_run

report = output('parent.txt')
report.write_text('primary', encoding='utf-8')
assert owned_run(report.parent.parent, writing=True) == report.parent.parent
subprocess.run([sys.executable, '-B', '-c',
                "from tools.audit.workspace_paths import output; output('child.txt').write_text('child')"],
               check=True)
assert all(item['ok'] for item in close_runs())
"""
        result = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', code], cwd=linked, env=env,
                                capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        run, = (primary / '.scratch').glob('run-*')
        self.assertEqual({p.name for p in (run / 'reports').glob('*.txt')}, {'parent.txt', 'child.txt'})
        self.assertFalse((linked / '.scratch').exists())


if __name__ == '__main__':
    unittest.main()
