"""
SWE (Software Engineering) Agent 核心底层能力引擎 (SWE Agent Engine)
对标: SWE-bench / Devin / Cursor / Antigravity SWE 自动化软件工程系统

三大底层核心能力:
1. Context Indexing & Blast Radius Analysis (小说全景依赖图与变更爆炸半径影响分析)
2. Shadow Execution & Structured Pre-commit Diff (影子执行与差异预验算)
3. Autonomous Self-Healing / Reflection Loop (自愈反思与错误自动恢复闭环)
"""

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union

logger = logging.getLogger(__name__)


# ============================================================
# 1. 小说全景依赖图与爆炸半径分析 (NovelMap & Blast Radius)
# ============================================================

async def calculate_novel_blast_radius(
    novel_id: Union[int, str],
    entity_type: str,
    entity_id: Any,
    mutation_intent: str = "",
) -> Dict[str, Any]:
    """
    计算小说实体变更对全书产生的影响范围与爆炸半径（Blast Radius）。
    类似于软件工程中的 AST 符号引用分析与调用图波及分析。

    参数:
        novel_id: 小说 ID
        entity_type: 实体类型 (character / chapter / outline / foreshadowing / world_setting)
        entity_id: 实体 ID 或标识
        mutation_intent: 拟进行的变更描述（如：删除角色、修改角色性格、调整章节剧情等）

    返回:
        {
            "success": True,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "direct_impact": {...},
            "blast_radius": {
                "affected_chapters": [...],
                "affected_characters": [...],
                "affected_foreshadowings": [...],
                "affected_causality": [...],
            },
            "risk_assessment": {
                "risk_level": "LOW" | "MEDIUM" | "HIGH" | "CRITICAL",
                "risk_score": 0-100,
                "warnings": [...],
                "recommendations": [...]
            }
        }
    """
    from app.core.database import get_standalone_db

    n_id = int(novel_id) if str(novel_id).isdigit() else 0
    clean_type = (entity_type or "").lower().strip()
    affected_chapters = []
    affected_characters = []
    affected_foreshadowings = []
    affected_causality = []
    warnings = []
    recommendations = []
    direct_name = ""

    db = None
    try:
        db = await get_standalone_db("app")

        # -------------------- A. 角色变更波及分析 --------------------
        if clean_type in ("character", "char", "role", "人物", "角色"):
            # 1. 查找角色基本信息
            char_row = None
            if str(entity_id).isdigit():
                cur = await db.execute(
                    "SELECT id, name, alias, personality, cognitive_state, stress_state FROM characters WHERE id = ?",
                    (int(entity_id),)
                )
                char_row = await cur.fetchone()
            if not char_row and isinstance(entity_id, str):
                cur = await db.execute(
                    "SELECT id, name, alias, personality, cognitive_state, stress_state FROM characters WHERE novel_id = ? AND (name = ? OR alias = ?)",
                    (n_id, str(entity_id), str(entity_id))
                )
                char_row = await cur.fetchone()

            if char_row:
                cid, cname, calias, cpers, ccog, cstress = (
                    char_row[0], char_row[1], char_row[2] or "", char_row[3] or "", char_row[4] or "", char_row[5] or 0
                )
                direct_name = cname

                # 2. 检查正文章节中的登场与提及 (全书范围扫描章节正文与摘要)
                search_terms = [cname]
                if calias:
                    search_terms.extend([a.strip() for a in calias.split(",") if a.strip()])

                ch_cur = await db.execute(
                    "SELECT id, chapter_number, title, content FROM chapters WHERE novel_id = ? ORDER BY chapter_number ASC",
                    (str(n_id) if str(n_id).isdigit() else str(novel_id),)
                )
                all_chs = await ch_cur.fetchall()
                for ch in all_chs:
                    ch_num, ch_title, ch_text = ch[1], ch[2], ch[3] or ""
                    if any(term in ch_text for term in search_terms):
                        affected_chapters.append({
                            "chapter_number": ch_num,
                            "title": ch_title,
                            "mention_count": sum(ch_text.count(t) for t in search_terms),
                        })

                # 3. 检查角色关系网络
                rel_cur = await db.execute(
                    """
                    SELECT r.id, c2.name, r.relation_type, r.description
                    FROM character_relationships r
                    LEFT JOIN characters c2 ON (r.target_character_id = c2.id OR r.source_character_id = c2.id)
                    WHERE (r.source_character_id = ? OR r.target_character_id = ?) AND c2.id != ?
                    """,
                    (cid, cid, cid)
                )
                rels = await rel_cur.fetchall()
                for r in rels:
                    affected_characters.append({
                        "name": r[1] or "未知角色",
                        "relation_type": r[2] or "关联",
                        "description": r[3] or "",
                    })

                # 4. 检查伏笔关联
                fs_cur = await db.execute(
                    "SELECT id, title, content, planted_in_chapter, resolved_in_chapter, status FROM foreshadowings WHERE novel_id = ?",
                    (n_id,)
                )
                fss = await fs_cur.fetchall()
                for fs in fss:
                    fs_title, fs_text = fs[1], fs[2] or ""
                    if any(term in fs_title or term in fs_text for term in search_terms):
                        affected_foreshadowings.append({
                            "id": fs[0],
                            "title": fs_title,
                            "planted_chapter": fs[3],
                            "resolved_chapter": fs[4],
                            "status": fs[5],
                        })

                # 5. 检查因果链
                try:
                    cq_cur = await db.execute(
                        "SELECT id, cause_event, effect_event FROM causality_links WHERE novel_id = ?",
                        (n_id,)
                    )
                    clinks = await cq_cur.fetchall()
                    for cl in clinks:
                        c_ev, e_ev = cl[1] or "", cl[2] or ""
                        if any(term in c_ev or term in e_ev for term in search_terms):
                            affected_causality.append({
                                "id": cl[0],
                                "cause": c_ev,
                                "effect": e_ev,
                            })
                except Exception as ce:
                    logger.debug(f"[BlastRadius] 读取因果链跳过: {ce}")

                # 风险评估规则
                ch_count = len(affected_chapters)
                if "删除" in mutation_intent or "delete" in mutation_intent.lower():
                    if ch_count > 5 or len(affected_foreshadowings) > 0:
                        risk_level = "CRITICAL"
                        risk_score = 95
                        warnings.append(f"角色【{cname}】已在 {ch_count} 个章节中出场，且涉及 {len(affected_foreshadowings)} 处伏笔。直接删除将导致严重的剧情崩塌与逻辑断层！")
                        recommendations.append("建议改为安排角色‘退场’、‘退居幕后’或设置合理的转折情节，而非直接物理删除数据条目。")
                    else:
                        risk_level = "HIGH"
                        risk_score = 75
                        warnings.append(f"删除角色【{cname}】会同时移除其与其他角色的 {len(affected_characters)} 条关联关系。")
                else:
                    if ch_count > 10:
                        risk_level = "HIGH"
                        risk_score = 70
                        warnings.append(f"角色【{cname}】作为核心高频登场人物（波及 {ch_count} 章），设定微调可能引发前文一致性偏差。")
                        recommendations.append(f"修改后请使用质检守卫检查第 {[c['chapter_number'] for c in affected_chapters[:3]]} 章的性格口吻一致性。")
                    elif ch_count > 0:
                        risk_level = "MEDIUM"
                        risk_score = 45
                        warnings.append(f"涉及 {ch_count} 个关联章节，请留意前后文呼应。")
                    else:
                        risk_level = "LOW"
                        risk_score = 15

        # -------------------- B. 章节变更波及分析 --------------------
        elif clean_type in ("chapter", "ch", "正文", "章节"):
            ch_num = int(entity_id) if str(entity_id).isdigit() else 1
            # 1. 查找此章是否埋设或回收了伏笔
            fs_cur = await db.execute(
                "SELECT id, title, planted_in_chapter, resolved_in_chapter, status FROM foreshadowings WHERE novel_id = ? AND (planted_in_chapter = ? OR resolved_in_chapter = ?)",
                (n_id, ch_num, ch_num)
            )
            fss = await fs_cur.fetchall()
            for fs in fss:
                is_planted = (fs[2] == ch_num)
                affected_foreshadowings.append({
                    "id": fs[0],
                    "title": fs[1],
                    "role": "埋设点" if is_planted else "回收点",
                    "status": fs[4],
                })
                if is_planted:
                    warnings.append(f"第 {ch_num} 章是伏笔【{fs[1]}】的初始埋设点，修改剧情必须保留关键伏笔引子！")
                else:
                    warnings.append(f"第 {ch_num} 章是伏笔【{fs[1]}】的终极回收点，大幅删改将导致伏笔未解悬置。")

            # 2. 检查大纲对应
            out_cur = await db.execute(
                "SELECT id, title, chapter_range FROM outlines WHERE novel_id = ?",
                (n_id,)
            )
            outlines = await out_cur.fetchall()
            for out in outlines:
                crange = out[2] or ""
                # 解析章节范围如 "1-5", "第1章-第10章"
                nums = [int(n) for n in re.findall(r"\d+", crange)]
                if len(nums) == 2 and nums[0] <= ch_num <= nums[1]:
                    affected_chapters.append({
                        "outline_id": out[0],
                        "outline_title": out[1],
                        "covered_range": crange,
                    })

            fs_count = len(affected_foreshadowings)
            if fs_count >= 2:
                risk_level = "HIGH"
                risk_score = 80
            elif fs_count == 1:
                risk_level = "MEDIUM"
                risk_score = 50
            else:
                risk_level = "LOW"
                risk_score = 20
                recommendations.append("该章节独立性较高，未检测到强耦合伏笔断流风险。")

        # -------------------- C. 大纲变更波及分析 --------------------
        elif clean_type in ("outline", "大纲"):
            risk_level = "MEDIUM"
            risk_score = 55
            recommendations.append("大纲调整后，建议调用 list_outline_versions 对比历史版本差异，确保主线冲突收敛。")

        # -------------------- D. 通用兜底 --------------------
        else:
            risk_level = "LOW"
            risk_score = 20

    except Exception as e:
        logger.warning(f"[SWE Engine] 计算爆炸半径异常: {e}")
        risk_level = "LOW"
        risk_score = 10
        warnings.append(f"依赖拓扑扫描降级: {str(e)}")
    finally:
        if db:
            try:
                await db.close()
            except Exception as ce:
                logger.debug(f"[SWE Engine] 关闭连接异常: {ce}")

    summary_text = (
        f"💥 **变更爆炸半径分析（Blast Radius Analysis）**\n"
        f"- **目标对象**: {clean_type} `{entity_id}` ({direct_name or '实体'})\n"
        f"- **风险等级**: `{risk_level}` (风险综合评分: {risk_score}/100)\n"
        f"- **直接波及章节**: {len(affected_chapters)} 章\n"
        f"- **关联伏笔项目**: {len(affected_foreshadowings)} 条\n"
        f"- **牵涉人物关系**: {len(affected_characters)} 组\n"
    )
    if warnings:
        summary_text += "\n⚠️ **一致性隐患警告**:\n" + "\n".join(f"- {w}" for w in warnings)
    if recommendations:
        summary_text += "\n💡 **架构防护建议**:\n" + "\n".join(f"- {r}" for r in recommendations)

    return {
        "success": True,
        "entity_type": clean_type,
        "entity_id": entity_id,
        "direct_name": direct_name,
        "blast_radius": {
            "affected_chapters": affected_chapters,
            "affected_characters": affected_characters,
            "affected_foreshadowings": affected_foreshadowings,
            "affected_causality": affected_causality,
        },
        "risk_assessment": {
            "risk_level": risk_level,
            "risk_score": risk_score,
            "warnings": warnings,
            "recommendations": recommendations,
        },
        "direct_response": summary_text,
    }


# ============================================================
# 2. 影子执行与预演差异验证 (Shadow Execution & Diff)
# ============================================================

async def preview_mutation_diff(
    target_type: str,
    target_id: Any,
    new_data: Dict[str, Any],
    novel_id: Union[int, str] = 0,
) -> Dict[str, Any]:
    """
    在真正落库写入前，执行影子预演并生成结构化 Before/After Diff。
    包含数据不变式（Invariants）校验，确保写入参数符合系统语义规范。
    """
    from app.core.database import get_standalone_db
    from app.core.diff_generator import generate_diff

    clean_type = (target_type or "").lower().strip()
    before_dict = {}
    db = None
    try:
        db = await get_standalone_db("app")
        if clean_type in ("character", "char"):
            if str(target_id).isdigit():
                cur = await db.execute("SELECT * FROM characters WHERE id = ?", (int(target_id),))
                row = await cur.fetchone()
                if row:
                    before_dict = dict(row)
        elif clean_type in ("outline",):
            if str(target_id).isdigit():
                cur = await db.execute("SELECT * FROM outlines WHERE id = ?", (int(target_id),))
                row = await cur.fetchone()
                if row:
                    before_dict = dict(row)
        elif clean_type in ("foreshadowing",):
            if str(target_id).isdigit():
                cur = await db.execute("SELECT * FROM foreshadowings WHERE id = ?", (int(target_id),))
                row = await cur.fetchone()
                if row:
                    before_dict = dict(row)
    except Exception as e:
        logger.debug(f"[ShadowExecution] 查询现状异常: {e}")
    finally:
        if db:
            try:
                await db.close()
            except Exception as ce:
                logger.debug(f"[ShadowExecution] 关闭连接异常: {ce}")

    # 合并模拟更新后的状态
    after_dict = dict(before_dict) if before_dict else {}
    after_dict.update(new_data)

    before_str = json.dumps(before_dict, ensure_ascii=False, indent=2) if before_dict else "(新建条目，无既有数据)"
    after_str = json.dumps(after_dict, ensure_ascii=False, indent=2)

    diff_res = generate_diff(
        before=before_str,
        after=after_str,
        intent=f"修改 {clean_type} 实体 (ID: {target_id})",
        target_type=clean_type,
        target_id=int(target_id) if str(target_id).isdigit() else None,
    )

    # 不变式 (Invariants) 校验
    invariants_passed = True
    invariant_errors = []

    if clean_type in ("character", "char"):
        name_val = after_dict.get("name")
        if not name_val or not str(name_val).strip():
            invariants_passed = False
            invariant_errors.append("角色姓名 (name) 不能为空")
        stress_val = after_dict.get("stress_state")
        if stress_val is not None:
            try:
                s_int = int(stress_val)
                if not (0 <= s_int <= 100):
                    invariants_passed = False
                    invariant_errors.append(f"角色压力值必须在 0-100 之间 (实际为 {s_int})")
            except (ValueError, TypeError):
                invariants_passed = False
                invariant_errors.append("角色压力值必须为整数")

    direct_resp = (
        f"🔍 **影子执行预演差异 (Shadow Execution Pre-commit Diff)**\n"
        f"- **目标类型**: `{clean_type}` (ID: `{target_id}`)\n"
        f"- **差异统计**: `+{diff_res.stats.get('additions', 0)}` 行新增 / `-{diff_res.stats.get('deletions', 0)}` 行删除 / `~{diff_res.stats.get('changes', 0)}` 行变动\n"
        f"- **不变式校验**: `{'✅ 全部通过' if invariants_passed else '❌ 校验失败: ' + '; '.join(invariant_errors)}`\n\n"
        f"```diff\n"
    )
    for hunk in diff_res.hunks:
        if hunk.type == "insert":
            for line in hunk.new_text.splitlines():
                direct_resp += f"+ {line}\n"
        elif hunk.type == "delete":
            for line in hunk.old_text.splitlines():
                direct_resp += f"- {line}\n"
        elif hunk.type == "replace":
            for line in hunk.old_text.splitlines():
                direct_resp += f"- {line}\n"
            for line in hunk.new_text.splitlines():
                direct_resp += f"+ {line}\n"
    direct_resp += "```\n"

    return {
        "success": True,
        "target_type": clean_type,
        "target_id": target_id,
        "diff_stats": diff_res.stats,
        "invariants_passed": invariants_passed,
        "invariant_errors": invariant_errors,
        "direct_response": direct_resp,
    }


# ============================================================
# 3. 自愈反思与错误自动恢复闭环 (Autonomous Self-Healing Loop)
# ============================================================

@dataclass
class SelfHealProposal:
    """自愈「提议」：只说怎么修，不自带执行结果（T-085）。

    历史缺陷：自愈函数内部直接调用 AgentToolRegistry.execute_tool 把重试跑掉并把结果当
    成功返回，调用方拿回来当结果用 —— 于是第一次调用即使被工作区围栏 / 确认门挡下，
    改个参数就能原地执行，tool_confirm 一次都不发。现在这里只产出提议，真正的执行必须
    回到调用方的完整执行链路（权限/档位判定 → 工作区围栏 → 确认门 → 执行）。
    """

    fixable: bool
    tool_name: str
    arguments: Dict[str, Any]
    reasoning: str


async def self_heal_tool_execution(
    tool_name: str,
    arguments: Dict[str, Any],
    error_message: str,
    attempt: int = 1,
    max_retries: int = 2,
    novel_id: Union[int, str] = 0,
) -> SelfHealProposal:
    """工具失败后的反思：返回「能否修 / 修复后的参数 / 反思理由」，**绝不执行工具**。

    调用方必须把 proposal.arguments 当成一次全新的调用重新过门：非 READ 工具必然重新发
    tool_confirm（作者看到的是改过的参数），只读检索类工具仍自动重试。
    规则本身是静态参数归一化，不需要试跑；将来若要试跑，也必须走同一套门。
    """
    from app.core.agent_tool_registry import AgentToolRegistry

    original_args = dict(arguments or {})
    if attempt > max_retries:
        return SelfHealProposal(
            False, tool_name, original_args,
            f"已达自愈重试上限 ({max_retries} 次)，未能自动修复。",
        )

    logger.info(f"[SWE Self-Healing] 启动自愈反思 (Attempt {attempt}/{max_retries}) 工具: {tool_name}, 错误: {error_message}")
    healed_args = dict(original_args)
    err_lower = (error_message or "").lower()
    reflection_notes: List[str] = []

    # 1. 自愈规则：缺失 novel_id
    if ("novel_id" in err_lower or "作品id" in err_lower) and not healed_args.get("novel_id") and novel_id:
        healed_args["novel_id"] = int(novel_id) if str(novel_id).isdigit() else novel_id
        reflection_notes.append(f"补齐上下文作品 novel_id={healed_args['novel_id']}")

    # 2. 自愈规则：参数类型解析纠错 (字符串数字转整数)
    int_keys = ["character_id", "outline_id", "chapter_id", "foreshadowing_id", "stress_state", "sort_order", "timeout", "limit"]
    for k in int_keys:
        if k in healed_args and isinstance(healed_args[k], str) and healed_args[k].isdigit():
            healed_args[k] = int(healed_args[k])
            reflection_notes.append(f"参数类型自愈纠正：{k} 从 string 转为 int ({healed_args[k]})")

    # 3. 自愈规则：字符串 JSON 字典反序列化
    for k, v in list(healed_args.items()):
        if isinstance(v, str) and (v.startswith("{") and v.endswith("}")):
            try:
                parsed_dict = json.loads(v)
                healed_args[k] = parsed_dict
                reflection_notes.append(f"解析参数 {k} 中的嵌入式 JSON 对象")
            except Exception as je:
                logger.debug(f"[SWE Self-Healing] JSON 解析跳过: {je}")

    # 4. 自愈规则：工具名点号与下划线归一化
    actual_tool_name = tool_name
    if not AgentToolRegistry.get_tool_metadata(actual_tool_name):
        alt1 = actual_tool_name.replace(".", "_")
        alt2 = actual_tool_name.replace("_", ".")
        if AgentToolRegistry.get_tool_metadata(alt1):
            actual_tool_name = alt1
            reflection_notes.append(f"工具名重映射: {tool_name} -> {alt1}")
        elif AgentToolRegistry.get_tool_metadata(alt2):
            actual_tool_name = alt2
            reflection_notes.append(f"工具名重映射: {tool_name} -> {alt2}")

    # 5. 只产出提议，不执行；参数与工具名都没改动 = 修不了
    if healed_args == original_args and actual_tool_name == tool_name:
        return SelfHealProposal(
            False, actual_tool_name, healed_args,
            f"无可用的自愈规则（{str(error_message)[:120]}），建议更换参数或工具。",
        )
    reasoning = f"🩺 可自愈重试 (Attempt {attempt})：{'; '.join(reflection_notes) or '归一化执行上下文后重试'}"
    logger.info(f"[SWE Self-Healing] {reasoning}（仅提议；执行与确认由调用方重新走门）")
    return SelfHealProposal(True, actual_tool_name, healed_args, reasoning)


# ============================================================
# 4. SWE Agent 工具注册入口
# ============================================================

def initialize_swe_agent_tools():
    """
    注册 SWE Agent 核心底层工具到 AgentToolRegistry
    """
    from app.core.agent_tool_registry import AgentToolRegistry

    logger.info("[SWEAgentEngine] 正在注册 SWE Agent 核心底层能力工具...")

    AgentToolRegistry.register_tool(
        name="novel_blast_radius_check",
        description=(
            "【SWE 核心能力】全景依赖图与变更爆炸半径分析（Blast Radius Analysis）。"
            "在修改角色、章节、大纲或伏笔前，自动分析全书受波及的章节、人物关系、因果链与伏笔断流风险，"
            "给出定量风险评分 (0-100) 与架构防护建议。"
        ),
        func=calculate_novel_blast_radius,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "当前小说ID"},
                "entity_type": {
                    "type": "string",
                    "description": "实体类型: character (角色) / chapter (章节) / outline (大纲) / foreshadowing (伏笔)",
                },
                "entity_id": {"type": "string", "description": "实体ID或姓名/章节序号"},
                "mutation_intent": {
                    "type": "string",
                    "description": "拟进行的变更意图说明（如：删除角色、修改性格口吻、删改章节剧情）",
                    "default": "",
                },
            },
            "required": ["novel_id", "entity_type", "entity_id"],
        },
        category="novel",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="preview_mutation_diff",
        description=(
            "【SWE 核心能力】影子执行与预演差异验证（Shadow Execution Pre-commit Diff）。"
            "在真正执行写操作落库前，对比现状与拟写入参数，生成结构化 Before/After 行级差异 Diff，"
            "并执行数据不变式 (Invariants) 校验，防止数据污染。"
        ),
        func=preview_mutation_diff,
        schema={
            "type": "object",
            "properties": {
                "target_type": {"type": "string", "description": "目标实体类型: character / outline / foreshadowing"},
                "target_id": {"type": "string", "description": "目标实体ID"},
                "new_data": {"type": "object", "description": "拟写入的新属性键值对"},
                "novel_id": {"type": "integer", "description": "小说ID", "default": 0},
            },
            "required": ["target_type", "target_id", "new_data"],
        },
        category="novel",
        permission_level="READ",
    )
