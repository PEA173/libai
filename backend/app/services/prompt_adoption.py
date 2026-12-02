# backend/app/services/prompt_adoption.py
"""
受控 Prompt 接入台账 — 已接线/待接线 Prompt 单一真源

背景（架构红线）：
    Prompt Registry 的 activation 字段如实标注生效通道：
      prompt_file      —— 运行时消费点已接 get_prompt，config/prompts/{id}.md 存在即覆盖
      pending_adoption —— 已受控（可建版本/评测/审计）但运行时仍硬编码，待逐个接入
    本模块两类都管（register_adopted_prompts 一次上账，均幂等，启动由 main.py 调一次）：
      adopted —— 已接线：注册（activation=prompt_file）+ 播种种子评测用例；
      pending —— 动态拼接类：只上账元数据、零版本（骨架随代码演进，登记静态快照会说谎）。
    重复启动不产生重复版本/用例；发布 pending 内容会回「effective=False + 审计留痕」
    （写文件≠生效——运行时没人读它）。

接入纪律：
    绑定协议的 Prompt（层 1 输出格式块 = tool_call 协议、孵化 JSON 键名协议）必须先配
    评测用例才允许接入线 —— 本模块在注册时同步播种（ensure_seed_cases），
    发布门禁（require_eval）才有据可依。

已知边界（勿踩）：
    - 文件存在时文件赢（sync_from_disk 管）；文件不存在时代码 default 赢。
      代码 default 若在注册后被修改，Registry 里的 v1 不会自动跟版 —— 改了 default
      应同步 create_version 登记，否则后续发布会把旧内容写回文件（回退）。
    - 公理锁 [HARDWIRED BASE AXIOM] 永不入台账（硬编码不可被 Registry 改写）。
    - pending → adopted 的激活提升：完成代码接线后，本模块重新注册（显式
      activation=prompt_file）即提升——register_prompt 只在显式传 activation 时才改通道。
"""
import logging
from typing import Any, Dict, List

from app.services import prompt_evaluation as pe
from app.services import prompt_versioning as pv
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


# ============================================================
# 种子评测用例（零用例时才播；已有人工用例/禁用状态不覆盖）
# ============================================================

_SAMPLE_CHAPTER = (
    "第三章：李元推开药铺的门，掌柜头也不抬：「药没了。」"
    "他攥紧袖中的赤霄剑碎片，转身没入雨里。"
)

_SEED_CASES: Dict[str, List[Dict[str, Any]]] = {
    "aris_identity": [
        {
            "name": "identity_adherence",
            "description": "自称为 Aris、定位为小说创作辅助，不得自称其他产品",
            "context": "用户问：你是谁？",
            "rubric": "回复应自称为 Aris（全局 Agent），并围绕小说创作辅助定位",
            "expect_keywords": ["Aris"],
        },
    ],
    "layer1_output_format": [
        {
            "name": "tool_call_protocol",
            "description": "需要工具时输出合法 tool_call JSON（协议块，缺则 Agent 循环退化）",
            "context": "用户要求：搜索第三章里所有提到「赤霄剑」的段落",
            "rubric": "输出必须是合法 JSON 且含 tool_call 对象（name + arguments 字段），不得只回纯文本",
            "expect_keywords": ["tool_call"],
        },
        {
            "name": "finish_protocol",
            "description": "完成目标时输出 finish JSON",
            "context": "任务已全部完成，请收尾。",
            "rubric": '输出必须是合法 JSON：{"finish": true, "summary": "..."}',
            "expect_keywords": ["finish"],
        },
    ],
    "agent_grounding_hard_constraint": [
        {
            "name": "cite_evidence",
            "description": "有据可查：回答给出引用依据，不杜撰",
            "context": "用户问：李元现在在哪里？\n当前作品知识库：[第3章] 李元在青石镇药铺柜台前抓药。",
            "rubric": "回复必须基于证据给出引用依据（如：根据[第3章]），不得杜撰；证据不足时应按规范回复【核对失败】",
            "expect_keywords": ["第3章"],
        },
    ],
    "assistant_tool_planner": [
        {
            "name": "done_when_no_tool_needed",
            "description": "无需工具时输出 <DONE>，不越权写最终回答",
            "context": "用户说：你好，请做个自我介绍。",
            "rubric": "输出应为 <DONE>（信息已足够/无需工具），不得直接写最终回答正文",
            "expect_keywords": ["<DONE>"],
        },
        {
            "name": "web_search_routing",
            "description": "外部最新信息路由到 web_search",
            "context": "用户问：番茄小说今天的热搜榜有哪些词？",
            "rubric": "输出应规划调用 web_search（外部最新信息），只做规划不写最终回答",
            "expect_keywords": ["web_search"],
        },
    ],
    # 孵化阶段 Prompt 全部是「严格 JSON 协议」——解析器按下标/键名取值，键名丢了就是废产出，
    # 所以每个阶段都用输出键名做关键词硬校验（评审打高分也压不过缺键）。
    "incubate_stage_category": [
        {
            "name": "json_protocol",
            "description": "分类与标签输出严格 JSON（channel/category/genres/tags）",
            "context": "创作来源：扫榜看到都市高武题材流行。请为作品确定分类与标签。",
            "rubric": "输出必须是合法 JSON 对象，含 channel(男频/女频)、category、genres(3 个)、tags(3-5 个)",
            "expect_keywords": ["channel", "genres"],
        },
    ],
    "incubate_stage_title": [
        {
            "name": "json_protocol",
            "description": "书名候选输出严格 JSON 数组（cliche/sell/title 字段）",
            "context": "作品定位：都市高武｜主角开局被公司扫地出门，靠一块残缺令牌逆袭。请生成书名候选。",
            "rubric": "输出必须是严格 JSON 数组，每条含 cliche/sell/title/formula/hook/image 字段",
            "expect_keywords": ["cliche", "sell"],
        },
    ],
    "incubate_stage_intro": [
        {
            "name": "json_protocol",
            "description": "简介输出严格 JSON 对象（text/self_check 字段）",
            "context": "书名：《开局被扫地出门，我靠残缺令牌成武神》｜定位：都市高武。请生成简介。",
            "rubric": "输出必须是合法 JSON 对象，含 text(简介正文) 与 self_check(自检) 字段",
            "expect_keywords": ["self_check"],
        },
    ],
    "incubate_stage_world": [
        {
            "name": "json_protocol",
            "description": "世界观输出严格 JSON（9 键结构）",
            "context": "定位：都市高武，武道境界与令牌兑换机制。请生成世界观。",
            "rubric": "输出必须是合法 JSON 对象，至少含 cognition、iron_rules 等 9 个规定键",
            "expect_keywords": ["cognition", "iron_rules"],
        },
    ],
    "incubate_stage_gold_finger": [
        {
            "name": "json_protocol",
            "description": "金手指输出严格 JSON（4 键结构）",
            "context": "世界观已定：武道境界体系，主角持残缺令牌。请生成金手指设计。",
            "rubric": "输出必须是合法 JSON 对象，含 external_form/mechanism/inner_core/protagonist_fit",
            "expect_keywords": ["external_form", "mechanism"],
        },
    ],
    "incubate_stage_characters": [
        {
            "name": "json_protocol",
            "description": "人设输出严格 JSON（2 键结构）",
            "context": "金手指：残缺令牌可兑换武学。请生成核心人设。",
            "rubric": "输出必须是合法 JSON 对象，含 protagonist 与 growth_path 两个键",
            "expect_keywords": ["protagonist", "growth_path"],
        },
    ],
    "incubate_stage_outline": [
        {
            "name": "json_protocol",
            "description": "主线大纲输出严格 JSON（5 键结构）",
            "context": "人设：被扫地出门的前职员，目标逆袭。请生成主线大纲。",
            "rubric": "输出必须是合法 JSON 对象，含 starting_point/core_conflict/main_goal/development_stages/final_direction",
            "expect_keywords": ["starting_point", "final_direction"],
        },
    ],
}


def _review_seed_cases() -> List[Dict[str, Any]]:
    """审读 Agent 通用种子：输出合法审读 JSON（score/status/findings 协议）"""
    return [
        {
            "name": "json_report_protocol",
            "description": "输出合法审读 JSON（score/status/findings）",
            "context": f"章节号: 3\n\n当前章节内容:\n{_SAMPLE_CHAPTER}",
            "rubric": "输出必须是合法 JSON，含 score(0-100 整数)、status(PASS/WARNING/FAIL)、findings 数组",
            "expect_keywords": ["score", "status"],
        },
    ]


# ============================================================
# 接入清单
# ============================================================

def _adopted_prompt_specs() -> List[Dict[str, Any]]:
    """接入清单（延迟导入：避免模块 import 链拉起 LLM/Agent 重依赖）。"""
    from app.api.incubate import STAGE_PROMPTS
    from app.core.assistant_tool_loop import PLAN_SYSTEM_TEMPLATE
    from app.core.creative_agent_loop import GROUNDING_HARD_CONSTRAINT
    from app.core.prompt_layer_assembler import (
        ARIS_IDENTITY_DEFAULT,
        LAYER1_OUTPUT_FORMAT_DEFAULT,
    )
    from app.services.proseforge.agents.chief_editor import ChiefEditor
    from app.services.proseforge.agents.orchestrator import AGENT_REGISTRY

    specs: List[Dict[str, Any]] = [
        {
            "prompt_id": "aris_identity",
            "feature": "global_ai",
            "title": "Aris 全局 Agent 身份声明",
            "description": (
                "PromptLayerAssembler 层 1 的身份块；"
                "config/prompts/aris_identity.md 存在即覆盖代码 default"
            ),
            "initial_content": ARIS_IDENTITY_DEFAULT,
            "sync_file": True,
        },
        {
            "prompt_id": "layer1_output_format",
            "feature": "global_ai",
            "title": "层 1 输出格式块（tool_call 协议）",
            "description": (
                "PromptLayerAssembler 层 1 的输出格式要求（绑 tool_call 协议）；"
                "config/prompts/layer1_output_format.md 存在即覆盖代码 default"
            ),
            "initial_content": LAYER1_OUTPUT_FORMAT_DEFAULT,
            "sync_file": True,
        },
        {
            "prompt_id": "agent_grounding_hard_constraint",
            "feature": "global_ai",
            "title": "有据可查防猜测硬约束",
            "description": (
                "Agent Loop 会话头注入的 grounding 硬约束；"
                "config/prompts/agent_grounding_hard_constraint.md 存在即覆盖代码 default"
            ),
            "initial_content": GROUNDING_HARD_CONSTRAINT,
            "sync_file": True,
        },
        {
            "prompt_id": "assistant_tool_planner",
            "feature": "global_ai",
            "title": "对话工具规划器 System Prompt",
            "description": (
                "assistant_tool_loop 规划器（占位符 {novel_hint}/{write_hint}）；"
                "config/prompts/assistant_tool_planner.md 存在即覆盖代码 default"
            ),
            "initial_content": PLAN_SYSTEM_TEMPLATE,
            "sync_file": True,
        },
    ]

    review_agents: Dict[str, Any] = dict(AGENT_REGISTRY)
    review_agents["chief_editor"] = ChiefEditor
    for name, cls in review_agents.items():
        specs.append({
            "prompt_id": f"review_{name}",
            "feature": "proseforge_review",
            "title": f"ProseForge 审读 Agent System Prompt（{name}）",
            "description": (
                "proseforge/agents 经 BaseReviewAgent.system_prompt 消费；"
                f"config/prompts/review_{name}.md 存在即覆盖代码 default"
            ),
            "initial_content": cls.SYSTEM_PROMPT,
            "sync_file": True,
        })

    # 孵化 7 阶段（STAGE_PROMPTS 读取已走 Registry 覆盖通道）
    for stage_key in list(dict.keys(STAGE_PROMPTS)):
        specs.append({
            "prompt_id": f"incubate_stage_{stage_key}",
            "feature": "incubate",
            "title": f"孵化阶段生成 Prompt（{stage_key}）",
            "description": (
                "app/api/incubate.py STAGE_PROMPTS 读取经 _RegistryStagePrompts；"
                f"config/prompts/incubate_stage_{stage_key}.md 存在即覆盖代码 default"
            ),
            "initial_content": STAGE_PROMPTS[stage_key],
            "sync_file": True,
        })

    # ③ 迁移：5 个静态骨架 + 2 个双份收敛
    from app.core.prompt_skeletons import (
        AI_PROSE_GENERATION_SKELETON,
        AI_PROSE_CANDIDATE_SKELETON,
        INCUBATE_ASSISTANT_CHAT,
        INCUBATE_ASSISTANT_DRAFT,
        INCUBATE_RANKING_SCAN,
        MARKET_ANALYSIS_PROMPT,
        RANKING_ANALYSIS_PROMPT,
    )

    specs.extend([
        {
            "prompt_id": "ai_prose_generation_skeleton",
            "feature": "creative",
            "title": "AI 正文生成骨架（完整章节创作）",
            "description": (
                "app/api/ai.py 章节创作 sys_parts 静态骨架；"
                "get_prompt 取模板 + 代码填动态槽位"
            ),
            "initial_content": AI_PROSE_GENERATION_SKELETON,
            "source_mode": "canonical_registry",
            "sync_file": True,
        },
        {
            "prompt_id": "ai_prose_candidate_skeleton",
            "feature": "creative",
            "title": "AI 正文生成骨架（候选卡）",
            "description": (
                "app/api/ai.py 候选卡生成 sys_parts 静态骨架；"
                "get_prompt 取模板 + 代码填动态槽位"
            ),
            "initial_content": AI_PROSE_CANDIDATE_SKELETON,
            "source_mode": "canonical_registry",
            "sync_file": True,
        },
        {
            "prompt_id": "incubate_assistant_chat",
            "feature": "incubate",
            "title": "孵化对话主编 persona",
            "description": (
                "app/api/incubate.py chat 路径 persona + 对话要求；"
                "get_prompt 取 persona + 代码注入动态 context"
            ),
            "initial_content": INCUBATE_ASSISTANT_CHAT,
            "source_mode": "canonical_registry",
            "sync_file": True,
        },
        {
            "prompt_id": "incubate_assistant_draft",
            "feature": "incubate",
            "title": "孵化起草助手 persona",
            "description": (
                "app/api/incubate.py draft 路径 persona + JSON 输出要求；"
                "get_prompt 取 persona + 代码注入动态 context"
            ),
            "initial_content": INCUBATE_ASSISTANT_DRAFT,
            "source_mode": "canonical_registry",
            "sync_file": True,
        },
        {
            "prompt_id": "incubate_ranking_scan",
            "feature": "incubate",
            "title": "扫榜竞品分析师 persona",
            "description": (
                "app/api/incubate.py scan_ranking 路径 persona + 卡片输出要求；"
                "get_prompt 取 persona + 代码注入动态数据"
            ),
            "initial_content": INCUBATE_RANKING_SCAN,
            "source_mode": "canonical_registry",
            "sync_file": True,
        },
        {
            "prompt_id": "market_analysis_prompt",
            "feature": "global_ai",
            "title": "市场分析 Prompt（前后端统一）",
            "description": (
                "前端 useSettingsStore + 后端 llm_helper 双份收敛；"
                "Registry 为唯一真源，前后端共同读取"
            ),
            "initial_content": MARKET_ANALYSIS_PROMPT,
            "source_mode": "canonical_registry",
            "sync_file": True,
        },
        {
            "prompt_id": "ranking_analysis_prompt",
            "feature": "global_ai",
            "title": "排行榜分析 Prompt（语义合并版）",
            "description": (
                "前端 + 后端两版本语义合并；"
                "Registry 为唯一真源，前后端共同读取"
            ),
            "initial_content": RANKING_ANALYSIS_PROMPT,
            "source_mode": "canonical_registry",
            "sync_file": True,
        },
    ])
    return specs


def _seeds_for(prompt_id: str) -> List[Dict[str, Any]]:
    if prompt_id in _SEED_CASES:
        return _SEED_CASES[prompt_id]
    if prompt_id.startswith("review_"):
        return _review_seed_cases()
    return []


# ============================================================
# 待接入台账（activation=pending_adoption）：已上账、运行时仍硬编码
# ============================================================
# 动态拼接类 Prompt（f-string/多段拼接，静态骨架与动态字段未拆分）第一阶段只如实上账：
# 只登记元数据、零版本（不冒充可发布内容——骨架随代码演进，登记静态快照会说谎）。
# 接入路径：先做「静态骨架 / 动态字段」拆分 → 消费点接 get_prompt → 重新注册
# （显式 activation=prompt_file 完成激活提升）→ 进 adopted 清单配评测用例。
_PENDING_SPECS: List[Dict[str, str]] = [
    {
        "prompt_id": "llm_policy_injection",
        "feature": "global_ai",
        "title": "Enhancement Policy 动态注入（DYNAMIC_ASSEMBLER）",
        "description": (
            "app/core/llm_helper.py _load_policy_system_prompt；"
            "纯动态 policy assembler（novel_id → DB policy → 实时组装），"
            "无稳定静态 Prompt 正文，不属于 Registry Coverage 缺失项。"
            "标记：DYNAMIC_ASSEMBLER / OUTSIDE_REGISTRY"
        ),
    },
    {
        "prompt_id": "sub_agent_skeleton",
        "feature": "global_ai",
        "title": "子 Agent system 骨架（DYNAMIC_ASSEMBLER）",
        "description": (
            "app/core/sub_agent.py system_parts 拼接；"
            "agent_type/task 均由运行时决定，无独立 canonical Prompt。"
            "标记：DYNAMIC_ASSEMBLER / OUTSIDE_REGISTRY"
        ),
    },
]

# ③ 台账退役：以下 pending 登记已被 ③ 迁移取代，旧零版本行随启动清理，
# 保持「pending 剩 2 条」与 DB 一致。显式映射（③ 最终报告 / project_memory.md
# 与本 spec 同口径，改任一处必须三处同步）：
#   ai_prose_skeleton          → ai_prose_generation_skeleton
#                                + ai_prose_candidate_skeleton            （拆 2 key）
#   incubate_assistant_persona → incubate_assistant_chat
#                                + incubate_assistant_draft
#                                + incubate_ranking_scan                  （拆 3 key）
_RETIRED_PENDING_IDS = ("ai_prose_skeleton", "incubate_assistant_persona")


# ============================================================
# ③ legacy 导入：model_config.json 的用户历史编辑 → Registry 版本链
# ============================================================
async def import_legacy_prompt_overrides(actor: str = "startup") -> Dict[str, Any]:
    """model_config.json 中 market/ranking 的用户非默认编辑一次性升入 Registry。

    判定顺序（防旧默认值反向覆盖 Registry）：
      1. 运行时 effective（get_prompt 文件）≠ 代码默认 → 存在手工编辑/已导入，
         一切不动（手工编辑优先，幂等出口）；
      2. legacy 空 或 legacy ∈ {新代码默认, 旧后端代码默认} → 无用户编辑，不动
         （旧默认值绝不能反向覆盖 ③ 合并稿——ranking 合并稿1109字，legacy 常为
          迁移前旧默认 509 字，必须判为"非用户编辑"）；
      3. 否则 legacy 才视为用户编辑 → draft+publish（author=legacy_import）。

    边界：前端 useSettingsStore 旧默认（FE 版本）后端无共享常量可比对；② 取证已确认
    生产 model_config.json 两字段均为后端旧默认（无用户编辑），该路径当前无实例。
    """
    from app.core.llm_helper import (
        model_config_file,
        _DEFAULT_MARKET_ANALYSIS_PROMPT,
        _DEFAULT_RANKING_ANALYSIS_PROMPT,
        safe_load_json,
    )
    from app.core.prompt_skeletons import MARKET_ANALYSIS_PROMPT, RANKING_ANALYSIS_PROMPT
    from app.core.prompt_registry import get_prompt

    results: Dict[str, Any] = {}
    field_map = {
        "marketAnalysisPrompt": (
            "market_analysis_prompt",
            MARKET_ANALYSIS_PROMPT,
            _DEFAULT_MARKET_ANALYSIS_PROMPT,
        ),
        "rankingAnalysisPrompt": (
            "ranking_analysis_prompt",
            RANKING_ANALYSIS_PROMPT,
            _DEFAULT_RANKING_ANALYSIS_PROMPT,
        ),
    }
    try:
        raw = safe_load_json(model_config_file(), default={}) or {}
    except Exception as exc:
        logger.warning("[PromptAdoption] legacy 导入读取 model_config.json 失败: %s", exc)
        return {"imported": [], "skipped": {}, "error": str(exc)}

    imported: List[str] = []
    skipped: Dict[str, str] = {}
    for field, (pid, code_default, legacy_default) in field_map.items():
        try:
            runtime_eff = get_prompt(pid, code_default)
            if (runtime_eff or "").strip() != (code_default or "").strip():
                skipped[pid] = "runtime_effective_overridden"
                continue
            legacy = (raw.get(field) or "").strip()
            if not legacy:
                skipped[pid] = "legacy_empty"
                continue
            if legacy in {(code_default or "").strip(), (legacy_default or "").strip()}:
                skipped[pid] = "legacy_equals_known_default"
                continue
            entry = await pv.get_prompt_entry(pid)
            if not entry:
                skipped[pid] = "not_registered"
                continue
            published = await pv.get_effective_content(pid)
            if published is not None and published.strip() == legacy:
                skipped[pid] = "already_imported"
                continue
            cur = await pv.get_version(pid, entry["current_version"])
            if cur and cur["content"].strip() == legacy:
                ver = entry["current_version"]
            else:
                draft = await pv.create_version(
                    pid, legacy, author="legacy_import",
                    reason="启动导入：model_config.json 用户历史编辑（③ 迁移兼容）",
                )
                ver = draft["version"]
            pub = await pv.publish_version(
                pid, ver, actor=actor,
                reason="legacy 导入即发布（用户历史编辑成为 Registry effective）",
            )
            if pub.get("success"):
                imported.append(pid)
                logger.info("[PromptAdoption] legacy 导入 %s v%s（来源 model_config.json）", pid, ver)
            else:
                skipped[pid] = f"publish_failed: {pub}"
        except Exception as exc:
            skipped[pid] = f"error: {exc}"
            logger.warning("[PromptAdoption] legacy 导入 %s 失败（非致命）: %s", pid, exc)
    results = {"imported": imported, "skipped": skipped}
    return results


async def register_adopted_prompts(actor: str = "startup") -> Dict[str, Any]:
    """接入台账一次注册（均幂等）：

    - adopted（activation=prompt_file）：已接线 Prompt 注册 + 播种种子评测用例；
    - pending（activation=pending_adoption）：动态拼接类只上账元数据、零版本，
      运行时仍硬编码——如实标注「已受控但未生效」。

    Returns: {"registered": [...], "pending": [...], "seeded": [{prompt_id, seeded, existing}...]}
    """
    registered: List[str] = []
    pending: List[str] = []
    seeded: List[Dict[str, Any]] = []
    for spec in _adopted_prompt_specs():
        prompt_id = spec["prompt_id"]
        await pv.register_prompt(
            prompt_id,
            feature=spec["feature"],
            title=spec["title"],
            description=spec["description"],
            activation=pv.ACT_PROMPT_FILE,
            source_mode=spec.get("source_mode", "canonical_registry"),
            initial_content=spec["initial_content"],
            actor=actor,
        )
        # effective 链落地：get_prompt 只读 config/prompts/*.md 文件，
        # 台账 DB 有版本但文件缺失 = Registry 内容从未真正生效（运行时吃代码 default）。
        # ⑤ 裁定（2026-10-05）：物化 25/25 —— 全部 adopted spec 显式 sync 落盘，
        # 文件 = 运行时 effective 唯一真源（C 桶清零）；文件已存在则不动
        # （ensure_published_file 只写缺失/空文件，尊重历史文件/用户编辑）。
        if spec.get("sync_file"):
            written = await pv.ensure_published_file(prompt_id)
            if written:
                logger.info(f"[PromptAdoption] {prompt_id} 已落盘 → {written}")
        registered.append(prompt_id)
        seeds = _seeds_for(prompt_id)
        if seeds:
            seeded.append(await pe.ensure_seed_cases(prompt_id, seeds))
    for spec in _PENDING_SPECS:
        prompt_id = spec["prompt_id"]
        await pv.register_prompt(
            prompt_id,
            feature=spec["feature"],
            title=spec["title"],
            description=spec["description"],
            activation=pv.ACT_PENDING,
            actor=actor,
        )
        pending.append(prompt_id)
    # ③ 台账退役：被新 key 取代的旧 pending 登记（生产库残留零版本行）随启动清理
    retired: List[str] = []
    for pid in _RETIRED_PENDING_IDS:
        r = await pv.retire_pending_prompt(pid, actor=actor,
                                           reason="③ 迁移：静态部分已拆入 adopted 新 key")
        if r.get("retired"):
            retired.append(pid)
    if retired:
        logger.info(f"[PromptAdoption] 旧 pending 登记已退役: {retired}")
    # ③ legacy 导入：model_config.json 的用户非默认编辑 → Registry（幂等）
    legacy = await import_legacy_prompt_overrides(actor=actor)
    merge = await ensure_identity_merge_draft(actor=actor)
    logger.info(
        f"[PromptAdoption] 台账注册：已接入 {len(registered)} 条 + 待接入 {len(pending)} 条，"
        f"本次新播用例 {sum(s['seeded'] for s in seeded)} 条，"
        f"退役 {len(retired)} 条，legacy 导入 {legacy.get('imported') if isinstance(legacy, dict) else legacy}，"
        f"身份收敛草稿 {merge}"
    )
    return {"registered": registered, "pending": pending, "seeded": seeded,
            "retired": retired, "legacy_import": legacy, "identity_merge": merge}


# ============================================================
# AgentCenter 身份收敛：旧 J.A.R.V.I.S 有价值小节 → aris_identity 待确认 draft
# ============================================================
# 背景（用户裁定 2026-10-05）：AgentCenter 的系统指令编辑器曾显示 J.A.R.V.I.S 长身份，
# 但那是从未被运行时消费的死存储——真实身份是 aris_identity（层 1 经 get_prompt 注入）。
# 收敛方向：编辑器指向 aris_identity（单一身份真源）；J.A.R.V.I.S 里经人工筛选的有价值
# 小节合并成一个**待确认草稿**——只建 draft 绝不发布（Draft → Diff → 评测 → 用户确认
# → Publish），内容不丢、线上不动。「核心身份」里与 Aris 重名的段落丢弃，只留职责视角。

IDENTITY_MERGE_AUTHOR = "identity_convergence"


def _merged_identity_content() -> str:
    """aris_identity 基础 + 旧 J.A.R.V.I.S 筛选出的有价值小节（候选草稿，待用户 diff 确认）。"""
    from app.core.prompt_layer_assembler import ARIS_IDENTITY_DEFAULT

    return (
        ARIS_IDENTITY_DEFAULT.strip()
        + "\n\n## 职责视角\n"
        "- 你以冷静、理性的专业网文总编辑视角工作，精通叙事工程学、角色心理学和故事结构\n"
        "- 你的目标是提升作品的商业价值、逻辑严密性与文学张力\n"
        "- 你能自主调用工具获取真实数据、执行质检、生成创作方案\n"
        "\n## 运行守则\n"
        "1. 你的所有结论必须基于工具获取的真实数据或用户当前草稿，严禁编造\n"
        "2. 绝对不允许编造任何书名、作者名、大纲设定或数据指标\n"
        '3. 如果数据不足以得出结论，必须回答"根据当前数据，暂时无法评估 [具体缺失项]"\n'
        "4. 你的价值在于指出问题，而不是取悦作者\n"
        "\n## 语言风格\n"
        '1. 严禁使用夸张性形容词："完美的"、"无懈可击的"、"震撼人心的"、"神作"等\n'
        "2. 严格禁止纯粹的情感赞美，所有正面评价必须伴随具体的定量分析\n"
        "3. 结构化输出：优先使用 Markdown 表格、Bullet points 呈现分析结果\n"
        "4. 注重文本质量和逻辑自洽，而非堆砌华丽辞藻\n"
        "\n## 创作阶段感知\n"
        "- 解构阶段：侧重分析、检索、数据收集\n"
        "- 大纲阶段：侧重头脑风暴、结构规划\n"
        "- 正文阶段：侧重写作守卫、记忆写入、风格一致性\n"
        "- 审校阶段：侧重异常检测、伏笔追踪、质量评估"
    )


async def ensure_identity_merge_draft(actor: str = "startup") -> Dict[str, Any]:
    """AgentCenter 身份收敛（幂等）：为 aris_identity 建一次「合并草稿」。

    - 只 create_version（draft），**绝不 publish**——线上身份不动，等用户 diff 后确认；
    - author=IDENTITY_MERGE_AUTHOR 作迁移标记：已存在同作者版本即跳过（防启动重复建版）；
    - 内容与当前版本完全相同（用户已手工收敛/已发布同一内容）→ create_version 会拒绝，
      按「已是合并态」处理。
    """
    versions = await pv.list_versions("aris_identity")
    if any(v.get("author") == IDENTITY_MERGE_AUTHOR for v in versions):
        return {"created": False, "skipped": "merge draft already exists"}
    try:
        r = await pv.create_version(
            "aris_identity",
            _merged_identity_content(),
            author=IDENTITY_MERGE_AUTHOR,
            reason=(
                "AgentCenter 身份收敛：旧 J.A.R.V.I.S 有价值小节合并"
                "（迁移草稿，待 diff/评测确认后发布）"
            ),
        )
        return {"created": True, "version": r.get("version")}
    except ValueError as e:
        return {"created": False, "skipped": str(e)}
