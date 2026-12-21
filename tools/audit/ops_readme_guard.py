"""Tracked runnable scripts under ops/ must be named in ops/README.md.

The entry table is the operator index. A tracked script that never appears
there can be invoked without being findable from the documented surface.
Markdown files are the documentation itself and are not required to list
themselves. Matching uses the repository-relative path so a bare filename
in another sentence does not count as an entry.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys

README = 'ops/README.md'
SCRIPT_SUFFIXES = {'.ps1', '.py', '.sql', '.sh', '.cmd', '.bat'}


@dataclass(frozen=True)
class MissingScript:
    path: str


def tracked_paths(root: Path) -> set[str]:
    try:
        raw = subprocess.run(
            ['git', '-c', 'core.quotePath=false', 'ls-files', '--cached', '-z'],
            cwd=root, check=True, capture_output=True,
        ).stdout
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode('utf-8', 'replace').strip()
        raise RuntimeError(detail or 'git ls-files 失败') from exc
    return {os.fsdecode(part) for part in raw.split(b'\0') if part}


def is_runnable_script(path: str) -> bool:
    if not path.startswith('ops/') or path == README or path.endswith('.md'):
        return False
    name = path.rsplit('/', 1)[-1]
    suffix = Path(name).suffix.lower()
    if suffix in SCRIPT_SUFFIXES:
        return True
    return '/' in path[4:] and suffix == ''


def read_readme(root: Path, *, staged: bool) -> str:
    if staged:
        try:
            return subprocess.check_output(
                ['git', 'show', f':{README}'], cwd=root,
            ).decode('utf-8-sig')
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.decode('utf-8', 'replace').strip()
            raise RuntimeError(detail or f'无法读取暂存的 {README}') from exc
    path = root / README
    try:
        return path.read_text(encoding='utf-8-sig')
    except OSError as exc:
        raise RuntimeError(f'无法读取 {README}：{exc}') from exc


def scan(root: Path, *, staged: bool = False) -> list[MissingScript]:
    tracked = tracked_paths(root)
    scripts = sorted(path for path in tracked if is_runnable_script(path))
    text = read_readme(root, staged=staged)
    return [MissingScript(path) for path in scripts if path not in text]


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None:
            reconfigure(encoding='utf-8', errors='backslashreplace')


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description='检查 ops/ 已跟踪脚本是否写入 ops/README.md。')
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--staged', action='store_true', help='按暂存区的 ops/README.md 核对')
    args = parser.parse_args(argv)
    try:
        found = scan(args.root, staged=args.staged)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f'运维脚本入口检查未能完成：{exc}', file=sys.stderr)
        return 2
    for item in found:
        print(f'{README}: 未记载已跟踪脚本：{item.path}')
    return 1 if found else 0


if __name__ == '__main__':
    raise SystemExit(main())
