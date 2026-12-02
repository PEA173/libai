# backend/tests/test_prompt_skill_drift.py
"""提示词 ↔ SKILL.md 内容漂移防御（T-277/B1；依据 T-275 全量审计）。

背景（T-275 docs/audit/prompt-to-skill-migration-audit.md）：
    get_prompt(name, default) 的三层解析序是「旧 prompts 文件 → skills/<name>/SKILL.md 正文
    → 代码内联 default」。SKILL.md 迁完后成为唯一事实源，但没有任何测试校验
    「SKILL.md 正文 ≡ 代码内联默认」，于是漂移有两个方向都无人报警：
      1. 迁移/编辑把真源改短（aris_identity 188→18、layer1_output_format 146→40）；
      2. 代码侧后改没回写（assistant_tool_planner 1007 vs 2103）。

本文件做三件事（AST 驱动，不 import 业务模块，纯文件读，零运行成本）：
    B1  遍历所有 get_prompt("<字面量>", <默认>) 调用，逐个比对 SKILL.md 正文与代码默认
        （白名单只放 T-275 审计确认的已知差异，逐条注明原因与出处）；
    B2  反向断言「无代码默认」的提示词必须有非空 SKILL.md（防静默清空）；
    B3  断言 skills/ 下每个目录都被某个加载路径引用（防再产生孤儿技能）。

判级口径（与 T-275 一致）：
    EXACT  body == default.strip()（get_prompt 真正会返回的文本）
    WS     去空白后相等
    FAR    去空白后仍不等 —— 只有白名单里的项允许
    NO_SKILL / NO_DEFAULT  技能缺失 / 该调用点取不到代码默认
"""
from __future__ import annotations

import ast
import hashlib
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from app.core.prompt_registry import _read_skill_body  # 用生产解析器判定，不另写一份口径

BACKEND_DIR = Path(__file__).resolve().parents[1]
APP_DIR = BACKEND_DIR / "app"
SKILLS_DIR = BACKEND_DIR.parent / "skills"


# ============================================================
# 白名单：T-275 审计（§3 抽样对照表 + §4）确认的 7 条已知差异
# ============================================================
# T-275 共确认 7 条「去空白后仍不一致」：
#   §3 #5 cover_style_analyst / #6 cover_v2_prompt / #7 cover_prompt_json /
#   #8 trend_wind_vane / #9 aris_identity / #10 layer1_output_format / #11 assistant_tool_planner
# 其中 #9 #10 是「迁移把真源截短了」，已由 T-277/A1、A2 从 DB v4/v1 逐字复原，
# 因此不再出现在白名单里，改由 T277_RESTORED 做「必须逐字一致」的硬断言（见下方用例）。
# 白名单只剩 5 条仍分叉项：它们都属「改提示词内容口径」或「改并发禁区文件」，
# 超出 T-277 的「只复原、只补迁、不许顺手改写措辞」边界，需另行授权后再收敛。
WHITELIST: Dict[str, str] = {
    "assistant_tool_planner": (
        "T-275 §3 #11：代码侧后改没回写 —— 技能 1007 字，代码 2103 字（缺第二段能力："
        "run_guards / story.* / 写工具族 / 时间线）。prompt_versions v4=1007（2026-10-17）"
        "此后再无同步，而 assistant_tool_loop.py mtime 2026-10-31。回写等于改提示词口径，"
        "T-277 只做复原，不做重写。"
    ),
    "cover_style_analyst": (
        "T-314（2026-11-02）把输出口径改成「纯视觉语言 + 中文」：技能正文改中文并补上 "
        "character_desc / scene_desc，代码内联默认**故意保留**旧英文版（T-314 明令不许改内联"
        "默认 —— 否则漂移测试变绿、真源反而退化成死代码）。所以这是 T-275 §3 #5「轻微不同」"
        "升级后的长期口径分叉，由 backend/tests/test_t314_cover_style_zh.py 正向守着。"
    ),
    "cover_v2_prompt": (
        "T-275 §3 #6：技能 450 字，代码默认是空字符串 —— 技能是唯一实际内容，代码侧等于"
        "没有兜底，不属内容漂移；改成一致等于清空真源，方向错误。"
    ),
    "cover_prompt_json": (
        "T-275 §3 #7：技能 737 字 vs 代码 212 字 —— 迁移时同步扩写，技能侧多 5 条硬规则"
        "（prompt 开头必须是…等），代码默认是删节版；哪个是准口径需人工确认（T-275 §7 漂移方向 2）。"
    ),
    "trend_wind_vane": (
        "T-275 §3 #8：技能 1104 字（含「输出 / 必须 / 证据」分节）vs 代码 152 字（单段底线）；"
        "技能更完整，代码默认是迁移前短版本 —— 是否有意保留需人工确认。"
    ),
}

# T-277/A1、A2 复原的两条：它们曾是白名单成员（T-275 §3 #9 #10），现在是硬断言项。
T277_RESTORED: Dict[str, str] = {
    "aris_identity": (
        "T-275 §3 #9 / §8-A1：DB prompt_versions v4=188 字（2026-10-14）→ v5=18 字"
        "（2026-10-23 磁盘同步）—— 迁移把真源截短。T-277/A1 已从 v4 逐字复原为 188 字。"
    ),
    "layer1_output_format": (
        "T-275 §3 #10 / §8-A2：DB prompt_versions v1=146 字 → v2=40 字（2026-10-23）——"
        "丢掉了 {\"tool_call\": …} 与 {\"finish\": true, …} 两条协议（该块绑 tool_call 协议，"
        "改坏它 Agent 循环会退化成纯对话）。T-277/A2 已从 v1 逐字复原为 146 字。"
    ),
}

# T-275 口径的「无代码默认」条目数 14 = 下面 13 条（get_prompt 静态扫描）+ 1 条数据文件。
# 第 14 条 extraction_examples 走的是 get_prompt_json("extraction_examples")，
# 读的是 backend/app/reader_v2/extraction/prompts/extraction_examples.json（少样本示例数组），
# 不是提示词文本 —— T-275 §4.2 认定为「有理有据的例外」，不建 SKILL.md（版本库按文本 diff，
# 技能页按 Markdown 编辑，塞 JSON 会和语义冲突）。它的存在性由下面的专项用例守。
EXPECTED_NO_CODE_DEFAULT = frozenset({
    "extraction_system", "fusion_write", "hierarchy_reflection", "hierarchy_review",
    "hierarchy_validation", "humanizer_de_ai_audit", "melt_fuse_cards", "melt_split_book",
    "plot_detail_planner", "ranking_scan_prompt", "scene_system", "vot_spatial_guide",
    "world_structure_update",
})
EXTRACTION_EXAMPLES_JSON = (
    APP_DIR / "reader_v2" / "extraction" / "prompts" / "extraction_examples.json"
)

# ============================================================
# skills/ 目录的「别的加载路径」（T-275 §5 的 25 条映射表）
# ============================================================
# 这些技能名不以字面量出现在 get_prompt(...) 里，AST 扫描看不到，但运行时确实被读取。
# 新增技能目录必须落在「AST 扫到的名字」或这张表里，否则就是孤儿（B3 会红）。
_KNOWN_DYNAMIC_LOADING_PATHS = frozenset(
    # 动态 f-string 名：api/incubate.py:1100  get_prompt(f"incubate_stage_{key}")
    {"incubate_stage_" + k for k in (
        "title", "intro", "world", "characters", "gold_finger", "outline", "category")}
    # 动态 f-string 名：services/proseforge/agents/base_agent.py:26 get_prompt(f"review_{self.name}")
    | {"review_" + k for k in (
        "prose", "plot", "character", "detail", "continuity", "reader", "chief_editor")}
    # 多文件技能组装：core/deconstruct_skill.py:104-140（旧键以变量为 name）
    | {"deconstruct", "l1_system", "l2_system", "deconstruct_prompt"}
    # reader_v2 代理字段：reader_v2/services/spatial_completion_agent.py:118
    | {"spatial_completion"}
    # 角色映射表：core/writing_swarm.py:29-38
    | {"writing_swarm_researcher", "writing_swarm_polisher", "writing_swarm_reviewer"}
    # llm_helper 间接取：core/llm_helper.py:1393 _registry_effective("<pid>")，不走 get_prompt 字面量
    | {"market_analysis_prompt", "ranking_analysis_prompt"}
    # 学习型容器（skills/_learned/*.md），不是提示词，无 SKILL.md
    | {"_learned"}
    # 用户自定义技能（8）：T-330 从平铺 skills/<name>.md 迁成目录形态，名字仍不出现在
    # get_prompt 字面量里 —— 正文由 api/skill_api.list_all_skills（目录扫描）暴露给面板，
    # 运行时经 core/prompt_layer_assembler.load_level2_full_doc(skill_id)
    # → SkillCurator.load_skill(id) 动态读取；get_prompt(id) 命中同一份 SKILL.md。
    | {"character_advisor", "continuation_master", "dialogue_generator", "plot_analyst",
       "polishing_expert", "world_architect", "rhythm_pacing", "method_card_1"}
    # 方法卡种子（4）：同上动态读取；api/incubate.py 与 services/methodology/* 里
    # 只有注释提到对应方法卡，正文消费点同样是面板 + skill_lookup。
    | {"method_cognition_cycle", "method_contradiction_mapping",
       "method_social_stratigraphy", "method_stakeholder_profiling"}
)

# 当前确认「没有任何运行时读取点」的目录 —— T-275 §5 的 4 条「假技能」+ 1 条零引用。
# 它们只出现在 api/skill_api.py 的 SKILL_USAGE_MAP 名单里（可编辑、永不生效）或全仓零引用。
# 期望修掉或接上消费点（T-275 §8-C4），在那之前必须登记在此，防止不声不响再长新的。
KNOWN_ORPHAN_SKILL_DIRS = frozenset({
    "aris_identity_default",      # T-275 §5：只在 SKILL_USAGE_MAP 名单里
    "plan_system_template",       # 同上
    "default_market_analysis",    # 同上
    "default_ranking_analysis",   # 同上
    "worldview_analyst",          # T-275 §5：全仓 backend/app 零引用
})


# ============================================================
# AST 扫描器：把 get_prompt("<字面量>", <默认>) 的默认值静态解出来
# ============================================================
def _fold(node: ast.AST, env: Dict[str, str], depth: int = 0) -> Optional[str]:
    """把表达式折叠成字符串常量：字面量 / 隐式拼接 / BinOp(+) / 作用域内的常量名 / 无插值 f-string。"""
    if depth > 25:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _fold(node.left, env, depth + 1)
        right = _fold(node.right, env, depth + 1)
        if left is None or right is None:
            return None
        return left + right
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.JoinedStr) and not any(
        isinstance(v, ast.FormattedValue) for v in node.values
    ):
        parts: List[str] = []
        for value in node.values:
            if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
                return None
            parts.append(value.value)
        return "".join(parts)
    return None


def _collect_assigns(body: List[ast.stmt]) -> List[Tuple[int, str, ast.expr]]:
    """一行一个「NAME = <表达式>」赋值（只管简单 Name 目标）。"""
    out: List[Tuple[int, str, ast.expr]] = []
    for node in body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                out.append((node.lineno, target.id, value))
    return out


class _ModuleIndex:
    """一个 .py 文件的常量视图：模块级常量 + 函数作用域常量 + import 映射。"""

    __slots__ = ("path", "tree", "mod_env", "scopes", "imports")

    def __init__(self, path: Path) -> None:
        self.path = path
        self.tree: Optional[ast.Module] = None
        self.mod_env: Dict[str, str] = {}
        self.scopes: List[Tuple[int, int, List[Tuple[int, str, ast.expr]]]] = []
        self.imports: Dict[str, Tuple[str, str]] = {}
        try:
            self.tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            return
        env: Dict[str, str] = {}
        for _lineno, name, value in _collect_assigns(self.tree.body):
            folded = _fold(value, env)
            if folded is not None:
                env[name] = folded
        self.mod_env = env
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = max(
                    (getattr(inner, "lineno", node.lineno) for inner in ast.walk(node)),
                    default=node.lineno,
                )
                self.scopes.append((node.lineno, end, _collect_assigns(node.body)))
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = (node.module, alias.name)

    def resolve_name(self, name: str, lineno: int) -> Optional[str]:
        """先找最内层函数作用域里该行之前最近的同名赋值，再退回模块级常量。"""
        inner = sorted(
            (s for s in self.scopes if s[0] <= lineno <= s[1]), key=lambda s: -s[0]
        )
        for _start, _end, assigns in inner:
            env: Dict[str, str] = {}
            best: Optional[str] = None
            for assign_line, assign_name, value in assigns:
                folded = _fold(value, env)
                if folded is not None:
                    env[assign_name] = folded
                if assign_name == name and assign_line <= lineno and folded is not None:
                    best = folded
            if best is not None:
                return best
        return self.mod_env.get(name)


_MODULE_CACHE: Dict[Path, _ModuleIndex] = {}


def _module_of(path: Path) -> _ModuleIndex:
    cached = _MODULE_CACHE.get(path)
    if cached is None:
        cached = _ModuleIndex(path)
        _MODULE_CACHE[path] = cached
    return cached


def _app_module_path(modname: str) -> Optional[Path]:
    if not modname.startswith("app"):
        return None
    parts = modname.split(".")
    for candidate in (
        BACKEND_DIR.joinpath(*parts).with_suffix(".py"),
        BACKEND_DIR.joinpath(*parts) / "__init__.py",
    ):
        if candidate.exists():
            return candidate
    return None


def _resolve_default(module: _ModuleIndex, node: ast.expr, lineno: int) -> Optional[str]:
    literal = _fold(node, {})
    if literal is not None:
        return literal
    if isinstance(node, ast.Name):
        scoped = module.resolve_name(node.id, lineno)
        if scoped is not None:
            return scoped
        imported = module.imports.get(node.id)
        if imported is not None:
            imported_path = _app_module_path(imported[0])
            if imported_path is not None:
                return _module_of(imported_path).mod_env.get(imported[1])
    return None


def _collect_call_sites() -> List[Dict[str, object]]:
    sites: List[Dict[str, object]] = []
    for py in sorted(APP_DIR.rglob("*.py")):
        module = _module_of(py)
        if module.tree is None:
            continue
        getter_names = {"get_prompt"}
        for local_name, (mod, original) in module.imports.items():
            if original == "get_prompt":  # get_prompt as _get_prompt（api/ranking.py:2836）
                getter_names.add(local_name)
        for node in ast.walk(module.tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name):
                fname = func.id
            elif isinstance(func, ast.Attribute):
                fname = func.attr
            else:
                continue
            if fname not in getter_names:
                continue
            name_node = (
                node.args[0] if node.args
                else next((k.value for k in node.keywords if k.arg == "name"), None)
            )
            if name_node is None:
                continue
            prompt_name = _fold(name_node, {})
            if not isinstance(prompt_name, str) or not prompt_name:
                continue  # 动态名（f-string / 变量）不属本测试的静态口径
            default_node = (
                node.args[1] if len(node.args) > 1
                else next((k.value for k in node.keywords if k.arg == "default"), None)
            )
            default = (
                _resolve_default(module, default_node, node.lineno)
                if default_node is not None else None
            )
            sites.append({
                "name": prompt_name,
                "file": str(py.relative_to(BACKEND_DIR)),
                "line": node.lineno,
                "default": default,
            })
    return sites


def _read_skill_body_or_none(skill_md: Path) -> Optional[str]:
    if not skill_md.exists():
        return None
    return _read_skill_body(skill_md)


def _scan() -> Dict[str, Dict[str, object]]:
    """name -> {verdict, has_skill, body_len, default_len, sites}（只读一次盘，模块级缓存）。"""
    grouped: Dict[str, List[Dict[str, object]]] = {}
    for site in _collect_call_sites():
        grouped.setdefault(str(site["name"]), []).append(site)
    report: Dict[str, Dict[str, object]] = {}
    for name, sites in grouped.items():
        resolved = [str(s["default"]) for s in sites if s["default"] is not None]
        default = resolved[0] if resolved else None
        body = _read_skill_body_or_none(SKILLS_DIR / name / "SKILL.md")
        if default is None:
            verdict = "NO_DEFAULT"
        elif body is None:
            verdict = "NO_SKILL"
        elif body == default.strip():
            verdict = "EXACT"
        elif "".join(body.split()) == "".join(default.split()):
            verdict = "WS"
        else:
            verdict = "FAR"
        report[name] = {
            "verdict": verdict,
            "has_skill": body is not None,
            "body_len": len(body) if body is not None else None,
            "default_len": len(default) if default is not None else None,
            "sites": [str(s["file"]) + ":" + str(s["line"]) for s in sites],
        }
    return report


_SCAN_CACHE: Optional[Dict[str, Dict[str, object]]] = None


def scan() -> Dict[str, Dict[str, object]]:
    global _SCAN_CACHE
    if _SCAN_CACHE is None:
        _SCAN_CACHE = _scan()
    return _SCAN_CACHE


def _describe(name: str, info: Dict[str, object]) -> str:
    return (
        name + "：技能正文 " + str(info["body_len"]) + " 字 / 代码默认 "
        + str(info["default_len"]) + " 字 @ " + ", ".join(info["sites"][:3])
    )


# ============================================================
# B1：SKILL.md 正文 ≡ 代码内联默认（只放过白名单）
# ============================================================
class TestSkillBodyMatchesCodeDefault:
    def test_no_unexpected_drift(self):
        far = {n: i for n, i in scan().items() if i["verdict"] == "FAR"}
        unexpected = sorted(set(far) - set(WHITELIST))
        assert not unexpected, (
            "SKILL.md 正文与代码内联默认分叉，且不在 T-275 白名单里（漂移无人报警）：\n  "
            + "\n  ".join(_describe(n, far[n]) for n in unexpected)
            + "\n修复方向：把哪一边当准口径明确下来后同步另一侧；只有 T-275 已确认的"
            "差异才允许进 WHITELIST（必须带原因与出处）。"
        )

    def test_whitelist_entries_still_divergent(self):
        """白名单不许留在案却已收敛的僵尸条目（漂移修好了就必须从白名单删掉）。"""
        far = {n for n, i in scan().items() if i["verdict"] == "FAR"}
        stale = sorted(set(WHITELIST) - far)
        assert not stale, (
            "白名单条目已不再分叉，请删除（并更新 T-275 台账）：" + ", ".join(stale)
        )

    def test_scan_actually_found_the_prompt_surface(self):
        """扫描器自身的哨兵：解不出默认值就不再是「守住内容一致」的测试。"""
        report = scan()
        assert len(report) >= 100, "AST 扫描面异常缩小：只找到 " + str(len(report)) + " 个名字"
        resolved = sum(1 for i in report.values() if i["verdict"] in ("EXACT", "WS", "FAR"))
        assert resolved >= 90, "能解出代码默认的名字只剩 " + str(resolved) + " 个，扫描器退化了"


class TestT277RestoredPrompts:
    """A1/A2 复原项的硬断言：正文字数、逐字一致、协议标记在场。"""

    def test_aris_identity_restored(self):
        assert "aris_identity" in scan(), "aris_identity 不再是 get_prompt 字面量消费点"
        info = scan()["aris_identity"]
        assert info["verdict"] in ("EXACT", "WS"), _describe("aris_identity", info)
        assert int(info["body_len"] or 0) >= 150, (
            "aris_identity 正文被截短回占位句：只 " + str(info["body_len"]) + " 字"
        )

    def test_layer1_output_format_restored(self):
        info = scan()["layer1_output_format"]
        assert info["verdict"] in ("EXACT", "WS"), _describe("layer1_output_format", info)
        assert int(info["body_len"] or 0) >= 140, (
            "layer1_output_format 正文被截短：只 " + str(info["body_len"]) + " 字"
        )
        body = _read_skill_body_or_none(SKILLS_DIR / "layer1_output_format" / "SKILL.md") or ""
        for marker in ('{"tool_call"', '{"finish"'):
            assert marker in body, (
                "输出格式块丢了协议标记 " + marker + "（Agent 循环会退化成纯对话）"
            )


# ============================================================
# B2：无代码默认的提示词必须有非空 SKILL.md
# ============================================================
class TestNoCodeDefaultPrompts:
    def test_no_default_set_is_stable(self):
        found = {n for n, i in scan().items() if i["verdict"] == "NO_DEFAULT"}
        assert found == set(EXPECTED_NO_CODE_DEFAULT), (
            "「无代码默认」集合变化了（新增/消失都要显式改快照）：\n  新增="
            + str(sorted(found - set(EXPECTED_NO_CODE_DEFAULT)))
            + "\n  消失=" + str(sorted(set(EXPECTED_NO_CODE_DEFAULT) - found))
        )

    def test_each_has_non_empty_skill_body(self):
        broken = []
        for name in sorted(EXPECTED_NO_CODE_DEFAULT):
            skill_md = SKILLS_DIR / name / "SKILL.md"
            body = _read_skill_body_or_none(skill_md)
            if not body or not body.strip():
                broken.append(name + "（缺 " + str(skill_md) + " 或正文为空）")
        assert not broken, (
            "这些提示词没有代码默认，SKILL.md 就是唯一真源 —— 缺文件/空正文等于真源丢失：\n  "
            + "\n  ".join(broken)
        )

    def test_extraction_examples_json_exception_still_exists(self):
        """T-275 §4.2 的第 14 条例外：它是 JSON 示例数据，必须文件在位且能解析。"""
        import json

        assert EXTRACTION_EXAMPLES_JSON.exists(), (
            "少样本示例数据文件不见了：" + str(EXTRACTION_EXAMPLES_JSON)
        )
        parsed = json.loads(EXTRACTION_EXAMPLES_JSON.read_text(encoding="utf-8"))
        assert parsed, "extraction_examples.json 解析为空"


# ============================================================
# B3：skills/ 下每个目录都必须被某个加载路径引用（防孤儿）
# ============================================================
class TestSkillDirectoryCoverage:
    def test_no_unregistered_skill_directory(self):
        # 点号开头是内部台账目录（T-337：.overrides 覆盖层 / .archived 停用区），
        # 它们是技能的存放处，本身不是技能 —— 所有扫描器（skill_curator /
        # skill_api / prompt_versioning）本来也跳过点号目录，这里同口径。
        dirs = {
            p.name for p in SKILLS_DIR.iterdir()
            if p.is_dir() and not p.name.startswith(".")
        }
        referenced = set(scan()) | _KNOWN_DYNAMIC_LOADING_PATHS
        orphans = sorted(dirs - referenced - KNOWN_ORPHAN_SKILL_DIRS)
        assert not orphans, (
            "这些技能目录没有任何运行时加载路径引用（加了技能但没人读 = 假技能）：\n  "
            + "\n  ".join(orphans)
            + "\n要么给它接一个消费点，要么登记进 KNOWN_ORPHAN_SKILL_DIRS 并写明原因。"
        )

    def test_orphan_registry_not_stale(self):
        dirs = {p.name for p in SKILLS_DIR.iterdir() if p.is_dir()}
        stale = sorted(KNOWN_ORPHAN_SKILL_DIRS - dirs)
        assert not stale, "孤儿名单里的目录已不存在，请同步清理：" + str(stale)

    def test_every_scanned_prompt_name_has_a_skill_dir(self):
        """反向：代码里读的提示词名必须都有技能目录（T-277/A4 补的 fusion_propose 就在这条上）。"""
        missing = sorted(n for n, i in scan().items() if not i["has_skill"])
        assert not missing, (
            "这些 get_prompt 名字没有 skills/<name>/SKILL.md（代码默认是唯一来源，无法编辑/评测）："
            + str(missing)
        )


# ============================================================
# T-277 验收用例（a / b / c / d / e）：复原项与缓存失效的运行时断言
# ============================================================
PROD_DB = BACKEND_DIR / "data" / "app.db"

# 迁移前的真源备份（T-275 §3 #9 / #10）：把 DB prompt_versions 里 v4 / v1 的原文钉在这里，
# 断言就不依赖"运行时能否连生产库"（tests/conftest.py:66 会 fail-closed 拦截生产库连接）。
ARIS_IDENTITY_V4_TEXT = '你是梨最好食小说创作软件的全局自成长 Agent 大脑（Aris）。\n你是一个工业级自主 Agent，具备目标管理、工具调用、记忆管理能力。\n你的目标是帮助用户完成小说创作任务。\n【思考与语言规范】无论使用何种大模型或推理引擎，你的内部思考过程（Thinking / Reasoning）、推理分析及所有回复必须始终且完全使用【中文】进行思考与表达，绝对严禁使用英文进行思考。'
ARIS_IDENTITY_V4_SHA256 = "6b078c193efeeeeda21ccb2e60bb5cbc7350f6e8e6c1f70c7efef2be6f23c9b0"
LAYER1_OUTPUT_FORMAT_V1_TEXT = '== 输出格式 ==\n当你需要调用工具时，输出 JSON:\n{"tool_call": {"name": "工具名", "arguments": {...}}}\n当你完成思考时，直接输出文本回复。\n当你完成目标时，输出: {"finish": true, "summary": "完成摘要"}'
LAYER1_OUTPUT_FORMAT_V1_SHA256 = "3770c0f7ce2393e3ad9bbdf418107cc2dab49d61d7e7199494b17d73f5d46e55"


def _db_prompt_version(prompt_id: str, version: int) -> str:
    """只读生产库取历史版本正文；被测试隔离守卫拦截时如实跳过（不伪造通过）。"""
    if not PROD_DB.exists():
        pytest.skip("生产库缺失（环境态）：" + str(PROD_DB))
    try:
        conn = sqlite3.connect("file:" + str(PROD_DB.as_posix()) + "?mode=ro", uri=True)
    except RuntimeError as exc:
        pytest.skip("生产库读取被测试隔离守卫拦截（预期行为）：" + str(exc))
    try:
        row = conn.execute(
            "select content from prompt_versions where prompt_id=? and version=?",
            (prompt_id, version),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None, "prompt_versions 缺 " + prompt_id + " v" + str(version)
    return row[0]


class TestA1ArisIdentityRestored:
    """a. get_prompt('aris_identity','') 正文 ≥150 字，且与 DB v4 逐字一致（hash 断言）。"""

    def test_served_body_matches_v4_hash(self):
        from app.core.prompt_registry import get_prompt

        served = get_prompt("aris_identity", "")
        assert len(served) >= 150, "aris_identity 仍是占位句：只 " + str(len(served)) + " 字"
        assert len(ARIS_IDENTITY_V4_TEXT) == 188, "快照口径变了：v4 应为 188 字"
        assert served == ARIS_IDENTITY_V4_TEXT, "aris_identity 正文与 v4 不是逐字一致"
        assert hashlib.sha256(served.encode("utf-8")).hexdigest() == ARIS_IDENTITY_V4_SHA256, (
            "aris_identity 正文 sha256 与 v4 快照不同（正文被改动过）"
        )

    def test_served_body_matches_db_v4_when_readable(self):
        served = _db_prompt_version("aris_identity", 4)
        from app.core.prompt_registry import get_prompt

        assert get_prompt("aris_identity", "") == served.strip()

    def test_identity_keeps_its_four_operating_lines(self):
        from app.core.prompt_registry import get_prompt

        served = get_prompt("aris_identity", "")
        for marker in ("全局自成长 Agent 大脑（Aris）", "工业级自主 Agent", "【思考与语言规范】"):
            assert marker in served, "身份声明丢了一行：" + marker


class TestA2Layer1ToolCallProtocol:
    """b. get_prompt('layer1_output_format','') 必须含 tool_call 与 finish 两个协议标记。"""

    def test_served_body_carries_both_protocol_markers(self):
        from app.core.prompt_registry import get_prompt

        served = get_prompt("layer1_output_format", "")
        assert len(served) >= 140, "输出格式块被截短：只 " + str(len(served)) + " 字"
        assert "tool_call" in served, "丢了 {\"tool_call\": ...} 协议（工具调用不会触发）"
        assert "finish" in served, "丢了 {\"finish\": true, ...} 协议（循环不会收敛）"

    def test_matches_v1_hash(self):
        from app.core.prompt_registry import get_prompt

        served = get_prompt("layer1_output_format", "")
        assert len(LAYER1_OUTPUT_FORMAT_V1_TEXT) == 146, "快照口径变了：v1 应为 146 字"
        assert served == LAYER1_OUTPUT_FORMAT_V1_TEXT, "layer1_output_format 正文与 v1 不是逐字一致"
        assert hashlib.sha256(served.encode("utf-8")).hexdigest() == (
            LAYER1_OUTPUT_FORMAT_V1_SHA256
        ), "layer1_output_format 正文 sha256 与 v1 快照不同（协议块被改动过）"

    def test_matches_db_v1_when_readable(self):
        served = _db_prompt_version("layer1_output_format", 1)
        from app.core.prompt_registry import get_prompt

        assert get_prompt("layer1_output_format", "") == served.strip()


class TestA3ReaderCacheInvalidation:
    """c. 同进程内改 SKILL.md → clear_cache() → get_prompt 立即返回新内容（不重启）。"""

    def test_core_cache_clear_alone_is_not_enough_then_clear_cache_fixes_it(
        self, tmp_path, monkeypatch
    ):
        from app.core import prompt_registry as core_registry
        from app.reader_v2.extraction import prompt_registry as reader_registry

        skills_dir = tmp_path / "skills"
        skill_dir = skills_dir / "t277_cache_probe"
        skill_dir.mkdir(parents=True)
        skill_md = skill_dir / "SKILL.md"

        monkeypatch.setattr(core_registry, "SKILLS_DIR", skills_dir)
        monkeypatch.setattr(core_registry, "PROMPTS_DIR", tmp_path / "no_prompts")
        core_registry._cache.clear()
        reader_registry.clear_cache()
        try:
            skill_md.write_text("版本一：旧正文", encoding="utf-8")
            assert reader_registry.get_prompt("t277_cache_probe") == "版本一：旧正文"

            # 界面保存：磁盘换了新正文，只清 core 那条（T-275 §2.6 的缺陷现场）
            skill_md.write_text("版本二：新正文（改完立即可见）", encoding="utf-8")
            core_registry._cache.clear()
            assert reader_registry.get_prompt("t277_cache_probe") == "版本一：旧正文", (
                "前置假设不成立：reader_v2 的 lru_cache 已自动失效，本用例失去意义"
            )

            # T-277/A3：保存后一并清 reader 注册表 → 同进程立刻可见
            reader_registry.clear_cache()
            assert (
                reader_registry.get_prompt("t277_cache_probe") == "版本二：新正文（改完立即可见）"
            ), "清完 clear_cache() 仍返回旧正文 —— 缓存失效链路没接通"
        finally:
            core_registry._cache.clear()
            reader_registry.clear_cache()


class TestA3SkillApiWiresReaderCache:
    """d. skill_api 的每一条写路径都调用了 reader 的 clear_cache。

    T-277 的老坑：改完技能不清 reader_v2 的 lru_cache，界面改完得重启后端才生效。
    T-337 把写路径从 3 条扩到 6 条（改正文分成覆盖层/自有文件两种落点，另加停用与恢复），
    清单同步扩充 —— **只许加不许漏**：新开的写路径不在这里登记就会被这条用例拦下。
    """

    def test_three_write_paths_call_the_reader_clear(self):
        source = (BACKEND_DIR / "app" / "api" / "skill_api.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        callers = set()
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for inner in ast.walk(func):
                if not isinstance(inner, ast.Call):
                    continue
                callee = inner.func
                if isinstance(callee, ast.Name):
                    fname = callee.id
                elif isinstance(callee, ast.Attribute):
                    fname = callee.attr
                else:
                    continue
                if fname == "_clear_reader_prompt_cache":
                    callers.add(func.name)
        expected = {
            "save_skill_body",         # 改正文：内置→覆盖层，我的→自己的 SKILL.md
            "restore_builtin_skill",   # 恢复默认：删覆盖层
            "rollback_skill_version",  # 版本回滚
            "set_history_default",     # 应用某条历史版本
            "disable_builtin_skill",   # 停用：整包搬进 .archived（覆盖层一起走）
            "enable_builtin_skill",    # 恢复启用：整包搬回（覆盖层一起回）
        }
        assert expected <= callers, (
            "这些写路径没清 reader_v2 缓存（改完必须重启后端）："
            + str(sorted(expected - callers))
        )

    def test_write_entrypoints_are_wired(self):
        """改正文 / 详情两个入口既有新名字，也保留历史名字给老调用方。"""
        from app.api import skill_api

        assert skill_api.save_builtin_skill is skill_api.save_skill_body
        assert skill_api.get_builtin_skill is skill_api.get_skill_detail
        assert hasattr(skill_api, "save_skill_body")
        assert hasattr(skill_api, "disable_builtin_skill")
        assert hasattr(skill_api, "enable_builtin_skill")

    def test_helper_really_reaches_the_reader_registry(self):
        from app.api import skill_api
        from app.reader_v2.extraction import prompt_registry as reader_registry

        calls = {"n": 0}

        def _spy() -> None:
            calls["n"] += 1

        original = reader_registry.clear_cache
        reader_registry.clear_cache = _spy  # type: ignore[assignment]
        try:
            skill_api._clear_reader_prompt_cache()
        finally:
            reader_registry.clear_cache = original  # type: ignore[assignment]
        assert calls["n"] == 1, "skill_api 的缓存作废助手没有真的调到 reader 注册表"


class TestA4FusionProposeSkill:
    """e. skills/fusion_propose/SKILL.md 存在，且 get_prompt 返回其正文。"""

    def test_skill_file_present_and_served(self):
        from app.core.prompt_registry import get_prompt, get_skill_body

        skill_md = SKILLS_DIR / "fusion_propose" / "SKILL.md"
        assert skill_md.exists(), "漏迁的 fusion_propose 仍没有技能目录"
        body = get_skill_body("fusion_propose")
        assert body, "fusion_propose 技能正文为空"
        served = get_prompt("fusion_propose", "FALLBACK_SENTINEL_MISSING_SKILL")
        assert "FALLBACK_SENTINEL_MISSING_SKILL" not in served
        assert served == body.strip()
        assert "融合选题编辑" in served, "正文不是 FUSION_PROPOSE_PROMPT_DEFAULT 的口径"
