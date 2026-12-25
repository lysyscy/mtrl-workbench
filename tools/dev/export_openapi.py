"""确定性导出 FastAPI OpenAPI 3.1 JSON（供前端白名单 TS 契约生成使用，不连库）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "backend" / "pyproject.toml").is_file())
BACKEND_DIR = ROOT / "backend"
DEFAULT_OUTPUT = ROOT / "apps" / "frontend" / "openapi.json"


def export_openapi(output_path: Path) -> Path:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from app.main import app

    schema = app.openapi()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    output_path.write_text(rendered, encoding="utf-8", newline="\n")
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export deterministic FastAPI OpenAPI JSON.")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output JSON path (default: {DEFAULT_OUTPUT})",
    )
    args = parser.parse_args(argv)
    out = export_openapi(args.output)
    print(f"Exported OpenAPI schema to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
