"""运行目录边界：统一落盘 .scratch/run-<id>/、相对cwd、越界与收尾。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.audit import workspace_paths as W


def test_run_outputs_close_and_release_work(tmp_path, monkeypatch):
    for key in ('MTRL_RUN_ID', 'MTRL_OUTPUT_DIR', 'MTRL_LIFECYCLE_OUTPUT'):
        monkeypatch.delenv(key, raising=False)
    report = W.output('result.json', root=tmp_path)
    report.write_text('verified', encoding='utf-8')
    work = W.output('private.tmp', kind='work', root=tmp_path)
    work.write_text('temporary', encoding='utf-8')
    run = report.parent.parent
    assert run.parent == (tmp_path / '.scratch').resolve()
    assert run.name.startswith('run-')
    W.close_runs()
    assert (run / 'reports/result.json').read_text(encoding='utf-8') == 'verified'
    assert not (run / 'work').exists()
    assert not (tmp_path / '.artifacts').exists()


def test_output_rejects_path_traversal(tmp_path, monkeypatch):
    import pytest
    for key in ('MTRL_RUN_ID', 'MTRL_OUTPUT_DIR', 'MTRL_LIFECYCLE_OUTPUT'):
        monkeypatch.delenv(key, raising=False)
    for name in ('../secret', 'D:/secret', 'a\\secret'):
        with pytest.raises(ValueError):
            W.output(name, root=tmp_path)
    for bad_id in ('../bad', 'BAD', 'run-'):
        monkeypatch.setenv('MTRL_RUN_ID', bad_id)
        with pytest.raises(ValueError):
            W.output('result.json', root=tmp_path)


def test_runtime_paths_are_absolute_and_separate(monkeypatch, tmp_path):
    from app.core.config import Settings
    from app.core import preview_store
    from app.mod02_i8 import cookie_store, source_cache, wh_cache
    monkeypatch.chdir(tmp_path)
    for name in ('LOGS_DIR', 'ARTIFACTS_DIR'):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None)
    root = Path(__file__).resolve().parents[2]
    assert settings.exports_path == root / 'exports'
    assert settings.logs_path == root / 'var/log'
    assert settings.artifacts_path == root / 'var/data'
    assert preview_store.PREVIEW_DIR == root / 'var/state/import_preview'
    assert cookie_store.CACHE_DIR == root / 'var/state/i8_cookie'
    assert source_cache.DIR == root / 'var/data/i8_source'
    assert wh_cache.CACHE_DIR == root / 'var/cache/i8_warehouse'
