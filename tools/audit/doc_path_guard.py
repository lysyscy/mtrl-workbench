"""现行 Markdown 里的仓库文件路径必须指向 Git 已跟踪文件。

只认正文行内代码中、整段就是仓库相对文件路径的引用。完成计划
``docs/tasks/`` 与设计档案 ``.impeccable/`` 是历史记录。代码块、占位符、
通配符、查询串，以及本地虚拟环境和安装目录，不按缺失文件判失败。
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
SKIP_SEGMENTS = {'.venv', 'node_modules', '__pycache__'}
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
INLINE = re.compile(r'(?<!`)(`+)(?!`)([^\n]*?)(?<!`)\1(?!`)')
COMMENT = re.compile(r'<!--.*?(?:-->|$)', re.DOTALL)
QUOTE = re.compile(r'^(?: {0,3}>[ \t]?)+')
REJECTED = set('*<>{}|$:?#\\')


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


def scan(root: Path, *, staged: bool = False) -> list[MissingPath]:
    tracked = tracked_paths(root)
    changed = set()
    if staged:
        raw = subprocess.check_output(['git', 'diff', '--name-only', '-z', '--', '*.md'], cwd=root)
        changed = {os.fsdecode(part) for part in raw.split(b'\0') if part}
    roots = {name.split('/', 1)[0] for name in tracked if '/' in name}
    sources = sorted(
        name for name in tracked
        if name.endswith('.md') and not name.startswith(SKIP_SOURCE_PREFIXES)
    )
    found: list[MissingPath] = []
    seen: set[tuple[str, int, str]] = set()
    for name in sources:
        path = root / name
        try:
            if name in changed:
                text = subprocess.check_output(['git', 'show', f':{name}'], cwd=root).decode('utf-8-sig')
            else:
                text = path.read_text(encoding='utf-8-sig')
        except OSError as exc:
            raise RuntimeError(f'无法读取 {name}：{exc}') from exc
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


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None:
            reconfigure(encoding='utf-8', errors='backslashreplace')


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description='检查现行 Markdown 是否引用了仓库中不存在的文件路径。')
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--staged', action='store_true', help='检查暂存区的文档正文')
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
