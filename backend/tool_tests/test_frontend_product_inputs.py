"""Fingerprint and publication preflight without a build or service."""
import subprocess

import pytest

from ops import frontend_release
from tools.dev import frontend_preview_runtime as runtime


WORKSPACE = 'apps/frontend/pnpm-workspace.yaml'
PATCH = 'apps/frontend/patches/grid.patch'
BROWSER_CHECK = 'tools/dev/frontend_preview_browser_check.py'


@pytest.mark.parametrize('name', [WORKSPACE, PATCH, BROWSER_CHECK])
def test_added_changed_and_deleted_inputs_invalidate_the_right_fingerprints(tmp_path, monkeypatch, name):
    monkeypatch.setattr(runtime, 'ROOT', tmp_path)
    item = tmp_path / name
    item.parent.mkdir(parents=True)
    initial_frontend = runtime.product_sources(frontend_only=True)
    initial_product = runtime.product_sources()

    item.write_text('first input', encoding='utf-8')
    original_frontend = runtime.product_sources(frontend_only=True)
    original_product = runtime.product_sources()
    assert original_product.keys() - initial_product.keys() == {name}
    assert (original_frontend != initial_frontend) is (name != BROWSER_CHECK)

    item.write_text('changed input', encoding='utf-8')
    assert runtime.product_sources()[name] != original_product[name]
    assert (runtime.product_sources(frontend_only=True) != original_frontend) is (name != BROWSER_CHECK)

    item.unlink()
    assert runtime.product_sources() == initial_product
    assert runtime.product_sources(frontend_only=True) == initial_frontend


@pytest.mark.parametrize(('name', 'change'), [
    (WORKSPACE, 'modified'),
    (PATCH, 'added'),
    (BROWSER_CHECK, 'deleted'),
])
def test_release_preflight_refuses_uncommitted_declared_inputs(tmp_path, name, change):
    item = tmp_path / name
    item.parent.mkdir(parents=True, exist_ok=True)
    item.write_text('initial\n', encoding='utf-8')
    subprocess.run(['git', 'init', '-q'], cwd=tmp_path, check=True, capture_output=True)
    if change != 'added':
        subprocess.run(['git', 'add', '--', name], cwd=tmp_path, check=True, capture_output=True)
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=t@example.invalid', 'commit', '-q', '-m', 'init'],
                       cwd=tmp_path, check=True, capture_output=True)
    if change == 'modified':
        item.write_text('changed\n', encoding='utf-8')
    elif change == 'deleted':
        item.unlink()
    with pytest.raises(RuntimeError, match='尚未提交'):
        frontend_release.require_committed_product(tmp_path)
