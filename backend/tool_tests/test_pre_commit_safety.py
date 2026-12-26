"""Pre-commit hook safety checks for credential files and business originals."""

from collections.abc import Mapping
import os
from pathlib import Path
import subprocess

import pytest

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[2]


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ['git', '-c', 'core.autocrlf=false', *args],
        cwd=root,
        capture_output=True,
        check=True,
    )


def _write_file(root: Path, relpath: str, content: bytes = b'fixture only\n') -> Path:
    path = root / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _has_python(venv: Path) -> bool:
    return (venv / 'Scripts' / 'python.exe').is_file() or (venv / 'bin' / 'python').is_file()


def _resolve_venv_env(
    tmp_path: Path,
    *,
    repo_root: Path = ROOT,
    environ: Mapping[str, str] | None = None,
) -> Path:
    venv_env = repo_root / 'backend' / '.venv'
    if _has_python(venv_env):
        return venv_env
    env = os.environ if environ is None else environ
    configured = env.get('UV_PROJECT_ENVIRONMENT', '').strip()
    if configured and _has_python(Path(configured)):
        return Path(configured)
    probe = subprocess.run(
        ['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    if probe.returncode == 0 and probe.stdout.strip():
        common_venv = Path(probe.stdout.strip()).parent / 'backend' / '.venv'
        if _has_python(common_venv):
            return common_venv
    return tmp_path / '.venv'


def _run_hook(tmp_path: Path, hook_id: str, staged_name: str) -> subprocess.CompletedProcess[str]:
    _git(tmp_path, 'init', '-q')
    for relpath in (
        '.pre-commit-config.yaml',
        'ops/hooks/pre-commit',
        'backend/pyproject.toml',
        'backend/.python-version',
        'backend/uv.lock',
    ):
        _write_file(tmp_path, relpath, (ROOT / relpath).read_bytes())
    (tmp_path / 'ops/hooks/pre-commit').chmod(0o755)
    _write_file(tmp_path, staged_name)
    _git(tmp_path, 'add', '--', staged_name, '.pre-commit-config.yaml')
    env_dir = _resolve_venv_env(tmp_path)
    return subprocess.run(
        [
            'git',
            '-c',
            'core.quotePath=true',
            '-c',
            'core.hooksPath=ops/hooks',
            'hook',
            'run',
            'pre-commit',
            '--',
            hook_id,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding='utf-8',
        env={**os.environ, 'UV_PROJECT_ENVIRONMENT': str(env_dir)},
    )


@pytest.mark.parametrize(
    ('name', 'blocked'),
    [
        ('.ENV', True),
        ('backend/含空格 的文件夹/.Env.local', True),
        ('.env.prod.example', True),
        ('.env.example', False),
        ('backend/.env.example', False),
    ],
)
def test_pre_commit_env_names_in_isolated_repo(tmp_path: Path, name: str, blocked: bool) -> None:
    hook = _run_hook(tmp_path, 'block-env', name)
    output = hook.stdout + hook.stderr
    assert hook.returncode == int(blocked), output
    assert ('请移除暂存的凭据文件' in output) == blocked, output


@pytest.mark.parametrize(
    ('name', 'blocked'),
    [
        ('backend/app/resources/templates/tpl.xlsx', False),
        ('backend/app/resources/templates/leaked.pdf', True),
        ('apps/frontend/src/exports/index.ts', False),
        ('exports/out.csv', True),
        ('data/source/a.xlsx', True),
        ('var/backups/db.dump', True),
        ('invoice.pdf', True),
    ],
)
def test_pre_commit_blocks_business_originals_in_isolated_repo(
    tmp_path: Path, name: str, blocked: bool
) -> None:
    hook = _run_hook(tmp_path, 'block-business-originals', name)
    output = hook.stdout + hook.stderr
    assert hook.returncode == int(blocked), output
    assert ('请移除暂存的业务原件或数据库备份文件' in output) == blocked, output


def test_resolve_venv_env_ignores_ruff_cache_only_dir(tmp_path: Path) -> None:
    fake_repo = tmp_path / 'worktree'
    (fake_repo / 'backend' / '.venv' / '.ruff_cache').mkdir(parents=True)
    shared_venv = tmp_path / 'shared-venv'
    (shared_venv / 'Scripts').mkdir(parents=True)
    (shared_venv / 'Scripts' / 'python.exe').write_bytes(b'')
    assert not _has_python(fake_repo / 'backend' / '.venv')
    resolved = _resolve_venv_env(
        tmp_path / 'scratch',
        repo_root=fake_repo,
        environ={'UV_PROJECT_ENVIRONMENT': str(shared_venv)},
    )
    assert resolved == shared_venv
    fallback = _resolve_venv_env(tmp_path / 'scratch', repo_root=fake_repo, environ={})
    assert fallback == tmp_path / 'scratch' / '.venv'
