"""运维脚本入口守卫：未写入 README 的已跟踪脚本必须失败，补记后必须通过。"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.audit.ops_readme_guard import main, scan

ROOT = Path(__file__).resolve().parents[2]
PRE_FIX_README = """\
# 运维脚本入口

运行、配置、服务账号与前提见 `docs/guides/deployment.md`；首次部署和恢复见 `docs/guides/deployment.md`。本目录保留实际执行资源，现行工程正文已经迁入docs。

| 动作 | 入口 |
|---|---|
| 服务状态、发布与重启 | `ops/server_ctl.ps1`；restart/publish复用frontend_release.py，CheckOnly只做准备核验；先读部署指南权限与分支说明 |
| 首次空库安装与只读环境核对 | `ops/deploy_restore.ps1`、`ops/selfcheck.ps1` |
| 服务注册 | `ops/nssm_install.ps1`，实际安装须当前授权 |
| 初始化定义 | `ops/init_db.sql`；凭据风险及数据库写入边界回部署指南 |
| 提交保护 | `ops/hooks/pre-commit`；每个克隆运行一次 `ops/install_hooks.ps1`。工作树共用主检出的规则，审计当前工作树的暂存内容。更新规则后直接生效 |

脚本在场不构成服务启停、安装、登录或真实业务写入授权。
"""
TRACKED_SCRIPTS = (
    'ops/backup_databases.py',
    'ops/deploy_restore.ps1',
    'ops/frontend_release.py',
    'ops/hooks/pre-commit',
    'ops/init_db.sql',
    'ops/install_hooks.ps1',
    'ops/nssm_install.ps1',
    'ops/nssm_uninstall.ps1',
    'ops/republish.ps1',
    'ops/selfcheck.ps1',
    'ops/server_ctl.ps1',
)


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ['git', '-c', 'core.autocrlf=false', *args],
        cwd=root, check=True, capture_output=True,
    )


def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


def checkout(tmp_path: Path, readme: str) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    git(root, 'init', '--initial-branch=trunk')
    put(root / 'ops/README.md', readme)
    for name in TRACKED_SCRIPTS:
        put(root / name, '# fixture\n')
    git(root, 'add', '--', 'ops/README.md', *TRACKED_SCRIPTS)
    return root


def test_pre_fix_readme_omits_republish_and_other_scripts(tmp_path: Path):
    root = checkout(tmp_path, PRE_FIX_README)
    missing = [item.path for item in scan(root)]
    assert missing == [
        'ops/backup_databases.py',
        'ops/frontend_release.py',
        'ops/nssm_uninstall.ps1',
        'ops/republish.ps1',
    ]
    assert main(['--root', str(root)]) == 1

    put(root / 'ops/README.md', (ROOT / 'ops/README.md').read_text(encoding='utf-8'))
    git(root, 'add', '--', 'ops/README.md')
    assert scan(root) == []
    assert main(['--root', str(root)]) == 0


def test_bare_filename_does_not_count_as_an_entry(tmp_path: Path):
    root = checkout(tmp_path, PRE_FIX_README)
    assert 'ops/frontend_release.py' in [item.path for item in scan(root)]
    assert 'frontend_release.py' in PRE_FIX_README


def test_unstaged_readme_fix_cannot_hide_a_staged_omission(tmp_path: Path):
    root = checkout(tmp_path, PRE_FIX_README)
    put(root / 'ops/README.md', (ROOT / 'ops/README.md').read_text(encoding='utf-8'))
    assert main(['--root', str(root)]) == 0
    assert main(['--root', str(root), '--staged']) == 1


def test_cp1252_console_reports_missing_script(tmp_path: Path):
    root = checkout(tmp_path, PRE_FIX_README)
    env = os.environ.copy()
    env.pop('PYTHONUTF8', None)
    env['PYTHONIOENCODING'] = 'cp1252'
    result = subprocess.run(
        [sys.executable, str(ROOT / 'tools/audit/ops_readme_guard.py'), '--root', str(root)],
        cwd=root, env=env, capture_output=True, check=False,
    )
    assert b'UnicodeEncodeError' not in result.stderr
    assert result.returncode == 1
    assert '未记载已跟踪脚本：ops/republish.ps1' in result.stdout.decode('utf-8')


def test_markdown_and_untracked_files_stay_quiet(tmp_path: Path):
    root = checkout(tmp_path, (ROOT / 'ops/README.md').read_text(encoding='utf-8'))
    put(root / 'ops/notes.md', 'scratch\n')
    put(root / 'ops/local_only.ps1', '# untracked\n')
    git(root, 'add', '--', 'ops/notes.md')
    assert scan(root) == []


def test_unreadable_git_index_is_a_distinct_failure(tmp_path: Path):
    assert main(['--root', str(tmp_path)]) == 2


def test_repository_ops_scripts_are_named_in_readme():
    assert scan(ROOT) == []
