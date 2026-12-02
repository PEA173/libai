"""旧底座清理防回流棘轮（T-240 / B7）。

四条红线，任何一条被打破即红：

1. **起内核只有一处**：`app/` 里调用 `asyncio.create_subprocess_exec` 的文件被冻结在
   `SPAWN_ALLOWED`（当天实测清单）；其中真正「起 DSH 内核」的只有 `app/core/dsh_bridge.py`。
2. **旧底座四个模块永久归零**（B7）：`harness_boot` / `plugin_kernel` / `plugin_loader` /
   `plugin_builtins` 文件不存在、`find_spec` 为 None、import 必抛 ModuleNotFoundError。
3. **不许再 import 它们或它们的符号**（B7）：AST 级拦截 —— 任何 `Import` / `ImportFrom`
   指向这四个模块，或导入 `ensure_booted` / `core_declarations` / `PluginDeclaration`，
   即红。注释与文档里提到模块名（墓碑说明）不算违规：拦的是可执行引用。
4. **T-243 删掉的符号不许回流**：文本级 + hasattr 级双重拦截（patch 行三件套等）。

棘轮只拦「新增」，不要求清理历史债。
"""
from __future__ import annotations

import ast
import importlib
import importlib.util
import re
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = BACKEND_ROOT / "app"

# ① 子进程启动点冻结清单（2026-10-31 实测）。新增文件即红。
SPAWN_ALLOWED = {
    "app/core/dsh_bridge.py",            # 唯一合法的 DSH 内核/CLI 启动点
    # T-430/T-433：常驻内核的进程生命周期（spawn/就绪/空闲回收/崩溃重启）独立成模块；
    # 内核命令行（含 --profile）仍只在 dsh_bridge 拼，所以 KERNEL_SPAWN_ALLOWED 不变。
    "app/core/dsh_resident.py",
    "app/core/mcp_manager.py",           # MCP server 子进程
    "app/core/ollama_manager.py",        # ollama serve
    "app/services/agent_reach_bridge.py",  # 外部 CLI 探测
    "app/services/claude_compat.py",     # 第三方插件 handler 命令
}
# 内核启动标记：同时出现「子进程」与「--profile」的只许是 dsh_bridge
KERNEL_SPAWN_ALLOWED = {"app/core/dsh_bridge.py"}
KERNEL_MARKER = '"--profile"'

# ② B7：旧底座四个模块 —— 文件、模块、符号全部归零
B7_REMOVED_MODULES = (
    "app.core.harness_boot",
    "app.core.plugin_kernel",
    "app.core.plugin_loader",
    "app.core.plugin_builtins",
)
# 与四个模块一起下线的符号：不许再从任何模块导入
B7_REMOVED_SYMBOLS = ("ensure_booted", "core_declarations", "PluginDeclaration")

# ③ T-243 禁止回流清单：曾经删掉的符号（模块已不存在，只能做文本级拦截）
# 注意：**裸 "patch_rows" 不进本清单** —— 它曾经是活的编译链同名形参，只能拦 "patch_rows()"。
FORBIDDEN_SYMBOL_NAMES = (
    "put_patch_row",
    "remove_patch_row",
    "apply_row",
    "toggle_plugin",
    "dump_config",
    "save_tree",
    "bundled_plugins",
)
# 文本级残留（文档除外，只扫 backend/ 下的代码）。
# 注意：**裸 "patch_rows" 不能进本清单** —— _apply_patch(rows, patch_rows: List[dict], ...)
# 的同名形参是活的编译链内部变量（T-243 红线），只能拦它的模块属性/调用形态。
FORBIDDEN_TEXT = (
    "harness_lifecycle",
    "bundled_plugins",
    "plugin_loader.resolve",
    "patch_rows()",
    "put_patch_row",
    "remove_patch_row",
    "apply_row",
    "toggle_plugin",
    "save_tree",
)


def _rel(path: Path) -> str:
    return path.relative_to(BACKEND_ROOT).as_posix()


def _app_py_files() -> list[Path]:
    return sorted(
        p for p in APP_ROOT.rglob("*.py") if "__pycache__" not in p.parts
    )


# 文本级扫描范围：只扫自家源码。backend/data 里是第三方装进来的插件（9,495 个 .py），
# 不是本仓代码，扫它既慢又没有棘轮意义。
TEXT_SCAN_ROOTS = (APP_ROOT, BACKEND_ROOT / "tests", BACKEND_ROOT / "scripts")


def _read(path: Path) -> str:
    # 仓库里有带 UTF-8 BOM 的历史文件（如 tests/test_decon_p0.py）：用 utf-8-sig 解码，
    # 否则 ast.parse 会因 U+FEFF 抛 SyntaxError（Python 起进程时本来会吃掉 BOM）。
    return path.read_text(encoding="utf-8-sig", errors="replace")


def _scan_py_files() -> list[Path]:
    """AST 扫描范围：自家源码 + 测试 + 脚本（测试里 import 回来同样算回流）。"""
    candidates: list[Path] = []
    for root in TEXT_SCAN_ROOTS:
        candidates.extend(root.rglob("*.py"))
    return sorted(
        p for p in set(candidates) if "__pycache__" not in p.parts and p.name != Path(__file__).name
    )


def _import_hits(path: Path) -> list[str]:
    """返回该文件里对 B7 已删模块/符号的 import 引用（行号 + 形态）。"""
    tree = ast.parse(_read(path), filename=str(path))
    hits: list[str] = []
    for node in ast.walk(tree):
        targets: list[str] = []
        if isinstance(node, ast.Import):
            targets = [a.name for a in node.names]
            for alias in node.names:
                if alias.asname in B7_REMOVED_SYMBOLS:
                    hits.append(f"{_rel(path)}:{node.lineno}: import ... as {alias.asname}")
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            targets = [base] + [f"{base}.{a.name}" if base else a.name for a in node.names]
            for alias in node.names:
                if alias.name in B7_REMOVED_SYMBOLS:
                    hits.append(
                        f"{_rel(path)}:{node.lineno}: from {base or '.'} import {alias.name}"
                    )
        for target in targets:
            for removed in B7_REMOVED_MODULES:
                if target == removed or target.startswith(removed + "."):
                    hits.append(f"{_rel(path)}:{node.lineno}: import {target}")
    return hits


def test_kernel_spawn_only_in_dsh_bridge() -> None:
    """a. 起内核的子进程只有 dsh_bridge（白名单外出现即红）。"""
    spawn_sites = {
        _rel(p) for p in _app_py_files() if "create_subprocess_exec" in _read(p)
    }
    illegal = sorted(spawn_sites - SPAWN_ALLOWED)
    assert illegal == [], (
        f"新增子进程启动点未登记（起内核只允许 dsh_bridge.py）: {illegal}"
    )

    kernel_sites = sorted(
        _rel(p)
        for p in _app_py_files()
        if "create_subprocess_exec" in _read(p) and KERNEL_MARKER in _read(p)
    )
    assert kernel_sites == sorted(KERNEL_SPAWN_ALLOWED), (
        f"内核启动点必须唯一: {kernel_sites}"
    )


@pytest.mark.parametrize("module", B7_REMOVED_MODULES)
def test_b7_module_file_is_gone(module: str) -> None:
    """b-1. 四个模块的源文件必须不存在（删掉了就不许放回来）。"""
    rel = Path(*module.split(".")[1:]).with_suffix(".py")  # app/core/harness_boot.py 形态
    path = APP_ROOT / rel
    assert not path.exists(), f"{module} 已删除，源文件不许放回: {_rel(path)}"


@pytest.mark.parametrize("module", B7_REMOVED_MODULES)
def test_b7_module_is_not_importable(module: str) -> None:
    """b-2. find_spec 为 None + import 必抛 ModuleNotFoundError。"""
    assert importlib.util.find_spec(module) is None, f"{module} 还能被找到"
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module)


# ===== Step 5（T-290）：内核接缝这一层永久归零 =====
# 旧底座（B7）之后 kernel_seam 已是纯墓碑，Step 5 把墓碑、17 处调用点、三个过渡 getter
# 与三个 apply_* 钩子一并删掉。这里守两件事：模块文件必须不存在；任何 .py 不许再引用
# 这些符号（AST 级 —— 注释与文档里写名字不算违规）。
STEP5_REMOVED_MODULES = ("app.core.kernel_seam",)
STEP5_REMOVED_SYMBOLS = (
    "kernel_context",
    "KERNEL_SEAM_ENABLED",
    "get_creative_service",
    "get_guard_service",
    "get_ai_caps_service",
    "apply_creative",
    "apply_guards",
    "apply_ai_caps",
)


def _step5_hits(path: Path) -> list[str]:
    """该文件对 Step 5 已删模块/符号的可执行引用（import / 名字 / 属性 / def）。"""
    tree = ast.parse(_read(path), filename=str(path))
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if any(alias.name == m or alias.name.startswith(m + ".") for m in STEP5_REMOVED_MODULES):
                    hits.append(f"{_rel(path)}:{node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if any(base == m or base.startswith(m + ".") for m in STEP5_REMOVED_MODULES):
                hits.append(f"{_rel(path)}:{node.lineno}: from {base} import ...")
            for alias in node.names:
                for removed in STEP5_REMOVED_SYMBOLS:
                    if alias.name == removed or alias.asname == removed:
                        hits.append(f"{_rel(path)}:{node.lineno}: from {base} import {alias.name}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in STEP5_REMOVED_SYMBOLS:
                hits.append(f"{_rel(path)}:{node.lineno}: def {node.name}")
        elif isinstance(node, ast.Name):
            if node.id in STEP5_REMOVED_SYMBOLS:
                hits.append(f"{_rel(path)}:{node.lineno}: name {node.id}")
        elif isinstance(node, ast.Attribute):
            if node.attr in STEP5_REMOVED_SYMBOLS:
                hits.append(f"{_rel(path)}:{node.lineno}: attribute .{node.attr}")
    return hits


@pytest.mark.parametrize("module", STEP5_REMOVED_MODULES)
def test_step5_seam_module_file_is_gone(module: str) -> None:
    """e-1. kernel_seam 的源文件必须不存在（删掉了就不许放回来）。"""
    rel = Path(*module.split(".")[1:]).with_suffix(".py")
    path = APP_ROOT / rel
    assert not path.exists(), f"{module} 已删除，源文件不许放回: {_rel(path)}"


@pytest.mark.parametrize("module", STEP5_REMOVED_MODULES)
def test_step5_seam_module_is_not_importable(module: str) -> None:
    """e-2. find_spec 为 None + import 必抛 ModuleNotFoundError。"""
    assert importlib.util.find_spec(module) is None, f"{module} 还能被找到"
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module)


def test_step5_no_code_references_the_removed_seam_again() -> None:
    """e-3. 任何 .py 再引用那段接缝（符号或模块）即红。注释里写名字不算。"""
    offenders: list[str] = []
    for path in _scan_py_files():
        offenders.extend(_step5_hits(path))
    assert offenders == [], f"已删的内核接缝被重新引用: {offenders}"


def test_step5_domain_services_keeps_only_the_three_facades() -> None:
    """e-4. domain_services 只剩三个 facade 类：getter / apply_* 连定义一起消失。"""
    from app.services import domain_services

    for name in STEP5_REMOVED_SYMBOLS:
        assert not hasattr(domain_services, name), name + " 又回来了"
    for cls in ("CreativeService", "GuardService", "AICapsService"):
        assert isinstance(getattr(domain_services, cls), type), cls + " 不该消失"


def test_no_code_imports_removed_modules_or_symbols() -> None:
    """c. 任何 .py 再 import 四模块（或 ensure_booted / core_declarations /
    PluginDeclaration）即红。注释里写模块名做墓碑说明不算 —— 拦的是可执行引用。"""
    offenders: list[str] = []
    for path in _scan_py_files():
        offenders.extend(_import_hits(path))
    assert offenders == [], f"已删模块/符号被重新 import: {offenders}"


def test_removed_symbol_names_absent_from_app_code() -> None:
    """c'. 生产代码里连符号名都不许出现（定义/属性访问一并拦）。"""
    offenders: list[str] = []
    for path in _app_py_files():
        text = _read(path)
        for name in B7_REMOVED_SYMBOLS + FORBIDDEN_SYMBOL_NAMES:
            if name in text:
                offenders.append(f"{_rel(path)}:{name}")
    assert offenders == [], f"已删符号名回流: {offenders}"


def test_no_textual_reference_to_removed_names() -> None:
    """c-3. 代码里不许再写字面引用（文档除外）。"""
    offenders: list[str] = []
    for path in _scan_py_files():
        text = _read(path)
        for token in FORBIDDEN_TEXT:
            if token in text:
                offenders.append(f"{_rel(path)}:{token}")
    assert offenders == [], f"残留对已删符号的引用: {offenders}"


def test_app_main_imports() -> None:
    """d. 删完代码后 app.main 仍能正常 import。"""
    mod = importlib.import_module("app.main")
    assert getattr(mod, "app", None) is not None
    print("IMPORT_OK")


# ===== T-297：旧助手引擎枚举（助手的 legacy 取值）不许回流 =====
# 用户裁定（A 选项）：旧引擎底座已在 B7 删除，那个取值**跑不起来** ⇒ 枚举值删掉，
# 读到（或任何未知值）一律回落 dsh + 一条中性日志。这里守两件事：
#   ① 常量名不许再出现（app / tests / scripts 全扫）；
#   ② 引擎模块里不许再写「该枚举值的分支」—— `== "legacy"` / `!= "legacy"`。
# 常量名在下面这个文件里是**拼出来**的：本文件一旦原样写出它就会自命中（与
# FORBIDDEN_TEXT 同理——写进扫描清单即违规）。
FORBIDDEN_ENGINE_ENUM = "ASSISTANT_ENGINE_" + "LEGACY"
ENGINE_MODULES = (
    "app/core/dsh_bridge.py",
    "app/api/ai.py",
    "app/api/incubate.py",
    "app/core/creative_agent_loop.py",
    "app/api/agent.py",
)
_ENGINE_LEGACY_BRANCH = re.compile(r"""(?:==|!=)\s*["']legacy["']""")


def _rel_prefixed(root: Path, path: Path) -> str:
    """把命中文件写成「app/core/x.py」「tests/test_x.py」这种稳定形态（不依赖 BACKEND_ROOT）。"""
    return f"{root.name}/{path.relative_to(root).as_posix()}"


def legacy_engine_enum_offenders(root: Path) -> list[str]:
    """root 下仍出现旧引擎常量的 .py（形如 app/core/x.py）。"""
    offenders: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        if FORBIDDEN_ENGINE_ENUM in _read(path):
            offenders.append(_rel_prefixed(root, path))
    return offenders


def legacy_engine_branch_offenders(root: Path, modules=None) -> list[str]:
    """引擎模块里对该枚举值的分支判断（file:line）。注释行不算违规。"""
    targets = ENGINE_MODULES if modules is None else modules
    offenders: list[str] = []
    for rel in targets:
        path = root / rel
        if not path.is_file():
            continue
        for lineno, line in enumerate(_read(path).splitlines(), 1):
            code = line.strip()
            if not code or code.startswith("#"):
                continue
            if _ENGINE_LEGACY_BRANCH.search(code):
                offenders.append(f"{rel}:{lineno}")
    return offenders


def test_t297_legacy_engine_enum_is_gone() -> None:
    """f-1. 旧助手引擎的枚举常量归零（常量对象本身也不许在）。"""
    offenders = legacy_engine_enum_offenders(APP_ROOT)
    for root in (BACKEND_ROOT / "tests", BACKEND_ROOT / "scripts"):
        if root.is_dir():
            offenders.extend(legacy_engine_enum_offenders(root))
    assert offenders == [], f"旧助手引擎枚举常量回流: {offenders}"

    from app.core import dsh_bridge

    assert not hasattr(dsh_bridge, FORBIDDEN_ENGINE_ENUM), "枚举常量又回到了 dsh_bridge"


def test_t297_legacy_engine_branch_is_gone() -> None:
    """f-2. 引擎模块里不许再出现「该枚举值的分支」（== / != legacy）。"""
    offenders = legacy_engine_branch_offenders(BACKEND_ROOT)
    assert offenders == [], f"引擎模块里又出现该枚举值的分支: {offenders}"


def test_t297_ratchet_can_see_a_relapse(tmp_path) -> None:
    """f-3. 反向验证：把常量写进临时 app/、把分支写进临时模块 ⇒ 两个检查都必须红。"""
    probe_app = tmp_path / "app"
    probe_app.mkdir()
    (probe_app / "relapse.py").write_text(
        FORBIDDEN_ENGINE_ENUM + " = \"legacy\"\n", encoding="utf-8"
    )
    assert legacy_engine_enum_offenders(probe_app) == ["app/relapse.py"]

    (tmp_path / "engine_probe.py").write_text(
        "if engine == \"legacy\":\n    pass\n", encoding="utf-8"
    )
    assert legacy_engine_branch_offenders(tmp_path, ("engine_probe.py",)) == [
        "engine_probe.py:1"
    ]


# ===== T-304：删枚举后不可达的残留不许回流 =====
# T-297 把 ASSISTANT_ENGINE 收敛成只剩 dsh、未知值回落 dsh 且**不再抛异常**之后，下面两样
# 东西都再也触发不到，T-304 一并删掉。这里守两件事：
#   ① 引擎配置异常类型不许回流（解析器不再抛它 ⇒ 那四个 except 守卫不可达）；
#   ② CLI 侧那个「非法取值」状态不许回流（它只由 ① 产生，是那条不可达守卫的产物）。
# 三个字面量同样**拼出来**：本文件一旦原样写出就会自命中（同 FORBIDDEN_ENGINE_ENUM）。
FORBIDDEN_ENGINE_CONFIG_ERROR = "AssistantEngine" + "ConfigError"
FORBIDDEN_INVALID_ENGINE_VALUE = "invalid" + "_engine"
FORBIDDEN_INVALID_ENGINE_CONST = "STATUS_" + "INVALID_ENGINE"


def engine_residue_offenders(root: Path, needle: str) -> list[str]:
    """root 下仍出现 needle 的 .py（形如 app/core/x.py）。"""
    offenders: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        if needle in _read(path):
            offenders.append(_rel_prefixed(root, path))
    return offenders


def _engine_residue_in_repo(needle: str) -> list[str]:
    offenders = engine_residue_offenders(APP_ROOT, needle)
    for root in (BACKEND_ROOT / "tests", BACKEND_ROOT / "scripts"):
        if root.is_dir():
            offenders.extend(engine_residue_offenders(root, needle))
    return offenders


def test_t304_engine_config_error_is_gone() -> None:
    """g-1. 引擎配置异常类型与它的 except 守卫归零（解析器不再抛 ⇒ 守卫不可达）。"""
    offenders = _engine_residue_in_repo(FORBIDDEN_ENGINE_CONFIG_ERROR)
    assert offenders == [], f"引擎配置异常类型回流: {offenders}"

    from app.core import dsh_bridge

    assert not hasattr(dsh_bridge, FORBIDDEN_ENGINE_CONFIG_ERROR), "类型又回了 dsh_bridge"


def test_t304_illegal_engine_status_is_gone() -> None:
    """g-2. 「非法取值」状态归零：取值字面量与常量名都不许在。"""
    offenders = _engine_residue_in_repo(FORBIDDEN_INVALID_ENGINE_VALUE)
    offenders.extend(engine_residue_offenders(APP_ROOT, FORBIDDEN_INVALID_ENGINE_CONST))
    assert offenders == [], f"非法取值状态回流: {offenders}"

    from app.core import dsh_bridge

    assert not hasattr(dsh_bridge, FORBIDDEN_INVALID_ENGINE_CONST), "状态常量又回了 dsh_bridge"


def test_t304_ratchet_can_see_a_relapse(tmp_path) -> None:
    """g-3. 反向验证：类型/状态写回临时 app/ ⇒ 两个检查都必须红（且互不误报）。"""
    probe_app = tmp_path / "app"
    probe_app.mkdir()
    (probe_app / "relapse.py").write_text(
        "class " + FORBIDDEN_ENGINE_CONFIG_ERROR + "(Exception):\n    pass\n", encoding="utf-8"
    )
    assert engine_residue_offenders(probe_app, FORBIDDEN_ENGINE_CONFIG_ERROR) == ["app/relapse.py"]
    assert engine_residue_offenders(probe_app, FORBIDDEN_INVALID_ENGINE_VALUE) == []

    (probe_app / "status_probe.py").write_text(
        FORBIDDEN_INVALID_ENGINE_CONST + " = \"" + FORBIDDEN_INVALID_ENGINE_VALUE + "\"\n",
        encoding="utf-8",
    )
    assert engine_residue_offenders(probe_app, FORBIDDEN_INVALID_ENGINE_VALUE) == [
        "app/status_probe.py"
    ]
    assert engine_residue_offenders(probe_app, FORBIDDEN_INVALID_ENGINE_CONST) == [
        "app/status_probe.py"
    ]


# ===== T-310：旧 Agent Loop 大分支 / 孵化工具循环开关不许回流 =====
# 三样东西随 T-310 删除：
#   ① api/ai.py 里头「旧 Agent Loop」相关的一切（Python 侧阻塞工具循环的构造点）；
#   ② api/incubate.py 的孵化工具循环开关（T-013d 引入，0 调用方）；
#   ③ 孵化工具循环的取证函数（同上，0 调用方）。
# 字面量同样**拼出来**：本文件原样写出就会自命中。
FORBIDDEN_BLOCKING_LOOP = "blocking" + "_loop_impl"
FORBIDDEN_INCUBATE_SWITCH = "INCUBATE_" + "TOOL_LOOP"
FORBIDDEN_INCUBATE_EVIDENCE = "_incubate_chat_tool_loop_" + "evidence"
FORBIDDEN_ENGINE_USED = "_engine" + "_used"

# 旧 Agent Loop 只在**助手对话两条端点的实现里**被判死；ai.py 里还有一条与助手对话
# 无关的活路径（抽卡对比的 COMPARE 上下文增强，见 test_t310_ai_py 剩余那一条），
# 它由请求体 enable_agent_tools 显式打开，属于业务行为，本刀不许动（任务书硬要求 3）。
ASSISTANT_CHAT_ENTRIES = ("_ai_chat_core", "_ai_chat_stream_core")


def _func_source(text: str, name: str) -> str:
    """取模块级 def 的函数体源码（到下一个顶格行为止）；找不到返回空串。"""
    marker = "def " + name + "("
    at = text.find(marker)
    if at < 0:
        return ""
    lines = text[at:].splitlines()
    out = [lines[0]]
    for line in lines[1:]:
        if line and not line[0].isspace():
            break
        out.append(line)
    return "\n".join(out)


def assistant_chat_loop_offenders(ai_path: Path) -> list[str]:
    """助手对话端点实现里仍出现阻塞工具循环的行（file:func:行内容）。"""
    text = ai_path.read_text(encoding="utf-8")
    offenders: list[str] = []
    for func in ASSISTANT_CHAT_ENTRIES:
        body = _func_source(text, func)
        if not body:
            offenders.append(f"{ai_path.name}:{func}:函数不见了（入口必须仍在）")
            continue
        for line in body.splitlines():
            code = line.strip()
            if not code or code.startswith("#"):
                continue
            if FORBIDDEN_BLOCKING_LOOP in code:
                offenders.append(f"{ai_path.name}:{func}:{code[:60]}")
    return offenders


def t310_residue_offenders(root: Path, needle: str) -> list[str]:
    """root 下仍出现 needle 的 .py（形如 app/api/x.py）。"""
    offenders: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        if needle in _read(path):
            offenders.append(_rel_prefixed(root, path))
    return offenders


def _t310_residue_in_repo(needle: str) -> list[str]:
    offenders = t310_residue_offenders(APP_ROOT, needle)
    for root in (BACKEND_ROOT / "tests", BACKEND_ROOT / "scripts"):
        if root.is_dir():
            offenders.extend(t310_residue_offenders(root, needle))
    return offenders


def test_t310_assistant_chat_loop_branch_is_gone() -> None:
    """h-1. 助手对话端点里不许再出现旧 Agent Loop 的实现（分支已删）。"""
    offenders = assistant_chat_loop_offenders(APP_ROOT / "api" / "ai.py")
    assert offenders == [], f"助手对话端点里又出现了旧工具循环: {offenders}"


def test_t310_ai_py_remaining_blocking_loop_is_only_draw_card() -> None:
    """h-2. ai.py 里剩下的阻塞循环只能落在抽卡对比那条**活路径**上（残留清单，只列不改）。

    抽卡对比（POST /api/ai/draw-card-compare，请求体 enable_agent_tools=true）确实会构造
    一个 CreativeAgentLoop 做 COMPARE 上下文增强 —— 那是现役业务行为，不在「删死分支」
    范围。这条把它的**行数**钉死：任何新增出现都红。
    """
    text = (APP_ROOT / "api" / "ai.py").read_text(encoding="utf-8")
    code_lines = [
        line.strip() for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#") and FORBIDDEN_BLOCKING_LOOP in line
    ]
    assert len(code_lines) == 2, f"ai.py 里阻塞循环的出现处变了（应为抽卡对比那 2 行）: {code_lines}"
    draw_card = _func_source(text, "draw_card_compare")
    assert draw_card, "抽卡对比端点不见了？先确认它没被误删"
    for line in code_lines:
        assert line in draw_card, f"抽卡对比之外出现了阻塞循环: {line}"


def test_t310_incubate_tool_loop_switch_is_gone() -> None:
    """h-3. 孵化工具循环开关、取证函数、旧引擎归属变量全部归零。"""
    for needle in (FORBIDDEN_INCUBATE_SWITCH, FORBIDDEN_INCUBATE_EVIDENCE, FORBIDDEN_ENGINE_USED):
        offenders = _t310_residue_in_repo(needle)
        assert offenders == [], f"已删除的残留回流（{needle}）: {offenders}"

    from app.api import incubate

    assert not hasattr(incubate, "INCUBATE_" + "TOOL_LOOP_ENV"), "开关常量又回到了 incubate"
    assert not hasattr(incubate, FORBIDDEN_INCUBATE_EVIDENCE), "取证函数又回到了 incubate"


def test_t310_ratchet_can_see_a_relapse(tmp_path) -> None:
    """h-4. 反向验证：注入 ⇒ 红（三个检查互不误报）。"""
    probe_app = tmp_path / "app"
    (probe_app / "api").mkdir(parents=True)
    ai_probe = probe_app / "api" / "ai.py"
    ai_probe.write_text(
        "def _ai_chat_core(request):\n"
        "    from app.core.agent_runtime import " + FORBIDDEN_BLOCKING_LOOP + "\n"
        "    return " + FORBIDDEN_ENGINE_USED + "\n"
        "\n"
        "def _ai_chat_stream_core(request):\n"
        "    return None\n",
        encoding="utf-8",
    )
    assert assistant_chat_loop_offenders(ai_probe) == [
        "ai.py:_ai_chat_core:from app.core.agent_runtime import " + FORBIDDEN_BLOCKING_LOOP
    ]
    assert t310_residue_offenders(probe_app, FORBIDDEN_ENGINE_USED) == ["app/api/ai.py"]

    (probe_app / "api" / "incubate.py").write_text(
        FORBIDDEN_INCUBATE_SWITCH + "_ENV = \"" + FORBIDDEN_INCUBATE_SWITCH + "\"\n",
        encoding="utf-8",
    )
    assert t310_residue_offenders(probe_app, FORBIDDEN_INCUBATE_SWITCH) == ["app/api/incubate.py"]
    assert t310_residue_offenders(probe_app, FORBIDDEN_ENGINE_USED) == ["app/api/ai.py"]


# ===== T-311（B5 收尾 S8）：空壳 / 开关 / 对照臂措辞不许回流 =====
# 三样东西随 T-311 一起删除：
#   ① creative 域的本地服务解析点（恒 None 的空壳；T-290 之后就没用了，S8 删）；
#   ② B5 的 A/B 开关常量（S7 时已零引用，S8 连同说明注释一起删）；
#   ③ 「A/B 对照臂」「B 臂」这类过渡期措辞（app 代码里早已没有对立分支，留着只是误导）。
# 前两个字面量**拼出来**：本文件原样写出就会自命中（同 FORBIDDEN_ENGINE_ENUM 的道理）。
FORBIDDEN_CREATIVE_GETTER = "_creative" + "_svc"
FORBIDDEN_CREATIVE_SWITCH = "_CREATIVE_" + "LEGACY_SQL_AB"
FORBIDDEN_AB_PHRASES = ("A/B " + "对照", "B " + "臂")


def test_t311_creative_getter_is_gone() -> None:
    """i-1. 本地服务解析点归零：app 全树搜不到，模块上也取不到。"""
    offenders = engine_residue_offenders(APP_ROOT, FORBIDDEN_CREATIVE_GETTER)
    assert offenders == [], f"已删的 creative 域解析点回流: {offenders}"

    from app.api import creative

    assert not hasattr(creative, FORBIDDEN_CREATIVE_GETTER), "解析点又挂回 creative 模块了"


def test_t311_creative_ab_switch_is_gone() -> None:
    """i-2. B5 的 A/B 开关常量归零：app 全树搜不到，模块上也取不到。"""
    offenders = engine_residue_offenders(APP_ROOT, FORBIDDEN_CREATIVE_SWITCH)
    assert offenders == [], f"已删的 A/B 开关回流: {offenders}"

    from app.api import creative

    assert not hasattr(creative, FORBIDDEN_CREATIVE_SWITCH), "开关常量又挂回 creative 模块了"


def test_t311_no_ab_arm_wording_in_app_code() -> None:
    """i-3. app 代码里不许再出现「A/B 对照」「B 臂」（测试里的「已删除」说明不算）。"""
    offenders: list[str] = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        text = _read(path)
        for phrase in FORBIDDEN_AB_PHRASES:
            if phrase in text:
                offenders.append(f"{_rel(path)}:{phrase}")
    assert offenders == [], f"过渡期对照臂措辞回流（app 代码）: {offenders}"


def test_t311_ratchet_can_see_a_relapse(tmp_path) -> None:
    """i-4. 反向验证：三处注入 ⇒ 三个检查都必须红；删掉注入 ⇒ 必须绿。"""
    probe_app = tmp_path / "app"
    (probe_app / "api").mkdir(parents=True)
    relapse = probe_app / "api" / "relapse.py"
    relapse.write_text(
        "def " + FORBIDDEN_CREATIVE_GETTER + "():\n"
        "    return None\n"
        "\n"
        + FORBIDDEN_CREATIVE_SWITCH + " = False\n"
        "# 过渡期说明：" + FORBIDDEN_AB_PHRASES[0] + " 与 " + FORBIDDEN_AB_PHRASES[1] + "\n",
        encoding="utf-8",
    )
    assert engine_residue_offenders(probe_app, FORBIDDEN_CREATIVE_GETTER) == ["app/api/relapse.py"]
    assert engine_residue_offenders(probe_app, FORBIDDEN_CREATIVE_SWITCH) == ["app/api/relapse.py"]
    hit = [p for p in probe_app.rglob("*.py") if any(x in _read(p) for x in FORBIDDEN_AB_PHRASES)]
    assert [p.name for p in hit] == ["relapse.py"]

    relapse.unlink()
    assert engine_residue_offenders(probe_app, FORBIDDEN_CREATIVE_GETTER) == []
    assert engine_residue_offenders(probe_app, FORBIDDEN_CREATIVE_SWITCH) == []
    assert [p for p in probe_app.rglob("*.py")] == []
