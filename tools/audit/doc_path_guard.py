"""现行 Markdown 与 Python 源码里的仓库文件路径必须指向 Git 已跟踪文件。

Markdown 只认正文行内代码中、整段就是仓库相对文件路径的引用。Python
源码检查平铺的 ``tools/<script>.py`` 引用：脚本已迁入 ``tools/dev/``、
``tools/probe/``、``tools/mut/`` 与 ``tools/audit/``，根目录不再放置脚本。
完成计划 ``docs/tasks/``、设计档案 ``.impeccable/`` 与迁移
``backend/alembic/versions/`` 是历史记录。代码块、占位符、通配符、查询串、
本地虚拟环境、安装目录，以及盘符或仓外前缀下的 ``tools/`` 路径，不按缺失
文件判失败。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys

SKIP_SOURCE_PREFIXES = ('docs/tasks/', '.impeccable/')
SKIP_PYTHON_PREFIXES = SKIP_SOURCE_PREFIXES + ('backend/alembic/versions/',)
SKIP_SEGMENTS = {'.venv', 'node_modules', '__pycache__'}
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
INLINE = re.compile(r'(?<!`)(`+)(?!`)([^\n]*?)(?<!`)\1(?!`)')
COMMENT = re.compile(r'<!--.*?(?:-->|$)', re.DOTALL)
QUOTE = re.compile(r'^(?: {0,3}>[ \t]?)+')
REJECTED = set('*<>{}|$:?#\\')
FLAT_TOOL_SCRIPT = re.compile(
    r'(?<![A-Za-z0-9_./\\-])tools[/\\]([A-Za-z0-9_.-]+\.py)(?![A-Za-z0-9_])'
)


@dataclass(frozen=True)
class MissingPath:
    source: str
    line: int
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


def repository_path(span: str, roots: set[str]) -> str | None:
    text = span.strip()
    if not text or any(char.isspace() or char in REJECTED for char in text):
        return None
    if text.startswith(('/', '~')) or '...' in text or '::' in text:
        return None
    parts = text.split('/')
    if len(parts) < 2 or parts[0] not in roots:
        return None
    if any(part in {'', '.', '..'} or part in SKIP_SEGMENTS for part in parts):
        return None
    if parts[-1].rfind('.') <= 0:
        return None
    return text


def code_spans(text: str):
    fence = ''
    text = COMMENT.sub(lambda match: '\n' * match.group(0).count('\n'), text)
    for number, original in enumerate(text.splitlines(), 1):
        line = QUOTE.sub('', original)
        marker = FENCE.match(line)
        if fence:
            if marker and marker.group(1).startswith(fence) and not marker.group(2).strip():
                fence = ''
            continue
        if marker:
            fence = marker.group(1)
            continue
        if line.startswith(('    ', '\t')):
            continue
        for match in INLINE.finditer(line):
            yield number, match.group(2)


def flat_tool_scripts(text: str):
    for number, line in enumerate(text.splitlines(), 1):
        for match in FLAT_TOOL_SCRIPT.finditer(line):
            yield number, f'tools/{match.group(1)}'


def read_source(root: Path, name: str, changed: set[str]) -> str:
    path = root / name
    try:
        if name in changed:
            return subprocess.check_output(['git', 'show', f':{name}'], cwd=root).decode('utf-8-sig')
        return path.read_text(encoding='utf-8-sig')
    except OSError as exc:
        raise RuntimeError(f'无法读取 {name}：{exc}') from exc


def changed_names(root: Path, pattern: str) -> set[str]:
    raw = subprocess.check_output(['git', 'diff', '--name-only', '-z', '--', pattern], cwd=root)
    return {os.fsdecode(part) for part in raw.split(b'\0') if part}


def scan_markdown(root: Path, tracked: set[str], *, staged: bool) -> list[MissingPath]:
    changed = changed_names(root, '*.md') if staged else set()
    roots = {name.split('/', 1)[0] for name in tracked if '/' in name}
    sources = sorted(
        name for name in tracked
        if name.endswith('.md') and not name.startswith(SKIP_SOURCE_PREFIXES)
    )
    found: list[MissingPath] = []
    seen: set[tuple[str, int, str]] = set()
    for name in sources:
        text = read_source(root, name, changed)
        for number, span in code_spans(text):
            reference = repository_path(span, roots)
            if reference is None or reference in tracked:
                continue
            key = (name, number, reference)
            if key in seen:
                continue
            seen.add(key)
            found.append(MissingPath(name, number, reference))
    return found


def scan_python(root: Path, tracked: set[str], *, staged: bool) -> list[MissingPath]:
    changed = changed_names(root, '*.py') if staged else set()
    sources = sorted(
        name for name in tracked
        if name.endswith('.py') and not name.startswith(SKIP_PYTHON_PREFIXES)
    )
    found: list[MissingPath] = []
    seen: set[tuple[str, int, str]] = set()
    for name in sources:
        text = read_source(root, name, changed)
        for number, reference in flat_tool_scripts(text):
            if reference in tracked:
                continue
            key = (name, number, reference)
            if key in seen:
                continue
            seen.add(key)
            found.append(MissingPath(name, number, reference))
    return found


def scan(root: Path, *, staged: bool = False) -> list[MissingPath]:
    tracked = tracked_paths(root)
    return scan_markdown(root, tracked, staged=staged) + scan_python(root, tracked, staged=staged)


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None:
            reconfigure(encoding='utf-8', errors='backslashreplace')


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description='检查现行 Markdown 与 Python 源码是否引用了仓库中不存在的文件路径。',
    )
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--staged', action='store_true', help='检查暂存区的文档与 Python 正文')
    args = parser.parse_args(argv)
    try:
        found = scan(args.root, staged=args.staged)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f'文档路径检查未能完成：{exc}', file=sys.stderr)
        return 2
    for item in found:
        print(f'{item.source}:{item.line}: 仓库路径不存在：{item.path}')
    return 1 if found else 0


if __name__ == '__main__':
    raise SystemExit(main())
