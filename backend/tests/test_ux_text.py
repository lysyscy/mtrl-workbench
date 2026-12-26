"""后端用户可见消息的静态守卫；技术细节保留在运行日志。"""

from __future__ import annotations

import ast
import functools
import re
from pathlib import Path

_CODE_SHAPES: tuple[tuple[str, str], ...] = (
    (r"（R\d+）", "需求编号 —— 真例：按钮「从付款域引用（R8）」"),
    (r"（D\d+）", "决策代号 —— 真例：「（决策 D9）」"),
    (r"（决策\s?[A-Z]?\d+", "决策代号（带「决策」二字的写法）—— 真例：「（决策 2）」"),
    (r"DEV-[A-Z]-\d+", "工程决定代号 —— 真例：`DEV-J-01` / `DEV-P-07`"),
    (r"（ENT-\d+）", "实体编号 —— 真例：「发票子表（ENT-07）」"),
    (r"（API-0\d）", "接口代号（**只认带全角括号的** —— 数据表那种 `api:'API-01'` 写法不管）"),
    (r"链路\s?[ABC]", "内部叫法 —— 真例：卡头「待人工建档（链路 A · 多仓库）」"),
)

_DOC_SHAPES: tuple[tuple[str, str], ...] = (
    (r"ops[/\\]", "工程侧底账目录（`ops/…` / `ops\\…`）"),
    (r"见\s*ops", "同上（「见 ops …」这种写法）"),
    (r"\.codebuddy", "治理层目录名"),
    (r"artifacts[/\\]", "产物目录名"),
    (r"tools[/\\]", "工具目录名"),
    (r"\.md\b", "内部文档扩展名"),
)


_APP_DIR = Path(__file__).resolve().parents[1] / "app"


@functools.lru_cache(maxsize=1)
def _parsed_sources() -> list[tuple[Path, str, ast.Module]]:
    sources = []
    for path in sorted(_APP_DIR.rglob("*.py")):
        src = path.read_text(encoding="utf-8")
        sources.append((path, src, ast.parse(src)))
    return sources


def _backend_user_strings() -> list[tuple[str, int, str]]:
    """后端 `app/**/*.py` 里**会拼进回执 / 报错 / 说明**的字符串常量 ⇒ `(件, 行号, 值)`。

    ⚠️ 三条边界（都是**量出来的**，⛔ 别放宽也别无谓收紧）：
      ① **跳过"裸字符串语句"**（module / class / function 的 docstring ＋ **属性 docstring** ＋
         拿字符串当注释的老写法）—— 那些值**无处可去**，不是上屏文字
         （实测：不收这一条，会在 `mod03_notice/service.py` 的 `files:` 属性文档上**假阳一次**）；
      ② **代号被反引号包住 ⇒ 不算** —— 本仓「工程侧笔记」一律用反引号包标识符
         （真例：守卫表 `FORBIDDEN_TEXTS` 的墓碑值「（业务上无此数据，`DEV-R-03`）」—— 那张表本身就是"这些串**不许出现**"）；
         而用户面上写代号**从不加反引号**（清掉的那 9 处无一例外）；
      ③ 注释 **AST 根本看不见** ⇒ 不用管。
    """
    out: list[tuple[str, int, str]] = []
    for p, _, tree in _parsed_sources():
        skip: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Expr) and isinstance(node.value, (ast.Constant, ast.JoinedStr)):
                for sub in ast.walk(node.value):
                    if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                        skip.add(id(sub))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
                out.append((p.relative_to(_APP_DIR.parent.parent).as_posix(), node.lineno, node.value))
    return out


def test_后端的用户可见串里也不许出现工程代号():
    """⭐ `TAIL-211`（2026-10-01）：**把"工程代号混进用户可见文字"这一类也罩住后端**（守则 §2.5 / §3.1）。

    ⚠️ **为什么必须补**：本件上面那几条源码扫查（`**` / 工程代号 / 工程侧文件名）**靶全是壳源码** ——
       而后端**同样**会把串拼上屏（域自报文案 / `MustReportError` / 回执块标题）。
       `TAIL-210` 第 3 批改词那轮当场撞到 **3 例**（`（API-06）` · `链路 A` · `（M5 未开工）`）：
       前两例就在后端 —— **已顺手清掉，但当时没有任何判据兜住** ⇒ 这就是本条的来历。
    ⚠️ **立判据当场又抓出 9 处**（量法 = `历史文案扫描`）：`（决策 1 兜底）` ·
       `（决策 2：…）`×2 · `（DEV-P-04）` · `（链路 A）` · `（API-05）`×2 · `（R1）` ·
       以及 `report_export/resources.py` 那句给用户看的 `_RETRY` 里写着的 `docs/reference/template-export.md`
       ＋ 交付面 / 仓内两条路径；对应单次补丁已完成。
    ⚠️ **能证伪**：往任一后端**字符串**里写 `（R99）` ⇒ 本件必红（自证见 `历史反例验证` 的 `T5`）。
       ⛔ 写进**注释 / docstring**、或把代号**用反引号包住** ⇒ 不红（那两种都是工程侧记法）。
    """
    bad: list[str] = []
    for rel, lineno, v in _backend_user_strings():
        stripped = re.sub(r"`[^`]*`", "", v)          # 反引号段 = 工程侧记号 ⇒ 不算
        for pat, why in _CODE_SHAPES + _DOC_SHAPES:
            if re.search(pat, stripped):
                bad.append(f"{rel}:{lineno}  [{why}]  {stripped[:90]}")
                break
    assert not bad, (
        "**后端**拼给用户的串里出现了**工程代号 / 工程侧文件名**（守则 §2.5 / §3.1）：\n  "
        + "\n  ".join(bad)
        + "\n⇒ 直接删掉它（⛔ 别改判据）；`§节号` 与 `MOD-xx` 编号**不在此列**。"
    )




#: ⭐ `TAIL-212`（2026-10-01）：**异常类名 / 原始报错串只许进运行日志**（守则 §3.1 / §3.7）。
#: ⚠️ **唯一例外** = **执行记录**（`error_message=`）—— 它是排障面，判据钉着"失败要留下原因"
#:    （`test_acc_inv_fetch`：`"boom" in rec.error_message`）。
_EXC_TECH = ("type(exc).__name__", "type(e).__name__")
_EXC_ALLOW = ("logger.", "getLogger(", "log_exc(", "human_reason(", "error_message=")
_EXC_EXEMPT = {_APP_DIR / "core" / "errors.py"}     # 技术串的**出口**自己（`log_exc` 就写在那儿）


def _cached_source_segment(lines: list[bytes], node) -> str:
    """AST列号按UTF-8字节切片；每件预拆源码，保持get_source_segment语义。"""
    if (getattr(node, 'end_lineno', None) is None or
            getattr(node, 'end_col_offset', None) is None or not hasattr(node, 'lineno')):
        return ""
    a, b = node.lineno - 1, node.end_lineno - 1
    if a == b:
        return lines[a][node.col_offset:node.end_col_offset].decode('utf-8')
    return (lines[a][node.col_offset:] + b''.join(lines[a + 1:b]) +
            lines[b][:node.end_col_offset]).decode('utf-8')


def _exception_class_hits(src: str, tree: ast.Module) -> list[int]:
    """原扫描范围和逐行例外不变，只把重复全源码拆行移出节点循环。"""
    lines = src.splitlines()
    # 只按Python解析器的CR/LF拆行，FF与Unicode分隔符仍留在源码行里。
    source_lines = [m.group().encode('utf-8') for m in re.finditer(r'[^\r\n]*(?:\r\n|\n|\r|$)', src)]
    skip: set[int] = set()
    for node in ast.walk(tree):
        # 裸表达式语句（值**无处可去**）⇒ 与 `_backend_user_strings()` 的第 ① 条同口径，跳过
        # ⚠️ 要连**子孙一起跳** —— 只跳 `node.value` 的话，里面那个 `type(exc).__name__`
        #    节点仍会被 `walk` 单独访问到（2026-10-01 自证 `③″` 当场抓到：假红）。
        if isinstance(node, ast.Expr) and not isinstance(node.value, ast.Constant):
            skip.add(id(node))            # ⚠️ 连**语句节点自己**一起跳（`Expr` 的 segment 就是整句）
            for sub in ast.walk(node.value):
                skip.add(id(sub))
    hit: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):        # 普通字符串 / docstring：值里没有运行期信息
            continue
        if id(node) in skip:
            continue
        seg = _cached_source_segment(source_lines, node)
        if not any(k in seg for k in _EXC_TECH):
            continue
        a = getattr(node, "lineno", None)
        assert a is not None
        b = getattr(node, "end_lineno", None) or a
        span = "\n".join(lines[a - 1:b])
        if any(k in span for k in _EXC_ALLOW):
            continue
        hit.add(a)
    return sorted(hit)


def test_用户可见串里不许拼异常原文():
    """⭐⭐ `TAIL-212`（2026-10-01）：**异常类名 / 原始报错串不许拼进用户可见文案**（守则 §3.1 / §3.7）。

    **为什么补**：真例（同日"技术串"收尾一路撞到）—— `mod02_i8/client.py` 把
    「i8 接口 `<路径>` 返回 HTTP `<状态码>`：`<响应原文前 200 字>`」拼进异常**直接上屏**；
    `fetch_task.degrade*` 把 `RuntimeError: …` 拼进回执；`report_export/resources.py` 把模板
    **文件路径 ＋ 两条 SHA256** 塞进报错 ⇒ 用户拿到它**不知道该干什么**（§3.7 要"人话 ＋ 下一步"，它两条都不满足）。
    实测这一类在 `backend/app` 还余 **23 处 / 15 件**（量法 = 搜 `type(exc).__name__`）。

    ⚠️ **判法**（三条都是**刻意**这么定的）：
      ① 走 **AST**（表达式节点的 `get_source_segment`）⇒ **注释与 docstring 天然看不见**
         —— 本件头部那条教训（手写词法状态机被注释带偏、报出 130 多条假阳性）在这儿同样适用；
      ② **逐行白名单**：`logger.` / `log_exc(` / `human_reason(` ＝ 技术串**该去的地方**；
         `error_message=` ＝ **执行记录**（排障面，有判据钉着"要有原因"）；
      ③ 出口件 `app/core/errors.py` 自己豁免（`log_exc` 的实现就在那儿，天经地义）。
    ⚠️ **能证伪**：在任一**非日志、非 `error_message`**的行写 `f"失败：{type(exc).__name__}: {exc}"` ⇒ 本件必红；
       ⛔ 写进**注释 / docstring** ⇒ 不红（自证见 `历史反例验证` 的 `T6`）。
    """
    bad: list[str] = []
    for p, src, tree in _parsed_sources():
        if p in _EXC_EXEMPT:
            continue
        rel = p.relative_to(_APP_DIR.parent.parent).as_posix()
        bad += [f"{rel}:{ln}" for ln in _exception_class_hits(src, tree)]
    assert not bad, (
        "**用户可见的串**里拼了**异常的类名 / 原文**（守则 §3.1 细节不上屏 / §3.7 人话＋下一步）：\n  "
        + "\n  ".join(bad)
        + "\n⇒ 改走 `app/core/errors.py` 的 `human_reason(人话前缀, exc)`"
          "（它返回人话 ＋ 下一步，细节自己记进运行日志）；"
          "⛔ `error_message=`（执行记录）是唯一例外。"
    )


#: ⭐⭐ `TAIL-220`（2026-10-02 · **架构走查候选③**）：**原始异常正文**（`{exc}`）拼进用户可见串 ——
#: 上面那条**只挡类名**（`type(exc).__name__`）⇒ 这一类**落在它射程之外**（＝"有判据 ≠ 这一类被管着"）。
#: ⚠️ **口径（判据的边界，写在这里免得含糊）**：
#:   · **放行** = 该 `except` 的类型是「**我们自己的**」异常（见 `_EXC_OURS`）—— 本仓约定：`AppError` 家族
#:     与 `MoneyError` / **我们主动抛的** `ValueError`，其 `message` **必须是人话**
#:     （`core/errors.py` 头部那句「`message` 会原样呈给用户，务必写清"发生了什么"」）⇒ 把人话再拼一次**不算技术串**；
#:   · **报红** = 该 `except` 是**外来的**（`Exception` / `JSONDecodeError` / `ArithmeticError` / `OSError`…）
#:     ⇒ 原文（英文、带路径 / 行列号）直接甩给用系统的人看，两条都不满足 §3.7。
#:   ⚠️ **已知边界**：`except ValueError` 一律按"我们的"放行 —— 哪天把**库抛的** `ValueError` 拼上屏，
#:     本判据**看不见**（机器判不出"谁抛的"）⇒ 那一层靠 review；
#:     ⛔ 但**别为了堵这个把判据放宽成"一律报红"** —— 会当场假红 8 处人话（2026-10-02 量过，见
#:     `work/10-designs/设计-架构候选3-异常原文-20261002.md`）。
_EXC_OURS = ("MustReportError", "MoneyError", "MRE", "AppError", "NotConfiguredError",
             "ExternalServiceError", "DataConflictError", "DataIntegrityError", "ValueError")
#: 异常惯用变量名（只认这些 —— 免得把别的同名变量算进来）
_EXC_VARS = {"exc", "e", "err", "error", "_exc"}


def _except_map(tree) -> dict:
    """行号 ⇒ `(异常类型名, as 变量名)`；⚠️ **嵌套 `except` 内层赢**（按覆盖范围**从小到大**写入 ⇒ 后写的覆盖先写的）。"""

    spans: list[tuple[int, int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        tname = ast.unparse(node.type) if node.type is not None else "Exception"
        start = node.lineno
        end = max((getattr(n, "end_lineno", None) or getattr(n, "lineno", None) or start
                   for n in ast.walk(node)), default=start)
        spans.append((end - start, start, tname, node.name or ""))
    out: dict = {}
    for size, start, tname, var in sorted(spans):
        for ln in range(start, start + size + 1):
            out[ln] = (tname, var)
    return out


def test_用户可见串里不许拼异常正文():
    """⭐ `TAIL-220`（2026-10-02）：**原始异常正文**不许拼进用户可见文案（守则 §3.1 / §3.7）。

    这条覆盖原`异常正文（`{exc}`）。收发结存导出曾通过 `problems` 把 XML 解析异常显示给用户。
    ⚠️ 另有一处是**量法误报**、判据必须放行的：`mod06_proc/router.py` 的 `except ValueError`
    —— `mech_ui.parse_mech_values` 抛的是**我们自己写的人话**（`「辅材」不是数字：'abc'`）。

    ⚠️ **能证伪**：任一处 `except Exception as exc:` 里写 `f"失败：{exc}"` ⇒ 本件必红；
       而写在 `except MustReportError` / `error_message=` 那一行 ⇒ **不红**。
    """
    import re as _re

    bad: list[str] = []
    for p, src, tree in _parsed_sources():
        if p in _EXC_EXEMPT:
            continue
        lines = src.splitlines()
        hof = _except_map(tree)
        skip: set[int] = set()
        for node in ast.walk(tree):
            # 裸表达式语句（值**无处可去**）⇒ 与上面那条同口径，跳过（含子孙）
            if isinstance(node, ast.Expr) and not isinstance(node.value, ast.Constant):
                skip.add(id(node))
                for sub in ast.walk(node.value):
                    skip.add(id(sub))
        for node in ast.walk(tree):
            names: set[str] = set()
            if isinstance(node, ast.JoinedStr):                     # f"…{exc}…"
                for part in node.values:
                    if isinstance(part, ast.FormattedValue) and isinstance(part.value, ast.Name):
                        names.add(part.value.id)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr == "format":                 # "…{0}".format(exc)
                names |= {kw.value.id for kw in node.keywords if isinstance(kw.value, ast.Name)}
                names |= {a.id for a in node.args if isinstance(a, ast.Name)}
            else:
                continue
            names &= _EXC_VARS
            if not names or id(node) in skip:
                continue
            a, b = node.lineno, node.end_lineno or node.lineno
            tname, hvar = hof.get(a, ("", ""))
            if hvar not in names:                 # ⛔ 不是"这个 except 的那个变量"⇒ 不算
                continue
            parts = set(_re.findall(r"[A-Za-z_][A-Za-z_0-9]*", tname))
            if parts and all(x in _EXC_OURS for x in parts):        # 我们自己的异常 ⇒ message 本就是人话
                continue
            span = "\n".join(lines[a - 1:b])                        # ⚠️ 查**整行 span**（与上面那条同口径）
            if any(k in span for k in _EXC_ALLOW):
                continue
            bad.append(f"{p.relative_to(_APP_DIR.parent.parent).as_posix()}:{a}  [except {tname}]")
    assert not bad, (
        "**用户可见的串**里拼了**原始异常正文**（守则 §3.1 细节不上屏 / §3.7 人话＋下一步）：\n  "
        + "\n  ".join(bad)
        + "\n⇒ 改走 `app/core/errors.py` 的 `human_reason(人话前缀, exc, next_step=…)`"
          "（返回人话 ＋ 下一步，细节自己进运行日志）；"
          "\n⚠️ 若这一处的异常**本来就是我们自己抛的人话**（`AppError` 家族 / `MoneyError` / 我们抛的 "
          "`ValueError`）⇒ 它该被放行 —— 那种情形**修判据、别改代码**（见本件 `_EXC_OURS`）。"
    )
