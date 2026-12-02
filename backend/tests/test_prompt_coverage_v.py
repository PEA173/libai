# backend/tests/test_prompt_coverage_v.py
"""
⑤ Prompt Coverage Invariant —— 25 条 Registry 条目的运行时真源机器判定

⑤ 要回答的唯一问题（禁止人工 grep 作答，必须机器可重复）：
    每一个应受 Prompt Registry 管辖的 Prompt，正常运行时的 effective 内容
    到底来自哪里？

三分类定义（逐字来自 ⑤ 验收口径，本文件按此机器分桶）：
    A. canonical_runtime_source —— Registry → get_prompt → effective；
       Registry file 就是运行时 effective 真源（生产落盘文件存在且非空 +
       消费点通道接通 + 哨兵探针证明文件内容真到达消费点）。
    B. legal_fallback_only —— 正常路径由 Registry 供给 effective，代码 default
       只在 Registry 异常时兜底，且能证明 fallback ≠ normal effective source。
       机器判据：存在运行时消费点直接读 Registry DB 已发布内容
       （get_effective_content）作为正常供给——当前应为 0 条。
    C. metadata_only —— Registry 有登记，但正常运行的服务方仍是代码 default
       （生产文件缺位 → get_prompt 每次回落 default）。不能拿 source_mode=
       canonical_registry 的 DB 元数据盖过去——必须如实列为残留治理项。
    unexpected_second_source —— 同一 Prompt 实体存在第二个正常 effective 来源
       （绕过 get_prompt 的常量直用、第二文件目录、第二 Store、model_config
       旧值等）。必须为 0。

判定规则（硬口径）：
    M（C 桶条数）> 0 → ⑤ = PARTIAL（未完成），不许为好看归入合法 fallback；
    M == 0 且其余四桶全 0/对账 → ⑤ 具备 CLOSED 条件。

边界（本测试显式守护，勿"顺手统一"）：
    - GROUNDED_SYSTEM_PROMPT（Global AI Assistant，前端）有意独立于 Registry，
      不得迁入 aris_identity —— 两个不同 Agent ≠ 第二真源；
    - reader_v2 / world_model m2_11 / meme_adapter 是 OUTSIDE 子系统：
      实体名与 25 条零交集即可，不算第二 Store（不同实体≠同实体第二来源）；
    - 2 条 DYNAMIC_ASSEMBLER pending 零版本留账，明确排除出 25 分母。

快照棘轮：EXPECTED_* 是登记在案的覆盖状态。任何条目换桶（如物化文件把
C 翻成 A）必须显式改快照 = 承认覆盖状态变化，防止无声漂移。
"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import aiosqlite
import pytest

from app.services import prompt_adoption as pa
from app.services import prompt_versioning as pv


# ============================================================
# 常量与覆盖状态快照（棘轮）
# ============================================================

BACKEND_DIR = Path(__file__).resolve().parents[1]
FRONTEND_SRC = BACKEND_DIR.parent / "ui-frontend" / "src"

# 生产落盘目录：从模块文件位置推导，绝不使用被 fixture patch 掉的 PROMPTS_DIR
PROD_PROMPTS_DIR = Path(pv.__file__).resolve().parent.parent / "config" / "prompts"
# Skill 迁移（2026-10-22）：25 条的生产真源物化为技能包 SKILL.md；
# 2026-10-23 用户口径再迁移：技能数据唯一真源改为**软件根目录下的 skills/**
# （对标 OpenWrite；get_prompt 解析序：旧文件 → 技能正文 → 代码 default）。
# 覆盖裁定据此扩展：技能正文非空 = 生产 effective 真源在位（A 桶）。
PROD_SKILLS_DIR = BACKEND_DIR.parent / "skills"
PROD_DB = BACKEND_DIR / "data" / "app.db"

# 25 条 adopted 全集（activation=prompt_file）
EXPECTED_ADOPTED = frozenset({
    "aris_identity",
    "layer1_output_format",
    "agent_grounding_hard_constraint",
    "assistant_tool_planner",
    "review_continuity",
    "review_character",
    "review_prose",
    "review_plot",
    "review_reader",
    "review_detail",
    "review_chief_editor",
    "incubate_stage_category",
    "incubate_stage_world",
    "incubate_stage_title",
    "incubate_stage_outline",
    "incubate_stage_characters",
    "incubate_stage_gold_finger",
    "incubate_stage_intro",
    "ai_prose_generation_skeleton",
    "ai_prose_candidate_skeleton",
    "incubate_assistant_chat",
    "incubate_assistant_draft",
    "incubate_ranking_scan",
    "market_analysis_prompt",
    "ranking_analysis_prompt",
})

# A 桶快照：全部 25 条 —— 生产 effective 真源在位且非空。
# ⑤ 物化裁定（2026-10-05 用户裁定「物化全部 18 条」）：18 条 metadata_only 已全部
# 物化（ensure_published_file 只补缺失文件，published v1 == 代码 default 逐字节一致
# 已证 → 零内容变化的纯真源翻转），C 桶清零。
# ⑤ Skill 迁移裁定（2026-10-22 用户裁定「提示词全部换 skill、彻底替换」）：25 条的
# 生产真源从 config/prompts/{pid}.md 迁移为 config/skills/{pid}/SKILL.md（正文非空
# 即在位），旧目录清空；换源属显式覆盖状态变化，本快照与分桶判据已同步扩展。
EXPECTED_A = EXPECTED_ADOPTED

# C 桶快照：物化后为空。若快照重新出现 C 条目 = 覆盖状态回退（文件被删/登记被改），
# verdict 测试会失败并要求显式确认 —— 棘轮反向保护。
EXPECTED_C: frozenset = frozenset()

# B 桶快照：当前无任何运行时消费点读 Registry DB 内容作正常供给
EXPECTED_B: frozenset = frozenset()

EXPECTED_PENDING = frozenset({"llm_policy_injection", "sub_agent_skeleton"})

# 路由内部消费点（无法独立调用其函数，用与消费点逐字相同的 get_prompt 表达式做探针）
ROUTE_INTERNAL_PIDS = (
    "ai_prose_generation_skeleton",
    "ai_prose_candidate_skeleton",
    "incubate_assistant_chat",
    "incubate_assistant_draft",
    "incubate_ranking_scan",
    "assistant_tool_planner",
)

# 代码 default 常量 → 所属条目（第二来源扫描的靶子）
_CONST_BY_PID: Dict[str, tuple] = {
    "aris_identity": ("ARIS_IDENTITY_DEFAULT",),
    "layer1_output_format": ("LAYER1_OUTPUT_FORMAT_DEFAULT",),
    "agent_grounding_hard_constraint": ("GROUNDING_HARD_CONSTRAINT",),
    "assistant_tool_planner": ("PLAN_SYSTEM_TEMPLATE",),
    "ai_prose_generation_skeleton": ("AI_PROSE_GENERATION_SKELETON",),
    "ai_prose_candidate_skeleton": ("AI_PROSE_CANDIDATE_SKELETON",),
    "incubate_assistant_chat": ("INCUBATE_ASSISTANT_CHAT",),
    "incubate_assistant_draft": ("INCUBATE_ASSISTANT_DRAFT",),
    "incubate_ranking_scan": ("INCUBATE_RANKING_SCAN",),
    "market_analysis_prompt": ("MARKET_ANALYSIS_PROMPT", "_DEFAULT_MARKET_ANALYSIS_PROMPT"),
    "ranking_analysis_prompt": ("RANKING_ANALYSIS_PROMPT", "_DEFAULT_RANKING_ANALYSIS_PROMPT"),
}


# ============================================================
# 夹具（与 test_prompt_migration_iii 同款隔离）
# ============================================================

@pytest.fixture
async def env(monkeypatch, tmp_path):
    db_path = str(tmp_path / "prompt_coverage_v.db")

    async def fake_standalone(name="app"):
        conn = await aiosqlite.connect(db_path)
        conn.row_factory = aiosqlite.Row
        return conn

    monkeypatch.setattr(pv, "get_standalone_db", fake_standalone)
    from app.services import prompt_evaluation as pe
    monkeypatch.setattr(pe, "get_standalone_db", fake_standalone)

    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    monkeypatch.setattr(pv, "PROMPTS_DIR", prompts_dir)

    from app.core import llm_helper, prompt_registry
    monkeypatch.setattr(prompt_registry, "PROMPTS_DIR", prompts_dir)
    # Skill 迁移（2026-10-22）：隔离内置技能层（config/skills）——探针 OFF 相位
    # 必须回落代码 default；技能真源由 test_coverage_verdict 的生产检查单独守护
    builtin_skills_dir = tmp_path / "skills_builtin"
    builtin_skills_dir.mkdir()
    monkeypatch.setattr(prompt_registry, "SKILLS_DIR", builtin_skills_dir)
    # 发布落盘目标（prompt_versioning.BUILTIN_SKILLS_DIR）也必须隔离：
    # 未 patch 时 publish 会直接写生产 config/skills/<id>/SKILL.md（2026-10-23 实测污染）。
    monkeypatch.setattr(pv, "BUILTIN_SKILLS_DIR", builtin_skills_dir)
    prompt_registry._cache.clear()
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", tmp_path / "model_config.json")

    yield {"prompts_dir": prompts_dir, "db_path": db_path}

    prompt_registry._cache.clear()


# ============================================================
# 源码扫描基础设施
# ============================================================

def _app_sources() -> Dict[str, str]:
    """backend/app 全部生产源码（排除测试文件）：{相对路径: 文本}。"""
    out: Dict[str, str] = {}
    for py in sorted((BACKEND_DIR / "app").rglob("*.py")):
        rel = py.relative_to(BACKEND_DIR).as_posix()
        if py.name.startswith("test_") or "/tests/" in f"/{rel}":
            continue
        out[rel] = py.read_text(encoding="utf-8", errors="replace")
    return out


def _squash(src: str) -> str:
    return re.sub(r"\s+", "", src)


def _find_channel(pid: str, sources: Dict[str, str]) -> Optional[Tuple[str, str]]:
    """定位条目的运行时 Registry 消费通道（get_prompt 调用点）。

    返回 (通道类型, 文件相对路径)；None = 无通道（比 metadata_only 更严重，
    意味着 Registry 有登记但运行时压根不经过 Registry 取该 Prompt）。
    """
    # 1) 字面量消费点（逐行；跳过整行注释）
    needle = f'get_prompt("{pid}"'
    for rel, src in sources.items():
        for line in src.splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or needle not in line:
                continue
            return ("get_prompt_literal", rel)

    # 2) llm_helper 间接消费（_registry_effective 跨行调用 → 整文件去空白匹配）
    if pid in ("market_analysis_prompt", "ranking_analysis_prompt"):
        rel = "app/core/llm_helper.py"
        if rel in sources and f'_registry_effective("{pid}"' in _squash(sources[rel]):
            return ("registry_effective", rel)

    # 3) review_* 模板消费（BaseReviewAgent.system_prompt 属性）
    if pid.startswith("review_"):
        rel = "app/services/proseforge/agents/base_agent.py"
        if rel in sources and 'get_prompt(f"review_{self.name}"' in _squash(sources[rel]):
            return ("template_review", rel)

    # 4) incubate_stage_* 模板消费（_RegistryStagePrompts.__getitem__/.get）
    if pid.startswith("incubate_stage_"):
        rel = "app/api/incubate.py"
        if rel in sources and 'get_prompt(f"incubate_stage_{key}"' in _squash(sources[rel]):
            return ("template_stage", rel)

    return None


def _code_lines(lines: List[str]) -> List[Tuple[int, str, bool]]:
    """(行号, 行文本, 是否在 docstring 内) —— 简易三引号状态机。"""
    out: List[Tuple[int, str, bool]] = []
    in_doc = False
    for i, ln in enumerate(lines, 1):
        out.append((i, ln, in_doc))
        ticks = ln.count('"""') + ln.count("'''")
        if ticks % 2 == 1:
            in_doc = not in_doc
    return out


def _db_getter_sites(sources: Dict[str, str]) -> List[str]:
    """B 桶探测 + 第二来源探测：get_effective_content（Registry DB 内容读取）使用点。

    允许 = 服务/控制面（prompt_versioning 本体、prompt_ops 编辑器 GET、
    prompt_adoption 登记面、prompt_evaluation 评测）+ ai.py 设置页编辑链
    （_sync_prompts_to_registry，写路径比对，非运行时供给）。
    其余任何命中 = 有运行时消费点直读 DB 内容 → 必须显式归入 B 桶进快照，
    否则即为未分类的第二来源 —— 测试失败并给出 file:line。
    """
    service_files = {
        "app/services/prompt_versioning.py",
        "app/api/prompt_ops.py",
        "app/services/prompt_adoption.py",
        "app/services/prompt_evaluation.py",
        "app/services/ai_capability_tools.py",
    }
    violations: List[str] = []
    for rel, src in sources.items():
        if rel in service_files:
            continue
        lines = src.splitlines()
        for i, ln in enumerate(lines):
            if "get_effective_content(" not in ln or ln.strip().startswith("#"):
                continue
            # 向上找最近的 def（缩进归零的函数头），判定是否编辑链
            enclosing = ""
            for j in range(i, -1, -1):
                m = re.match(r"\s*(?:async\s+)?def\s+(\w+)", lines[j])
                if m:
                    enclosing = m.group(1)
                    break
            if rel == "app/api/ai.py" and enclosing == "_sync_prompts_to_registry":
                continue  # 设置页编辑链（写路径）—— 非运行时供给
            violations.append(f"{rel}:{i + 1} get_effective_content 在非 ops 模块（enclosing={enclosing}）")
    return violations


def _same_function_registry_first(lines: List[str], idx: int) -> bool:
    """idx 所在函数段内（向上扫到最近 def/class，期间无新函数头）是否
    已先经 get_prompt 取过值 —— 「Registry-first + 异常回落」的机械代理。"""
    for j in range(idx, -1, -1):
        if re.match(r"^\s*(?:async\s+)?def\s+\w+|^\s*class\s+\w+", lines[j]):
            return False  # 到函数头仍未见 get_prompt → 非 Registry-first
        if "get_prompt(" in lines[j] and not lines[j].strip().startswith("#"):
            return True
    return False


def _const_usage_violations(sources: Dict[str, str]) -> List[str]:
    """第二来源扫描：代码 default 常量只允许出现在下列上下文。

    允许：get_prompt 默认参（fallback）/ render_skeleton·_registry_effective
    跨行调用的守卫参（异常路径）/ Registry-first 函数内的 .format 回落
    （模板占位符未落地 → 内置默认接管）/ 常量定义 / import 及其续行
    / 登记面 prompt_adoption.py / 注释与 docstring。
    其余命中 = 代码 default 绕过 Registry 直接生效 → 第二正常来源。
    """
    violations: List[str] = []
    for const in sorted({c for cs in _CONST_BY_PID.values() for c in cs}):
        pattern = re.compile(rf"(?<![\w]){re.escape(const)}(?![\w])")
        for rel, src in sources.items():
            if rel.endswith("prompt_adoption.py"):
                continue  # 登记面（initial_content 种子），非运行时
            lines = src.splitlines()
            # 守卫调用的开行（可能跨行：const 出现在开行之后的参数列表里）
            guard_opener_lines = {
                i for i, ln in enumerate(lines)
                if "render_skeleton(" in ln or "_registry_effective(" in ln
            }
            for i, text, in_doc in _code_lines(lines):
                if not pattern.search(text):
                    continue
                stripped = text.strip()
                if in_doc or stripped.startswith("#"):
                    continue  # 注释 / docstring
                if "get_prompt(" in text:
                    continue  # fallback 默认参 —— 正常路径由 Registry 供给
                if re.match(rf"^{re.escape(const)}\s*[:=]", stripped):
                    continue  # 常量定义
                if stripped.startswith(("import ", "from ")):
                    continue  # import 头
                if re.match(rf"^{re.escape(const)}\s*,?\s*$", stripped):
                    continue  # 多行 import 续行
                if any(abs((i - 1) - j) <= 3 for j in guard_opener_lines):
                    continue  # 跨行守卫调用的参数行（render_skeleton/default 参）
                if ".format(" in text and _same_function_registry_first(lines, i - 1):
                    continue  # Registry-first 函数内占位符回落（异常路径接管）
                violations.append(f"{rel}:{i}: {const} 出现在允许上下文之外 → {stripped[:90]}")
    return violations


def _file_location_issues() -> List[str]:
    """唯一文件位置 + 唯一读取管线：config/prompts 路径只能由两个模块构造，
    且二者解析到同一目录；get_prompt 纯文件通道（不碰 DB）。"""
    issues: List[str] = []
    pr_mod = BACKEND_DIR / "app" / "core" / "prompt_registry.py"
    pv_mod = BACKEND_DIR / "app" / "services" / "prompt_versioning.py"
    expect = (BACKEND_DIR / "app" / "config" / "prompts").resolve()

    # __file__ 推导的目录必须同址（不依赖可能被 patch 的模块属性）
    pr_dir = pr_mod.resolve().parent.parent / "config" / "prompts"
    pv_dir = pv_mod.resolve().parent.parent / "config" / "prompts"
    if pr_dir != expect or pv_dir != expect:
        issues.append(f"PROMPTS_DIR 不同址: prompt_registry={pr_dir} prompt_versioning={pv_dir} expect={expect}")

    # 全仓构造 config/prompts 路径的模块恰为二者
    builders = set()
    for rel, src in _app_sources().items():
        for line in src.splitlines():
            if "Path(" in line and '"config"' in line and '"prompts"' in line:
                builders.add(rel)
    allowed = {"app/core/prompt_registry.py", "app/services/prompt_versioning.py"}
    extra = builders - allowed
    if extra:
        issues.append(f"出现构造 config/prompts 路径的第三方模块: {sorted(extra)}")

    # get_prompt 纯文件通道：不 import DB / 版本服务
    # 2026-10-23：原实现按子串全文匹配，docstring 里提到 prompt_versioning
    # 也被判违规（误报）；改为只认真实 import 语句，语义不变。
    pr_src = pr_mod.read_text(encoding="utf-8")
    pr_imports = "\n".join(
        ln for ln in pr_src.splitlines()
        if ln.strip().startswith(("import ", "from "))
    )
    if "aiosqlite" in pr_imports or "prompt_versioning" in pr_imports:
        issues.append("prompt_registry 混入 DB/版本服务依赖 —— 不再是纯文件通道")
    return issues


# ============================================================
# 1. 分母对账：25 条 adopted 全集快照
# ============================================================

async def test_adopted_universe_matches_snapshot(env):
    """⑤ 分母机器对账：spec 全集 == 快照 25 条；pending 2 条与分母零交集；
    物化裁定后全部 adopted 必须带 sync_file（文件 = 运行时 effective 载体）。"""
    spec_list = pa._adopted_prompt_specs()
    specs = {s["prompt_id"] for s in spec_list}
    assert specs == EXPECTED_ADOPTED, (
        f"adopted 集合漂移: 新增={sorted(specs - EXPECTED_ADOPTED)} "
        f"消失={sorted(EXPECTED_ADOPTED - specs)}（换桶必须显式改快照）"
    )
    sync = {s["prompt_id"] for s in spec_list if s.get("sync_file")}
    assert sync == EXPECTED_ADOPTED, (
        f"sync_file 覆盖漂移（⑤ 物化裁定 25/25）: 缺={sorted(EXPECTED_ADOPTED - sync)}"
    )

    r = await pa.register_adopted_prompts(actor="test")
    assert len(r["registered"]) == 25

    entries = await pv.list_prompts()
    file_prompts = [e for e in entries if e["activation"] == pv.ACT_PROMPT_FILE]
    assert {e["prompt_id"] for e in file_prompts} == EXPECTED_ADOPTED
    assert {e["source_mode"] for e in file_prompts} == {"canonical_registry"}
    pending = {e["prompt_id"] for e in entries if e["activation"] == pv.ACT_PENDING}
    assert pending == EXPECTED_PENDING
    assert not (pending & EXPECTED_ADOPTED), "pending 不得进 25 分母"


# ============================================================
# 2. 通道接通：25 条全部有运行时 get_prompt 消费点
# ============================================================

def test_every_entry_has_runtime_registry_channel():
    """逐条机器定位消费通道：任何一条无通道 = 比 metadata_only 更严重
    （登记了但运行时压根不经过 Registry）→ 直接失败。"""
    sources = _app_sources()
    dead: List[str] = []
    channel_report: List[str] = []
    for pid in sorted(EXPECTED_ADOPTED):
        ch = _find_channel(pid, sources)
        if ch is None:
            dead.append(pid)
        else:
            channel_report.append(f"{pid} ← {ch[0]} ({ch[1]})")
    assert dead == [], f"无运行时 Registry 通道的条目: {dead}"
    # 通道形态对账：4 模板族 + 字面量族都必须出现过（防扫描退化成恒真）
    kinds = {line.split(" ← ")[1].split(" ")[0] for line in channel_report}
    assert {"get_prompt_literal", "registry_effective", "template_review", "template_stage"} <= kinds


# ============================================================
# 3. 哨兵端到端探针：文件在 → Registry 文本到达真实消费点；
#    文件不在 → 代码 default 接管（B 形态结构证明）
# ============================================================

async def test_consumer_end_to_end_registry_then_fallback(env):
    """对 18 个可独立调用的消费点做双相探针 + 对 6 个路由内部消费点
    做逐字表达式探针：

      相位 ON ：写 {pid}.md 哨兵 → 消费点输出必须包含/等于哨兵
                 （证明消费点真的经 Registry 取内容，静态调用点不是死代码）；
      相位 OFF：删文件 → 输出必须回落该消费点自己的 default 且不含哨兵
                 （证明 fallback ≠ 正常供给的结构，且 default 各归其位）。
    """
    from app.core import llm_helper, prompt_registry

    await pa.register_adopted_prompts(actor="test")
    specs = {s["prompt_id"]: s for s in pa._adopted_prompt_specs()}

    # ---- 组装消费点探针：pid → (取值函数, 期望回落值, 断言模式) ----
    probes: Dict[str, Tuple[Callable[[], str], str, str]] = {}

    # 层 1 组装器（aris_identity + layer1_output_format 共用一个消费点）
    from app.core.prompt_layer_assembler import PromptLayerAssembler
    assembler = PromptLayerAssembler()

    def _layer1() -> str:
        return assembler.assemble_layer1_static([])

    for pid in ("aris_identity", "layer1_output_format"):
        probes[pid] = (_layer1, specs[pid]["initial_content"].strip(), "contains")

    # grounding 硬约束
    from app.core.creative_agent_loop import get_grounding_constraint
    probes["agent_grounding_hard_constraint"] = (
        get_grounding_constraint,
        specs["agent_grounding_hard_constraint"]["initial_content"].strip(),
        "equals",
    )

    # review_* × 7（BaseReviewAgent.system_prompt 属性）
    from app.services.proseforge.agents.chief_editor import ChiefEditor
    from app.services.proseforge.agents.orchestrator import AGENT_REGISTRY
    review_agents = dict(AGENT_REGISTRY)
    review_agents["chief_editor"] = ChiefEditor
    for name, cls in review_agents.items():
        pid = f"review_{name}"
        if pid not in EXPECTED_ADOPTED:
            continue
        assert getattr(cls, "name", None) == name, (
            f"{cls.__name__}.name={getattr(cls, 'name', None)!r} ≠ registry key {name!r} "
            f"—— 属性通道会取到别的 pid"
        )
        inst = cls.__new__(cls)  # 绕开 __init__：属性只依赖类级 name/SYSTEM_PROMPT
        probes[pid] = (
            (lambda _inst=inst: _inst.system_prompt),
            cls.SYSTEM_PROMPT.strip(),
            "equals",
        )

    # incubate_stage_* × 7（STAGE_PROMPTS 包装 dict）
    from app.api.incubate import STAGE_PROMPTS
    for key in dict.keys(STAGE_PROMPTS):
        pid = f"incubate_stage_{key}"
        if pid not in EXPECTED_ADOPTED:
            continue
        probes[pid] = (
            (lambda _k=key: STAGE_PROMPTS.get(_k)),
            dict.__getitem__(STAGE_PROMPTS, key).strip(),
            "equals",
        )

    # market / ranking（llm_helper._registry_effective，代码 default 仅异常兜底）
    for pid, default_attr in (
        ("market_analysis_prompt", "_DEFAULT_MARKET_ANALYSIS_PROMPT"),
        ("ranking_analysis_prompt", "_DEFAULT_RANKING_ANALYSIS_PROMPT"),
    ):
        fallback = getattr(llm_helper, default_attr)
        probes[pid] = (
            (lambda _p=pid, _f=fallback: llm_helper._registry_effective(_p, _f)),
            fallback.strip(),
            "equals",
        )

    # 路由内部 6 条：与消费点逐字相同的 get_prompt 表达式
    for pid in ROUTE_INTERNAL_PIDS:
        default = specs[pid]["initial_content"]
        probes[pid] = (
            (lambda _p=pid, _d=default: prompt_registry.get_prompt(_p, _d)),
            default.strip(),
            "equals",
        )

    assert set(probes) == EXPECTED_ADOPTED, (
        f"探针未覆盖全集: 缺={sorted(EXPECTED_ADOPTED - set(probes))}"
    )

    # ---- 双相执行 ----
    failures: List[str] = []
    for pid in sorted(probes):
        get_value, expected_fallback, mode = probes[pid]
        sentinel = f"COV5_SENTINEL::{pid}::7f3a"
        fpath = env["prompts_dir"] / f"{pid}.md"

        # 相位 ON：Registry 文件内容必须到达消费点
        fpath.write_text(sentinel, encoding="utf-8")
        prompt_registry._cache.clear()
        try:
            got_on = get_value()
        except Exception as exc:  # noqa: BLE001 — 探针如实记录异常
            failures.append(f"{pid} 相位 ON 消费点抛异常: {exc!r}")
            fpath.unlink(missing_ok=True)
            continue
        if mode == "contains":
            on_ok = sentinel in got_on
        else:
            on_ok = got_on == sentinel
        if not on_ok:
            failures.append(f"{pid} 相位 ON: Registry 文件内容未到达消费点")

        # 相位 OFF：文件缺位 → 该消费点自己的 default 接管，哨兵绝不出现在输出里
        fpath.unlink()
        prompt_registry._cache.clear()
        try:
            got_off = get_value()
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{pid} 相位 OFF 消费点抛异常: {exc!r}")
            continue
        if sentinel in got_off:
            failures.append(f"{pid} 相位 OFF: 文件已删仍返回哨兵（缓存/旁路）")
        if mode == "contains":
            off_ok = expected_fallback in got_off
        else:
            off_ok = got_off == expected_fallback
        if not off_ok:
            failures.append(
                f"{pid} 相位 OFF: 回落值不是该消费点的 default "
                f"（got={got_off[:60]!r}...）"
            )

    prompt_registry._cache.clear()
    assert failures == [], "端到端探针失败:\n" + "\n".join(failures)


# ============================================================
# 4. ⑤ 总判定：逐条分桶 == 快照，打印五桶判定表
# ============================================================

def test_coverage_verdict_matches_snapshot():
    """⑤ 机器总判定（唯一权威答案，禁止人工 grep 作答）。

    分桶输入只有机器事实：
      - 通道是否接通（_find_channel 静态定位 + 测试 3 端到端探针）
      - 生产落盘文件是否存在且非空（Registry file 是否为正常供给方）
      - 是否有运行时直读 DB 内容的消费点（B 桶探测）
    分桶结果必须与 EXPECTED_* 快照逐条一致；任何不一致 = 覆盖状态变化，
    必须显式改快照承认，不允许静默通过。
    """
    sources = _app_sources()

    buckets: Dict[str, List[str]] = {
        "canonical_runtime_source": [],
        "legal_fallback_only": [],
        "metadata_only": [],
        "no_channel": [],
    }
    for pid in sorted(EXPECTED_ADOPTED):
        channel = _find_channel(pid, sources)
        if channel is None:
            buckets["no_channel"].append(pid)
            continue
        # 生产 effective 真源：技能包正文（Skill 迁移后）或旧 prompts 文件（迁移期兼容）
        fpath = PROD_PROMPTS_DIR / f"{pid}.md"
        from app.core.prompt_registry import get_skill_body

        skill_body = get_skill_body(pid)  # 读生产技能包（本测试不用 env 夹具，走真实目录）
        file_live = bool(skill_body) or (
            fpath.exists() and fpath.read_text(encoding="utf-8").strip() != ""
        )
        if file_live:
            buckets["canonical_runtime_source"].append(pid)  # A：文件 = 正常供给
        else:
            # 无运行时 DB 供给点（下面 db_sites 断言兜底）→ 服务方只能是代码 default
            buckets["metadata_only"].append(pid)  # C

    # B 桶探测：运行时直读 Registry DB 内容 → legal_fallback_only（期望 0）
    db_sites = _db_getter_sites(sources)
    if not db_sites:
        buckets["legal_fallback_only"] = []
    else:
        buckets["legal_fallback_only"] = ["<<见 db_sites 断言：须显式归桶进快照>>"]

    # 第二来源扫描（constants / 文件位置）
    const_violations = _const_usage_violations(sources)
    loc_issues = _file_location_issues()
    unexpected = const_violations + loc_issues + db_sites

    m = len(buckets["metadata_only"])
    verdict = "PARTIAL（M>0，metadata_only = 残留治理项）" if m > 0 else "具备 CLOSED 条件"
    print("\n=============== ⑤ Prompt Coverage Verdict ===============")
    print(f"25 Registry entries (activation=prompt_file)")
    print(f"  A canonical_runtime_source : {len(buckets['canonical_runtime_source']):>2}  "
          f"{sorted(buckets['canonical_runtime_source'])}")
    print(f"  B legal_fallback_only      : {len(buckets['legal_fallback_only']):>2}  "
          f"{sorted(buckets['legal_fallback_only'])}")
    print(f"  C metadata_only            : {m:>2}  {sorted(buckets['metadata_only'])}")
    print(f"  no_channel                 : {len(buckets['no_channel']):>2}  {buckets['no_channel']}")
    print(f"  unexpected_second_source   : {len(unexpected):>2}  {unexpected if unexpected else ''}")
    print(f"  判定：⑤ = {verdict}")
    print("==========================================================\n")

    # ---- 快照对账（换桶必须显式改快照） ----
    assert buckets["canonical_runtime_source"] == sorted(EXPECTED_A), (
        "A 桶漂移：生产落盘文件状态与快照不一致（物化/删除文件 = 覆盖状态变化）"
    )
    assert buckets["legal_fallback_only"] == sorted(EXPECTED_B), (
        f"B 桶漂移（运行时 DB 供给点）: {db_sites}"
    )
    assert buckets["metadata_only"] == sorted(EXPECTED_C), (
        "C 桶漂移：与快照不一致（文件物化会把 C 翻成 A —— 属覆盖面变化，须改快照）"
    )
    assert buckets["no_channel"] == [], f"无通道条目: {buckets['no_channel']}"
    assert unexpected == [], "unexpected_second_source 必须为 0:\n" + "\n".join(unexpected)


# ============================================================
# 5. 代码 default 常量无绕过（第二正常来源扫描）
# ============================================================

def test_code_defaults_never_bypass_registry():
    """代码 default 常量只允许出现在 fallback/守卫/定义/import/登记面；
    其余任何位置 = 绕过 Registry 的第二正常来源。"""
    violations = _const_usage_violations(_app_sources())
    assert violations == [], "代码 default 绕过 Registry:\n" + "\n".join(violations)


# ============================================================
# 6. 唯一文件位置 + 唯一读取管线
# ============================================================

def test_single_file_location_and_read_pipeline():
    """config/prompts 只能由 prompt_registry / prompt_versioning 构造且同址；
    get_prompt 纯文件通道（不碰 DB）。"""
    issues = _file_location_issues()
    assert issues == [], "\n".join(issues)


# ============================================================
# 7. 第二 Store 排除：model_config 旧值不参与 effective + 前端无第二 Store
# ============================================================

async def test_no_second_store_model_config_and_frontend(env):
    """model_config.json 中 market/ranking 陈旧值不得成为 effective（行为级）；
    前端 stores 目录无第二 Prompt Store。"""
    from app.core import llm_helper, prompt_registry

    await pa.register_adopted_prompts(actor="test")

    Path(llm_helper.MODEL_CONFIG_FILE).write_text(
        json.dumps({
            "models": [],
            "defaultModelId": "",
            "marketAnalysisPrompt": "文件里的陈旧值（不得成为 effective）",
            "rankingAnalysisPrompt": "文件里的陈旧值 2（不得成为 effective）",
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    cfg = llm_helper.load_model_config()
    from app.core.prompt_skeletons import MARKET_ANALYSIS_PROMPT, RANKING_ANALYSIS_PROMPT
    assert cfg["marketAnalysisPrompt"] == MARKET_ANALYSIS_PROMPT, "model_config 旧值成为 effective"
    assert cfg["rankingAnalysisPrompt"] == RANKING_ANALYSIS_PROMPT, "model_config 旧值成为 effective"
    prompt_registry._cache.clear()

    # 前端无第二 Prompt Store（market/ranking 只经 useSettingsStore 聚合）
    stores = [
        p.name for p in (FRONTEND_SRC / "stores").glob("*.ts")
        if "prompt" in p.name.lower() and p.name != "useSettingsStore.ts"
    ]
    assert stores == [], f"前端出现第二 Prompt Store: {stores}"


# ============================================================
# 8. OUTSIDE 子系统实体隔离（不同实体 ≠ 第二真源）
# ============================================================

def test_external_prompt_namespaces_disjoint():
    """reader_v2 / world_model m2_11 / meme_adapter 是 OUTSIDE 子系统：
    实体名与 25 条零交集 + 目录独立（非第二 Registry Pipeline）。"""
    ids = EXPECTED_ADOPTED | EXPECTED_PENDING

    r2_dir = BACKEND_DIR / "app" / "reader_v2" / "extraction" / "prompts"
    r2 = {p.stem for p in r2_dir.glob("*") if p.is_file()}
    m211_dir = BACKEND_DIR / "app" / "world_model" / "m2_11" / "prompts"
    m211 = {p.stem for p in m211_dir.glob("*.txt")}

    assert not (r2 & ids), f"reader_v2 提示词与 Registry 实体同名（第二来源）: {sorted(r2 & ids)}"
    assert not (m211 & ids), f"m2_11 提示词与 Registry 实体同名: {sorted(m211 & ids)}"
    # 目录独立：二者都不指向 config/prompts（_file_location_issues 另行兜底）
    for d in (r2_dir, m211_dir):
        assert d.resolve() != PROD_PROMPTS_DIR.resolve()

    # meme_adapter：非审读 Agent、无 Registry 条目（其 SYSTEM_PROMPT = 单一代码来源）
    from app.services.meme_adapter import MemeAdapter
    from app.services.proseforge.agents.orchestrator import AGENT_REGISTRY
    assert "meme" not in AGENT_REGISTRY
    assert not any(i.startswith("meme") for i in ids)
    assert MemeAdapter.SYSTEM_PROMPT.strip() != ""


# ============================================================
# 9. DYNAMIC_ASSEMBLER 排除证明（2 条 pending 零版本留账）
# ============================================================

async def test_dynamic_assembler_exclusion_proven(env):
    """2 条 DYNAMIC_ASSEMBLER pending 的排除必须机器可证：
    activation=pending + 零版本（无可冒充的 canonical 正文）+ 描述标记
    + 消费点确为动态组装器 + 与 25 分母零交集。"""
    await pa.register_adopted_prompts(actor="test")

    pending_ids = {s["prompt_id"] for s in pa._PENDING_SPECS}
    assert pending_ids == EXPECTED_PENDING
    assert not (pending_ids & EXPECTED_ADOPTED)

    sources = _app_sources()
    for pid in sorted(EXPECTED_PENDING):
        entry = await pv.get_prompt_entry(pid)
        assert entry is not None, pid
        assert entry["activation"] == pv.ACT_PENDING, pid
        assert entry["current_version"] == 0 and entry["published_version"] == 0, (
            f"{pid} 有版本 —— DYNAMIC_ASSEMBLER 不得登记静态快照正文"
        )
        assert await pv.list_versions(pid) == [], pid
        assert "DYNAMIC_ASSEMBLER" in entry["description"], pid
        assert "OUTSIDE_REGISTRY" in entry["description"], pid

    # 消费点确为动态组装器（源码标记存在）
    llm_src = sources.get("app/core/llm_helper.py", "")
    assert "_load_policy_system_prompt" in llm_src, "llm_policy_injection 消费点标记消失"
    sub_hits = [rel for rel, src in sources.items() if "sub_agent" in rel and "system_parts" in src]
    assert sub_hits, "sub_agent_skeleton 消费点标记消失"


# ============================================================
# 10. 两个不同 Agent ≠ 第二真源（GROUNDED ↔ aris_identity 隔离）
# ============================================================

def test_global_assistant_identity_isolated_from_registry():
    """GROUNDED_SYSTEM_PROMPT（Global AI Assistant，前端）有意独立：
    后端零出现、Registry 无对应条目、前端定义唯一且组件必须经
    buildAssistantSystemPrompt 消费；aris_identity 运行时消费点恰一个。"""
    sources = _app_sources()

    # 1) 后端零出现 —— Global AI Assistant 身份不进 Registry，也不被后端引用
    backend_hits = sorted(rel for rel, src in sources.items() if "GROUNDED_SYSTEM_PROMPT" in src)
    assert backend_hits == [], f"GROUNDED_SYSTEM_PROMPT 渗入后端: {backend_hits}"

    # 2) Registry（adopted + pending）无 grounded 类条目
    #    （注意 agent_grounding_hard_constraint 是另一实体——有据可查硬约束，
    #     ≠ Global AI Assistant 身份 GROUNDED_SYSTEM_PROMPT，不误伤）
    ids = {s["prompt_id"] for s in pa._adopted_prompt_specs()} | {s["prompt_id"] for s in pa._PENDING_SPECS}
    assert not any("grounded" in i for i in ids), "GROUNDED 被登记进 Registry"

    # 3) 前端定义唯一 + 组件不直接把常量当 system 内容（必须走 buildAssistantSystemPrompt）
    fe_files = {
        p.relative_to(FRONTEND_SRC).as_posix():
            p.read_text(encoding="utf-8", errors="replace")
        for p in FRONTEND_SRC.rglob("*.ts*")
        if p.is_file() and "__tests__" not in p.parts and ".d.ts" not in p.name
    }
    def_files = sorted(rel for rel, src in fe_files.items() if "const GROUNDED_SYSTEM_PROMPT" in src)
    assert def_files == ["components/GlobalAIAssistant.types.ts"], f"定义不再唯一: {def_files}"
    direct = sorted(
        rel for rel, src in fe_files.items()
        if any(
            re.search(r"content:\s*GROUNDED_SYSTEM_PROMPT", ln)
            and not ln.strip().startswith(("//", "/*", "*", "/**"))  # 注释里的禁令说明不算
            for ln in src.splitlines()
        )
    )
    assert direct == [], f"组件直接以 GROUNDED_SYSTEM_PROMPT 当 system 内容: {direct}"
    referencing = sorted(rel for rel, src in fe_files.items() if "GROUNDED_SYSTEM_PROMPT" in src)
    assert referencing == ["components/GlobalAIAssistant.types.ts"], (
        f"GROUNDED 引用越出 GlobalAIAssistant 模块（第二消费路径）: {referencing}"
    )

    # 4) aris_identity 运行时消费点恰一个（层 1 组装器），无第二消费点
    aris_consumers = sorted(
        rel for rel, src in sources.items()
        if any("GROUNDED" not in ln and f'get_prompt("aris_identity"' in ln
               and not ln.strip().startswith("#")
               for ln in src.splitlines())
    )
    assert aris_consumers == ["app/core/prompt_layer_assembler.py"], (
        f"aris_identity 出现第二消费点: {aris_consumers}"
    )


# ============================================================
# 11. C 桶内容对账：运行时服务的文本必须被 Registry 背书
# ============================================================

def test_metadata_bucket_content_endorsed_by_registry():
    """C 桶的加重条件检查（生产库只读）：
    C 桶运行时服务方 = 代码 default，它必须与生产 Registry 已发布内容逐字节
    一致——否则运行时服务的是 Registry 未背书的文本（比 metadata_only 更糟）。
    物化裁定后 EXPECTED_C 为空 → 本测试当前为空转，但只要快照重新出现
    C 条目（文件被删 / 新条目未物化）即自动重新武装。
    A 桶不查（用户编辑使 published ≠ default 属合法，fallback ≠ 正常供给）。"""
    if not PROD_DB.exists():
        pytest.skip("生产库缺失（环境态）")

    specs = {s["prompt_id"]: s for s in pa._adopted_prompt_specs()}
    drifted: List[str] = []
    try:
        conn = sqlite3.connect(f"file:{PROD_DB.as_posix()}?mode=ro", uri=True)
    except RuntimeError as exc:
        # conftest 全局 fail-closed 拦截生产库连接（测试隔离红线）。
        # 本用例只读生产库做 C 桶内容对账——C 桶为空时本就是空转，
        # 隔离守卫在场时如实跳过而非伪造通过。
        pytest.skip(f"生产库读取被测试隔离守卫拦截（预期行为）: {exc}")
    try:
        for pid in sorted(EXPECTED_C):
            row = conn.execute(
                "SELECT published_version FROM prompt_entries WHERE prompt_id = ?",
                (pid,),
            ).fetchone()
            if row is None:
                drifted.append(f"{pid}: 生产库无条目")
                continue
            if row[0] < 1:
                drifted.append(f"{pid}: 无已发布版本")
                continue
            vrow = conn.execute(
                "SELECT content FROM prompt_versions WHERE prompt_id = ? AND version = ?",
                (pid, row[0]),
            ).fetchone()
            if vrow is None:
                drifted.append(f"{pid}: v{row[0]} 内容行缺失")
                continue
            expect = specs[pid]["initial_content"].strip()
            if vrow[0].strip() != expect:
                drifted.append(
                    f"{pid}: 生产 published v{row[0]} ≠ 代码 default"
                    f"（运行时服务 Registry 未背书文本）"
                )
    finally:
        conn.close()
    assert drifted == [], "C 桶内容漂移:\n" + "\n".join(drifted)
