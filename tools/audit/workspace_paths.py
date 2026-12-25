"""开发运行输出：统一落盘到项目 `.scratch/run-<id>/`，子进程继承父轮。"""
from __future__ import annotations

import atexit
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = next(
    (p for p in Path(__file__).resolve().parents if (p / 'backend' / 'pyproject.toml').is_file() or (p / '.git').exists()),
    Path(__file__).resolve().parents[2],
)
KINDS = frozenset({'reports', 'logs', 'screenshots', 'traces', 'exports', 'work', 'recovery'})
RUN_ID_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,79}')
RUN_DIR_RE = re.compile(r'run-[a-z0-9][a-z0-9-]{0,79}')

_owned: dict[Path, str] = {}
_owns_run = False
_protected = False


def _project_root(root: Path) -> Path:
    root = Path(root)
    if (root / '.git').is_file():
        result = subprocess.run(
            ['git', '--no-optional-locks', 'rev-parse', '--path-format=absolute', '--git-dir', '--git-common-dir'],
            cwd=root, check=True, capture_output=True, text=True, encoding='utf-8',
        )
        git_dir, common = map(Path, result.stdout.splitlines())
        if git_dir != common:
            return common.parent.resolve()
    return root.resolve()


def _same_dir(left: Path, right: Path) -> bool:
    if left == right:
        return True
    try:
        return left.exists() and right.exists() and left.samefile(right)
    except OSError:
        return False


def _no_links(path: Path, *stops: Path) -> None:
    stop_abs = [Path(os.path.abspath(stop)) for stop in stops]
    for parent in (path, *path.parents):
        if parent.is_symlink() or parent.is_junction():
            raise ValueError('输出路径含链接')
        if any(_same_dir(parent, stop) for stop in stop_abs):
            break


def _checked_path(path: Path, *stops: Path) -> Path:
    path = Path(path)
    if '..' in path.parts:
        raise ValueError('运行路径不得包含父目录跳转')
    absolute = Path(os.path.abspath(path))
    _no_links(absolute, *stops)
    return absolute.resolve()


def _allowed_scratch_roots(root: Path) -> tuple[Path, ...]:
    resolved = Path(root).resolve()
    project = _project_root(resolved)
    return (resolved / '.scratch',) if project == resolved else (resolved / '.scratch', project / '.scratch')


def _verify_tree_no_links(directory: Path) -> None:
    def raise_error(error: OSError) -> None:
        raise error

    for current, folders, files in os.walk(directory, onerror=raise_error):
        for name in (*folders, *files):
            entry = Path(current) / name
            if entry.is_symlink() or entry.is_junction():
                raise ValueError('输出路径含链接')


def development_run(*, abandonment_safe: bool = False) -> None:
    """Compatible opt-in hook for disposable development entries."""
    _ = abandonment_safe


def protect_run(reason: str, condition: str) -> None:
    """Keep work/ intact on close when an entry detects an unresolved outcome."""
    global _protected
    if not str(reason).strip() or not str(condition).strip():
        raise ValueError('须明确保护原因与解除条件')
    _protected = True


def owned_run(path: Path | None, *, root: Path | None = None, writing: bool = True) -> Path:
    """Validate that path is a safe `.scratch/run-<id>` directory for this project."""
    _ = writing
    if path is None:
        raise RuntimeError('须指定已有运行归属 --run')
    root_path = ROOT if root is None else Path(root)
    project = _project_root(root_path)
    try:
        run = _checked_path(path, root_path, project)
    except (OSError, ValueError) as error:
        raise RuntimeError('运行路径不安全或含链接') from error
    if run.parent not in _allowed_scratch_roots(root_path) or not RUN_DIR_RE.fullmatch(run.name):
        raise RuntimeError('运行不属于本项目 .scratch/run-* 目录')
    if run.exists() and not run.is_dir():
        raise RuntimeError('运行路径不是目录')
    return run


def owned_work(path: Path, *, root: Path | None = None, writing: bool = False) -> Path:
    """Validate a descendant under an owned `.scratch/run-<id>/work` directory."""
    root_path = ROOT if root is None else Path(root)
    project = _project_root(root_path)
    work = _checked_path(path, root_path, project)
    for parent in work.parents:
        if parent.name != 'work':
            continue
        try:
            run = owned_run(parent.parent, root=root_path, writing=writing)
        except RuntimeError:
            continue
        return run / 'work' / work.relative_to(parent)
    raise RuntimeError('构建不属于本项目运行的 work 目录')


@contextmanager
def consume_run(path: Path, *, root: Path | None = None, writing: bool = True):
    """Validate an owned run for its consumer scope."""
    yield owned_run(path, root=ROOT if root is None else root, writing=writing)


def attach_run(path: Path, *, root: Path | None = None) -> Path:
    """Bind an explicitly passed run for child processes without taking closure ownership."""
    run = owned_run(path, root=ROOT if root is None else root, writing=True)
    os.environ['MTRL_RUN_ID'] = run.name.removeprefix('run-')
    os.environ['MTRL_OUTPUT_DIR'] = str(run)
    os.environ.pop('MTRL_LIFECYCLE_OUTPUT', None)
    return run


def output_dir(kind: str = 'reports', *, root: Path = ROOT) -> Path:
    global _owns_run
    if kind not in KINDS:
        raise ValueError('未知开发输出类型')
    root_path = Path(root)
    project = _project_root(root_path)
    inherited = os.environ.get('MTRL_OUTPUT_DIR') or os.environ.get('MTRL_LIFECYCLE_OUTPUT')
    if inherited and root_path == ROOT:
        base = owned_run(Path(inherited), root=root_path, writing=True)
        if env_id := os.environ.get('MTRL_RUN_ID'):
            if not RUN_ID_RE.fullmatch(env_id):
                raise ValueError('MTRL_RUN_ID 必须是安全的短标识')
            bare = env_id.removeprefix('run-')
            if not RUN_ID_RE.fullmatch(bare) or base.name != f'run-{bare}':
                raise ValueError('继承的运行输出目录与 MTRL_RUN_ID 不符')
    else:
        run_id = os.environ.get('MTRL_RUN_ID')
        if run_id is None:
            run_id = datetime.now().strftime('%H%M%S-%f') + '-' + str(os.getpid())
            os.environ['MTRL_RUN_ID'] = run_id
            _owns_run = True
        if not RUN_ID_RE.fullmatch(run_id):
            raise ValueError('MTRL_RUN_ID 必须是安全的短标识')
        bare = run_id.removeprefix('run-')
        if not RUN_ID_RE.fullmatch(bare):
            raise ValueError('MTRL_RUN_ID 必须是安全的短标识')
        base = _checked_path(project / '.scratch' / f'run-{bare}', root_path, project)
        if _owns_run:
            _owned[base] = bare
            if root_path == ROOT:
                os.environ['MTRL_OUTPUT_DIR'] = str(base)
    target = base / kind
    _no_links(Path(os.path.abspath(target)), root_path, project)
    target.mkdir(parents=True, exist_ok=True)
    return target.resolve()


def output(name: str, *, kind: str = 'reports', root: Path = ROOT) -> Path:
    rel = Path(name)
    if rel.is_absolute() or '..' in rel.parts or ':' in name or '\\' in name:
        raise ValueError('输出名不得越界')
    root_path = Path(root)
    project = _project_root(root_path)
    target = output_dir(kind, root=root_path) / rel
    _no_links(Path(os.path.abspath(target)), root_path, project)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def retire_preview_builds(path: Path, *, root: Path) -> dict:
    """Release only rebuildable `work/build-*` directories from one stopped preview run."""
    root_path = Path(root).resolve()
    project = _project_root(root_path)
    run = _checked_path(path, root_path, project)
    if run.parent not in _allowed_scratch_roots(root_path) or not RUN_DIR_RE.fullmatch(run.name):
        return {'retained': 'outside-local-runs'}
    from tools.dev import frontend_preview_runtime as previews

    live, _ = previews.preview_inventory(root=root_path)
    for entry in live:
        try:
            if entry.path.resolve().is_relative_to(run):
                return {'retained': 'active-preview'}
        except OSError:
            return {'retained': 'active-preview'}
    work = _checked_path(run / 'work', root_path, project)
    if not work.is_dir():
        return {'removed': []}
    builds = []
    for candidate in sorted(work.glob('build-*')):
        build = _checked_path(candidate, root_path, project)
        if build.parent != work:
            raise ValueError('预览构建路径越界')
        if build.is_dir():
            _verify_tree_no_links(build)
            builds.append(build)
    for build in builds:
        shutil.rmtree(build)
    return {'removed': [str(build) for build in builds]}


def _cleanup_warning(base: Path, error: Exception) -> dict:
    value = {
        'ok': False,
        'run': str(base),
        'error': type(error).__name__,
        'message': '运行产物清理未完成，文件保留待重试；原操作结果保持不变',
    }
    print(json.dumps(value, ensure_ascii=False), file=sys.stderr)
    try:
        report = base / 'reports/cleanup.json'
        _no_links(Path(os.path.abspath(report)), base)
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    except (OSError, ValueError):
        pass
    return value


def close_runs(*, success: bool = True) -> list[dict]:
    """Release `work/` for succeeded owned runs; cleanup failure never overrides producer outcome."""
    global _owns_run, _protected
    results = []
    closed_ids = set(_owned.values())
    for base, _run_id in list(_owned.items()):
        try:
            if success and not _protected and (base / 'work').exists():
                work = _checked_path(base / 'work', base)
                if not work.is_relative_to(base.resolve()) or work == base.resolve():
                    raise ValueError('work 目录越界')
                _verify_tree_no_links(work)
                shutil.rmtree(work)
            results.append({'ok': True, 'run': str(base), 'protected': _protected})
        except (OSError, ValueError, RuntimeError) as error:
            results.append(_cleanup_warning(base, error))
        finally:
            _owned.pop(base, None)
    env_id = os.environ.get('MTRL_RUN_ID')
    if env_id and env_id.removeprefix('run-') in closed_ids:
        os.environ.pop('MTRL_RUN_ID', None)
        os.environ.pop('MTRL_OUTPUT_DIR', None)
        os.environ.pop('MTRL_LIFECYCLE_OUTPUT', None)
        _owns_run = False
    _protected = False
    return results


def finish_run(code: int = 0) -> int:
    """Close an explicitly finished CLI run while preserving its original exit code."""
    close_runs(success=code in (None, 0))
    return code


atexit.register(lambda: close_runs(success=False))
