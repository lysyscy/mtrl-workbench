"""Behavioral tests for ops/frontend_release.py without touching live services or .env."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ops import frontend_release as release


def _make_build(directory: Path, body: str = "v1", *, base: str = "/app/") -> Path:
    (directory / "assets").mkdir(parents=True, exist_ok=True)
    (directory / "index.html").write_text(f'<script src="{base}assets/main.js"></script>{body}', encoding="utf-8")
    (directory / "assets/main.js").write_text(body, encoding="utf-8")
    return directory


def _init_git_repo(root: Path) -> str:
    (root / "apps/frontend/src").mkdir(parents=True, exist_ok=True)
    (root / "apps/frontend/index.html").write_text("<div id='root'></div>\n", encoding="utf-8")
    (root / "apps/frontend/src/main.ts").write_text("export {};\n", encoding="utf-8")
    for cmd in (["init", "-q"], ["add", "--", "apps/frontend"],
                ["-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "init"]):
        subprocess.run(["git", *cmd], cwd=root, check=True, capture_output=True, encoding="utf-8")
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, encoding="utf-8").stdout.strip()


def test_require_committed_product_blocks_dirty_and_accepts_clean(tmp_path):
    head = _init_git_repo(tmp_path)
    assert release.require_committed_product(tmp_path) == (head, head[:12])
    (tmp_path / "GLOSSARY.md").write_text("unrelated\n", encoding="utf-8")
    assert release.require_committed_product(tmp_path) == (head, head[:12])
    (tmp_path / "apps/frontend/src/main.ts").write_text("export const x = 1;\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="尚未提交"):
        release.require_committed_product(tmp_path)


def test_validate_build_dir_checks_app_base_and_index(tmp_path):
    valid = _make_build(tmp_path / "good", "ok", base="/app/")
    assert release.validate_build_dir(valid) == (valid / "index.html").read_bytes()
    with pytest.raises(ValueError, match="/preview/"):
        release.validate_build_dir(_make_build(tmp_path / "preview", "bad", base="/preview/"))
    missing = tmp_path / "missing"
    (missing / "assets").mkdir(parents=True)
    with pytest.raises(ValueError, match="index.html"):
        release.validate_build_dir(missing)


def test_atomic_env_update_preserves_other_secrets_and_crlf(tmp_path):
    env_path = tmp_path / ".env"
    original = (
        "# comment\r\nDATABASE_URL=postgresql://secret@127.0.0.1/db\r\n"
        'FRONTEND_APP_DIR="D:/old/release"\r\nSESSION_SECRET=keep-me\r\nPRINTER_IPP_URL=ipp://192.168.1.9/ipp/print\r\n'
    ).encode("utf-8")
    env_path.write_bytes(original)
    prev_val, prev_line = release.update_frontend_app_dir(env_path, tmp_path / "new/rel")
    assert prev_val == "D:/old/release"
    updated = env_path.read_bytes()
    assert b"DATABASE_URL=postgresql://secret@127.0.0.1/db\r\n" in updated
    assert b"SESSION_SECRET=keep-me\r\nPRINTER_IPP_URL=ipp://192.168.1.9/ipp/print\r\n" in updated
    assert release.read_frontend_app_dir(env_path) == (tmp_path / "new/rel").as_posix()
    release.update_frontend_app_dir(env_path, prev_val, raw_line=prev_line)
    assert env_path.read_bytes() == original


@pytest.mark.parametrize("failure_mode", ["start", "probe"])
def test_apply_release_rolls_back_env_and_restarts_on_failure(tmp_path, failure_mode):
    old_dir = _make_build(tmp_path / "var/frontend/releases/111111111111", "old")
    new_dir = _make_build(tmp_path / "var/frontend/releases/222222222222", "new")
    env_path = tmp_path / ".env"
    original = f'SESSION_SECRET=keep\r\nFRONTEND_APP_DIR="{old_dir.as_posix()}"\r\n'.encode("utf-8")
    env_path.write_bytes(original)
    calls, fail_once = [], {"start": failure_mode == "start"}

    def fake_control(_name: str, action: str, _wait: float) -> None:
        calls.append(action)
        if action == "start" and fail_once["start"]:
            fail_once["start"] = False
            raise RuntimeError("service failed to start")

    fake_get = lambda path: httpx.Response(200) if path == "/healthz" else httpx.Response(200, content=b"stale-html")
    with pytest.raises(RuntimeError):
        release.apply_release(tmp_path, new_dir, "2" * 40, wait_sec=0.02, service_control=fake_control, http_get=fake_get)
    assert env_path.read_bytes() == original
    assert calls[0] == "stop" and calls[-1] == "start"
    assert not (tmp_path / "var/state/frontend-release/current.json").exists()


def test_apply_release_prunes_older_releases_keeping_active_and_previous(tmp_path):
    releases = tmp_path / "var/frontend/releases"
    r1, r2, r3 = (_make_build(releases / (c * 12), f"v{c}") for c in ("1", "2", "3"))
    for idx, d in enumerate((r1, r2, r3), start=1):
        os.utime(d, (1000 + idx, 1000 + idx))
    env_path = tmp_path / ".env"
    env_path.write_text(f"FRONTEND_APP_DIR={r2.as_posix()}\n", encoding="utf-8")
    calls: list[str] = []

    def fake_get(path: str) -> httpx.Response:
        if path == "/healthz":
            return httpx.Response(200)
        return httpx.Response(200, content=(Path(release.read_frontend_app_dir(env_path)) / "index.html").read_bytes())

    result = release.apply_release(tmp_path, r3, "3" * 40, wait_sec=0.1,
                                   service_control=lambda _n, a, _w: calls.append(a), http_get=fake_get)
    assert result["status"] == "published" and result["pruned"] == ["1" * 12]
    assert not r1.exists() and r2.is_dir() and r3.is_dir() and calls == ["stop", "start"]
    receipt = json.loads((tmp_path / "var/state/frontend-release/current.json").read_text(encoding="utf-8"))
    assert receipt["commit"] == "3" * 40 and receipt["release_dir"] == r3.resolve().as_posix()
    assert release.prune_releases(releases, r3, r3) == [] and r2.is_dir() and r3.is_dir()


def test_publish_check_only_writes_nothing_to_disk(tmp_path, monkeypatch, capsys):
    head = _init_git_repo(tmp_path)
    (tmp_path / ".env").write_text("FRONTEND_APP_DIR=D:/existing/rel\n", encoding="utf-8")
    monkeypatch.setattr(release, "ROOT", tmp_path)
    assert release.main(["publish", "--check-only"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "checked" and payload["commit"] == head and payload["current_frontend_app_dir"] == "D:/existing/rel"
    assert not (tmp_path / ".scratch").exists() and not (tmp_path / "var").exists()


def test_non_admin_publish_builds_then_elevates_apply_dir(tmp_path, monkeypatch, capsys):
    head = _init_git_repo(tmp_path)
    built = _make_build(tmp_path / "var/frontend/releases" / head[:12], "built")
    elevated_scripts: list[str] = []

    def fake_run_ps(script: str) -> subprocess.CompletedProcess[str]:
        elevated_scripts.append(script)
        # Parse --result-file path from the Start-Process ArgumentList and simulate child writing success JSON
        marker = "--result-file "
        idx = script.index(marker) + len(marker)
        tail = script[idx:]
        result_file = Path(tail.split("'", 1)[0].strip().strip('"'))
        result_file.write_text(
            json.dumps({"ok": True, "status": "published", "commit": head, "release_dir": built.as_posix()}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(["powershell.exe"], 0, stdout="0\n", stderr="")

    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "build_release", lambda _r, _s: built)
    monkeypatch.setattr(release, "is_admin", lambda: False)
    monkeypatch.setattr(release, "_run_ps", fake_run_ps)
    assert release.main(["publish"]) == 0
    assert len(elevated_scripts) == 1
    assert "-WorkingDirectory" in elevated_scripts[0]
    assert "--apply-dir" in elevated_scripts[0] and "--commit" in elevated_scripts[0]
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["status"] == "published"


def test_build_release_republish_same_sha_preserves_existing_dir(tmp_path, monkeypatch):
    sha12 = "abcdef123456"
    existing = _make_build(tmp_path / "var/frontend/releases" / sha12, "live-v1")
    existing_index_before = (existing / "index.html").read_bytes()

    def fake_run(cmd, **_kwargs):
        out_dir = Path(cmd[cmd.index("--outDir") + 1])
        _make_build(out_dir, "rebuilt-v2")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(release.shutil, "which", lambda name: "pnpm.cmd" if name == "pnpm.cmd" else None)
    monkeypatch.setattr(release.subprocess, "run", fake_run)
    new_dir = release.build_release(tmp_path, sha12)
    assert new_dir != existing.resolve()
    assert new_dir.name.startswith(f"{sha12}-")
    assert existing.is_dir() and (existing / "index.html").read_bytes() == existing_index_before
    assert b"rebuilt-v2" in (new_dir / "index.html").read_bytes()


@pytest.mark.parametrize(
    "env_content",
    [
        None,
        "SESSION_SECRET=only\n",
        "FRONTEND_APP_DIR=D:/a\nFRONTEND_APP_DIR=D:/b\n",
        "FRONTEND_APP_DIR=D:/a\n  FRONTEND_APP_DIR=D:/b\n",
        "FRONTEND_APP_DIR=D:/a\nfrontend_app_dir=D:/b\n",
        "FRONTEND_APP_DIR=D:/a\nexport frontend_app_dir=D:/b\n",
    ],
)
def test_invalid_frontend_app_dir_fails_in_check_only_and_before_stop(tmp_path, monkeypatch, capsys, env_content):
    head = _init_git_repo(tmp_path)
    env_path = tmp_path / ".env"
    if env_content is not None:
        env_path.write_text(env_content, encoding="utf-8")
    monkeypatch.setattr(release, "ROOT", tmp_path)
    assert release.main(["publish", "--check-only"]) == 1
    err_payload = json.loads(capsys.readouterr().err)
    assert err_payload["ok"] is False and err_payload["error"]

    new_dir = _make_build(tmp_path / "var/frontend/releases" / head[:12], "new")
    service_calls: list[str] = []
    with pytest.raises(RuntimeError):
        release.apply_release(
            tmp_path,
            new_dir,
            head,
            wait_sec=0.05,
            service_control=lambda _n, action, _w: service_calls.append(action),
            http_get=lambda _p: httpx.Response(200),
        )
    assert service_calls == []


def test_elevate_propagates_child_error_json_via_result_file(tmp_path, monkeypatch, capsys):
    captured_result_path: list[Path] = []

    def fake_run_ps(script: str) -> subprocess.CompletedProcess[str]:
        assert f"-WorkingDirectory '{tmp_path}'" in script
        marker = "--result-file "
        idx = script.index(marker) + len(marker)
        result_file = Path(script[idx:].split("'", 1)[0].strip().strip('"'))
        captured_result_path.append(result_file)
        result_file.write_text(
            json.dumps({"ok": False, "status": "failed", "error": "boom-from-child"}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(["powershell.exe"], 0, stdout="1\n", stderr="")

    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "_run_ps", fake_run_ps)
    code = release.elevate(["-B", "ops/frontend_release.py", "publish", "--apply-dir", "x", "--commit", "abc"])
    assert code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    err_payload = json.loads(captured.err)
    assert err_payload["ok"] is False and err_payload["error"] == "boom-from-child"
    assert len(captured_result_path) == 1 and not captured_result_path[0].exists()


def test_apply_release_rollback_failure_preserves_original_error(tmp_path):
    old_dir = _make_build(tmp_path / "var/frontend/releases/111111111111", "old")
    new_dir = _make_build(tmp_path / "var/frontend/releases/222222222222", "new")
    env_path = tmp_path / ".env"
    original = f"FRONTEND_APP_DIR={old_dir.relative_to(tmp_path).as_posix()}\n".encode("utf-8")
    env_path.write_bytes(original)
    stop_count = 0

    def fake_control(_name: str, action: str, _wait: float) -> None:
        nonlocal stop_count
        if action == "stop":
            stop_count += 1
            if stop_count == 2:
                raise RuntimeError("rollback stop failed")

    fake_get = lambda path: httpx.Response(200) if path == "/healthz" else httpx.Response(200, content=b"wrong")
    with pytest.raises(RuntimeError) as exc_info:
        release.apply_release(tmp_path, new_dir, "2" * 40, wait_sec=0.02, service_control=fake_control, http_get=fake_get)
    msg = str(exc_info.value)
    assert "HTTP 探活超时" in msg
    assert "rollback error:" in msg
    assert "rollback stop failed" in msg
    assert env_path.read_bytes() == original


@pytest.mark.parametrize(
    "extra_args",
    [
        ["--apply-dir", "existing"],
        ["--apply-dir", "existing", "--commit", "a" * 40],
        ["--result-file", "out.json"],
        ["--apply-dir", "existing", "--commit", "a" * 40, "--result-file", "out.json"],
    ],
)
def test_check_only_rejects_apply_dir_and_result_file_without_side_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    extra_args: list[str],
) -> None:
    _init_git_repo(tmp_path)
    env_path = tmp_path / ".env"
    original_env = b"FRONTEND_APP_DIR=D:/existing/rel\r\n"
    env_path.write_bytes(original_env)
    result_file = tmp_path / "out.json"
    resolved_args = [
        str(result_file) if arg == "out.json" else str(tmp_path / "existing") if arg == "existing" else arg
        for arg in extra_args
    ]
    calls: list[str] = []
    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "build_release", lambda *_a, **_k: calls.append("build"))
    monkeypatch.setattr(release, "elevate", lambda *_a, **_k: calls.append("elevate") or 0)
    monkeypatch.setattr(release, "apply_release", lambda *_a, **_k: calls.append("apply") or {})

    assert release.main(["publish", "--check-only", *resolved_args]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    err_payload = json.loads(captured.err)
    assert err_payload["ok"] is False and "--check-only" in err_payload["error"]
    assert calls == []
    assert not result_file.exists()
    assert env_path.read_bytes() == original_env
    assert not (tmp_path / "var").exists()


def test_publish_check_only_does_not_refresh_git_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    head = _init_git_repo(tmp_path)
    (tmp_path / ".env").write_text("FRONTEND_APP_DIR=D:/existing/rel\n", encoding="utf-8")
    tracked = tmp_path / "apps/frontend/src/main.ts"
    stat = tracked.stat()
    os.utime(tracked, (stat.st_atime + 60, stat.st_mtime + 60))
    index_path = tmp_path / ".git/index"
    index_before = index_path.read_bytes()

    monkeypatch.setattr(release, "ROOT", tmp_path)
    assert release.main(["publish", "--check-only"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["commit"] == head
    assert index_path.read_bytes() == index_before


@pytest.mark.parametrize(
    ("raw_line", "expected_dir", "expect_bom"),
    [
        (b'  frontend_app_dir = "D:/rel/one" # active\r\n', "D:/rel/one", False),
        (b"\xef\xbb\xbfexport frontend_app_dir='D:/rel/two' # note\r\n", "D:/rel/two", True),
    ],
)
def test_env_parses_indented_lowercase_export_and_updates_canonically(
    tmp_path: Path,
    raw_line: bytes,
    expected_dir: str,
    expect_bom: bool,
) -> None:
    env_path = tmp_path / ".env"
    original = raw_line + b"SESSION_SECRET=keep\r\n"
    env_path.write_bytes(original)
    assert release.read_frontend_app_dir(env_path) == expected_dir

    prev_val, prev_line = release.update_frontend_app_dir(env_path, "D:/rel/new")
    assert prev_val == expected_dir
    updated = env_path.read_bytes()
    expected_prefix = b"\xef\xbb\xbfFRONTEND_APP_DIR=D:/rel/new\r\n" if expect_bom else b"FRONTEND_APP_DIR=D:/rel/new\r\n"
    assert updated == expected_prefix + b"SESSION_SECRET=keep\r\n"

    release.update_frontend_app_dir(env_path, prev_val, raw_line=prev_line)
    assert env_path.read_bytes() == original


def test_apply_release_parses_inline_comment_and_preserves_real_previous_release(tmp_path: Path) -> None:
    releases = tmp_path / "var/frontend/releases"
    r1, r2, r3 = (_make_build(releases / (c * 12), f"v{c}") for c in ("1", "2", "3"))
    for idx, directory in enumerate((r1, r2, r3), start=1):
        os.utime(directory, (1000 + idx, 1000 + idx))
    env_path = tmp_path / ".env"
    env_path.write_text('FRONTEND_APP_DIR="var/frontend/releases/111111111111" # active\r\n', encoding="utf-8")
    assert release.read_frontend_app_dir(env_path) == "var/frontend/releases/111111111111"

    def fake_get(path: str) -> httpx.Response:
        if path == "/healthz":
            return httpx.Response(200)
        return httpx.Response(200, content=(Path(release.read_frontend_app_dir(env_path)) / "index.html").read_bytes())

    result = release.apply_release(
        tmp_path,
        r3,
        "3" * 40,
        wait_sec=0.1,
        service_control=lambda _n, _a, _w: None,
        http_get=fake_get,
    )
    assert result["pruned"] == ["2" * 12]
    assert r1.is_dir() and not r2.exists() and r3.is_dir()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows cmd fake pnpm fixture")
def test_build_release_captures_pnpm_output_and_preserves_dot_tmp_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sha12 = "abcdef123456"
    dot_tmp = _make_build(tmp_path / "var/frontend/releases" / f"{sha12}.tmp", "live-dot-tmp")
    dot_tmp_index = (dot_tmp / "index.html").read_bytes()
    (tmp_path / ".env").write_text(f"FRONTEND_APP_DIR={dot_tmp.as_posix()}\n", encoding="utf-8")

    builder = tmp_path / "fake_pnpm.py"
    builder.write_text(
        "import os, pathlib, sys\n"
        "print('noisy-pnpm-stdout')\n"
        "print('noisy-pnpm-stderr', file=sys.stderr)\n"
        "if os.environ.get('FAKE_PNPM_FAIL') == '1':\n"
        "    raise SystemExit(7)\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--outDir') + 1])\n"
        "(out / 'assets').mkdir(parents=True, exist_ok=True)\n"
        "(out / 'index.html').write_text('<script src=\"/app/assets/main.js\"></script>ok', encoding='utf-8')\n",
        encoding="utf-8",
    )
    fake_pnpm = tmp_path / "fake_pnpm.cmd"
    fake_pnpm.write_text(f'@echo off\r\n"{sys.executable}" "{builder}" %*\r\n', encoding="utf-8")
    monkeypatch.setattr(release.shutil, "which", lambda name: str(fake_pnpm) if name == "pnpm.cmd" else None)

    built = release.build_release(tmp_path, sha12)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    assert built.is_dir() and built != dot_tmp.resolve()
    assert dot_tmp.is_dir() and (dot_tmp / "index.html").read_bytes() == dot_tmp_index

    monkeypatch.setenv("FAKE_PNPM_FAIL", "1")
    with pytest.raises(RuntimeError) as exc_info:
        release.build_release(tmp_path, sha12)
    err_msg = str(exc_info.value)
    assert "exit=7" in err_msg and "noisy-pnpm-stderr" in err_msg and "noisy-pnpm-stdout" in err_msg
    assert dot_tmp.is_dir() and (dot_tmp / "index.html").read_bytes() == dot_tmp_index
    leftovers = list((tmp_path / "var/frontend/releases").glob(f".{sha12}-build-*"))
    assert leftovers == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell service probe")
def test_control_service_nonexistent_error_has_no_clixml() -> None:
    with pytest.raises(RuntimeError) as exc_info:
        release.control_service("mtrl-nonexistent-service-for-test-99999", "stop", 1)
    msg = str(exc_info.value)
    assert msg and "#< CLIXML" not in msg and "CLIXML" not in msg


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1 wrapper check")
def test_server_ctl_publish_check_only_with_stderr_redirection_returns_clean_exit_code(tmp_path: Path) -> None:
    source_venv = Path(sys.executable).parent.parent
    fake_venv = tmp_path / "backend/.venv"
    (fake_venv / "Scripts").mkdir(parents=True)
    shutil.copy2(source_venv / "pyvenv.cfg", fake_venv / "pyvenv.cfg")
    shutil.copy2(source_venv / "Scripts/python.exe", fake_venv / "Scripts/python.exe")
    (tmp_path / "ops").mkdir(parents=True)
    (tmp_path / "ops/frontend_release.py").write_text(
        "import json, sys\n"
        "assert '--check-only' in sys.argv\n"
        "print(json.dumps({'ok': False, 'status': 'failed', 'error': 'missing .env'}), file=sys.stderr)\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    ctl = Path(__file__).resolve().parents[2] / "ops/server_ctl.ps1"
    ps_cmd = (
        f"$out = & '{ctl}' -Action publish -CheckOnly -RepoRoot '{tmp_path}' 2>&1; "
        "$code = $LASTEXITCODE; "
        "Write-Output ($out -join \"`n\"); "
        "Write-Output \"EXIT=$code\""
    )
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-OutputFormat", "Text", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    combined = res.stdout + res.stderr
    assert "RemoteException" not in combined
    assert "EXIT=1" in res.stdout
    assert "missing .env" in combined


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1 Show-FrontendDir check")
@pytest.mark.parametrize(
    ("env_text", "expected"),
    [
        ('FRONTEND_APP_DIR="var/frontend/releases/111111111111" # active\r\n', "var/frontend/releases/111111111111"),
        ("  export frontend_app_dir = 'D:/rel/two' # comment\r\n", "D:/rel/two"),
        ("FRONTEND_APP_DIR=D:/first\r\nfrontend_app_dir=D:/second # trailing\r\n", "D:/second"),
    ],
)
def test_server_ctl_show_frontend_dir_strips_quotes_and_inline_comments(
    tmp_path: Path,
    env_text: str,
    expected: str,
) -> None:
    (tmp_path / ".env").write_text(env_text, encoding="utf-8")
    ctl = Path(__file__).resolve().parents[2] / "ops/server_ctl.ps1"
    ps_cmd = (
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        f"$ast = [System.Management.Automation.Language.Parser]::ParseFile('{ctl}', [ref]$null, [ref]$null); "
        "$fn = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Show-FrontendDir' }, $true); "
        "function Line([string]$m) { Write-Output $m }; "
        f"$RepoRoot = '{tmp_path}'; "
        "Invoke-Expression $fn.Extent.Text; "
        "Show-FrontendDir"
    )
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-OutputFormat", "Text", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    assert res.stdout.strip() == f"前端目录：{expected}"


def test_try_hot_reload_publishes_without_service_restart_and_prunes(tmp_path: Path) -> None:
    releases = tmp_path / "var/frontend/releases"
    r1, r2, r3 = (_make_build(releases / (c * 12), f"v{c}") for c in ("1", "2", "3"))
    for idx, d in enumerate((r1, r2, r3), start=1):
        os.utime(d, (1000 + idx, 1000 + idx))
    env_path = tmp_path / ".env"
    env_path.write_text(f"FRONTEND_APP_DIR={r2.as_posix()}\n", encoding="utf-8")

    def fake_get(path: str) -> httpx.Response:
        if path == "/healthz":
            return httpx.Response(200)
        return httpx.Response(200, content=(Path(release.read_frontend_app_dir(env_path)) / "index.html").read_bytes())

    result = release.try_hot_reload(tmp_path, r3, "3" * 40, wait_sec=0.1, http_get=fake_get)
    assert result is not None
    assert result["status"] == "published" and result["mode"] == "hot-reload"
    assert result["pruned"] == ["1" * 12]
    assert not r1.exists() and r2.is_dir() and r3.is_dir()


def test_try_hot_reload_restores_env_when_running_service_stays_stale(tmp_path: Path) -> None:
    old_dir = _make_build(tmp_path / "var/frontend/releases/111111111111", "old")
    new_dir = _make_build(tmp_path / "var/frontend/releases/222222222222", "new")
    env_path = tmp_path / ".env"
    original = f"FRONTEND_APP_DIR={old_dir.as_posix()}\r\n".encode("utf-8")
    env_path.write_bytes(original)

    def stale_get(path: str) -> httpx.Response:
        if path == "/healthz":
            return httpx.Response(200)
        return httpx.Response(200, content=(old_dir / "index.html").read_bytes())

    result = release.try_hot_reload(tmp_path, new_dir, "2" * 40, wait_sec=0.05, http_get=stale_get)
    assert result is None
    assert env_path.read_bytes() == original
    assert not (tmp_path / "var/state/frontend-release/current.json").exists()
