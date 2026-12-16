"""uv 版本钉必须带有 backend-ty 运行器能下载的 CPython。"""

from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
_SPEC = spec_from_file_location('uv_python_pin', ROOT / 'tools/audit/uv_python_pin.py')
assert _SPEC is not None and _SPEC.loader is not None
pincheck = module_from_spec(_SPEC)
sys.modules[_SPEC.name] = pincheck
_SPEC.loader.exec_module(pincheck)

BROKEN = """\
jobs:
  backend-ty:
    runs-on: windows-2025
    steps:
      - uses: astral-sh/setup-uv@0123456789abcdef0123456789abcdef01234567 # v10.3.3
        with:
          version: '0.13.10'
"""
WINDOWS = {
    'key': 'cpython-3.15.3-windows-x86_64-none',
    'version': '3.15.3',
    'os': 'windows',
    'arch': 'x86_64',
    'implementation': 'cpython',
}


def test_empty_catalog_rejects_the_december_2026_pin_pair():
    pin = pincheck.Pin('0.13.10', '3.15.3', 'windows-2025', 'windows', 'x86_64')
    message = pincheck.mismatch(pin, '0.13.10', [], require_pin_match=True)
    assert message is not None
    assert '0.13.10' in message
    assert '3.15.3' in message
    assert 'windows-2025' in message


def test_windows_download_satisfies_the_runner():
    pin = pincheck.Pin('0.13.15', '3.15.3', 'windows-2025', 'windows', 'x86_64')
    assert pincheck.mismatch(pin, '0.13.15', [WINDOWS], require_pin_match=True) is None
    assert pincheck.catalog_key([WINDOWS], pin) == 'cpython-3.15.3-windows-x86_64-none'


def test_linux_download_does_not_cover_the_windows_runner():
    pin = pincheck.Pin('0.13.15', '3.15.3', 'windows-2025', 'windows', 'x86_64')
    linux = {**WINDOWS, 'key': 'cpython-3.15.3-linux-x86_64-gnu', 'os': 'linux'}
    assert pincheck.mismatch(pin, '0.13.15', [linux], require_pin_match=True) is not None


def test_query_must_use_the_uv_pin_from_the_workflow():
    pin = pincheck.Pin('0.13.15', '3.15.3', 'windows-2025', 'windows', 'x86_64')
    message = pincheck.mismatch(pin, '0.13.10', [WINDOWS], require_pin_match=True)
    assert message is not None
    assert '0.13.10' in message and '0.13.15' in message


def test_workflow_parser_reads_setup_uv_and_runner():
    assert pincheck.parse_workflow(BROKEN) == ('0.13.10', 'windows-2025')


@pytest.mark.parametrize('workflow', [
    BROKEN.replace('    steps:', '  other-job:\n    steps:'),
    BROKEN.replace('        with:', '      - uses: actions/checkout@v5\n        with:'),
    BROKEN.replace('        with:', '        with:\n          enable-cache: false\n        env:'),
], ids=['another-job', 'another-step', 'outside-with'])
def test_setup_uv_cannot_borrow_a_version(workflow):
    with pytest.raises(pincheck.PinError):
        pincheck.parse_workflow(workflow)


def test_repository_pins_name_a_supported_runner():
    pin = pincheck.load_pin(pincheck.WORKFLOW, pincheck.PYTHON_VERSION_FILE)
    assert pin.runs_on == 'windows-2025'
    assert (pin.os_name, pin.arch) == ('windows', 'x86_64')
    assert pin.uv == '0.13.15'
    assert pin.python == '3.15.3'


def test_partial_python_pin_is_rejected():
    with pytest.raises(pincheck.PinError):
        pincheck.python_version('3.15\n')


def test_unknown_runner_fails_closed(tmp_path):
    workflow = tmp_path / 'backend-checks.yml'
    workflow.write_text(BROKEN.replace('windows-2025', 'ubuntu-24.04'), encoding='utf-8')
    python_file = tmp_path / '.python-version'
    python_file.write_text('3.15.3\n', encoding='utf-8')
    with pytest.raises(pincheck.PinError, match='ubuntu-24.04'):
        pincheck.load_pin(workflow, python_file)


def test_cp1252_console_can_print_the_report():
    env = os.environ.copy()
    env.pop('PYTHONUTF8', None)
    env['PYTHONIOENCODING'] = 'cp1252'
    result = subprocess.run(
        [sys.executable, str(ROOT / 'tools/audit/uv_python_pin.py')],
        env=env, capture_output=True, check=False,
    )
    assert b'UnicodeEncodeError' not in result.stderr
    assert result.returncode in {0, 1, 2}


def test_workflow_uv_can_download_pinned_python():
    uv = shutil.which('uv')
    pin = pincheck.load_pin(pincheck.WORKFLOW, pincheck.PYTHON_VERSION_FILE)
    release = pincheck.uv_release(uv) if uv else ''
    if uv is None or release != pin.uv:
        if os.environ.get('GITHUB_ACTIONS') == 'true':
            raise AssertionError(f'CI uv is {release or "missing"}, workflow pins {pin.uv}')
        pytest.skip(f'local uv is {release or "missing"}, workflow pins {pin.uv}')
    code, message = pincheck.check(
        uv, pincheck.WORKFLOW, pincheck.PYTHON_VERSION_FILE, require_pin_match=True,
    )
    assert code == 0, message


def test_staged_mode_reads_index_not_working_tree(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    subprocess.run(['git', 'init', '--initial-branch=trunk'], cwd=repo, check=True, capture_output=True)
    workflow = repo / '.github' / 'workflows' / 'backend-checks.yml'
    workflow.parent.mkdir(parents=True)
    workflow.write_text(BROKEN.replace('0.13.10', '0.13.15'), encoding='utf-8')
    python_file = repo / 'backend' / '.python-version'
    python_file.parent.mkdir(parents=True)
    python_file.write_text('3.15\n', encoding='utf-8')
    subprocess.run(
        ['git', 'add', '--', '.github/workflows/backend-checks.yml', 'backend/.python-version'],
        cwd=repo, check=True, capture_output=True,
    )
    python_file.write_text('3.15.3\n', encoding='utf-8')
    code, message = pincheck.check(
        'missing-uv-binary', workflow, python_file,
        require_pin_match=True, staged=True, root=repo, skip_when_uv_differs=True,
    )
    assert code == 2
    assert '3.15' in message

    subprocess.run(['git', 'add', '--', 'backend/.python-version'], cwd=repo, check=True, capture_output=True)
    python_file.write_text('broken\n', encoding='utf-8')
    code, message = pincheck.check(
        'missing-uv-binary', workflow, python_file,
        require_pin_match=True, staged=True, root=repo, skip_when_uv_differs=True,
    )
    assert code == 0
    assert '跳过离线清单核对' in message


def test_skip_when_uv_differs_allows_different_local_uv_version(monkeypatch, tmp_path):
    workflow = tmp_path / 'backend-checks.yml'
    workflow.write_text(BROKEN.replace('0.13.10', '0.13.15'), encoding='utf-8')
    python_file = tmp_path / '.python-version'
    python_file.write_text('3.15.3\n', encoding='utf-8')
    monkeypatch.setattr(pincheck, 'uv_release', lambda uv: '0.14.0')
    code, message = pincheck.check(
        'uv', workflow, python_file,
        require_pin_match=True, skip_when_uv_differs=True,
    )
    assert code == 0
    assert '0.14.0' in message
