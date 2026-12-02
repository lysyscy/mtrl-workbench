"""费用年度表的金额取数和保存校验的反向验证。"""
from __future__ import annotations
import hashlib
import subprocess
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / 'backend' / '.venv' / 'Scripts' / 'python.exe'
TARGETS = ['tests/test_acc_fee_mon.py', 'tests/test_wired_m09.py']
DOMAIN = 'backend/app/mod09_fee/domain.py'
SERVICE = 'backend/app/mod09_fee/service.py'
MUTATIONS = [
    (DOMAIN, '自动费用漏掉出库条件',
     'and r.get("direction") == DIRECTION_OUT:', ':'),
    (DOMAIN, '月份错列',
     'month = int(ym[5:]) - 1', 'month = int(ym[5:]) - 2'),
    (DOMAIN, '合计漏掉最后一个费用项',
     'for r in result), ZERO) for i in range(12)]',
     'for r in result[:-1]), ZERO) for i in range(12)]'),
    (DOMAIN, '默认核算月改成当月',
     'return default_period("fee", now)', 'return default_period("notice", now)'),
    (SERVICE, '非法金额覆盖成零',
     'if problem:\n            return _flash("err", problem)',
     'if problem:\n            value = "0"'),
]


def _fit(fragment: bytes, sample: bytes) -> bytes:
    """把片段的行尾归一成 `sample` 的样子（本仓源码行尾不统一）。"""
    if b'\r\n' in sample:
        return fragment.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
    return fragment.replace(b'\r\n', b'\n')

def main() -> int:
    bad: list[str] = []
    for rel, label, old, new in MUTATIONS:
        f = ROOT / rel
        src = f.read_bytes()
        md5_before = hashlib.md5(src).hexdigest()
        o, n = (_fit(old.encode('utf-8'), src), _fit(new.encode('utf-8'), src))
        if src.count(o) != 1:
            print(f'  ⚠️ 未验证（变异点命中 {src.count(o)} 次）：{rel} · {label}')
            bad.append(label)
            continue
        try:
            f.write_bytes(src.replace(o, n, 1))
            r = subprocess.run([str(PY), '-m', 'pytest', '-q', *TARGETS], cwd=str(ROOT / 'backend'), capture_output=True, text=True, encoding='utf-8', errors='replace')
            ok = r.returncode != 0
        finally:
            f.write_bytes(src)
        md5_after = hashlib.md5(f.read_bytes()).hexdigest()
        flag = '✅ 变红' if ok else '❌ 仍绿（假绿，判据没区分力）'
        same = '逐字节复原' if md5_before == md5_after else '!! MD5 BAD !!'
        print(f'  {flag}  {rel} · {label}  [{same}]')
        if not ok or md5_before != md5_after:
            bad.append(label)
    print(f'\n合计 {len(MUTATIONS)} 处 · 通过 {len(MUTATIONS) - len(bad)} · 有问题 {len(bad)}')
    if bad:
        print('有问题：' + ' / '.join(bad))
        return 1
    print('⚠️ 本脚本只跑了目标文件 ⇒ 接着必须重跑**全套** pytest 再出报表（否则报表掉绿）。')
    return 0
if __name__ == '__main__':
    sys.exit(main())
