"""Build, switch, verify, and prune production /app React releases."""
from __future__ import annotations

import argparse
import base64
from collections.abc import Callable
import ctypes
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from dotenv import dotenv_values
import httpx

ROOT = next(
    (p for p in Path(__file__).resolve().parents if (p / "backend/pyproject.toml").is_file() or (p / ".git").exists()),
    Path(__file__).resolve().parents[1],
)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.dev.frontend_preview_runtime import product_inputs  # noqa: E402

FRONTEND_DIR_RE = re.compile(rb"(?mi)^(?:\xef\xbb\xbf)?[ \t]*(?:export[ \t]+)?FRONTEND_APP_DIR[ \t]*=[^\r\n]*")
SERVICE_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]+$")
PS_PREAMBLE = "$ProgressPreference = 'SilentlyContinue'; [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false);"


def git(*args: str, root: Path | None = None) -> str:
    return subprocess.run(
        ["git", "--no-optional-locks", *args],
        cwd=root or ROOT,
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()


def require_committed_product(root: Path | None = None) -> tuple[str, str]:
    repo = Path(root) if root is not None else ROOT
    roots, files = product_inputs()
    dirty = git("status", "--porcelain=v1", "-uall", "--", *roots, *files, root=repo)
    if dirty:
        raise RuntimeError(f"产品源码尚未提交，先固定待发布版本:\n{dirty}")
    commit = git("rev-parse", "HEAD", root=repo)
    return commit, commit[:12]


def validate_build_dir(directory: Path) -> bytes:
    target, index = Path(directory), Path(directory) / "index.html"
    if not index.is_file() or not (target / "assets").is_dir():
        raise ValueError("构建目录缺少 index.html 或 assets/")
    raw = index.read_bytes()
    html = raw.decode("utf-8")
    if "/app/assets/" not in html or "/preview/" in html:
        raise ValueError("构建基址须为 /app/，不得包含 /preview/")
    return raw


def _allocate_release_dir(releases: Path, sha12: str) -> Path:
    base = releases / sha12
    if not base.exists():
        return base
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    candidate = releases / f"{sha12}-{stamp}"
    counter = 1
    while candidate.exists():
        candidate = releases / f"{sha12}-{stamp}-{counter}"
        counter += 1
    return candidate


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(text.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def build_release(root: Path, sha12: str) -> Path:
    pnpm = shutil.which("pnpm.cmd") or shutil.which("pnpm")
    if not pnpm:
        raise RuntimeError("未找到 pnpm")
    releases = root / "var/frontend/releases"
    releases.mkdir(parents=True, exist_ok=True)
    tmp_dir = releases / f".{sha12}-build-{uuid4().hex[:8]}"
    tmp_dir.mkdir(exist_ok=False)
    try:
        res = subprocess.run(
            [pnpm, "--dir", str(root / "apps/frontend"), "build", "--outDir", str(tmp_dir)],
            cwd=root,
            env={**os.environ, "MTRL_FRONTEND_BASE": "/app/"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if res.returncode != 0:
            detail = "\n".join(part.strip() for part in (res.stderr, res.stdout) if part and part.strip())
            tail = detail[-2000:] if len(detail) > 2000 else detail
            raise RuntimeError(f"前端构建失败 (exit={res.returncode}): {tail or '无输出'}")
        validate_build_dir(tmp_dir)
        release_dir = _allocate_release_dir(releases, sha12)
        os.replace(tmp_dir, release_dir)
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    return release_dir.resolve()


def _extract_dir(matched_line: bytes) -> str:
    parsed = dotenv_values(stream=io.StringIO(matched_line.decode("utf-8-sig")))
    normalized = {k.upper(): v for k, v in parsed.items()}
    val = normalized.get("FRONTEND_APP_DIR")
    return val if val is not None else ""


def read_frontend_app_dir(env_path: Path) -> str:
    if not env_path.is_file():
        raise RuntimeError(f"缺少配置文件: {env_path}")
    raw = env_path.read_bytes()
    matches = list(FRONTEND_DIR_RE.finditer(raw))
    if len(matches) != 1:
        raise RuntimeError(f"须在 {env_path} 中明确配置一次 FRONTEND_APP_DIR（当前匹配 {len(matches)} 处）")
    return _extract_dir(matches[0].group())


def update_frontend_app_dir(env_path: Path, new_dir: Path | str, *, raw_line: bytes | None = None) -> tuple[str, bytes]:
    original = env_path.read_bytes()
    matches = list(FRONTEND_DIR_RE.finditer(original))
    if len(matches) != 1:
        raise RuntimeError(f"须在 {env_path} 中明确配置一次 FRONTEND_APP_DIR（当前匹配 {len(matches)} 处）")
    prev_line = matches[0].group()
    prefix = b"\xef\xbb\xbf" if prev_line.startswith(b"\xef\xbb\xbf") else b""
    replacement = raw_line if raw_line is not None else prefix + b"FRONTEND_APP_DIR=" + Path(new_dir).as_posix().encode("utf-8")
    updated = FRONTEND_DIR_RE.sub(lambda _: replacement, original, count=1)
    fd, tmp = tempfile.mkstemp(prefix=".env-frontend-", dir=env_path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
        shutil.copymode(env_path, tmp)
        os.replace(tmp, env_path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return _extract_dir(prev_line), prev_line


def _run_ps(script: str) -> subprocess.CompletedProcess[str]:
    full_script = (
        f"{PS_PREAMBLE}\n"
        f"try {{\n{script}\n}} catch {{\n"
        "[Console]::Error.WriteLine($_.Exception.Message)\n"
        "exit 1\n}"
    )
    encoded = base64.b64encode(full_script.encode("utf-16-le")).decode("ascii")
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-OutputFormat", "Text", "-EncodedCommand", encoded],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def control_service(service_name: str, action: str, wait_sec: float) -> None:
    if not SERVICE_NAME_RE.fullmatch(service_name):
        raise ValueError(f"非法服务名: {service_name}")
    target, cmd = ("Stopped", "Stop-Service") if action == "stop" else ("Running", "Start-Service")
    res = _run_ps(
        f"$ErrorActionPreference='Stop';$s=Get-Service -Name '{service_name}';"
        f"if($s.Status -ne '{target}'){{{cmd} -Name '{service_name}';"
        f"$s.WaitForStatus('{target}',[TimeSpan]::FromSeconds({max(1, int(wait_sec))}))}}"
    )
    if res.returncode != 0:
        raise RuntimeError(f"服务 {action} 失败: {(res.stderr or res.stdout).strip()}")


def is_admin() -> bool:
    windll = getattr(ctypes, "windll", None)
    return bool(windll and windll.shell32.IsUserAnAdmin())


def elevate(args: list[str]) -> int:
    fd, raw_result_path = tempfile.mkstemp(prefix="mtrl-frontend-release-", suffix=".json")
    os.close(fd)
    result_path = Path(raw_result_path)
    result_path.unlink(missing_ok=True)
    child_args = [*args, "--result-file", str(result_path)]
    exe = "'" + str(sys.executable).replace("'", "''") + "'"
    workdir = "'" + str(ROOT).replace("'", "''") + "'"
    cmdline = "'" + subprocess.list2cmdline(child_args).replace("'", "''") + "'"
    try:
        res = _run_ps(
            f"$ErrorActionPreference='Stop';$p=Start-Process -FilePath {exe} -WorkingDirectory {workdir} "
            f"-ArgumentList {cmdline} -Verb RunAs -WindowStyle Hidden -Wait -PassThru;Write-Output $p.ExitCode"
        )
        if res.returncode != 0:
            raise RuntimeError(f"UAC 提权失败: {(res.stderr or res.stdout).strip()}")
        code = int((res.stdout.strip() or "1").splitlines()[-1])
        output = result_path.read_text(encoding="utf-8").strip() if result_path.is_file() else ""
        if output:
            print(output, file=sys.stdout if code == 0 else sys.stderr)
        elif code != 0:
            print(
                json.dumps(
                    {"ok": False, "status": "failed", "error": f"提权子进程异常退出 (exit={code})"},
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
        return code
    finally:
        result_path.unlink(missing_ok=True)


def try_hot_reload(
    root: Path,
    release_dir: Path,
    commit: str,
    *,
    wait_sec: float = 2.0,
    http_get: Callable[[str], httpx.Response] | None = None,
) -> dict[str, object] | None:
    """Switch a running service's /app release in-place without NSSM restart when supported."""
    env_path = root / ".env"
    if not env_path.is_file():
        return None
    expected_index = validate_build_dir(release_dir)
    prev_val = read_frontend_app_dir(env_path)
    prev_dir = (root / prev_val).resolve() if prev_val else None

    def _check_live(getter: Callable[[str], httpx.Response]) -> bool:
        try:
            return getter("/healthz").status_code == 200
        except (httpx.HTTPError, OSError):
            return False

    def _attempt(getter: Callable[[str], httpx.Response]) -> dict[str, object] | None:
        if not _check_live(getter):
            return None
        _, prev_line = update_frontend_app_dir(env_path, release_dir.resolve())
        try:
            probe_http(expected_index, min(wait_sec, 2.0), get=getter)
        except RuntimeError:
            update_frontend_app_dir(env_path, prev_val, raw_line=prev_line)
            return None
        removed: list[str] = []
        try:
            removed = prune_releases(root / "var/frontend/releases", release_dir, prev_dir)
        except OSError as exc:
            print(f"清理旧发布目录失败: {exc}", file=sys.stderr)
        receipt = root / "var/state/frontend-release/current.json"
        payload = {
            "commit": commit,
            "release_dir": release_dir.resolve().as_posix(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "mode": "hot-reload",
        }
        _atomic_write_text(receipt, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return {"status": "published", **payload, "pruned": removed, "receipt": receipt.as_posix()}

    if http_get is not None:
        return _attempt(http_get)
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=0.5, trust_env=False) as client:
        return _attempt(client.get)


def probe_http(expected_index: bytes, wait_sec: float, *, get: Callable[[str], httpx.Response] | None = None) -> None:
    if get is None:
        with httpx.Client(base_url="http://127.0.0.1:8000", timeout=3, trust_env=False) as client:
            probe_http(expected_index, wait_sec, get=client.get)
            return
    deadline, last = time.monotonic() + wait_sec, "尚未收到响应"
    while True:
        try:
            if get("/healthz").status_code != 200:
                raise ValueError("/healthz 未返回 200")
            resp = get("/app")
            if resp.status_code != 200 or resp.content != expected_index:
                raise ValueError("/app 未返回目标 index.html")
            return
        except (httpx.HTTPError, ValueError) as exc:
            last = str(exc)
            if time.monotonic() >= deadline:
                raise RuntimeError(f"HTTP 探活超时: {last}") from None
            time.sleep(min(0.05, max(0.01, wait_sec)))


def prune_releases(releases_dir: Path, active: Path, previous: Path | None = None) -> list[str]:
    if not releases_dir.is_dir():
        return []
    dirs = [p.resolve() for p in releases_dir.iterdir() if p.is_dir()]
    keep = {active.resolve()} | ({previous.resolve()} if previous and previous.resolve() in dirs else set())
    if len(keep) < 2:
        keep.update(sorted((d for d in dirs if d not in keep), key=lambda p: p.stat().st_mtime, reverse=True)[: 2 - len(keep)])
    removed = [d.name for d in sorted(dirs) if d not in keep]
    for name in removed:
        shutil.rmtree(releases_dir / name)
    return removed


def apply_release(
    root: Path, release_dir: Path, commit: str, *, service_name: str = "mtrl-workbench-server",
    wait_sec: float = 20, service_control: Callable[[str, str, float], None] | None = None,
    http_get: Callable[[str], httpx.Response] | None = None,
) -> dict[str, object]:
    expected_index, env_path, ctrl = validate_build_dir(release_dir), root / ".env", service_control or control_service
    prev_val = read_frontend_app_dir(env_path)
    prev_dir = (root / prev_val).resolve() if prev_val else None
    prev_line: bytes | None = None
    stopped, switched = False, False
    try:
        ctrl(service_name, "stop", wait_sec)
        stopped = True
        _, prev_line = update_frontend_app_dir(env_path, release_dir.resolve())
        switched = True
        ctrl(service_name, "start", wait_sec)
        probe_http(expected_index, wait_sec, get=http_get)
    except BaseException as exc:
        rb_errors: list[str] = []
        if switched and prev_line is not None:
            try:
                ctrl(service_name, "stop", wait_sec)
            except Exception as rb_exc:
                rb_errors.append(f"stop: {rb_exc}")
            try:
                update_frontend_app_dir(env_path, prev_val, raw_line=prev_line)
            except Exception as rb_exc:
                rb_errors.append(f"restore .env: {rb_exc}")
        if stopped:
            try:
                ctrl(service_name, "start", wait_sec)
            except Exception as rb_exc:
                rb_errors.append(f"start: {rb_exc}")
        if rb_errors:
            raise RuntimeError(f"{exc} (rollback error: {'; '.join(rb_errors)})") from exc
        raise
    removed: list[str] = []
    try:
        removed = prune_releases(root / "var/frontend/releases", release_dir, prev_dir)
    except OSError as exc:
        print(f"清理旧发布目录失败: {exc}", file=sys.stderr)
    receipt = root / "var/state/frontend-release/current.json"
    payload = {"commit": commit, "release_dir": release_dir.resolve().as_posix(), "finished_at": datetime.now(timezone.utc).isoformat()}
    _atomic_write_text(receipt, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return {"status": "published", **payload, "pruned": removed, "receipt": receipt.as_posix()}


def _emit(payload: dict[str, object], *, result_file: Path | None, is_error: bool = False) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    if result_file is not None:
        _atomic_write_text(result_file, text + "\n")
    print(text, file=sys.stderr if is_error else sys.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["publish"])
    parser.add_argument("--service-name", default="mtrl-workbench-server")
    parser.add_argument("--wait-sec", type=int, default=20)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--restart", action="store_true", help="强制通过重启服务切换，跳过零停机热切换")
    parser.add_argument("--apply-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--commit", help=argparse.SUPPRESS)
    parser.add_argument("--result-file", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not 1 <= args.wait_sec <= 120:
        parser.error("--wait-sec 须在 1 至 120 之间")
    result_file = None if args.check_only else args.result_file
    try:
        if args.check_only and (args.apply_dir is not None or args.result_file is not None):
            raise ValueError("--check-only 不得与 --apply-dir 或 --result-file 同时使用")
        if args.apply_dir is None:
            commit, sha12 = require_committed_product(ROOT)
            if args.check_only:
                _emit(
                    {
                        "ok": True,
                        "status": "checked",
                        "commit": commit,
                        "short_commit": sha12,
                        "current_frontend_app_dir": read_frontend_app_dir(ROOT / ".env"),
                        "target_release_dir": _allocate_release_dir(ROOT / "var/frontend/releases", sha12).as_posix(),
                    },
                    result_file=None,
                )
                return 0
            release_dir = build_release(ROOT, sha12)
            if not args.restart:
                hot = try_hot_reload(ROOT, release_dir, commit, wait_sec=min(args.wait_sec, 2.0))
                if hot is not None:
                    _emit({"ok": True, **hot}, result_file=result_file)
                    return 0
        else:
            if not args.commit:
                raise ValueError("--apply-dir 须配合 --commit 使用")
            release_dir, commit = args.apply_dir.resolve(), args.commit
        if not is_admin():
            if args.apply_dir is not None:
                raise RuntimeError("未取得管理员权限，未执行服务操作")
            return elevate(
                [
                    "-B",
                    "-X",
                    "utf8",
                    str(Path(__file__).resolve()),
                    "publish",
                    "--service-name",
                    args.service_name,
                    "--wait-sec",
                    str(args.wait_sec),
                    "--apply-dir",
                    str(release_dir),
                    "--commit",
                    commit,
                ]
            )
        result = apply_release(ROOT, release_dir, commit, service_name=args.service_name, wait_sec=args.wait_sec)
        _emit({"ok": True, **result}, result_file=result_file)
        return 0
    except Exception as exc:
        _emit(
            {"ok": False, "status": "failed", "error": str(exc), "reason": str(exc)},
            result_file=result_file,
            is_error=True,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
