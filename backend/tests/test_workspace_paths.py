"""运行目录边界：统一落盘 .scratch/run-<id>/、相对cwd、越界与收尾。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.dev import workspace_paths as W


def test_run_outputs_close_and_release_work(tmp_path, monkeypatch):
    for key in ('MTRL_RUN_ID', 'MTRL_OUTPUT_DIR'):
        monkeypatch.delenv(key, raising=False)
    report = W.output('result.json', root=tmp_path)
    report.write_text('verified', encoding='utf-8')
    work = W.output('private.tmp', kind='work', root=tmp_path)
    work.write_text('temporary', encoding='utf-8')
    run = report.parent.parent
    assert run.parent == (tmp_path / '.scratch').resolve()
    assert run.name.startswith('run-')
    W.close_runs()
    assert (run / 'reports/result.json').read_text(encoding='utf-8') == 'verified'
    assert not (run / 'work').exists()
    assert not (tmp_path / '.artifacts').exists()


def test_output_rejects_path_traversal(tmp_path, monkeypatch):
    import pytest
    for key in ('MTRL_RUN_ID', 'MTRL_OUTPUT_DIR'):
        monkeypatch.delenv(key, raising=False)
    for name in ('../secret', 'D:/secret', 'a\\secret'):
        with pytest.raises(ValueError):
            W.output(name, root=tmp_path)
    for bad_id in ('../bad', 'BAD', 'run-'):
        monkeypatch.setenv('MTRL_RUN_ID', bad_id)
        with pytest.raises(ValueError):
            W.output('result.json', root=tmp_path)


def test_runtime_paths_are_absolute_and_separate(monkeypatch, tmp_path):
    from app.core.config import Settings
    from app.core import preview_store
    from app.mod02_i8 import cookie_store, source_cache, wh_cache
    monkeypatch.chdir(tmp_path)
    for name in ('LOGS_DIR', 'ARTIFACTS_DIR'):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None)
    root = Path(__file__).resolve().parents[2]
    assert settings.exports_path == root / 'exports'
    assert settings.logs_path == root / 'var/log'
    assert settings.artifacts_path == root / 'var/data'
    assert preview_store.PREVIEW_DIR == root / 'var/state/import_preview'
    assert cookie_store.CACHE_DIR == root / 'var/state/i8_cookie'
    assert source_cache.DIR == root / 'var/data/i8_source'
    assert wh_cache.CACHE_DIR == root / 'var/cache/i8_warehouse'


def test_linked_worktree_writes_into_primary_scratch(tmp_path):
    root = Path(__file__).resolve().parents[2]
    primary = tmp_path.resolve() / 'primary'
    linked = tmp_path.resolve() / 'linked'
    primary.mkdir()

    def git(*args):
        return subprocess.run(
            ['git', *args], cwd=primary, check=True,
            capture_output=True, text=True, encoding='utf-8',
        ).stdout.strip()

    git('init', '--initial-branch=trunk')
    target = primary / 'tools/dev/workspace_paths.py'
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / 'tools/dev/workspace_paths.py', target)
    git('add', '--', 'tools/dev/workspace_paths.py')
    revision = git(
        '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
        'commit-tree', git('write-tree'), '-m', 'Producer fixture',
    )
    git('update-ref', 'refs/heads/trunk', revision)
    git('worktree', 'add', '--detach', str(linked), revision)
    env = {k: v for k, v in os.environ.items() if not k.startswith('MTRL_')}
    env['PYTHONPATH'] = str(linked)
    code = (
        "import subprocess, sys; "
        "from tools.dev.workspace_paths import close_runs, output, owned_run; "
        "report = output('parent.txt'); "
        "report.write_text('primary', encoding='utf-8'); "
        "assert owned_run(report.parent.parent, writing=True) == report.parent.parent; "
        "subprocess.run([sys.executable, '-B', '-c', "
        "\"from tools.dev.workspace_paths import output; output('child.txt').write_text('child')\"], check=True); "
        "assert all(item['ok'] for item in close_runs())"
    )
    result = subprocess.run(
        [sys.executable, '-B', '-X', 'utf8', '-c', code],
        cwd=linked, env=env, capture_output=True, text=True, encoding='utf-8',
    )
    assert result.returncode == 0, result.stderr
    (run,) = (primary / '.scratch').glob('run-*')
    assert {p.name for p in (run / 'reports').glob('*.txt')} == {'parent.txt', 'child.txt'}
    assert not (linked / '.scratch').exists()


def test_owned_run_boundaries_and_verify_build(tmp_path, monkeypatch):
    import hashlib
    import pytest
    from tools.dev import frontend_preview_runtime as runtime

    repo = (tmp_path / 'repo').resolve()
    run = repo / '.scratch/run-check'
    build = run / 'work/build'
    build.mkdir(parents=True)
    (build / 'index.html').write_text('verified entry', encoding='utf-8')
    monkeypatch.setattr(W, 'ROOT', repo)
    monkeypatch.setattr(runtime, 'ROOT', repo)

    assert W.owned_run(run, root=repo, writing=True) == run
    version = {'build_path': str(build), 'files': {'index.html': hashlib.sha256(b'verified entry').hexdigest()}}
    assert runtime.verify_build(version, check_sources=False) == build

    (build / 'index.html').write_text('tampered', encoding='utf-8')
    with pytest.raises(RuntimeError, match='散列'):
        runtime.verify_build(version, check_sources=False)

    not_dir = repo / '.scratch/run-file'
    not_dir.write_text('file', encoding='utf-8')
    for bad in (
        repo / '.artifacts/active/old-run',
        repo / '.scratch/notes',
        repo / '.scratch/run-a/nested',
        repo / '.scratch/../../outside',
        not_dir,
    ):
        with pytest.raises((RuntimeError, ValueError)):
            W.owned_run(bad, root=repo, writing=True)


def test_source_cache_round_trip_miss_and_overwrite(monkeypatch, tmp_path):
    from app.mod02_i8 import source_cache as SC

    monkeypatch.setattr(SC, 'DIR', tmp_path)
    assert SC.load('inv', '2026-09') is None
    SC.save('inv', '2026-09', b'PK\x03\x04first')
    assert SC.load('inv', '2026-09') == b'PK\x03\x04first'
    SC.save('inv', '2026-09', b'PK\x03\x04new')
    assert SC.load('inv', '2026-09') == b'PK\x03\x04new'

