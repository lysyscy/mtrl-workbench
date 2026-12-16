"""现行文档的仓库路径守卫：旧的前端平铺路径必须失败，迁走后的路径必须通过。"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.audit.doc_path_guard import main, scan

ROOT = Path(__file__).resolve().parents[2]


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ['git', '-c', 'core.autocrlf=false', *args],
        cwd=root, check=True, capture_output=True,
    )


def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


def checkout(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    git(root, 'init', '--initial-branch=trunk')
    put(root / 'apps/web/kept.tsx', 'export {}\n')
    put(root / 'docs/guide.md', '见 `apps/frontend/src/main.tsx`。\n')
    put(root / 'docs/tasks/done.md', '计划新增 `apps/frontend/src/main.tsx`。\n')
    put(root / '.impeccable/surfaces/old.md', 'primary `apps/frontend/src/main.tsx`\n')
    git(root, 'add', '--', 'apps/web/kept.tsx', 'docs/guide.md', 'docs/tasks/done.md',
        '.impeccable/surfaces/old.md')
    return root


def test_flat_frontend_path_fails_and_the_moved_path_passes(tmp_path: Path):
    root = checkout(tmp_path)
    assert [(item.source, item.line, item.path) for item in scan(root)] == [
        ('docs/guide.md', 1, 'apps/frontend/src/main.tsx'),
    ]
    assert main(['--root', str(root)]) == 1

    put(root / 'apps/frontend/src/app/main.tsx', 'export {}\n')
    put(root / 'docs/guide.md', '见 `apps/frontend/src/app/main.tsx`。\n')
    git(root, 'add', '--', 'apps/frontend/src/app/main.tsx', 'docs/guide.md')
    assert scan(root) == []
    assert main(['--root', str(root)]) == 0


def test_unstaged_fix_cannot_hide_a_stale_staged_path(tmp_path: Path):
    root = checkout(tmp_path)
    put(root / 'docs/guide.md', '见 \u0060apps/web/kept.tsx\u0060。\n')
    assert main(['--root', str(root)]) == 0
    assert main(['--root', str(root), '--staged']) == 1


def test_cp1252_console_reports_stale_path(tmp_path: Path):
    root = checkout(tmp_path)
    env = os.environ.copy()
    env.pop('PYTHONUTF8', None)
    env['PYTHONIOENCODING'] = 'cp1252'
    result = subprocess.run(
        [sys.executable, str(ROOT / 'tools/audit/doc_path_guard.py'), '--root', str(root)],
        cwd=root, env=env, capture_output=True, check=False,
    )
    assert b'UnicodeEncodeError' not in result.stderr
    assert result.returncode == 1
    assert '仓库路径不存在：apps/frontend/src/main.tsx' in result.stdout.decode('utf-8')


def test_history_examples_and_environment_paths_stay_quiet(tmp_path: Path):
    root = checkout(tmp_path)
    put(root / 'docs/guide.md', """\
现行文件是 `apps/web/kept.tsx`。

裸文件名 `main.tsx`、模块相对路径 `mod13_oilcard/invoices.py` 与路由 `/preview` 不按仓库根路径检查。
占位 `apps/frontend/{src,tests}`、通配 `apps/frontend/src/*.tsx` 与查询 `apps/web/kept.tsx?x=1` 也跳过。
pytest 节点 `apps/web/kept.tsx::test_name` 不是文件。本地环境 `backend/.venv` 与
`backend/.venv/Scripts/python.exe` 不在 Git 中。

```text
apps/frontend/src/missing-example.tsx
```

    apps/frontend/src/indented-example.tsx

<!-- `apps/frontend/src/commented.tsx` -->
""")
    git(root, 'add', '--', 'docs/guide.md')
    assert scan(root) == []


def test_unreadable_git_index_is_a_distinct_failure(tmp_path: Path):
    assert main(['--root', str(tmp_path)]) == 2


def test_repository_docs_name_tracked_files():
    assert scan(ROOT) == []


@pytest.mark.parametrize('name', [
    'apps/frontend/src/app/main.tsx',
    'apps/frontend/src/shared/api/api.ts',
    'apps/frontend/src/app/styles.css',
])
def test_moved_frontend_entries_are_tracked(name: str):
    assert (ROOT / name).is_file()
    assert name in {
        item for item in subprocess.check_output(
            ['git', '-c', 'core.quotePath=false', 'ls-files', '-z'], cwd=ROOT,
        ).decode().split('\0') if item
    }
