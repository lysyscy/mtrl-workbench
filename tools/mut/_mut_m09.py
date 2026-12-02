"""费用读取与写入接线的反向验证。"""
from pathlib import Path
import subprocess
import sys

from _isolated import isolated_backend

ROOT = Path(__file__).resolve().parents[2]
CASES = (
    ('''data = SV.build_year_data(s, year=str(p.get("year") or ""), project=str(p.get("pj") or ""))''',
     '''data = SV.build_year_data(s, year="2025", project="")''',
     "test_fee_year_reads_current_rows_and_keeps_amounts_as_text"),
    ('''@router.post("/api/m09/fee/item/{action}")''',
     '''@router.post("/api/m09/fee/retired/{action}")''',
     "test_fee_item_write_routes_are_mounted"),
)


def main():
    with isolated_backend("fee-wiring-") as (base, env):
        path = base / "app/mod09_fee/api.py"
        original = path.read_text(encoding="utf-8")
        for old, new, test in CASES:
            assert original.count(old) == 1, old
            args = [str(ROOT / "backend/.venv/Scripts/python.exe"), "-X", "utf8", "-m", "pytest",
                    f"tests/test_wired_m09.py::{test}", "-q", "--tb=short"]
            baseline = subprocess.run(args, cwd=base, env=env, capture_output=True, text=True, encoding="utf-8")
            assert baseline.returncode == 0, baseline.stdout + baseline.stderr
            path.write_text(original.replace(old, new), encoding="utf-8")
            try:
                result = subprocess.run(args, cwd=base, env=env, capture_output=True, text=True, encoding="utf-8")
                assert result.returncode == 1 and "FAILED " in result.stdout, result.stdout + result.stderr
                print(f"PASS {test}")
            finally:
                path.write_text(original, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
