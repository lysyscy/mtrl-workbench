"""机械存储反例的隔离后端配方：传原库与测试库供守卫核验，结束移除临时副本。"""

from contextlib import contextmanager
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = next(p for p in Path(__file__).resolve().parents if (p / 'backend' / 'pyproject.toml').is_file())
sys.path.insert(0, str(ROOT))


@contextmanager
def isolated_backend(prefix):
    """在临时后端副本中运行变异，复用测试数据库守卫。"""
    sys.path.insert(0, str(ROOT / 'backend'))
    from tools.audit.workspace_paths import output_dir
    from app.core.config import get_settings
    settings = get_settings()
    test_url = settings.test_database_url
    with tempfile.TemporaryDirectory(prefix=prefix, dir=output_dir('work')) as folder:
        base = Path(folder) / 'backend'
        base.mkdir()
        for name in ('app', 'tests'):
            shutil.copytree(ROOT / 'backend' / name, base / name,
                            ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy2(ROOT / 'backend/pytest.ini', base / 'pytest.ini')
        env = dict(os.environ, TEST_DATABASE_URL=test_url,
                   DATABASE_URL=settings.database_url, PYTHONIOENCODING='utf-8')
        yield base, env


def check_mutation(base, env, source, old, new, node):
    """在副本中先验原测试，再确认替换语句触发同一测试的业务断言。"""
    cmd = [sys.executable, '-B', '-X', 'utf8', '-m', 'pytest', '-q', node, '--tb=short']
    env = dict(env, PYTHONPATH=os.pathsep.join((str(base), str(ROOT))))
    subprocess.run(cmd, cwd=base, env=env, check=True)
    path = base / source
    original = path.read_bytes()
    needle = old.encode('utf-8')
    if original.count(needle) != 1:
        raise ValueError(f'{source} 的变异点必须唯一')
    try:
        path.write_bytes(original.replace(needle, new.encode('utf-8')))
        result = subprocess.run(cmd, cwd=base, env=env, capture_output=True, encoding='utf-8')
        if result.returncode != 1 or 'AssertionError' not in result.stdout or f'FAILED {node}' not in result.stdout:
            raise RuntimeError(result.stdout + result.stderr)
        print(f'已验证变异触发断言 {node}')
    finally:
        path.write_bytes(original)
