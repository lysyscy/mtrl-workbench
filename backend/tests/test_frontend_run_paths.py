"""Build/publication path contracts under .scratch/run-<id>/; no service or database."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ops import frontend_release as release
from tools.audit import workspace_paths as paths
from tools.dev import frontend_preview_runtime as runtime
from tools.dev import frontend_preview_server as server


class RunPathTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='frontend-run-paths-', dir=os.environ.get('MTRL_TEST_WORK'))
        self.addCleanup(self.temporary.cleanup)
        base = Path(self.temporary.name).resolve()
        self.repo = base / 'repo'
        self.repo.mkdir()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.addCleanup(lambda: paths.close_runs(success=False))
        for name in ('MTRL_RUN_ID', 'MTRL_OUTPUT_DIR', 'MTRL_LIFECYCLE_OUTPUT', 'MTRL_EFFORT'):
            self.stack.enter_context(patch.dict(os.environ))
            os.environ.pop(name, None)
        for module in (paths, runtime, server, release):
            self.stack.enter_context(patch.object(module, 'ROOT', self.repo))

    def make_run(self, name='run-test', root=None):
        run = (root or self.repo) / '.scratch' / name
        run.mkdir(parents=True, exist_ok=True)
        return run

    def version(self, run):
        build = run / 'work' / 'build'
        build.mkdir(parents=True)
        (build / 'index.html').write_text('verified entry', encoding='utf-8')
        return {'build_path': str(build), 'files': {'index.html': hashlib.sha256(b'verified entry').hexdigest()}}

    def test_scratch_run_and_build_are_accepted(self):
        run = self.make_run()
        self.assertEqual(server.owned_run(run), run)
        version = self.version(run)
        self.assertEqual(runtime.verify_build(version, check_sources=False), Path(version['build_path']))
        (Path(version['build_path']) / 'index.html').write_text('tampered', encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError, '散列'):
            runtime.verify_build(version, check_sources=False)

    def test_input_may_use_windows_short_and_long_names(self):
        raw_repo = Path(self.temporary.name) / 'repo'
        run = raw_repo / '.scratch/run-short'
        run.mkdir(parents=True)
        self.assertTrue(server.owned_run(run).samefile(run))

    def test_legacy_and_outside_and_non_run_paths_are_rejected(self):
        other = self.repo.parent / 'other-project'
        other_run = self.make_run(root=other)
        for bad in (
            self.repo / '.artifacts/active/release/old-run',
            self.repo / '.artifacts/runs/old-run',
            self.repo / '.scratch/notes',
            self.repo / '.scratch/run-a/nested',
            other_run,
            self.repo.parent / 'arbitrary',
        ):
            with self.subTest(run=str(bad)), self.assertRaises((RuntimeError, ValueError)):
                server.owned_run(bad)

    def test_parent_escape_and_file_run_are_rejected(self):
        with self.assertRaises((RuntimeError, ValueError)):
            server.owned_run(self.repo / '.scratch/../../outside')
        not_dir = self.repo / '.scratch/run-file'
        not_dir.parent.mkdir(parents=True, exist_ok=True)
        not_dir.write_text('not a directory', encoding='utf-8')
        with self.assertRaises((RuntimeError, ValueError)):
            server.owned_run(not_dir)

    def test_link_is_rejected_before_resolving_to_valid_scratch_run(self):
        run = self.make_run('run-real')
        alias = self.repo / '.scratch/run-linked'
        if os.name == 'nt':
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(alias), str(run)], check=True, capture_output=True)
            self.addCleanup(alias.rmdir)
        else:
            alias.symlink_to(run, target_is_directory=True)
            self.addCleanup(alias.unlink)
        with self.assertRaises((RuntimeError, ValueError)):
            server.owned_run(alias)

    def preflight(self, explicit):
        frontend = self.repo / 'apps/frontend'
        (frontend / 'src').mkdir(parents=True)
        (frontend / 'package.json').write_text(json.dumps({'packageManager': 'pnpm@12.15.0'}), encoding='utf-8')
        (frontend / 'index.html').write_text('source entry', encoding='utf-8')
        (frontend / 'src/main.ts').write_text('export {};', encoding='utf-8')
        for command in (['init', '-q'], ['add', '--', 'apps/frontend'],
                        ['-c', 'user.name=Isolated test', '-c', 'user.email=test@example.invalid', 'commit', '-q', '-m', 'fixture']):
            subprocess.run(['git', *command], cwd=self.repo, check=True, capture_output=True)
        real_run = subprocess.run
        builds = []

        def external(command, **kwargs):
            if command[0] == 'git':
                return real_run(command, **kwargs)
            if command[-1] == '--version':
                return subprocess.CompletedProcess(command, 0, '12.15.0\n', '')
            if '--outDir' in command:
                build = Path(command[command.index('--outDir') + 1])
                (build / 'assets').mkdir(parents=True)
                (build / 'index.html').write_text('<script src="/app/assets/app.js"></script>', encoding='utf-8')
                (build / 'assets/app.js').write_text('verified bundle', encoding='utf-8')
                builds.append(build)
            return subprocess.CompletedProcess(command, 0)

        class ReadOnlyHost:
            def __init__(self, *args):
                pass

            def validate(self):
                pass

        argv = ['frontend_release.py', 'publish', '--check-only']
        if explicit:
            argv += ['--run', str(self.make_run('run-explicit'))]
        with patch.object(release, 'output_dir', side_effect=lambda kind: paths.output_dir(kind, root=self.repo)), \
             patch.object(release, 'WindowsService', ReadOnlyHost), \
             patch.object(server, 'subprocess', SimpleNamespace(run=external)), \
             patch.object(server.shutil, 'which', return_value='corepack'), \
             patch.object(sys, 'argv', argv):
            self.assertEqual(release.main(), 0)
        self.assertEqual(len(builds), 1)
        run = builds[0].parent.parent
        self.assertEqual(run.parent, self.repo / '.scratch')
        self.assertTrue(run.name.startswith('run-'))
        self.assertEqual(json.loads((run / 'reports/preflight.json').read_text(encoding='utf-8'))['status'], 'checked')
        return run

    def test_default_publication_preflight_uses_scratch_and_releases_work(self):
        run = self.preflight(explicit=False)
        self.assertFalse((run / 'work').exists())

    def test_explicit_scratch_run_survives_publication_handoff(self):
        run = self.preflight(explicit=True)
        self.assertEqual(run.name, 'run-explicit')
        self.assertTrue((run / 'work').is_dir())


if __name__ == '__main__':
    unittest.main()
