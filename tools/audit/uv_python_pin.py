"""后端 CI 钉住的 uv 必须能下载 backend/.python-version 里的 CPython。

uv 把可下载的解释器清单编进发行包，清单外的补丁版本无法安装。
本工具读取 `.github/workflows/backend-checks.yml` 的 setup-uv 版本和 backend-ty 的 runs-on，
对照 `backend/.python-version`，向该 uv 查询内置清单。
GitHub 托管的 windows-2022、windows-2025 与 windows-latest 镜像是 x86_64。
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import sys

if __package__:
    from .stdio_utf8 import configure_utf8_stdio
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from stdio_utf8 import configure_utf8_stdio
    finally:
        sys.path.pop(0)

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / '.github' / 'workflows' / 'backend-checks.yml'
PYTHON_VERSION_FILE = ROOT / 'backend' / '.python-version'
RELEASE = re.compile(r'^uv (\d+\.\d+\.\d+)\b')
EXACT = re.compile(r'^\d+\.\d+\.\d+$')
RUNNER_TARGETS = {
    'windows-2022': ('windows', 'x86_64'),
    'windows-2025': ('windows', 'x86_64'),
    'windows-latest': ('windows', 'x86_64'),
}


class PinError(Exception):
    """版本钉或 uv 可执行文件无法读取。"""


@dataclass(frozen=True)
class Pin:
    uv: str
    python: str
    runs_on: str
    os_name: str
    arch: str


def parse_workflow(text: str) -> tuple[str, str]:
    uv_version = None
    runs_on = None
    in_jobs = in_job = in_steps = in_setup = in_with = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            in_jobs = stripped == 'jobs:'
        if indent <= 2:
            in_job = in_jobs and line.startswith('  backend-ty:')
        if not in_job:
            continue
        if indent <= 4:
            in_steps = stripped == 'steps:'
            if stripped.startswith('runs-on:'):
                runs_on = _token(line)
        if indent <= 6 or stripped.startswith('- '):
            in_setup = in_steps and indent == 6 and stripped.startswith('- uses: astral-sh/setup-uv@')
            in_with = False
        elif indent == 8:
            in_with = in_setup and stripped == 'with:'
        elif in_with and indent == 10 and stripped.startswith('version:'):
            uv_version = _token(line)
    if uv_version is None or runs_on is None:
        raise PinError('backend-checks.yml 缺少 setup-uv 的 version 或 backend-ty 的 runs-on')
    if not EXACT.match(uv_version):
        raise PinError(f'setup-uv 的 version 必须是 X.Y.Z，实际是 {uv_version!r}')
    return uv_version, runs_on


def python_version(text: str) -> str:
    version = text.strip()
    if not EXACT.match(version):
        raise PinError(f'backend/.python-version 必须是 X.Y.Z，实际是 {version!r}')
    return version


def load_pin_from_texts(workflow_text: str, python_text: str) -> Pin:
    uv_version, runs_on = parse_workflow(workflow_text)
    try:
        os_name, arch = RUNNER_TARGETS[runs_on]
    except KeyError:
        raise PinError(f'backend-ty 的 runs-on={runs_on} 没有对应的解释器平台') from None
    return Pin(uv_version, python_version(python_text), runs_on, os_name, arch)


def load_pin(workflow: Path, python_file: Path) -> Pin:
    return load_pin_from_texts(_read(workflow), _read(python_file))


def load_staged_pin(root: Path) -> Pin:
    workflow_text = _read_staged(root, '.github/workflows/backend-checks.yml')
    python_text = _read_staged(root, 'backend/.python-version')
    return load_pin_from_texts(workflow_text, python_text)


def uv_release(uv: str) -> str:
    completed = _run(uv, ['--no-config', '--version'])
    match = RELEASE.match(completed.stdout.strip())
    if match is None:
        raise PinError(f'无法解析 uv 版本：{completed.stdout.strip()!r}')
    return match.group(1)


def query_catalog(uv: str, version: str) -> list:
    completed = _run(uv, [
        'python', 'list', '--offline', '--only-downloads', '--all-versions',
        '--all-platforms', '--all-arches', version,
        '--output-format', 'json', '--color', 'never', '--no-config',
    ])
    try:
        payload = json.loads(completed.stdout or 'null')
    except json.JSONDecodeError as exc:
        raise PinError(f'uv python list 没有返回 JSON：{exc}') from exc
    if not isinstance(payload, list):
        raise PinError('uv python list 没有返回 JSON 列表')
    return payload


def catalog_key(entries: list, pin: Pin) -> str | None:
    for item in entries:
        if not isinstance(item, dict):
            continue
        if (
            item.get('implementation') == 'cpython'
            and item.get('version') == pin.python
            and item.get('os') == pin.os_name
            and item.get('arch') == pin.arch
        ):
            key = item.get('key')
            if isinstance(key, str) and key:
                return key
            return f'cpython-{pin.python}'
    return None


def mismatch(pin: Pin, release: str, entries: list, *, require_pin_match: bool) -> str | None:
    if require_pin_match and release != pin.uv:
        return f'正在查询的 uv 是 {release}，.github/workflows/backend-checks.yml 钉的是 {pin.uv}'
    if catalog_key(entries, pin) is None:
        return (
            f'uv {release} 的内置清单没有 {pin.runs_on}（{pin.os_name}/{pin.arch}）'
            f'可用的 CPython {pin.python}。'
            f'backend/.python-version 与 .github/workflows/backend-checks.yml 里的 setup-uv 版本钉不能一起用。'
            f'把 setup-uv 的 version 升到内置了这个解释器的 uv 发行版。'
        )
    return None


def check(
    uv: str,
    workflow: Path,
    python_file: Path,
    *,
    require_pin_match: bool,
    staged: bool = False,
    root: Path = ROOT,
    skip_when_uv_differs: bool = False,
) -> tuple[int, str]:
    try:
        pin = load_staged_pin(root) if staged else load_pin(workflow, python_file)
    except PinError as exc:
        return 2, str(exc)
    try:
        release = uv_release(uv)
    except PinError as exc:
        if skip_when_uv_differs:
            return 0, f'已校验版本钉（uv {pin.uv} / Python {pin.python}）；本机未找到可用 uv，跳过离线清单核对'
        return 2, str(exc)
    if skip_when_uv_differs and release != pin.uv:
        return 0, f'已校验版本钉（uv {pin.uv} / Python {pin.python}）；本机 uv 为 {release}，跳过离线清单核对'
    try:
        entries = query_catalog(uv, pin.python)
    except PinError as exc:
        return 2, str(exc)
    problem = mismatch(pin, release, entries, require_pin_match=require_pin_match)
    if problem:
        return 1, problem
    return 0, f'uv {release} 可以下载 {catalog_key(entries, pin)}，供 {pin.runs_on} 使用'


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--uv', default='uv')
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--staged', action='store_true')
    parser.add_argument('--skip-when-uv-differs', action='store_true')
    parser.add_argument('--workflow', type=Path, default=WORKFLOW)
    parser.add_argument('--python-version-file', type=Path, default=PYTHON_VERSION_FILE)
    parser.add_argument('--require-pin-match', action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args(argv)
    code, message = check(
        args.uv,
        args.workflow,
        args.python_version_file,
        require_pin_match=args.require_pin_match,
        staged=args.staged,
        root=args.root,
        skip_when_uv_differs=args.skip_when_uv_differs,
    )
    print(message, file=sys.stderr if code else sys.stdout)
    return code


def _token(line: str) -> str:
    raw = line.split(':', 1)[1].strip()
    raw = raw.split('#', 1)[0].strip()
    return raw.strip("'\"")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except OSError as exc:
        raise PinError(f'无法读取 {path}: {exc}') from exc


def _read_staged(root: Path, relpath: str) -> str:
    try:
        completed = subprocess.run(
            ['git', 'show', f':{relpath}'],
            cwd=root, check=False, capture_output=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PinError(f'无法从暂存区读取 {relpath}: {exc}') from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode('utf-8', 'replace').strip()
        raise PinError(detail or f'暂存区缺少 {relpath}')
    try:
        return completed.stdout.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise PinError(f'暂存区 {relpath} 不是有效 UTF-8: {exc}') from exc


def _run(uv: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            [uv, *args], check=False, capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PinError(f'无法执行 {uv}: {exc}') from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise PinError(detail or f'{uv} 退出码 {completed.returncode}')
    return completed


if __name__ == '__main__':
    raise SystemExit(main())
