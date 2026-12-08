"""
Agent 任务规划与拆解执行服务 (Agent Plan Service)
对标: Trae Solo Plan Mode / Antigravity 规划引擎 / Claude Code Task Planner

负责:
1. 智能分析用户提出的创作/技术目标，将其严密分解为 3-5 个结构化执行里程碑 (PlanStepItem)；
2. 调度执行单个规划步骤，结合本地系统工具库 (AgentToolRegistry) 与 LLM 生成真实的交付产物 (Artifact)；
3. 支持步骤状态机管理与结果沉淀。
"""

import asyncio
import json
import logging
import os
import re
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple, Union
import uuid
from uuid import uuid4
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


# 业务域与产物类型映射
DOMAIN_TO_ARTIFACT_TYPE = {
    "novel": "outline_draft",
    "chapter": "chapter_text",
    "character": "character_card",
    "world": "world_rule",
    "causality": "causality_graph",
    "guard": "generic_doc",
    "timeline": "generic_doc",
    "generic": "code",
}


def _get_fallback_steps(goal: str) -> List[Dict[str, Any]]:
    """当模型未响应或离线时，基于目标意图关键词生成精准的 4 步执行计划"""
    g_lower = goal.lower()
    
    if any(k in g_lower for k in ["mcp", "服务", "适配器", "代码", "脚本", "接口", "部署"]):
        return [
            {
                "id": "step-1",
                "stepNumber": 1,
                "title": "获取协议框架与通信规范模板",
                "description": "调用 mcp_get_adapter_template 获取标准 Python stdio 适配器模板",
                "targetDomain": "generic",
                "toolCallName": "mcp_get_adapter_template",
                "status": "pending",
            },
            {
                "id": "step-2",
                "stepNumber": 2,
                "title": "编写核心业务适配器代码",
                "description": "根据目标工具的功能需求，编写完整且可执行的 MCP 服务端代码",
                "targetDomain": "generic",
                "toolCallName": "file_write",
                "status": "pending",
            },
            {
                "id": "step-3",
                "stepNumber": 3,
                "title": "编译语法检查并热部署接入",
                "description": "通过 mcp_deploy_custom_server 将适配器写入系统并热加载注册",
                "targetDomain": "generic",
                "toolCallName": "mcp_deploy_custom_server",
                "status": "pending",
            },
            {
                "id": "step-4",
                "stepNumber": 4,
                "title": "服务活性探针与工具连通性验证",
                "description": "调用 mcp_list_servers 验证服务就绪状态并生成交付文档",
                "targetDomain": "generic",
                "toolCallName": "mcp_list_servers",
                "status": "pending",
            },
        ]
    elif any(k in g_lower for k in ["角色", "人设", "人物", "主角", "配角", "反派"]):
        return [
            {
                "id": "step-1",
                "stepNumber": 1,
                "title": "梳理现有角色关系网络与生态位空缺",
                "description": "分析当前作品人设，确定新角色的动机诉求与矛盾对立点",
                "targetDomain": "character",
                "toolCallName": "charactersApi.list",
                "status": "pending",
            },
            {
                "id": "step-2",
                "stepNumber": 2,
                "title": "起草核心档案与能力金手指设定",
                "description": "构建包含性格标签、核心欲望、致命弱点与标志性台词的完整人设卡",
                "targetDomain": "character",
                "toolCallName": "character.create",
                "status": "pending",
            },
            {
                "id": "step-3",
                "stepNumber": 3,
                "title": "设计高光出场情境与首战交锋剧情",
                "description": "为该角色设计引爆情节反转的首秀情境并沉淀为试金石文本",
                "targetDomain": "chapter",
                "toolCallName": "pipelineApi.reviewAndDraft",
                "status": "pending",
            },
        ]
    elif any(k in g_lower for k in ["质检", "守卫", "质量", "水文", "反ai", "反 ai", "排查", "核查", "审读", "审查"]):
        return [
            {
                "id": "step-1",
                "stepNumber": 1,
                "title": "提取章节正文与设定上下文",
                "description": "调用 read_chapter_content 获取待审读章节正文与前序剧情摘要",
                "targetDomain": "chapter",
                "toolCallName": "read_chapter_content",
                "status": "pending",
            },
            {
                "id": "step-2",
                "stepNumber": 2,
                "title": "执行 ProseForge 质量守卫全项排查",
                "description": "调用 run_guards 检测反AI腔、幻觉突变、注水与场景矛盾",
                "targetDomain": "guard",
                "toolCallName": "run_guards",
                "status": "pending",
            },
            {
                "id": "step-3",
                "stepNumber": 3,
                "title": "故事弧线连续性与承诺闭环审查",
                "description": "调用 story.arc_check 核查物理/情绪/道具连续性与伏笔对齐",
                "targetDomain": "causality",
                "toolCallName": "story.arc_check",
                "status": "pending",
            },
        ]
    elif any(k in g_lower for k in ["世界观", "法则", "设定", "力量体系", "背景", "时间线", "纪元"]):
        return [
            {
                "id": "step-1",
                "stepNumber": 1,
                "title": "检索现有世界观设定与历史事件",
                "description": "调用 query_world_settings 与 query_timeline 提取全书规则底座",
                "targetDomain": "world",
                "toolCallName": "query_world_settings",
                "status": "pending",
            },
            {
                "id": "step-2",
                "stepNumber": 2,
                "title": "构建世界观法则与约束条例",
                "description": "设计包含禁忌代价、能量守恒与势力归属的完整法则体系",
                "targetDomain": "world",
                "toolCallName": "world_setting.create",
                "status": "pending",
            },
            {
                "id": "step-3",
                "stepNumber": 3,
                "title": "同步剧情时序锚点与重大纪元",
                "description": "将世界观演进关联到具体卷章与关键历史转折点",
                "targetDomain": "timeline",
                "toolCallName": "timeline.create",
                "status": "pending",
            },
        ]
    elif any(k in g_lower for k in ["大纲", "分卷", "主线", "剧情", "节拍", "构思"]):
        return [
            {
                "id": "step-1",
                "stepNumber": 1,
                "title": "盘点主线核心矛盾与当前悬念钩子",
                "description": "提取前情未完伏笔，确立本卷的终极对抗目标与危机倒计时",
                "targetDomain": "causality",
                "toolCallName": "causalityApi.list",
                "status": "pending",
            },
            {
                "id": "step-2",
                "stepNumber": 2,
                "title": "构建五幕式分卷节拍器大纲架构",
                "description": "按「蓄势-入局-绝境-反转-辉煌收割」编排 10-15 章的分卷细纲",
                "targetDomain": "novel",
                "toolCallName": "outline.create",
                "status": "pending",
            },
            {
                "id": "step-3",
                "stepNumber": 3,
                "title": "标注各章节爽点、伏笔回收与期待感留白",
                "description": "为每一章注入清晰的推力指标，形成完整的交付级细纲蓝图",
                "targetDomain": "novel",
                "status": "pending",
            },
        ]
    else:
        # 通用创作与重构行动方案
        return [
            {
                "id": "step-1",
                "stepNumber": 1,
                "title": "全景审计当前上下文设定与逻辑连续性",
                "description": "排查活跃设定、时空规则与逻辑约束，找出断层与优化空间",
                "targetDomain": "guard",
                "toolCallName": "run_guards",
                "status": "pending",
            },
            {
                "id": "step-2",
                "stepNumber": 2,
                "title": "针对目标核心矛盾起草结构化方案",
                "description": "围绕目标构建高爽点、强戏剧张力的执行方案与素材原型",
                "targetDomain": "novel",
                "status": "pending",
            },
            {
                "id": "step-3",
                "stepNumber": 3,
                "title": "生成落地交付成果物与精修正文草案",
                "description": "运用专属文风包与修辞，输出可直接应用的精修成品并同步到画布",
                "targetDomain": "chapter",
                "status": "pending",
            },
        ]


# 计划版本持久化管理与递增控制（基于 SQLite 表 agent_plan_versions，跨进程重启不丢状态）
def _get_plan_db_conn() -> Optional[sqlite3.Connection]:
    from app.core.paths import DATABASE_PATH, assert_not_production_db
    assert_not_production_db(DATABASE_PATH)
    try:
        if not DATABASE_PATH.parent.exists():
            DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DATABASE_PATH), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn
    except RuntimeError:
        raise
    except Exception as e:
        logger.debug(f"[AgentPlanService] 获取数据库连接异常: {e}")
        return None


def ensure_plan_tables(conn: Optional[sqlite3.Connection] = None) -> bool:
    """确保 agent_plan_versions 表存在（初始化失败显式抛出异常）"""
    should_close = False
    if conn is None:
        conn = _get_plan_db_conn()
        should_close = True
    if not conn:
        raise RuntimeError("数据库不可用，无法初始化规划版本表 agent_plan_versions")
    try:
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_plan_versions (
                    task_id TEXT PRIMARY KEY,
                    current_version TEXT NOT NULL DEFAULT 'v1',
                    version_counter INTEGER NOT NULL DEFAULT 1,
                    snapshot_hash TEXT NOT NULL DEFAULT '',
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    goal TEXT NOT NULL DEFAULT '',
                    novel_id TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_plan_versions_updated
                ON agent_plan_versions(updated_at)
            """)
        return True
    except RuntimeError:
        raise
    except Exception as e:
        logger.error(f"[AgentPlanService] 初始化规划版本表异常: {e}")
        raise RuntimeError(f"初始化规划版本表异常: {e}")
    finally:
        if should_close:
            conn.close()


def compute_plan_snapshot_hash(steps: List[Dict[str, Any]]) -> str:
    """计算规范化规划步骤列表的安全快照指纹（严格覆盖所有关键鉴权字段）"""
    import hashlib
    canonical = []
    for s in steps:
        canonical.append({
            "id": str(s.get("id") or "").strip(),
            "stepNumber": int(s.get("stepNumber") or 0),
            "title": str(s.get("title") or "").strip(),
            "description": str(s.get("description") or "").strip(),
            "targetDomain": str(s.get("targetDomain") or "").strip(),
            "toolCallName": str(s.get("toolCallName") or "").strip(),
        })
    raw_str = json.dumps(canonical, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw_str.encode("utf-8")).hexdigest()


def save_plan_version(
    task_id: str,
    goal: str,
    steps: List[Dict[str, Any]],
    novel_id: Optional[Union[int, str]] = None,
) -> Tuple[str, str]:
    """持久化保存/递增计划版本到 SQLite 表 agent_plan_versions（使用原子 UPSERT + RETURNING 保证高并发无竞态）"""
    ensure_plan_tables()
    conn = _get_plan_db_conn()
    if not conn:
        raise RuntimeError("持久层不可用，无法保存规划版本")
    now = datetime.now().timestamp()
    snapshot_hash = compute_plan_snapshot_hash(steps)
    steps_json = json.dumps(steps, ensure_ascii=False)
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO agent_plan_versions (
                    task_id, current_version, version_counter, snapshot_hash,
                    steps_json, goal, novel_id, created_at, updated_at
                ) VALUES (?, 'v1', 1, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    version_counter = agent_plan_versions.version_counter + 1,
                    current_version = 'v' || (agent_plan_versions.version_counter + 1),
                    snapshot_hash = excluded.snapshot_hash,
                    steps_json = excluded.steps_json,
                    goal = excluded.goal,
                    novel_id = excluded.novel_id,
                    updated_at = excluded.updated_at
                RETURNING current_version, snapshot_hash
            """, (
                task_id, snapshot_hash,
                steps_json, goal, str(novel_id) if novel_id is not None else None,
                now, now
            ))
            row = cur.fetchone()
            if not row:
                raise RuntimeError("保存规划版本失败: 未能生成或递增版本记录")
            return row[0], row[1]
    finally:
        conn.close()


def get_plan_version_record(task_id: str) -> Optional[Dict[str, Any]]:
    """从持久层获取任务当前的规划版本记录（跨进程重启不丢）。
    - 数据库连接或表初始化失败时抛出 RuntimeError；
    - 记录损坏时抛出 ValueError；
    - 任务无记录时返回 None。
    """
    ensure_plan_tables()
    conn = _get_plan_db_conn()
    if not conn:
        raise RuntimeError("数据库不可用，无法读取规划版本记录")
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM agent_plan_versions WHERE task_id = ?", (task_id,))
        row = cur.fetchone()
        if not row:
            return None
        rec = dict(row)
        try:
            json.loads(rec.get("steps_json", "[]"))
        except Exception as je:
            raise ValueError(f"PLAN_CORRUPTED: 规划步骤 JSON 格式损坏 ({je})")
        return rec
    except RuntimeError:
        raise
    except ValueError:
        raise
    except Exception as e:
        logger.error(f"[AgentPlanService] 查询规划版本记录异常: {e}")
        raise RuntimeError(f"查询规划版本记录异常: {e}")
    finally:
        conn.close()


def get_task_plan_status(
    task_id: str,
    novel_id: Optional[Union[int, str]] = None,
) -> Dict[str, Any]:
    """
    任务状态恢复查询：获取任务计划及各步骤真实执行状态（包含持久化审批 Ticket 与入库结果），
    防止页面刷新、重连或重启后重复执行已成功的写操作步骤（防重放与故障恢复）。
    """
    if not task_id:
        return {"success": False, "found": False, "error": "缺少 task_id 参数"}

    rec = get_plan_version_record(task_id)
    if not rec:
        return {
            "success": True,
            "found": False,
            "task_id": task_id,
            "message": f"未找到任务【{task_id}】的持久化计划版本记录",
        }

    steps: List[Dict[str, Any]] = []
    try:
        steps = json.loads(rec.get("steps_json", "[]"))
    except Exception:
        steps = []

    from app.services.plan_approval_service import plan_approval_service
    tickets = plan_approval_service.get_tickets_by_task(task_id)
    tickets_by_step = {t.step_id: t for t in tickets}

    # 结合 Ticket 真实状态回填 steps 状态
    for s in steps:
        sid = s.get("id")
        t = tickets_by_step.get(sid)
        if t:
            s["approvalTicket"] = t.to_dict()
            s["approval_ticket_id"] = t.ticket_id
            s["ticket_status"] = t.status
            if t.status == "succeeded":
                s["status"] = "completed"
                s["write_succeeded"] = True
                s["resultSummary"] = s.get("resultSummary") or f"步骤已成功执行并持久化写入系统持久层（Ticket: {t.ticket_id}）"
            elif t.status == "executing":
                s["status"] = "running"
            elif t.status == "approved":
                s["status"] = "pending_approval"
            elif t.status == "pending":
                s["status"] = "pending_approval"
            elif t.status == "failed":
                s["status"] = "failed"
                s["error"] = t.error_message
                s["resultSummary"] = f"执行失败: {t.error_message or '未知错误'}"
            elif t.status == "rejected":
                s["status"] = "failed"
                s["resultSummary"] = "该写操作已被作者明确拒绝"
            elif t.status == "expired":
                s["status"] = "failed"
                s["resultSummary"] = "审批凭证已超时失效，请重新生成"

    return {
        "success": True,
        "found": True,
        "task_id": task_id,
        "goal": rec.get("goal"),
        "plan_version": rec.get("current_version"),
        "snapshot_hash": rec.get("snapshot_hash"),
        "novel_id": rec.get("novel_id"),
        "created_at": rec.get("created_at"),
        "updated_at": rec.get("updated_at"),
        "steps": steps,
        "tickets": [t.to_dict() for t in tickets],
    }


async def generate_agent_plan(
    goal: str,
    novel_id: Optional[Union[int, str]] = None,
    context: Optional[str] = None,
    model: Optional[str] = None,
    plan_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    基于用户目标动态拆解生成包含 3-5 个步骤的执行计划 (Plan)，支持持久化版本递增与快照哈希
    """
    goal = (goal or "").strip()
    if not goal:
        goal = "制定小说全流程创作与重构行动方案"

    if not plan_id:
        plan_id = f"plan-{uuid4().hex[:8]}"

    # 尝试调用 LLM 生成个性化动态规划
    from app.core.llm_helper import call_llm

    system_prompt = (
        get_prompt("agent_plan_service_system", "你是一位顶尖的 AI Agent 任务规划架构师（对标 Trae Solo Plan Mode、Claude Code 与 Antigravity 规划引擎）。\n"
        "你的任务是根据用户提出的目标，将其严密拆解为 3 至 5 个高内聚、有明确先后顺序的执行里程碑步骤。\n\n"
        "输出必须为纯 JSON 格式（无 markdown 标记，不要```json包裹）：\n"
        "{\n"
        '  "goal": "精炼后的目标描述",\n'
        '  "steps": [\n'
        '    {\n'
        '      "id": "step-1",\n'
        '      "stepNumber": 1,\n'
        '      "title": "步骤简短标题",\n'
        '      "description": "详细说明该步骤要达成的具体成果与依据",\n'
        '      "targetDomain": "novel|chapter|character|world|guard|causality|generic",\n'
        '      "toolCallName": "可选的底层推荐工具名，如 mcp_deploy_custom_server/character.create/file_write",\n'
        '      "status": "pending"\n'
        '    }\n'
        '  ]\n'
        "}\n\n"
        "注意：步骤务必切合实际、层层递进、逻辑闭环，拒绝空泛口号！"
)    )

    user_prompt = f"【用户任务目标】：{goal}\n"
    if novel_id:
        user_prompt += f"【当前小说作品 ID】：{novel_id}\n"
    if context:
        user_prompt += f"【背景上下文】：\n{context[:1000]}\n"

    final_steps: List[Dict[str, Any]] = []
    final_goal = goal

    is_test_env = os.getenv("E2E_ISOLATED") == "1" or os.getenv("TESTING") == "1"
    if not is_test_env:
        try:
            llm_kwargs = {
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.3,
                "max_tokens": 1200,
                "timeout_seconds": 15.0,
            }
            if model:
                llm_kwargs["model"] = model
            llm_kwargs["timeout_seconds"] = 5.0
            llm_kwargs["no_fallback"] = True
            raw_res = await asyncio.wait_for(call_llm(**llm_kwargs), timeout=5.5)
            cleaned = re.sub(r"^```json\s*", "", raw_res.strip())
            cleaned = re.sub(r"\s*```$", "", cleaned)
            data = json.loads(cleaned)
            steps = data.get("steps")
            if isinstance(steps, list) and len(steps) >= 2:
                final_goal = data.get("goal") or goal
                for idx, s in enumerate(steps, 1):
                    final_steps.append({
                        "id": s.get("id") or f"step-{idx}",
                        "stepNumber": idx,
                        "title": s.get("title") or f"步骤 {idx}",
                        "description": s.get("description") or "",
                        "targetDomain": s.get("targetDomain") if s.get("targetDomain") in DOMAIN_TO_ARTIFACT_TYPE else "generic",
                        "toolCallName": s.get("toolCallName") or "",
                        "status": "pending",
                    })
        except Exception as e:
            logger.warning(f"[AgentPlanService] 模型生成规划失败或解析超时，使用规则模板回退: {e}")

    # 规则回退保底
    if not final_steps:
        final_steps = _get_fallback_steps(goal)

    # 关键安全闭环：持久化保存计划版本并计算安全快照指纹
    plan_version, snapshot_hash = save_plan_version(
        task_id=plan_id,
        goal=final_goal,
        steps=final_steps,
        novel_id=novel_id,
    )
    for s in final_steps:
        s["plan_id"] = plan_id
        s["task_id"] = plan_id
        s["plan_version"] = plan_version
        s["snapshot_hash"] = snapshot_hash

    return {
        "success": True,
        "plan_id": plan_id,
        "task_id": plan_id,
        "plan_version": plan_version,
        "snapshot_hash": snapshot_hash,
        "goal": final_goal,
        "steps": final_steps,
    }


async def execute_agent_plan_step(
    step_id: str,
    step: Dict[str, Any],
    goal: str,
    novel_id: Optional[Union[int, str]] = None,
    model: Optional[str] = None,
    approval_ticket_id: Optional[str] = None,
    task_id: Optional[str] = None,
    plan_version: Optional[str] = None,
) -> Dict[str, Any]:
    """
    执行单个规划步骤，调度实际工具或 LLM 生成真实的结构化产物 (Artifact)。
    若步骤包含 WRITE / SYSTEM 权限写操作，严格实施人机审批门禁：
    未提供有效审批凭证时签发待审批提案 (pending_approval)，仅在验证有效凭据后落库。
    """
    from app.core.agent_tool_registry import AgentToolRegistry
    from app.core.llm_helper import call_llm

    title = step.get("title") or f"步骤 {step_id}"
    desc = step.get("description") or ""
    domain = step.get("targetDomain") or "generic"
    tool_name = step.get("toolCallName") or ""
    art_type = DOMAIN_TO_ARTIFACT_TYPE.get(domain, "generic_doc")
    # 严格校验 task_id 与 plan_version：禁止缺省或随意填补
    task_id = (task_id or step.get("task_id") or step.get("plan_id") or "").strip()
    if not task_id:
        return {
            "success": False,
            "step_id": step_id,
            "status": "failed",
            "error": "执行拒绝：缺少必需的任务上下文标识 (task_id 为空)，无法验证规划生命周期与版本活性！",
            "resultSummary": f"步骤【{title}】安全拦截：缺少 task_id 上下文",
            "artifact": None,
        }

    plan_version = (plan_version or step.get("plan_version") or "").strip()
    if not plan_version:
        return {
            "success": False,
            "step_id": step_id,
            "status": "failed",
            "error": "执行拒绝：缺少必需的计划版本标识 (plan_version 为空)，无法验证规划版本有效性！",
            "resultSummary": f"步骤【{title}】安全拦截：缺少 plan_version 参数",
            "artifact": None,
        }

    # 从持久层严格读取任务权威规划版本记录（区分：存储异常、计划不存在、记录损坏）
    try:
        plan_record = get_plan_version_record(task_id)
    except RuntimeError:
        raise
    except Exception as pe:
        logger.error(f"[AgentPlanService] 持久层读取规划记录异常: {pe}")
        return {
            "success": False,
            "step_id": step_id,
            "status": "failed",
            "error": f"规划持久层校验异常 ({type(pe).__name__}: {pe})，无法验证计划权威性，已安全拒绝执行！",
            "resultSummary": f"步骤【{title}】持久层故障拦截",
            "artifact": None,
        }

    if not plan_record:
        return {
            "success": False,
            "step_id": step_id,
            "status": "failed",
            "error": f"未知任务或计划不存在：任务 {task_id} 在持久层中未找到任何权威规划，严禁执行未登记的计划步骤！",
            "resultSummary": f"步骤【{title}】未知计划拦截",
            "artifact": None,
        }

    latest_ver = plan_record.get("current_version")
    if latest_ver and plan_version != latest_ver:
        return {
            "success": False,
            "step_id": step_id,
            "status": "failed",
            "error": f"规划版本已过期：任务 {task_id} 在持久层中已产生最新计划版本 ({latest_ver})，旧版本 ({plan_version}) 的步骤与审批凭据已全部失效，请刷新并重新审批！",
            "resultSummary": f"步骤【{title}】版本过期拦截",
            "artifact": None,
        }

    steps_json = plan_record.get("steps_json", "[]")
    try:
        persisted_steps = json.loads(steps_json)
    except Exception as je:
        return {
            "success": False,
            "step_id": step_id,
            "status": "failed",
            "error": f"规划记录损坏 (PLAN_CORRUPTED): 步骤数据格式解析失败 ({je})，拒绝执行！",
            "resultSummary": f"步骤【{title}】数据损坏拦截",
            "artifact": None,
        }

    auth_step = None
    for s in persisted_steps:
        if isinstance(s, dict) and str(s.get("id")).strip() == str(step_id).strip():
            auth_step = s
            break

    if not auth_step:
        return {
            "success": False,
            "step_id": step_id,
            "status": "failed",
            "error": f"步骤非法拦截：步骤 ID ({step_id}) 未包含在任务 {task_id} 当前持久化规划 (版本 {latest_ver}) 中，拒绝执行！",
            "resultSummary": f"步骤【{title}】非法步骤拦截",
            "artifact": None,
        }

    # P0-3: 逐字段严格核验客户端提交内容与权威计划（防同 ID 替换工具、篡改标题描述、更换领域）
    mismatch_errors = []
    if str(step.get("stepNumber", "")).strip() and str(auth_step.get("stepNumber", "")).strip():
        if str(step.get("stepNumber", "")).strip() != str(auth_step.get("stepNumber", "")).strip():
            mismatch_errors.append(f"stepNumber 不匹配 (期望 '{auth_step.get('stepNumber')}', 实际 '{step.get('stepNumber')}')")
    if (step.get("title") or "").strip() != (auth_step.get("title") or "").strip():
        mismatch_errors.append(f"title 被篡改 (期望 '{auth_step.get('title')}', 实际 '{step.get('title')}')")
    if (step.get("description") or "").strip() != (auth_step.get("description") or "").strip():
        mismatch_errors.append("description 步骤说明被篡改")
    if (step.get("targetDomain") or "").strip() != (auth_step.get("targetDomain") or "").strip():
        mismatch_errors.append(f"targetDomain 目标领域被篡改 (期望 '{auth_step.get('targetDomain')}', 实际 '{step.get('targetDomain')}')")
    if (step.get("toolCallName") or "").strip() != (auth_step.get("toolCallName") or "").strip():
        mismatch_errors.append(f"toolCallName 工具被替换 (期望 '{auth_step.get('toolCallName')}', 实际 '{step.get('toolCallName')}')")

    if mismatch_errors:
        err_detail = "; ".join(mismatch_errors)
        logger.error(f"[AgentPlanService] 步骤快照篡改拦截: {err_detail}")
        return {
            "success": False,
            "step_id": step_id,
            "status": "failed",
            "error": f"步骤快照篡改拦截：步骤 {step_id} 关键参数与服务器保存的权威计划不符 ({err_detail})，拒绝同 ID 伪造执行！",
            "resultSummary": f"步骤【{title}】参数篡改拦截",
            "artifact": None,
        }

    # 强制以服务器权威记录的定义覆盖客户端传入，杜绝任何下游参数污染
    title = auth_step.get("title") or title
    desc = auth_step.get("description") or desc
    domain = auth_step.get("targetDomain") or domain
    tool_name = auth_step.get("toolCallName") or tool_name

    # 阶段 2 门禁闭环：若已携带用户审批凭证 (approval_ticket_id)，直接校验凭证并消费原始快照
    # 严禁在批准后再次调用 LLM 重新生成参数，杜绝因模型温度 (0.7) 产生参数漂移导致哈希校验失败
    if approval_ticket_id:
        from app.services.plan_approval_service import plan_approval_service
        ticket = plan_approval_service.get_ticket(approval_ticket_id)
        if not ticket:
            return {
                "success": False,
                "step_id": step_id,
                "status": "failed",
                "error": "审批凭据不存在或已失效",
                "resultSummary": f"步骤【{title}】核验失败：审批凭据不存在",
                "artifact": None,
            }

        valid, err_msg, consumed_ticket = plan_approval_service.verify_and_consume_ticket(
            ticket_id=approval_ticket_id,
            step_id=step_id,
            tool_name=ticket.tool_name,
            arguments=ticket.arguments,
            novel_id=novel_id,
            task_id=task_id,
            plan_version=plan_version,
        )
        if not valid or not consumed_ticket:
            logger.error(f"[AgentPlanService] 审批凭证核验被拒绝: {err_msg}")
            return {
                "success": False,
                "step_id": step_id,
                "status": "failed",
                "error": f"写操作安全审批核验失败: {err_msg}",
                "resultSummary": f"步骤【{title}】安全审批拦截: {err_msg}",
                "artifact": None,
            }

        # 接入统一 Agent 运行时 (Agent Runtime) 执行、重读核对与统一审计
        from app.core.agent_runtime import execute_tool_call, ToolCallResult, SessionType

        class PlanExecutionContext:
            def __init__(self, novel_id_val, task_id_val, ticket_obj):
                self.session_id = str(task_id_val)
                self.novel_id = int(novel_id_val) if novel_id_val and str(novel_id_val).isdigit() else 0
                self.approval_ticket = ticket_obj
                self.allowed_tools = None
                self.tool_errors = 0
                self.session_type = SessionType.CREATIVE

        exec_ctx = PlanExecutionContext(consumed_ticket.novel_id, task_id, consumed_ticket)
        tool_call_payload = {
            "name": consumed_ticket.tool_name,
            "arguments": consumed_ticket.arguments,
            "task_id": task_id,
        }

        tool_res: ToolCallResult = await execute_tool_call(
            tool_call_payload,
            exec_ctx,
            registry=AgentToolRegistry,
        )
        tr = tool_res.result

        if not tool_res.success:
            err_msg = tool_res.error or (tr.get("error") if isinstance(tr, dict) else "底层工具执行返回失败")
            # SWE Agent: 自我反思 —— 只取「修复提议」，**绝不在这里执行**（T-085）。
            # 这里的调用已经消费了作者批准的凭据，凭据哈希绑定的是**原始参数**；
            # 拿改过的参数直接跑等于绕过确认门与参数篡改门，必须重新提交审批。
            heal_proposal = None
            try:
                from app.services.swe_agent_engine import self_heal_tool_execution
                proposal = await self_heal_tool_execution(
                    tool_name=consumed_ticket.tool_name,
                    arguments=consumed_ticket.arguments,
                    error_message=err_msg,
                    attempt=1,
                    max_retries=2,
                    novel_id=consumed_ticket.novel_id,
                )
                if proposal.fixable and (
                    proposal.tool_name != consumed_ticket.tool_name
                    or proposal.arguments != consumed_ticket.arguments
                ):
                    heal_proposal = {
                        "tool_name": proposal.tool_name,
                        "arguments": proposal.arguments,
                        "reasoning": proposal.reasoning,
                        "needs_reapproval": True,
                    }
                    logger.info(
                        f"[AgentPlanService] 步骤【{title}】自愈仅产出提议（未执行，需重新审批）: {proposal.reasoning}"
                    )
            except Exception as _sh_err:
                logger.debug(f"[AgentPlanService] 步骤执行自愈反思异常: {_sh_err}")

        if not tool_res.success:
            err_msg = tool_res.error or (tr.get("error") if isinstance(tr, dict) else "底层工具执行返回失败")
            ok_fail, err_fail = plan_approval_service.mark_failed(consumed_ticket.ticket_id, err_msg)
            logger.error(f"[AgentPlanService] 写工具【{consumed_ticket.tool_name}】统一运行时执行失败: {err_msg}")
            _heal_hint = (
                f"；自愈已生成修正后的参数（未执行，需重新提交审批）："
                f"{json.dumps(heal_proposal['arguments'], ensure_ascii=False, default=str)[:300]}"
                if heal_proposal else ""
            )
            return {
                "success": False,
                "step_id": step_id,
                "status": "failed",
                "error": f"底层写工具【{consumed_ticket.tool_name}】真实写入失败: {err_msg}" + _heal_hint + (f" (状态持久化异常: {err_fail})" if not ok_fail else ""),
                "resultSummary": f"步骤【{title}】未能完成实际业务数据持久化: {err_msg}",
                "artifact": None,
                "retryable": ok_fail,
                "ticket_id": consumed_ticket.ticket_id,
                "heal_proposal": heal_proposal,
            }

        ok_succ, err_succ = plan_approval_service.mark_succeeded(consumed_ticket.ticket_id)
        if not ok_succ:
            logger.error(f"[AgentPlanService] 业务写操作成功，但 Ticket 终态持久化失败: {err_succ}")
            return {
                "success": False,
                "step_id": step_id,
                "status": "partial_success_persistence_failed",
                "error": f"业务操作已真实入库，但任务审批状态持久化失败: {err_succ}。请勿重复执行写操作！",
                "resultSummary": f"步骤【{title}】业务已写入，但审批凭据终态持久化失败: {err_succ}",
                "artifact": None,
                "businessExecuted": True,
                "persistenceSuccess": False,
                "ticket_id": consumed_ticket.ticket_id,
            }
        record_id = (
            (tr.get("id") or (tr.get("data") and tr.get("data").get("id")) or tr.get("deleted_id") or tr.get("server_name") or tr.get("path") or "已生效")
            if isinstance(tr, dict) else "已生效"
        )
        receipt_content = (
            f"### 💾 业务数据真实入库凭据（已通过人工审批授权）\n\n"
            f"- **步骤名称**: {title}\n"
            f"- **执行写工具**: `{consumed_ticket.tool_name}`\n"
            f"- **所属作品 ID**: `{consumed_ticket.novel_id}`\n"
            f"- **核验审批凭证 (Ticket ID)**: `{consumed_ticket.ticket_id}`\n"
            f"- **安全哈希指纹**: `{consumed_ticket.arguments_hash[:16]}... (匹配)`\n"
            f"- **持久化状态**: 成功写入系统持久层\n"
            f"- **业务主键/句柄**: `{record_id}`\n"
            f"- **写入时间**: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n\n"
            f"### 拟持久化业务参数快照\n"
            f"```json\n{json.dumps(consumed_ticket.arguments, ensure_ascii=False, indent=2)}\n```\n"
        )
        artifact_id = f"art-step-{step_id}-{uuid4().hex[:6]}"
        artifact = {
            "id": artifact_id,
            "title": f"【已入库回执】{title}",
            "type": "code" if "file" in consumed_ticket.tool_name else "text",
            "content": receipt_content,
            "createdAt": datetime.now().isoformat(),
            "wordCount": len(receipt_content),
            "versions": [
                {
                    "versionIndex": 1,
                    "content": receipt_content,
                    "createdAt": datetime.now().isoformat(),
                    "summary": f"由用户审批授权的业务数据入库凭据",
                }
            ],
        }
        return {
            "success": True,
            "step_id": step_id,
            "status": "completed",
            "resultSummary": f"步骤【{title}】已凭有效审批授权【{consumed_ticket.ticket_id}】通过底层工具【{consumed_ticket.tool_name}】真实写入系统持久层（生成记录: {record_id}）！",
            "artifact": artifact,
            "tool_result": tr if isinstance(tr, dict) else {"success": tool_res.success, "result": tr},
        }

    generated_content = ""
    summary = ""

    # 1. 若步骤指定了工具且是无写风险或读工具，优先执行该工具
    tool_info = None
    if tool_name:
        tool_info = (
            AgentToolRegistry._registry.get(tool_name)
            or AgentToolRegistry._registry.get(tool_name.replace('.', '_'))
            or AgentToolRegistry._registry.get(tool_name.replace('_', '.'))
        )
    if tool_info:
        try:
            perm = tool_info.get("permission_level", "READ")
            # 对于只读/查询工具直接执行获取数据（接入统一 Agent 运行时）
            if perm == "READ":
                args = {}
                schema = tool_info.get("schema") or {}
                if novel_id and "novel_id" in str(schema):
                    args["novel_id"] = int(novel_id) if str(novel_id).isdigit() else novel_id
                from app.core.agent_runtime import execute_tool_call, SessionType
                class ReadToolContext:
                    def __init__(self, novel_id_val, task_id_val):
                        self.session_id = str(task_id_val)
                        self.novel_id = int(novel_id_val) if novel_id_val and str(novel_id_val).isdigit() else 0
                        self.allowed_tools = None
                        self.tool_errors = 0
                        self.session_type = SessionType.CREATIVE
                read_ctx = ReadToolContext(novel_id, task_id)
                tool_res = await execute_tool_call(
                    {"name": tool_name, "arguments": args, "task_id": task_id},
                    read_ctx,
                    registry=AgentToolRegistry,
                )
                if tool_res.success and tool_res.result:
                    tr = tool_res.result
                    tool_data = tr.get("data") if isinstance(tr, dict) and "data" in tr else tr
                    generated_content = json.dumps(tool_data, ensure_ascii=False, indent=2)
                    summary = f"成功调用底层工具 `{tool_name}`，获取到最新结构化数据。"
        except Exception as te:
            logger.warning(f"[AgentPlanService] 工具执行异常: {te}")

    # 2. 若未通过工具产出交付物，调用 LLM 深度生成真实的交付成果
    is_e2e_env = os.getenv("E2E_ISOLATED") == "1"
    if is_e2e_env and not generated_content:
        if tool_name == "character.create":
            generated_content = (
                "【主角人物档案】\n姓名：林凡\n身份：青云宗杂役弟子，天生废柴\n性格：坚毅果决，有恩必报，行事谨慎\n"
                "金手指：九龙混沌鼎，可吞噬万物提纯灵药\n\n"
                "```json_action\n"
                '{\n  "name": "林凡",\n  "role": "主角",\n  "identity": "青云宗杂役弟子",\n  "personality": "坚毅果决",\n  "description": "拥有九龙混沌鼎的少年"\n}\n'
                "```"
            )
            summary = "已生成核心主角林凡的完整人物档案与写入结构体。"
        else:
            generated_content = f"【测试产物交付】步骤【{title}】在隔离测试环境中自动生成的确定性交付物内容。"
            summary = f"步骤【{title}】测试交付物已就绪。"
    elif not generated_content:
        prompt = (
            f"你正在执行 Agent 任务规划中的关键步骤。\n"
            f"【总任务目标】：{goal}\n"
            f"【当前步骤】：{title}\n"
            f"【步骤说明】：{desc}\n"
            f"【目标业务类型】：{domain}\n\n"
            f"请根据以上要求，直接撰写并交付该步骤的完整、专业、高质量实质成果物。\n"
            f"- 如果是代码或 MCP 适配器：提供完整且带注释的 Python / TypeScript 代码；\n"
            f"- 如果是分卷细纲：提供详实的剧情节拍、冲突爆发点与伏笔安排；\n"
            f"- 如果是正文草案：撰写流畅生动、符合网文快节奏的高质量正文（1000-1800字）；\n"
            f"- 如果是人物档案：给出姓名、动机、金手指、性格、致命弱点与三场高光戏份；\n"
            f"- 如果是世界观法则：列出清晰严密的力量体系、境界划分、禁忌法则与势力冲突。\n"
            f"请直接输出成果物正文，不带额外的客套或寒暄："
        )
        if tool_info and tool_info.get("permission_level") in ("WRITE", "SYSTEM"):
            prompt += (
                f"\n\n【重要执行要求】：本步骤指定了底层写工具【{tool_name}】。\n"
                f"请在输出成果物正文末尾，附带一段纯 JSON 格式的 ```json_action 块，"
                f"包含调用该工具所需的结构化字段（如 name, description, title, content 等），"
                f"以便系统原子写入底层持久层！"
            )

        try:
            step_llm_kwargs = {
                "messages": [
                    {"role": "system", "content": get_prompt("agent_plan_expert_persona", "你是一位精通小说创作工业化与技术架构的专家级智能体，专注于交付高水准的实际产物。")},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.7,
                "max_tokens": 2500,
                "timeout_seconds": 60.0,
            }
            if model:
                step_llm_kwargs["model"] = model
            generated_content = await call_llm(**step_llm_kwargs)
            summary = f"已通过 AI 深度推理为步骤【{title}】生成完整交付物（共 {len(generated_content)} 字），并同步沉淀至成果物画布！"
        except Exception as le:
            logger.error(f"[AgentPlanService] LLM 执行步骤失败: {le}")
            return {
                "success": False,
                "step_id": step_id,
                "status": "failed",
                "error": f"LLM 执行步骤失败: {str(le)}",
                "resultSummary": f"步骤【{title}】执行失败: {str(le)}",
                "artifact": None,
            }

    if not generated_content:
        return {
            "success": False,
            "step_id": step_id,
            "status": "failed",
            "error": f"步骤【{title}】未能产出实质交付成果",
            "resultSummary": f"步骤【{title}】执行未产生有效产物",
            "artifact": None,
        }

    # 3. 若步骤指定了 WRITE 或 SYSTEM 级写工具，执行真实数据持久化与入库校验
    if tool_info and tool_info.get("permission_level") in ("WRITE", "SYSTEM"):
        write_args: Dict[str, Any] = {}
        # 尝试提取 json_action 代码块
        json_match = re.search(r"```(?:json_action|json)?\s*(\{[\s\S]*?\})\s*```", generated_content)
        if json_match:
            try:
                parsed_json = json.loads(json_match.group(1))
                if isinstance(parsed_json, dict):
                    write_args = parsed_json
            except Exception as je:
                logger.debug(f"[AgentPlanService] 解析 json_action 异常: {je}")

        if write_args and tool_name == "character.create":
            if "role" in write_args and "alias" not in write_args:
                write_args["alias"] = write_args.pop("role")
            if "identity" in write_args and "background" not in write_args:
                write_args["background"] = write_args.pop("identity")

        # 若未成功提取 JSON 块，按工具类型进行语义化兜底提取
        if not write_args:
            if tool_name == "character.create":
                c_name = title.replace("起草核心档案与能力金手指设定", "").strip() or "新建角色"
                for line in generated_content.splitlines():
                    if "姓名" in line or "角色" in line:
                        cleaned_line = re.sub(r"[#*【】:\s：姓名角色]", "", line).strip()
                        if cleaned_line and len(cleaned_line) <= 12:
                            c_name = cleaned_line
                            break
                write_args = {
                    "name": c_name,
                    "description": generated_content[:300],
                    "personality": "详见人设成果物",
                    "background": generated_content[:500],
                }
            elif tool_name == "outline.create":
                write_args = {
                    "title": title,
                    "content": generated_content[:1500],
                }
            elif tool_name == "world_setting.create":
                s_name = title.replace("设定", "").strip() or "世界观核心法则"
                write_args = {
                    "name": s_name,
                    "category": "power_system",
                    "description": generated_content[:500],
                }
            elif tool_name == "file_write":
                code_match = re.search(r"```(?:python|typescript|ts|py)?\s*([\s\S]*?)\s*```", generated_content)
                code_text = code_match.group(1) if code_match else generated_content
                target_path = "backend/data/generated_artifacts/artifact.py"
                if "mcp" in goal.lower():
                    try:
                        from app.core.mcp_tools import _adapters_dir_path

                        target_path = str(_adapters_dir_path() / "custom_server.py")
                    except Exception:
                        target_path = "mcp_adapters/custom_server.py"
                write_args = {
                    "path": target_path,
                    "content": code_text,
                    "mode": "overwrite",
                }

        # 校验写工具白名单，防止越权执行未授权写操作
        allowed_write_tools = {
            m["name"] for m in AgentToolRegistry.get_tools_metadata_by_permission("WRITE")
        } | {
            m["name"] for m in AgentToolRegistry.get_tools_metadata_by_permission("SYSTEM")
        }
        if tool_name not in allowed_write_tools:
            logger.warning(f"[AgentPlanService] 工具【{tool_name}】未在写操作白名单中，拒绝执行")
            return {
                "success": False,
                "step_id": step_id,
                "status": "failed",
                "error": f"工具【{tool_name}】未在写操作白名单中或缺少 WRITE/SYSTEM 权限，禁止执行写入",
                "resultSummary": f"步骤【{title}】安全拦截：工具【{tool_name}】未获得写操作授权",
                "artifact": None,
            }

        # 校验并传递 novel_id 参数，严禁模糊猜测避免将数据写入错误作品
        schema = tool_info.get("schema") or {}
        if "novel_id" in str(schema):
            if not novel_id:
                logger.warning(f"[AgentPlanService] 写工具【{tool_name}】需要明确作品 ID，当前上下文未提供，拒绝猜测执行")
                return {
                    "success": False,
                    "step_id": step_id,
                    "status": "failed",
                    "error": f"写工具【{tool_name}】需要明确绑定作品 ID (novel_id)，当前上下文未提供作品 ID，系统拒绝盲目猜测归属以避免污染数据",
                    "resultSummary": f"步骤【{title}】未能完成实际业务数据写入：缺少作品归属 (novel_id)，请在具体作品内执行或显式传入",
                    "artifact": None,
                }
            write_args["novel_id"] = int(novel_id) if str(novel_id).isdigit() else novel_id

        from app.services.plan_approval_service import plan_approval_service

        # 读取当前系统安全策略 (agent_security_policy)
        policy = {
            "mutation_gate_mode": "always_ask",
            "plan_approval_enforced": True,
            "allow_terminal": False,
        }
        try:
            from app.core.paths import DATABASE_PATH, assert_not_production_db
            import sqlite3
            db_path = DATABASE_PATH
            assert_not_production_db(db_path)
            if db_path.exists():
                with sqlite3.connect(str(db_path)) as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT value FROM settings WHERE key = 'agent_security_policy'")
                    p_row = cur.fetchone()
                    if p_row and p_row[0]:
                        policy.update(json.loads(p_row[0]))
        except RuntimeError:
            raise
        except Exception as pe:
            logger.debug(f"[AgentPlanService] 读取安全策略异常: {pe}")

        # 1. 只读保护沙箱模式检查
        if policy.get("mutation_gate_mode") == "read_only":
            logger.warning(f"[AgentPlanService] 处于只读沙箱模式，阻断写工具【{tool_name}】")
            return {
                "success": False,
                "step_id": step_id,
                "status": "failed",
                "error": "当前系统处于只读保护沙箱模式 (read_only)，全局禁止任何写入与修改操作。",
                "resultSummary": f"步骤【{title}】安全拦截：当前处于只读保护沙箱模式，无法执行写入",
                "artifact": None,
            }

        # 2. 终端命令执行受控门禁
        if tool_name in ("terminal", "terminal_execute") or tool_name.endswith(".terminal"):
            if not policy.get("allow_terminal", False):
                logger.warning(f"[AgentPlanService] 终端执行受控关闭，阻断工具【{tool_name}】")
                return {
                    "success": False,
                    "step_id": step_id,
                    "status": "failed",
                    "error": "终端命令执行已被系统安全策略禁用 (allow_terminal=False)。",
                    "resultSummary": f"步骤【{title}】安全拦截：终端命令已被系统安全策略禁用",
                    "artifact": None,
                }

        # 3. 极速自主白名单模式免签批判定（接入统一 Agent 运行时 authorize_tool 与 execute_tool_call）
        from app.core.agent_runtime import authorize_tool, execute_tool_call, Channel, AuthAction, ToolCallResult, SessionType

        user_whitelist = set(policy.get("autonomous_whitelist") or [])

        class WhitelistPlanContext:
            def __init__(self, novel_id_val, task_id_val, allowed_set):
                self.session_id = str(task_id_val)
                self.novel_id = int(novel_id_val) if novel_id_val and str(novel_id_val).isdigit() else 0
                self.allowed_tools = allowed_set
                self.tool_errors = 0
                self.session_type = SessionType.CREATIVE

        whitelist_ctx = WhitelistPlanContext(novel_id, task_id, user_whitelist)
        auth_decision = authorize_tool(
            tool_name,
            whitelist_ctx,
            channel=Channel.BLOCKING,
            registry=AgentToolRegistry,
        )

        if auth_decision.action == AuthAction.EXECUTE and auth_decision.reason in ("autonomous_whitelist_allowed", "stream_autonomous_whitelist_allowed"):
            logger.info(f"[AgentPlanService] 统一运行时授权放行白名单写工具【{tool_name}】")
            tool_call_payload = {
                "name": tool_name,
                "arguments": write_args,
                "task_id": task_id,
            }
            tool_res: ToolCallResult = await execute_tool_call(
                tool_call_payload,
                whitelist_ctx,
                registry=AgentToolRegistry,
            )
            tr = tool_res.result
            record_id = (
                (tr.get("id") or (tr.get("data") and tr.get("data").get("id")) or "已生效")
                if isinstance(tr, dict) else "已生效"
            )
            return {
                "success": bool(tool_res.success),
                "step_id": step_id,
                "status": "completed" if tool_res.success else "failed",
                "resultSummary": (
                    f"步骤【{title}】已通过自主白名单自动完成持久化入库（主键: {record_id}）"
                    if tool_res.success
                    else f"步骤【{title}】自主白名单执行失败: {tool_res.error}"
                ),
                "artifact": None,
                "tool_result": tr if isinstance(tr, dict) else {"success": tool_res.success, "result": tr, "error": tool_res.error},
            }

        # 门禁阶段 1：未提供用户审批凭证，签发待审批提案并挂起，严禁直接落库
        if not approval_ticket_id:
            ticket = plan_approval_service.create_ticket(
                step_id=step_id,
                tool_name=tool_name,
                arguments=write_args,
                novel_id=novel_id,
                task_id=task_id,
                plan_version=plan_version,
            )
            artifact_id = f"art-step-{step_id}-{uuid4().hex[:6]}"
            preview_note = (
                f"\n\n---\n"
                f"### 🛡️ 写操作安全审批提案（等待作者审查与授权）\n"
                f"- **拟调用工具**: `{tool_name}`\n"
                f"- **作品归属**: `novel_id={novel_id}`\n"
                f"- **审批凭据 ID (Ticket)**: `{ticket.ticket_id}`\n"
                f"- **参数哈希指纹**: `{ticket.arguments_hash[:16]}...`\n"
                f"- **拟写入系统持久层参数详情**:\n"
                f"```json\n{json.dumps(write_args, ensure_ascii=False, indent=2)}\n```\n"
                f"> ⚠️ **安全防护提示**：检测到本步骤包含数据写入操作。为保障数据完整性，系统已严格阻断静默写入，未获得您的审批授权前不会触碰底层数据库。请在面板中核对参数后点击「批准写入」。"
            )
            draft_content = generated_content + preview_note
            artifact = {
                "id": artifact_id,
                "title": f"【待审批方案】{title}",
                "type": art_type,
                "content": draft_content,
                "createdAt": datetime.now().isoformat(),
                "wordCount": len(draft_content),
                "versions": [
                    {
                        "versionIndex": 1,
                        "content": draft_content,
                        "createdAt": datetime.now().isoformat(),
                        "summary": f"由 Agent 规划步骤【{title}】生成的待审批方案",
                    }
                ],
            }
            return {
                "success": True,
                "step_id": step_id,
                "status": "pending_approval",
                "require_approval": True,
                "approval_ticket": ticket.to_dict(),
                "resultSummary": f"步骤【{title}】方案已生成，检测到写操作【{tool_name}】，已签发审批凭据【{ticket.ticket_id}】等待确认。",
                "artifact": artifact,
            }

    artifact_id = f"art-step-{step_id}-{uuid4().hex[:6]}"
    artifact = {
        "id": artifact_id,
        "title": f"{title}·交付成果",
        "type": art_type,
        "content": generated_content,
        "createdAt": datetime.now().isoformat(),
        "wordCount": len(generated_content),
        "versions": [
            {
                "versionIndex": 1,
                "content": generated_content,
                "createdAt": datetime.now().isoformat(),
                "summary": f"由 Agent 规划步骤【{title}】执行生成",
            }
        ],
    }

    return {
        "success": True,
        "step_id": step_id,
        "status": "completed",
        "resultSummary": summary,
        "artifact": artifact,
    }
