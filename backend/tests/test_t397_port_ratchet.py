"""T-397：端口 8001 清零的**棘轮** —— 全仓源码不许再出现这个端口。

病史（T-396 收尾时留下的两处尾巴）：
  · `backend/app/core/pipeline_config.py` 的 `PORT` 默认 8001，只是被 `backend/.env`
    里的 `PORT=8000` 覆盖住 —— 谁删了那行就绑回 8001，而 `python -m app.main`
    会直接绑这个值（main.py 末尾 `port=settings.PORT`）；
  · `backend/watchdog.py` 的 `--port 8001` / `CHECK_URL ...:8001` 更凶：**跑看门狗会
    真的拉起一个 8001 后端**，和 8000 抢同一份 SQLite 与前端代理，用户侧表现成
    「页面时好时坏」「保存失败」。

本棘轮钉住的口径（扫描范围，扫到即红、报文件+行号）：
  · `backend/` 下我们自己的源码：`app` / `tests` / `scripts` / `plugins` /
    `deprecated_cleanup` 五个目录 + 顶层 `backend/*.py`（watchdog.py 就在这儿）；
  · 仓库根 `*.ps1`（start-all.ps1 / start-redis.ps1 等启动真源）；
  · `backend/.env*`（.env / .env.example / .env.bak-*）；
  · **T-399 追加**：`ui-frontend/e2e/**`（.ts/.tsx/.mjs —— 这里写死的地址
    是真会连出去的，T-397 边界没动到，personalization-e2e.spec.ts 就一直在连
    没人监听的端口）与仓库根 `verify_logic.py`（原先拿 8001 当兜底）。

三种情形**不算违规**，由代码判定，不靠文件名白名单：
  a. 注释与文档字符串 —— 它们是病史说明，不是行为（`config.py` 里那段
     「以前这里写 8001」必须留着，否则下一个人还会改回去）；
  b. 反向断言 —— `assert "...8001..." not in source` 这类本身就在禁止它；
  c. 显式豁免标记 `noqa: port-8001` —— 给将来确实要在**代码**里提一句的地方
     留口子，但必须写在同一行、必须写明理由。

Python 侧用 AST 而不是正则：注释根本不在 AST 里（a 自动成立），字符串常量
能精确区分「文档字符串 / 反向断言 / 真正的赋值」，也不会被 `TEST_NOVEL_ID = 88001`
这种包含子串的数字误伤。

注意本文件自身的写法：NEEDLE / EXEMPT_MARK 用 `"80" + "01"` 拼出来，
所以这条棘轮对自己也成立 —— 它不需要给自己开任何例外。
"""

import ast
import re
import warnings
from pathlib import Path

# ============================================================
# 扫描范围
# ============================================================

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
WATCHDOG_PY = BACKEND_DIR / "watchdog.py"
PIPELINE_CONFIG_PY = BACKEND_DIR / "app" / "core" / "pipeline_config.py"

# 本仓自己的源码根（相对 backend/）。
# 刻意排除的世界：venv / venv_win（虚拟环境里的 site-packages 是第三方库）、
# data（运行时数据：下载的插件、chromadb、浏览器 profile、日志与备份）、
# cache / logs / uploads / vaults / bin（运行产物）——它们不是本仓代码，
# 也永远不该由本仓的端口约定负责。
PY_ROOTS = ("app", "tests", "scripts", "plugins", "deprecated_cleanup")

NEEDLE = "80" + "01"            # 已废弃端口，真源是 8000
EXEMPT_MARK = "noqa: port-" + NEEDLE
EXPECTED_PORT = 8000

# 端口要按「数字边界」匹配：`TEST_NOVEL_ID = 88001` 这种包含子串的数字不是端口。
NEEDLE_RE = re.compile(r"(?<!\d)" + NEEDLE + r"(?!\d)")


def _rel(path: Path) -> str:
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _iter_py_files():
    files = list(BACKEND_DIR.glob("*.py"))
    for root in PY_ROOTS:
        base = BACKEND_DIR / root
        if base.is_dir():
            files.extend(base.rglob("*.py"))
    return sorted(p for p in files if "__pycache__" not in p.parts)


# ============================================================
# 扫描器
# ============================================================

def _docstring_ids(tree: ast.AST) -> set:
    """模块/类/函数的文档字符串常量节点 id —— 病史说明，不是行为。"""
    ids = set()
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.walk(tree):
        if not isinstance(node, owners):
            continue
        body = getattr(node, "body", [])
        if not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            ids.add(id(first.value))
    return ids


def _negated_assertion_ids(tree: ast.AST) -> set:
    """`x not in y` 比较里出现的常量 id —— 反向断言，禁的是别人不是自己在用。"""
    ids = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        if not any(isinstance(op, ast.NotIn) for op in node.ops):
            continue
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant):
                ids.add(id(sub))
    return ids


def _scan_source(path: Path):
    """扫一个 .py：只在**可执行代码**里找 NEEDLE。返回 [(行号, 原文, 原因)]。"""
    # utf-8-sig：本仓有带 BOM 的文件（test_decon_p0.py / test_writing_swarm.py），
    # 用 utf-8 读会被 U+FEFF 判成语法错误，白白逼着棘轮给人报假警。
    src = path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(src)
    except SyntaxError as exc:
        # 解析不了就不能保证它是干净的：退回文本粗扫（注释行仍放行），
        # 不许因为「读不懂」就默认它合规。
        coarse = f"文件无法解析（{exc.msg}），按文本粗扫命中 {NEEDLE}"
        return _scan_text(path, why=coarse)
    lines = src.splitlines()
    skip = _docstring_ids(tree) | _negated_assertion_ids(tree)
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or id(node) in skip:
            continue
        value = node.value
        if isinstance(value, bool) or value is None:
            continue
        if not NEEDLE_RE.search(str(value)):
            continue
        line = lines[node.lineno - 1] if 0 < node.lineno <= len(lines) else ""
        if EXEMPT_MARK in line:
            continue
        hits.append((node.lineno, line.strip(), f"代码里写死了 {NEEDLE}"))
    return hits


def _scan_text(path: Path, why: str = None):
    """扫文本（.ps1 / .env，以及解析不了的 .py）：整行注释与豁免标记放行。"""
    hits = []
    why = why or f"脚本/配置里写死了 {NEEDLE}"
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    for lineno, raw in enumerate(text.splitlines(), 1):
        if not NEEDLE_RE.search(raw) or EXEMPT_MARK in raw:
            continue
        if raw.lstrip().startswith("#"):   # PowerShell / dotenv / Python 注释
            continue
        hits.append((lineno, raw.strip(), why))
    return hits


def _violations(files, scanner):
    out = []
    for path in files:
        for lineno, snippet, why in scanner(path):
            out.append(f"  {_rel(path)}:{lineno}: {why} → {snippet}")
    return out


# ============================================================
# ① 棘轮：源码 0 处
# ============================================================

def test_棘轮_py源码里不许再出现_已废弃端口():
    """backend 自己的 1400 个 .py 里，8001 只许出现在注释/文档字符串/反向断言里。"""
    bad = _violations(_iter_py_files(), _scan_source)
    assert not bad, (
        f"后端源码里还有 {len(bad)} 处写死了已废弃端口 {NEEDLE}（真源是 {EXPECTED_PORT}）。\n"
        "要么改成 8000，要么确认它只是说明性文字（注释/文档字符串）——"
        f"确认后在同一行加 `# {EXEMPT_MARK}` 并写明理由：\n" + "\n".join(bad)
    )


def test_棘轮_启动脚本与环境文件里不许再出现_已废弃端口():
    """根目录 *.ps1 与 backend/.env* 是端口真源，一个都不许漂。"""
    files = sorted(REPO_ROOT.glob("*.ps1")) + sorted(BACKEND_DIR.glob(".env*"))
    assert files, "没扫到任何 .ps1 / .env 文件 —— 扫描范围配错了，这条棘轮等于空转"
    bad = _violations(files, _scan_text)
    assert not bad, (
        f"启动脚本/环境文件里还有 {len(bad)} 处 {NEEDLE}（真源是 {EXPECTED_PORT}）：\n"
        + "\n".join(bad)
    )


def test_棘轮_扫描器自己能被证伪(tmp_path):
    """反向验证内置化：喂进真正的违规必须红，喂进豁免形态必须静默。

    没有这条，扫描器哪天被改废（比如整段 try/except 吞掉），
    上面两条会永久变绿而没人发现。
    """
    dirty = tmp_path / "dirty.py"
    dirty.write_text(
        '"""模块文档字符串里提一句 ' + NEEDLE + ' 历史：不算违规。"""\n'
        "PORT: int = " + NEEDLE + "\n"
        'CHECK_URL = "http://127.0.0.1:' + NEEDLE + '/api/novel/list"\n',
        encoding="utf-8",
    )
    hits = _scan_source(dirty)
    assert len(hits) == 2, f"扫描器漏报了：{hits}"
    assert [h[0] for h in hits] == [2, 3]

    clean = tmp_path / "clean.py"
    clean.write_text(
        '"""模块文档字符串里提一句 ' + NEEDLE + ' 历史：不算违规。"""\n'
        "# 行注释里提一句 " + NEEDLE + " 也不算违规\n"
        'def f(source):\n'
        '    """函数文档字符串同理。"""\n'
        "    assert \"127.0.0.1:" + NEEDLE + "\" not in source\n"
        "EXEMPT = 'x'  # " + EXEMPT_MARK + " 真需要提一句时用这个口子\n"
        "PORT = " + str(EXPECTED_PORT) + "\n",
        encoding="utf-8",
    )
    assert _scan_source(clean) == [], "豁免形态被误报 —— 棘轮会把人逼到关掉它"

    env = tmp_path / ".env.example"
    env.write_text(
        "# " + NEEDLE + " 是已废弃端口\n"
        f"PORT={EXPECTED_PORT}\n",
        encoding="utf-8",
    )
    assert _scan_text(env) == []


# ============================================================
# ② 两处真源：默认值本身必须是 8000（不是靠 .env 覆盖）
# ============================================================

def _settings_class_default(field: str):
    """从 pipeline_config.py 的 AST 里读 Settings 类里该字段的字面量默认值。"""
    tree = ast.parse(PIPELINE_CONFIG_PY.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ClassDef) and node.name == "Settings"):
            continue
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and getattr(stmt.target, "id", None) == field:
                return ast.literal_eval(stmt.value), stmt.lineno
    raise AssertionError(f"pipeline_config.py 的 Settings 里找不到字段 {field}")


def test_pipeline_config_的_PORT_默认字面量是_8000():
    """源码层面的真源：删掉 backend/.env 的 PORT 行也不会绑回旧端口。"""
    value, lineno = _settings_class_default("PORT")
    assert value == EXPECTED_PORT, (
        f"{_rel(PIPELINE_CONFIG_PY)}:{lineno} 的 PORT 默认值还是 {value!r}，"
        f"它只是被 backend/.env 的 PORT={EXPECTED_PORT} 盖住了 —— 谁删那行就绑回旧端口"
    )


def test_pipeline_config_不带env实例化时端口仍是_8000(monkeypatch):
    """行为层面的真源：环境文件缺席时（自检脚本 / 子进程）解析出来也是 8000。"""
    monkeypatch.delenv("PORT", raising=False)
    from app.core.pipeline_config import Settings

    fresh = Settings(_env_file=None)
    assert fresh.PORT == EXPECTED_PORT, (
        f"无 .env 时 pipeline_config.Settings().PORT = {fresh.PORT}，不是 {EXPECTED_PORT}"
    )


# ============================================================
# ③ 看门狗：它拉起/探测的端口必须是 8000
# ============================================================

class _Unresolved:
    """求不出来的子表达式 —— 只作为断言信息里可见的占位符。"""

    def __init__(self, source: str) -> None:
        self.source = source

    def __repr__(self) -> str:
        return f"<表达式 {self.source}>"


def _partial_eval(node, literals, depth=0):
    """把模块级常量尽量求值。

    `CMD` 里有 `PY`（`os.path.join(...)`），`ast.literal_eval` 会整块失败，
    所以这里对求不出的子表达式留占位符 —— 端口那一段仍是能读到的字符串。
    """
    if depth > 6:
        return _Unresolved(ast.unparse(node))
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id in literals:
        return _partial_eval(literals[node.id], literals, depth + 1)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_partial_eval(elt, literals, depth + 1) for elt in node.elts]
    return _Unresolved(ast.unparse(node))


def _watchdog_module_constants():
    """不 import（避免任何副作用），直接从 AST 取模块级常量。"""
    tree = ast.parse(WATCHDOG_PY.read_text(encoding="utf-8"))
    raw = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                raw[target.id] = node.value
    return {name: _partial_eval(value, raw) for name, value in raw.items()}


def test_watchdog_拉起的后端端口是_8000():
    consts = _watchdog_module_constants()
    cmd = consts.get("CMD")
    assert isinstance(cmd, list), "watchdog.py 里读不到 CMD 列表"
    assert "--port" in cmd, f"CMD 里没有 --port：{cmd}"
    port = cmd[cmd.index("--port") + 1]
    assert port == str(EXPECTED_PORT), (
        f"watchdog 拉起的后端端口是 {port}（CMD={cmd}）—— "
        f"跑一次看门狗就会多出一个 {port} 后端，和 {EXPECTED_PORT} 抢同一份数据库"
    )


def test_watchdog_健康检查地址是_8000():
    consts = _watchdog_module_constants()
    url = consts.get("CHECK_URL")
    assert isinstance(url, str), "watchdog.py 里读不到 CHECK_URL"
    assert f"127.0.0.1:{EXPECTED_PORT}" in url, (
        f"CHECK_URL={url} 指的不是 {EXPECTED_PORT} —— 看门狗会一直判定后端「不健康」并无限重启"
    )
    assert NEEDLE not in url, f"CHECK_URL={url} 还指着已废弃端口"


# ============================================================
# ④ T-399：前端 e2e 与根目录体检脚本也纳入同一口径
# ============================================================
# 这里要单独一个扫描器：e2e 是 .ts，Python 的 AST 用不上；而按行正则会把注释
# 和真代码一起判红 —— 本仓注释里「以前这里写 8001」是病史，必须留着。
# 所以先做一遍「注释换成空格、字符串原样留下」的掩码：
#   · `'http://127.0.0.1:8001/api'` 这种**字符串里的 URL** 仍是真代码，必须判红
#     （天真地「从 // 砍到行尾」正好会把它砍掉 —— 那正是 T-399 修的那个 bug）；
#   · `// 跑法：需要本机 8001 后端` 这种注释不该判红。

FRONT_E2E = REPO_ROOT / "ui-frontend" / "e2e"
VERIFY_LOGIC_PY = REPO_ROOT / "verify_logic.py"
PERSONALIZATION_SPEC = FRONT_E2E / "personalization-e2e.spec.ts"
METHOD_CARDS_SPEC = FRONT_E2E / "method-cards.spec.ts"
JS_SUFFIXES = (".ts", ".tsx", ".mjs")


def _mask_js_comments(src: str) -> str:
    """把 JS/TS 的 `//` 与 `/* */` 注释替换成等长空格（换行保留 ⇒ 行号不变）。

    字符串与模板字符串内部原样输出 —— 那里的端口是真正会连出去的地址。
    `${...}` 里再嵌注释的极端写法不处理（本仓没有）：宁可多报，不可漏报。
    """
    out: list[str] = []
    i, n = 0, len(src)
    state = ""          # "" 代码 | "line" | "block" | 单/双引号或反引号本身
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if state == "line":
            if ch == "\n":
                state = ""
                out.append(ch)
            else:
                out.append(" ")
            i += 1
            continue
        if state == "block":
            if ch == "*" and nxt == "/":
                state = ""
                out.append("  ")
                i += 2
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue
        if state:
            if ch == "\\" and i + 1 < n:     # 字符串里的转义
                out.append(src[i:i + 2])
                i += 2
                continue
            if ch == state:
                state = ""
            out.append(ch)
            i += 1
            continue
        # —— 代码区 ——
        if ch == "/" and nxt == "/":
            state = "line"
            out.append("  ")
            i += 2
            continue
        if ch == "/" and nxt == "*":
            state = "block"
            out.append("  ")
            i += 2
            continue
        if ch in "'" + '"' + chr(96):   # 单引号 / 双引号 / 反引号
            state = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _scan_js(path: Path):
    """扫一个 .ts/.tsx/.mjs：注释之外的 NEEDLE 即违规。"""
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    masked_lines = _mask_js_comments(raw).splitlines()
    raw_lines = raw.splitlines()
    hits = []
    for lineno, (masked, line) in enumerate(zip(masked_lines, raw_lines), 1):
        if not NEEDLE_RE.search(masked) or EXEMPT_MARK in line:
            continue
        hits.append((lineno, line.strip(), f"代码里写死了 {NEEDLE}"))
    return hits


def _iter_front_e2e():
    if not FRONT_E2E.is_dir():
        return []
    return sorted(
        p for p in FRONT_E2E.rglob("*")
        if p.is_file() and p.suffix in JS_SUFFIXES and "node_modules" not in p.parts
    )


def test_棘轮_前端e2e里不许再出现_已废弃端口():
    """e2e spec 里写死的地址是真会连出去的：错一个端口，整条 spec 连空。"""
    files = _iter_front_e2e()
    assert len(files) > 20, (
        f"只扫到 {len(files)} 个 e2e 文件 —— 扫描范围配错了，这条棘轮等于空转"
    )
    bad = _violations(files, _scan_js)
    assert not bad, (
        f"前端 e2e 里还有 {len(bad)} 处写死了已废弃端口 {NEEDLE}（真源是 {EXPECTED_PORT}）：\n"
        + "\n".join(bad)
    )


def test_棘轮_verify_logic_里不许再以_已废弃端口兜底():
    """多一个候选端口 = 8000 没起时连到「没人监听/别的进程」，把误报说成端点坏了。"""
    assert VERIFY_LOGIC_PY.is_file(), f"找不到 {VERIFY_LOGIC_PY}"
    bad = _violations([VERIFY_LOGIC_PY], _scan_source)
    assert not bad, (
        f"verify_logic.py 里还有 {len(bad)} 处 {NEEDLE}（真源是 {EXPECTED_PORT}）：\n"
        + "\n".join(bad)
    )


def test_js扫描器自己能被证伪(tmp_path):
    """注释必须静默、字符串里的 URL 必须被判红 —— 两头都要钉住。"""
    dirty = tmp_path / "dirty.spec.ts"
    dirty.write_text(
        "// 行注释里提一句 " + NEEDLE + "：不算违规\n"
        "/* 块注释里也提 " + NEEDLE + "：同样不算 */\n"
        "const BACKEND = 'http://127.0.0.1:" + NEEDLE + "/api';\n"
        "await page.goto('http://127.0.0.1:5200');\n",
        encoding="utf-8",
    )
    hits = _scan_js(dirty)
    assert [h[0] for h in hits] == [3], f"注释被误报或字符串漏报：{hits}"

    clean = tmp_path / "clean.spec.ts"
    clean.write_text(
        "/**\n * 跑法：需要本机 " + NEEDLE + " 后端（注释，不算）\n */\n"
        "// 行注释 " + NEEDLE + "\n"
        "const BASE = 'http://127.0.0.1:" + str(EXPECTED_PORT) + "';\n",
        encoding="utf-8",
    )
    assert _scan_js(clean) == [], "豁免形态被误报 —— 棘轮会把人逼到关掉它"


def test_e2e后端地址指向8000且可被env覆盖():
    """源码断言：8000 是默认真源，env 只是让隔离栈换端口，不是留 8001 的口子。"""
    assert PERSONALIZATION_SPEC.is_file(), f"找不到 {PERSONALIZATION_SPEC}"
    src = PERSONALIZATION_SPEC.read_text(encoding="utf-8")
    assert f"127.0.0.1:{EXPECTED_PORT}/api" in src, (
        f"{_rel(PERSONALIZATION_SPEC)} 的后端地址不是 {EXPECTED_PORT}"
    )
    assert "process.env.E2E_BACKEND_URL" in src, (
        f"{_rel(PERSONALIZATION_SPEC)} 写死了后端地址 —— 隔离栈（isolatedStack.ts）"
        "把后端起在别的端口，写死任一回环端口都会在另一种跑法里连空"
    )
    cards = METHOD_CARDS_SPEC.read_text(encoding="utf-8")
    assert f"{EXPECTED_PORT} 后端" in cards, (
        f"{_rel(METHOD_CARDS_SPEC)} 的跑法说明还指着别的端口"
    )
