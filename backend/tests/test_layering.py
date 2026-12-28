"""检查 core、业务包、导出层之间的依赖方向及跨包查询。"""

from __future__ import annotations

import ast
import functools
import importlib.util
import re
from collections import Counter
from pathlib import Path


APP = Path(__file__).resolve().parents[1] / "app"
CORE = APP / "core"


@functools.lru_cache(maxsize=None)
def _parse_ast(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _query_targets(tree: ast.Module, own: str, package: str | None = None) -> list[tuple[str, str, int]]:
    """C2：只识别查询目标；typing/domain/where/join 条件不算目标。

    支持类别名、models模块别名及绝对/相对import；返回(函数, 模型, 行)。
    ORM接收者认Session注解、session_scope绑定和本仓s/session约定，普通映射get放行。
    """
    hits = []

    def dotted(node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            base = dotted(node.value)
            return f"{base}.{node.attr}" if base else ""
        return ""

    def resolve(node, aliases):
        name = dotted(node)
        head, _, tail = name.partition('.')
        return aliases.get(head, head) + ('.' + tail if tail else '')

    def selected(node, aliases, statements):
        if isinstance(node, ast.Name):
            return node.id in statements
        if isinstance(node, ast.Call):
            if resolve(node.func, aliases) in ('sqlalchemy.select', 'sqlalchemy.sql.select', 'sqlalchemy.sql.expression.select'):
                return True
            if isinstance(node.func, ast.Attribute):
                return selected(node.func.value, aliases, statements)
        return False

    def visit(node, aliases, sessions, statements, function="<module>"):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            aliases = dict(aliases)
            sessions, statements = set(sessions), set(statements)
            if not isinstance(node, ast.Module):
                function = node.name
            # 函数调用发生在模块加载后；定义之后的模块import同样生效。
            # 各词法作用域先取自己的imports，不能把别的函数局部import混进来。
            def collect(scope):
                for child in ast.iter_child_nodes(scope):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue
                    if isinstance(child, ast.ImportFrom):
                        module = child.module or ''
                        if child.level:
                            module = importlib.util.resolve_name('.' * child.level + module, package or own)
                        for a in child.names:
                            aliases[a.asname or a.name] = f"{module}.{a.name}"
                    elif isinstance(child, ast.Import):
                        for a in child.names:
                            aliases[a.asname or a.name.split('.')[0]] = a.name if a.asname else a.name.split('.')[0]
                    else:
                        collect(child)
            collect(node)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                    if arg.annotation and any(resolve(part, aliases) in ('sqlalchemy.orm.Session', 'sqlalchemy.orm.session.Session')
                                              for part in ast.walk(arg.annotation)):
                        sessions.add(arg.arg)
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    if dotted(node.value) in sessions:
                        sessions.add(target.id)
                    if selected(node.value, aliases, statements):
                        statements.add(target.id)
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if (isinstance(item.context_expr, ast.Call) and isinstance(item.optional_vars, ast.Name)
                        and resolve(item.context_expr.func, aliases) == 'app.core.db.session_scope'):
                    sessions.add(item.optional_vars.id)
        if isinstance(node, ast.Call):
            name = dotted(node.func)
            resolved = resolve(node.func, aliases)
            method = node.func.attr if isinstance(node.func, ast.Attribute) else name
            is_select = resolved in ('sqlalchemy.select', 'sqlalchemy.sql.select', 'sqlalchemy.sql.expression.select')
            receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
            is_session = dotted(receiver) in sessions
            if is_select or (method in ('get', 'query') and is_session) or (method == 'select_from' and selected(receiver, aliases, statements)):
                args = node.args if is_select or method in ('query', 'select_from') else node.args[:1]
                if method == 'get' and not args:
                    args = [kw.value for kw in node.keywords if kw.arg == 'entity']
                models = set()
                for arg in args:
                    for part in ast.walk(arg):
                        ref = dotted(part)
                        first, _, rest = ref.partition('.')
                        ref = aliases.get(first, first) + ('.' + rest if rest else '')
                        match = re.match(r'^(app\.mod\d+_[a-z0-9_]+)\.models\.([A-Z]\w*)(?:\.|$)', ref)
                        if match and match[1] != own:
                            models.add(f"{match[1]}.models.{match[2]}")
                hits.extend((function, model, node.lineno) for model in sorted(models))
        for child in ast.iter_child_nodes(node):
            visit(child, aliases, sessions, statements, function)

    visit(tree, {}, {'s', 'session'}, set())
    return hits


# 按查询处登记（文件、函数、模型）；同处再多一次查询也必须报红。
_ALLOW_C2_BY_DESIGN: dict[tuple[str, str, str], str] = {
    ("mod05_flow/router.py", "api_revoke", "app.mod03_notice.models.PaymentNotice"):
        "撤销付款必须在付款侧同一事务内锁通知书行，从事实重读/确认到撤销流水/重算都保持锁；转手另开事务会破坏临界区",
}


@functools.lru_cache(maxsize=None)
def _scan_c2() -> Counter:
    """只扫app/mod*/**，与C同面；app顶层、home、report_export在面外。

    包数/件数下限防空扫；名单逐条命中由独立判据验证。
    可删除条件：业务包不再接触别包models，规则C足以守住全部直查入口。
    """
    pkgs = sorted(p for p in APP.glob('mod*') if p.is_dir())
    assert len(pkgs) >= 10, '规则 C2 包数不足，扫描面失效'
    files = [(d, p) for d in pkgs for p in _py_files(d)]
    assert len(files) >= 100, '规则 C2 件数不足，扫描面失效'
    found = Counter()
    for d, p in files:
        package = 'app.' + '.'.join(p.parent.relative_to(APP).parts)
        for fn, model, _ in _query_targets(_parse_ast(p), f'app.{d.name}', package):
            found[(p.relative_to(APP).as_posix(), fn, model)] += 1
    return found


def test_C2_不得把别包模型当查询目标():
    allowed = set(_ALLOW_C2_BY_DESIGN)
    extra = {key: n for key, n in _scan_c2().items() if key not in allowed or n != 1}
    assert not extra, f'跨包查询目标必须走主人service；新直查或同处增加查询：{extra}'


def test_C2_按设计的例外逐条命中():
    stale = _ALLOW_C2_BY_DESIGN.keys() - _scan_c2().keys()
    assert not stale, f'C2 名单未被扫出：{stale}'


_LEAF_REGISTRIES: tuple[str, ...] = (
    "export_registry.py",
    "project_lifecycle_registry.py",
    "oil_linkage_registry.py",
    "domain_query_registry.py",
    "payment_enrichment_registry.py",
)
_NON_LEAF_REGISTRIES: frozenset[str] = frozenset({"models_registry.py"})

RE = APP / "report_export"
#: 「直查业务包的表」的形态：`app.modNN_xxx.repository`（含它的子模块）
_BAD_REPO_RE = re.compile(r"^app\.mod\d+_[a-z0-9_]+\.repository($|\.)")

_BAD_TOP = "app.mod"


@functools.lru_cache(maxsize=None)
def _import_targets(path: Path) -> list[tuple[int, tuple[str, ...]]]:
    """→ `[(行号, 这条 import 可能触到的模块路径)]`。

    ⚠️⚠️ **必须把 `from X import Y` 展开成 `X` 与 `X.Y` 两份** —— 这是本仓的**老课**：
       `from app.mod05_flow import repository as flow_repo` 的 `node.module` 只是 `app.mod05_flow`，
       只按 `node.module` 判会**漏掉那条"直查对方表"**（本判据第一版就是这么漏的）。
    ⚠️ 认 `Import` 与 `ImportFrom`（`level == 0`）；`ast.walk` 全树扫 ⇒ **函数内延迟 import 也收**。
    """
    tree = _parse_ast(path)
    out: list[tuple[int, tuple[str, ...]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.append((node.lineno, tuple(a.name for a in node.names)))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                package = ".".join(path.parent.relative_to(APP.parent).parts)
                module = importlib.util.resolve_name("." * node.level + module, package)
            out.append((node.lineno, (module, *(f"{module}.{a.name}" for a in node.names))))
    return out


def _count_touching(path: Path, predicate) -> int:
    """这条文件里有**几条 import 语句**触到了 `predicate` 认的模块（一条语句算一处）。"""
    return sum(1 for _, cands in _import_targets(path) if any(predicate(c) for c in cands))


def _py_files(base: Path) -> list[Path]:
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _mod_imports(path: Path) -> list[str]:
    """一份源码里 import 的**业务顶层包**（`app.modXXXX_*`）—— 去重保序（规则 A 用）。"""
    out: list[str] = []
    for _, cands in _import_targets(path):
        for m in cands:
            if not m.startswith(_BAD_TOP):
                continue
            top = ".".join(m.split(".")[:2])      # app.mod05_flow.repository → app.mod05_flow
            if top not in out:
                out.append(top)
    return out


# ------------------------------------------------------------------------- 规则 A


@functools.lru_cache(maxsize=None)
def _scan_a() -> dict[tuple[str, str], int]:
    """→ `{(文件名, 业务顶层包): 次数}`（⛔ 只扫源文件）。"""
    found: dict[tuple[str, str], int] = {}
    files = _py_files(CORE)
    assert len(files) >= 8, f"`{CORE}` 下只扫到 {len(files)} 个 `.py` —— 路径变了，规则 A 已失效"
    for p in files:
        for top in _mod_imports(p):
            found[(p.name, top)] = found.get((p.name, top), 0) + 1
    return found


def test_A_core_不得反向依赖业务包():
    assert not _scan_a()


# ------------------------------------------------------------------------- 规则 B


def _is_export_layer(m: str) -> bool:
    return m == "app.report_export" or m.startswith("app.report_export.")


@functools.lru_cache(maxsize=None)
def _scan_b() -> dict[str, int]:
    """→ `{相对 `backend/app` 的路径: 该件里 `import app.report_export*` 的次数}`。"""
    found: dict[str, int] = {}
    mods = sorted(p for p in APP.glob("mod*") if p.is_dir())
    assert len(mods) >= 10, f"`{APP}` 下只扫到 {len(mods)} 个 `mod*` 包 —— 路径变了，规则 B 已失效"
    for d in mods:
        for p in _py_files(d):
            n = _count_touching(p, _is_export_layer)
            if n:
                found[p.relative_to(APP).as_posix()] = n
    return found


def test_B_业务包不得直接_import_导出层():
    assert not _scan_b()


def test_B2_注册表必须是叶子件():
    """全部解环 `*_registry.py`（除 `models_registry.py`）⛔ 不得 `import` 任何 `app.*`。

    ⭐ 为什么单立一条（它是规则 B/E 的**反绕过**那一半）：注册表一旦 import 了业务包或导出层，
       「业务 → 注册表 → 业务」就是**换了个名字的同一个环** ⇒ 填表的事只许在装配层 `*_bindings.py`。
    """
    discovered = sorted(
        p.name for p in APP.glob("*_registry.py") if p.name not in _NON_LEAF_REGISTRIES
    )
    assert set(_LEAF_REGISTRIES) <= set(discovered), (
        f"预期叶子注册表缺失：{sorted(set(_LEAF_REGISTRIES) - set(discovered))}"
    )
    violations: list[str] = []
    for name in discovered:
        reg_path = APP / name
        for ln, cands in _import_targets(reg_path):
            for m in cands:
                if m == "app" or m.startswith("app."):
                    violations.append(f"{name}:L{ln}: {m}")
    assert not violations, (
        "解环注册表是**绝对叶子件**（业务包 import 它们）⇒ ⛔ 不许 import 任何 `app.*`：\n  "
        + "\n  ".join(violations)
        + "\n  ⇒ 要填表请改对应的 `*_bindings.py`（装配层）。"
    )


#: 业务侧"按名取"的写法：`EXP.get("<名>")`（`EXP` 是各调用点给 `export_registry` 起的名）
_GET_RE = re.compile(r'\bEXP\.get\("([a-z0-9_]+)"\)')


def test_B3_业务按名取的每个名字都必须在绑定表里():
    """规则 B 的**另一半**：业务写的名字必须与装配层那张表对得上。

    ⭐ 为什么必须有：注册表的失败是**运行期**的（某条导出端点第一次被点到才炸）⇒ 光靠
       `get()` 报错要等线上才发现。本判据把它提前到**每轮 pytest**。
    """
    from app import export_bindings as bindings

    used: set[str] = set()
    mods = sorted(p for p in APP.glob("mod*") if p.is_dir())
    assert len(mods) >= 10, f"`{APP}` 下只扫到 {len(mods)} 个 `mod*` 包 —— 规则 B3 已失效"
    for d in mods:
        for p in _py_files(d):
            used |= set(_GET_RE.findall(p.read_text(encoding="utf-8")))
    assert used, ("一个 `EXP.get(\"…\")` 都没扫到 —— 写法变了，规则 B3 已失效"
                  "（⛔ 别让它静默通过）")

    unknown = sorted(used - set(bindings.BINDINGS))
    assert not unknown, (
        "业务包按名取的这些名字**不在**装配层的绑定表里（`app/export_bindings.BINDINGS`）⇒ "
        "那条导出端点第一次被点到就会抛「没有注册」：\n  "
        + "\n  ".join(unknown)
        + "\n  ⇒ 在 `app/export_bindings.py` 的表里补上（⛔ 别在该模块里另开第二条取件路）。"
    )
    # 顺带确认那张表**填得进**注册表（`register_all` 幂等；漏填会在第一次取件时才炸）
    bindings.register_all()


# ------------------------------------------------------------------------- 规则 C（一般式）

#: 「翻别人账本」的形态：`app.modNN_xxx.repository`（含它的子模块）
_BAD_CROSS_REPO_RE = re.compile(r"^app\.mod\d+_[a-z0-9_]+\.repository($|\.)")

_ALLOW_C_BY_DESIGN: dict[tuple[str, str], str] = {
    ("mod14_config/jc_ignore_api.py", "app.mod11_jc.repository"):
        "页面在 M14 / 数据主人在集采域（本文件头三行）· 方向单向不成环 · 与付款侧 `rules_api.py` 同构；"
        "⭐ 只有 1 个调用者 ⇒ 加 4 个 `return R.xxx()` 只是「把手伸过去改个名字」（用户 2026-10-02 否掉的做法）",
}


@functools.lru_cache(maxsize=None)
def _scan_c() -> dict[tuple[str, str], int]:
    """→ `{(相对 `backend/app` 的路径, 被翻的 `repository`): 次数}`（**一般式** · 扫全部 `mod*` 包）。

    ⚠️ **自己包的 `repository` 不受影响**（翻自己的账本正当）⇒ 按"本包前缀"排除。
    ⚠️ **扫描面 = `app/mod*/**`** ⇒ `app/` 顶层（装配层 `core_bindings.py` / `export_bindings.py`）
       **天然豁免** —— 装配层**就是**干"接线"这件事的地方，⛔ 不用往名单里塞条目。
    ⚠️ 两条防"空扫"断言（⛔ 别让"扫到空集"伪装成"没有违规"）。
    """
    found: dict[tuple[str, str], int] = {}
    pkgs = sorted(p for p in APP.glob("mod*") if p.is_dir())
    assert len(pkgs) >= 10, f"`{APP}` 下只扫到 {len(pkgs)} 个 `mod*` 包 —— 路径变了，规则 C 已失效"
    scanned = 0
    for d in pkgs:
        own = f"app.{d.name}"
        for p in _py_files(d):
            scanned += 1
            for _, cands in _import_targets(p):
                for m in cands:
                    if not _BAD_CROSS_REPO_RE.match(m):
                        continue
                    target = m.split(".repository", 1)[0]        # app.mod05_flow
                    if target == own:                            # 翻自己的账本：正当
                        continue
                    key = (p.relative_to(APP).as_posix(), f"{target}.repository")
                    found[key] = found.get(key, 0) + 1
    assert scanned >= 100, (f"只扫到 {scanned} 个 `.py` —— 扫描面变了，规则 C 已失效"
                            "（⛔ 别让空扫伪装成没有违规）")
    return found


def test_C_包间不得直查对方表_只许经包间出口():
    assert not (_scan_c().keys() - _ALLOW_C_BY_DESIGN.keys())


def test_C_按设计的例外必须带理由():
    """例外表**看理由不看数量** —— 每条必须带出处，且对象**必须还命中**。"""
    assert _ALLOW_C_BY_DESIGN, (
        "`_ALLOW_C_BY_DESIGN` 空了 —— 若确实一处都不剩，**请连本判据一起删掉**"
        "（⛔ 别留一张空表假装还在守）。"
    )
    thin = sorted(k for k, why in _ALLOW_C_BY_DESIGN.items() if len((why or "").strip()) < 12)
    assert not thin, (
        "`_ALLOW_C_BY_DESIGN` 里这些条目**没写理由（或太短）** ⇒ 例外就成了「随便放行」：\n  "
        + "\n  ".join(f"{f} → {m}" for f, m in thin)
        + "\n  ⇒ 每条写清「为什么加个转手出口也没用」＋出处（文件头 / 裁定）。"
    )
    stale = sorted(set(_ALLOW_C_BY_DESIGN) - set(_scan_c()))
    assert not stale, (
        "`_ALLOW_C_BY_DESIGN` 里有**已经不存在**的条目（那个调用点改了/没了 ⇒ 例外该销没销）：\n  "
        + "\n  ".join(f"{f} → {m}" for f, m in stale)
    )


# ------------------------------------------------------------------------- 包间出口（`TAIL-218` 批 1）

#: 包间出口的**取样表**：`(出口所在模块, 出口函数名, 它该转发到的仓储模块)`。
#: ⭐ **新增出口 ⇒ 往本表加一行**（表里每条都会被"打桩"验一次）。
_EXPORT_SMOKE: tuple[tuple[str, str, str], ...] = (
    ("app.mod02_i8.service", "create_run_record", "app.mod02_i8.repository"),
    ("app.mod02_i8.service", "finish_run_record", "app.mod02_i8.repository"),
    ("app.mod06_proc.service", "load_inv_rows", "app.mod06_proc.repository"),
    ("app.mod06_proc.service", "load_mech", "app.mod06_proc.repository"),
    ("app.mod06_proc.service", "load_history", "app.mod06_proc.repository"),
    ("app.mod06_proc.service", "load_cutoffs", "app.mod06_proc.repository"),
    # ⭐ `TAIL-218` 批 2：`mod01_projects` 新开的 5 个包间出口（11 处调用点改走它们）。
    ("app.mod01_projects.service", "all_projects", "app.mod01_projects.repository"),
    ("app.mod01_projects.service", "warehouse_index", "app.mod01_projects.repository"),
    ("app.mod01_projects.service", "warehouse_alias_map", "app.mod01_projects.repository"),
    ("app.mod01_projects.service", "list_projects", "app.mod01_projects.repository"),
    ("app.mod01_projects.service", "export_phids", "app.mod01_projects.repository"),
    ("app.mod01_projects.service", "create_project", "app.mod01_projects.repository"),
    ("app.mod01_projects.service", "set_keywords", "app.mod01_projects.repository"),
    # ⭐ `TAIL-218` 批 3：两个**同型出口**（C 组给 `mod08_inv` / `mod04_plan` 各补 1 个）。
    ("app.mod08_inv.service", "load_rows", "app.mod08_inv.repository"),
    ("app.mod08_inv.service", "load_original_inbound", "app.mod08_inv.repository"),
)


def test_包间出口必须真转发_打得着桩():
    """⭐ `TAIL-218` 批 1：**出口 ⛔ 不许写成模块级别名**（`load_mech = R.load_mech`）。

    为什么单立一条（本仓**踩过**）：模块级别名会在 **import 那一刻**把函数对象绑死 ⇒
    测试里 `monkeypatch.setattr(repository, "load_mech", …)` **再也打不着**、改实现也换不掉
    （2026-09-30 实测：**12 条判据当场红**，症状是 `session=None` 一路传到真查询里）。

    做法 = **打桩**：把仓储那份换成哨兵 ⇒ 出口**必须**把哨兵还回来。
    ⭐ 钉的是**"是不是真转发"这个意图**，⛔ 不是钉代码写法（出口里怎么写都行，只要换得掉）。
    """
    import importlib

    missing = [f"{m}.{n}" for m, n, _ in _EXPORT_SMOKE if not hasattr(importlib.import_module(m), n)]
    assert not missing, (
        f"`_EXPORT_SMOKE` 里这些出口**不存在**（改名 / 搬走 ⇒ 请更新那张表）：{missing}"
    )

    bad: list[str] = []
    for mod_name, fn_name, repo_name in _EXPORT_SMOKE:
        svc = importlib.import_module(mod_name)
        repo = importlib.import_module(repo_name)
        orig = getattr(repo, fn_name, None)
        assert orig is not None, f"`{repo_name}.{fn_name}` 不在 ⇒ 出口没有对标的仓储函数"
        sentinel = object()
        setattr(repo, fn_name, lambda *args, result=sentinel, **kwargs: result)
        try:
            call = getattr(svc, fn_name)
            if fn_name == "create_run_record":
                got = call(None, run_type="fetch", target="test", started_at=None)
            elif fn_name == "finish_run_record":
                got = call(None, object(), status="success", success=1, fail=0, detail={})
            else:
                got = call(None)
        except Exception as exc:                      # 绑死的那种会把真函数跑起来 ⇒ 在这儿炸
            got = f"<炸了：{type(exc).__name__}>"
        finally:
            setattr(repo, fn_name, orig)              # ⭐ 打桩必须复原
        if got is not sentinel:
            bad.append(f"{mod_name}.{fn_name}")
    assert not bad, (
        "这些包间出口**没走 `repository`**（写成了模块级别名？）—— 函数对象在 import 期被绑死 ⇒ "
        "打桩打不着、改实现也换不掉：\n  " + "\n  ".join(bad)
        + "\n  ⇒ 改成函数：`def f(session, **kw): from app.<包> import repository as R; return R.f(session, **kw)`"
    )


# ------------------------------------------------------------------------- 规则 D


@functools.lru_cache(maxsize=None)
def _scan_d() -> dict[tuple[str, str], int]:
    """→ `{(相对 `backend/app` 的路径, 被禁模块): 次数}`（只扫导出层）。"""
    found: dict[tuple[str, str], int] = {}
    files = _py_files(RE)
    assert len(files) >= 15, f"`{RE}` 下只扫到 {len(files)} 个 `.py` —— 路径变了，规则 D 已失效"
    for p in files:
        hits = [m for _, cands in _import_targets(p) for m in cands if _BAD_REPO_RE.match(m)]
        for m in dict.fromkeys(hits):
            found[(p.relative_to(APP).as_posix(), m)] = hits.count(m)
    return found


def test_D_导出层不得直查业务包的表():
    assert not _scan_d()


_CYCLES_BASELINE = Path(__file__).resolve().with_name("layering_cycles_baseline.json")
_MOD_EDGE_RE = re.compile(r"^app\.(mod\d+_[a-z0-9_]+)(?:\.|$)")

_LAYER_RANK: dict[str, int] = {
    "mod01_projects": 0,
    "mod02_i8": 0,
    "mod04_plan": 0,
    "mod15_user": 0,
    "mod03_notice": 1,
    "mod08_inv": 1,
    "mod16_equipment": 1,
    "mod05_flow": 2,
    "mod09_fee": 2,
    "mod11_jc": 2,
    "mod07_setl": 3,
    "mod14_config": 3,
    "mod06_proc": 3,
    "mod13_oilcard": 3,
}


@functools.lru_cache(maxsize=None)
def _scan_mod_graph() -> dict[str, set[str]]:
    """全 AST 扫描 `app/mod*/**/*.py`（含函数内延迟 import 与 `TYPE_CHECKING`），返回跨包有向图。"""
    mods = sorted(d.name for d in APP.iterdir() if d.is_dir() and d.name.startswith("mod"))
    assert len(mods) >= 12, f"`{APP}` 下只扫到 {len(mods)} 个 mod* 包 —— 路径变了，规则 E 已失效"
    graph: dict[str, set[str]] = {m: set() for m in mods}
    scanned = 0
    for m in mods:
        for py in _py_files(APP / m):
            scanned += 1
            for _, cands in _import_targets(py):
                for cand in cands:
                    hit = _MOD_EDGE_RE.match(cand)
                    if hit and hit.group(1) != m and hit.group(1) in graph:
                        graph[m].add(hit.group(1))
    assert scanned >= 100, f"规则 E 只扫到 {scanned} 个业务包 `.py` —— 判据可能失效"
    return graph


def _scan_mod_scc_edges() -> set[str]:
    """返回全部非平凡 SCC 内的跨包有向边。"""
    graph = _scan_mod_graph()
    mods = sorted(graph)

    counter = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal counter
        indices[v] = lowlink[v] = counter
        counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(graph[v]):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                sccs.append(sorted(comp))

    for v in mods:
        if v not in indices:
            strongconnect(v)

    return {
        f"{u} -> {v}"
        for comp in sccs
        for u in comp
        for v in graph[u]
        if v in comp
    }


def test_E_业务包依赖图必须零环():
    """`app/mod*/**` 跨包依赖图必须为严格无环 DAG（SCC = 0），且禁止回退引入环基线文件。"""
    assert not _CYCLES_BASELINE.exists(), (
        f"`{_CYCLES_BASELINE.name}` 已在 Phase 1 退役清零，严禁重新引入跨包环基线。"
    )
    actual = sorted(_scan_mod_scc_edges())
    assert not actual, (
        "检测到**跨包循环依赖边**（落入强连通分量 SCC）：\n  "
        + "\n  ".join(actual)
        + "\n  ⇒ 请改走叶子注册表反转或下沉纯契约至 `app/core/`。"
    )


def test_E2_业务包依赖方向遵守四层拓扑():
    """所有 `mod*` 包必须登记在 4 层 `_LAYER_RANK` 中，且禁止低层反向依赖高层。"""
    graph = _scan_mod_graph()
    unranked = sorted(set(graph) - set(_LAYER_RANK))
    assert not unranked, f"存在未登记分层的新业务包：{unranked}（请在 `_LAYER_RANK` 中明确其层级）"
    violations = [
        f"{u} (L{_LAYER_RANK[u]}) -> {v} (L{_LAYER_RANK[v]})"
        for u in sorted(graph)
        for v in sorted(graph[u])
        if _LAYER_RANK[u] < _LAYER_RANK[v]
    ]
    assert not violations, (
        "检测到低层业务包反向依赖高层业务包（违反 4 层拓扑）：\n  "
        + "\n  ".join(violations)
    )


_APP_ENTRYPOINTS: frozenset[str] = frozenset({"app.main", "app.models_registry"})


def _referenced_app_modules() -> set[str]:
    """扫描生产代码根（app/、alembic/、ops/、tools/、skills/，跳过 test_*.py）对 `app.*` 的引用。"""
    repo_root = APP.parent.parent
    roots = (APP, APP.parent / "alembic", repo_root / "ops", repo_root / "tools", repo_root / "skills")
    refs: set[str] = set()
    for base in roots:
        if not base.is_dir():
            continue
        for py in _py_files(base):
            if py.name.startswith("test_"):
                continue
            if py.resolve().is_relative_to(APP.resolve()):
                for _, cands in _import_targets(py):
                    refs.update(cands)
                continue
            tree = ast.parse(py.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    refs.update(a.name for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    refs.add(node.module)
                    refs.update(f"{node.module}.{a.name}" for a in node.names)
    return refs


def test_F_后端模块不得零引用孤立():
    """`backend/app/` 下每个模块（除明确入口）都须被生产代码引用；仅被墓碑测试引用不算存活。"""
    all_mods: dict[str, str] = {}
    for py in _py_files(APP):
        if py.name == "__init__.py":
            continue
        dotted = ".".join(py.relative_to(APP.parent).with_suffix("").parts)
        all_mods[dotted] = py.relative_to(APP).as_posix()
    assert len(all_mods) >= 100, f"规则 F 只扫到 {len(all_mods)} 个模块 —— 扫描面可能失效"

    refs = _referenced_app_modules()
    dead = sorted(
        rel
        for mod, rel in all_mods.items()
        if mod not in _APP_ENTRYPOINTS
        and mod not in refs
        and not any(r.startswith(f"{mod}.") for r in refs)
    )
    assert not dead, (
        "检测到未被生产代码引用的后端孤立模块（仅被测试引用也不算存活）：\n  "
        + "\n  ".join(dead)
        + "\n  ⇒ 请将其接入生产调用链，或连同专属测试一并退役删除。"
    )
