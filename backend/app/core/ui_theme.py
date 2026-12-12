"""工作台主题调色板与样式生成（单一真源，不依赖任何业务包）。"""

from __future__ import annotations

DEFAULT_THEME = "松绿"

# 外部约束: THEME-DEF BEGIN（tests/test_theme.py 解析色值定义区边界）
THEME_SEEDS: dict[str, dict[str, str]] = {
    DEFAULT_THEME: {
        "--bg": "#edf3f0", "--sf": "#ffffff", "--sf2": "#f2f7f5", "--sf3": "#e6efeb",
        "--tx": "#182c26", "--tx2": "#304640", "--mut": "#4c625b", "--mut2": "#526a61",
        "--on": "#ffffff",
        "--bd": "#cfddd7", "--bd2": "#e0e9e4", "--bd3": "#6b8177",
        "--pri": "#0c6b61", "--pri-d": "#09544c", "--pri-l": "#e6f2ee",
        "--pri-bd": "#98c5bc", "--pri-hl": "#4d9a90",
        "--sb": "#0b221d", "--sb-bd": "#28453e", "--sb-hd": "#f4faf7",
        "--sb-tx": "#d9e9e2", "--sb-mut": "#a9c1b7", "--sb-dis": "#a9c1b7",
        "--sb-hover": "#15352c", "--sb-on": "#17483d", "--sb-on-hl": "#effbf6",
        "--toast-bg": "#0b221d", "--code-bg": "#ffffff",
        "--row-hover": "#edf6f2", "--sel": "#c5e7dc", "--th-hover": "#ddeae4",
        "--ex-bg": "#f2f7f5", "--hl": "#f3eedf", "--hl-hover": "#ebdfc4",
        "--edit-l": "#f2ecdc", "--edit-bd": "#c8a265", "--void-bg": "#efece8",
        "--draft": "#eef1ea", "--del-line": "#6b8177",
        "--ok": "#215b45", "--ok-d": "#184433", "--ok-l": "#eaf4ed", "--ok-bd": "#b3cdbe",
        "--wn": "#69490c", "--wn-d": "#523808", "--wn-l": "#fcf2db", "--wn-bd": "#ddc58f",
        "--dg": "#962f38", "--dg-d": "#78222a", "--dg-l": "#f9eaea", "--dg-bd": "#e1b6b8",
        "--bl": "#245974", "--bl-d": "#1b4358", "--bl-l": "#ebf4f8", "--bl-bd": "#b5cedc",
        "--in": "#455650", "--in-d": "#32403b", "--in-l": "#eef2f0", "--in-bd": "#bac7c2",
        "--vi": "#5b3b8c", "--vi-d": "#452b6c", "--vi-l": "#f3effa", "--vi-bd": "#cabce3",
        "--mask": "rgba(8, 27, 22, 0.52)",
        "--shadow": "0 1px 2px rgba(8, 27, 22, 0.08)",
        "--shadow-pop": "0 6px 20px rgba(8, 27, 22, 0.14)",
        "--shadow-md": "0 16px 40px rgba(8, 27, 22, 0.2)",
        "--shadow-toast": "0 8px 22px rgba(8, 27, 22, 0.24)",
    },
}
# 外部约束: THEME-DEF END（tests/test_theme.py 解析色值定义区边界）

THEME_SPEC = {
    DEFAULT_THEME: {"scene": "日常录入 · 台账核对", "style": "精工深墨松绿"},
}
REACT_THEME_SPEC = {
    name: {"description": spec["style"], "scene": spec["scene"], "label": name}
    for name, spec in THEME_SPEC.items()
}

GEOMETRY = {
    "--r": "6px", "--r2": "8px",
    "--fs": "'Microsoft YaHei UI','Microsoft YaHei','PingFang SC','Segoe UI',system-ui,sans-serif",
    "--fm": "var(--fs)",
}
REACT_GEOMETRY = {
    "--ui-scheme": "light",
    "--font-ui-size": "13.5",
    "--radius-input": "var(--r)",
    "--radius-card": "var(--r2)",
    "--radius-inner": "var(--r)",
    "--radius-pill": "var(--r)",
    "--motion-fast": "130ms",
}


def theme_name(name: str | None) -> str:
    """未设置、退役或未知的主题名显示为松绿。"""
    return name if name is not None and name in THEME_SEEDS else DEFAULT_THEME


def theme_variables(name: str | None) -> dict[str, str]:
    return {**THEME_SEEDS[theme_name(name)], **GEOMETRY}


def render_theme(name: str | None) -> str:
    body = "\n".join(f"  {key}:{value};" for key, value in theme_variables(name).items())
    return ":root{\n" + body + "\n}\n"


def theme_names() -> list[str]:
    return list(THEME_SEEDS)


def _react_variables(name: str | None) -> dict[str, str]:
    return {**theme_variables(name), **REACT_GEOMETRY}


def theme_choices() -> list[dict]:
    return [
        {"name": name, **spec, "style": spec["description"], "vars": _react_variables(name)}
        for name, spec in REACT_THEME_SPEC.items()
    ]


def render_react_theme(name: str | None) -> str:
    body = "\n".join(f"  {key}:{value};" for key, value in _react_variables(name).items())
    return ":root{\n" + body + "\n  color-scheme:var(--ui-scheme);\n}\n"


THEME_CSS = render_theme(DEFAULT_THEME)

__all__ = [
    "DEFAULT_THEME",
    "GEOMETRY",
    "REACT_GEOMETRY",
    "REACT_THEME_SPEC",
    "THEME_CSS",
    "THEME_SEEDS",
    "THEME_SPEC",
    "render_react_theme",
    "render_theme",
    "theme_choices",
    "theme_name",
    "theme_names",
    "theme_variables",
]
