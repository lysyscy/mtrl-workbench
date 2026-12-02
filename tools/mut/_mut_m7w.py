"""结存抓取确认与机械单格保存的变异检查。--no-full-suite 仅运行两个目标。"""
from pathlib import Path
import subprocess
import sys

from _isolated import check_mutation, isolated_backend

CASES = (
    ('app/mod07_setl/api.py', 'confirmed=req.confirm', 'confirmed=True',
     'tests/test_wired_m07.py::test_抓取端点必须显式确认'),
    ('app/mod06_proc/router.py', 'mech_ui.parse_mech_values(req.values).items()', '{}.items()',
     'tests/test_proc_split_cutoffs.py::test_single_cell_api_preserves_other_amounts_and_origins'),
)


def main() -> int:
    with isolated_backend('m7w-') as (base, env):
        for case in CASES:
            check_mutation(base, env, *case)
    if '--no-full-suite' in sys.argv:
        return 0
    root = Path(__file__).resolve().parents[2]
    return subprocess.run([sys.executable, '-B', '-X', 'utf8', 'tools/dev/backend_verify.py',
                           '--source-env', '.env', '--test', 'tests'], cwd=root).returncode


if __name__ == '__main__':
    raise SystemExit(main())
