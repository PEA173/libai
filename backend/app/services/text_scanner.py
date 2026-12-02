"""
Silverfish 系统 - 核心后台静默扫描引擎 (Text Scanner)

当章节内容发生变化时，由 BackgroundTasks 异步调用。
负责从章节文本中提取：
  - 人物登场与互动（含认知状态、压力状态更新）
  - 地点与区域变化
  - 道具物品获取与转移（含持有者、状态更新）
  - 联动关系（creative_linkages）

所有写入严格绑定 novel_id，异常时记录日志但不抛异常，
确保后台任务不会影响主流程。
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional

from app.core.json_repair import regex_fix_json, safe_parse_json
from app.core.llm_helper import call_llm
from app.services.character_name_validator import is_valid_character_name
from app.core.prompt_registry import get_prompt

logger = logging.getLogger("uvicorn")

# ---------- Prompt 构建 ----------

_SCAN_SYSTEM_PROMPT_DEFAULT = (
"""你是一位专业的小说文本分析引擎，擅长从章节正文中提取结构化创作要素。

请严格输出纯 JSON 对象，不要包含任何 markdown 标记、代码块或额外文字。
输出的第一个字符必须是 {，最后一个字符必须是 }。

输出格式:
{
  "characters": [
    {
      "name": "角色名",
      "alias": "别名（如有）",
      "is_new": true,
      "action": "登场/互动/离开/状态变化",
      "cognitive_state": "当前认知状态",
      "stress_state": "当前压力状态",
      "interaction_with": ["互动对象角色名"]
    }
  ],
  "locations": [
    {
      "name": "地点名",
      "is_new": true,
      "category": "城池/洞府/战场/秘境/广场/其他",
      "description": "地点描述",
      "change_type": "首次出现/环境变化/区域转移"
    }
  ],
  "items": [
    {
      "name": "道具名",
      "is_new": true,
      "category": "装备/丹药/功法/材料/其他",
      "rarity": "普通/稀有/史诗/传说",
      "action": "获取/转移/使用/丢失",
      "owner_name": "当前持有者",
      "status": "已获取/使用中/已损坏/已转移"
    }
  ],
  "linkages": [
    {
      "element_type": "character/location/item",
      "element_name": "关联要素名称",
      "associated_event": "关联事件描述",
      "snippet": "原文片段（30字以内）"
    }
  ]
}

硬性要求:
1. 输出必须是纯 JSON，首字符 {，末字符 }
2. 禁止使用 ``` 代码块标记
3. 如果某类别无内容，使用空数组 []
4. 字段之间必须有逗号分隔
5. 所有字符串必须用双引号，不能使用单引号
6. 输出完成后不要添加任何文字说明"""
)

def _build_scan_prompt(
    chapter_content: str,
    existing_characters: List[str],
    existing_locations: List[str],
    existing_items: List[str],
) -> str:
    """构建扫描分析的用户 Prompt。"""
    ctx_lines = []
    if existing_characters:
        ctx_lines.append("### 已有角色名单\n" + "\n".join(f"- {c}" for c in existing_characters))
    if existing_locations:
        ctx_lines.append("### 已有地点名单\n" + "\n".join(f"- {l}" for l in existing_locations))
    if existing_items:
        ctx_lines.append("### 已有道具名单\n" + "\n".join(f"- {i}" for i in existing_items))

    context = "\n\n".join(ctx_lines) if ctx_lines else "（暂无已有要素信息）"

    # 截断过长文本，避免超出 token 限制
    max_len = 12000
    truncated = chapter_content[:max_len]
    if len(chapter_content) > max_len:
        truncated += f"\n\n[文本已截断，原文共 {len(chapter_content)} 字符]"

    return f"""{context}

## 章节正文

{truncated}

请分析以上章节内容，提取人物、地点、道具及联动关系，输出严格 JSON。"""


# ---------- JSON 安全解析（统一管线 v4.1 #32） ----------

def _safe_parse_json(raw_text: str) -> Optional[Dict[str, Any]]:
    """
    安全解析 LLM 返回的 JSON（v4.1 #32 统一六阶段管线）：
      1. thinking 剥离（AI-Reader-V2 _strip_thinking）
      2. markdown 代码块提取
      3. 直接解析 + 数组 unwrap
      4. 截断补全（AI-Reader-V2 truncation repair，先于语法修复）
      5. 正则语法修复（含"非字符串上下文"空白折叠约束）
      6. 花括号提取
    委托 app.core.json_repair.safe_parse_json，保持函数名向后兼容。
    """
    return safe_parse_json(raw_text)


# ---------- Schema 校验 ----------

class SchemaValidator:
    """
    Silverfish 输出 Schema 校验器。
    仅验证必须字段存在且类型正确，不做业务语义约束（如 category 枚举）。
    不修改 Schema，不抛出异常，只做防御性过滤。
    """

    @staticmethod
    def validate(data: dict) -> dict:
        """校验并过滤无效数据。返回过滤后的数据。"""
        result = {}
        for key in ["characters", "locations", "items", "linkages"]:
            items = data.get(key, [])
            if not isinstance(items, list):
                items = []
            valid = [item for item in items if SchemaValidator._validate_item(key, item)]
            if valid:
                result[key] = valid
        return result

    @staticmethod
    def _validate_item(key: str, item: dict) -> bool:
        """单条记录校验。仅验证必须字段存在且类型正确。"""
        if not isinstance(item, dict):
            return False

        if key in ("characters", "locations", "items"):
            # 必须字段: name 非空字符串
            name = item.get("name", "")
            if not isinstance(name, str) or not name.strip():
                return False

        if key == "linkages":
            # 必须字段: element_type + element_name 均非空字符串
            et = item.get("element_type", "")
            en = item.get("element_name", "")
            if not isinstance(et, str) or not et.strip():
                return False
            if not isinstance(en, str) or not en.strip():
                return False

        return True


# ---------- Fallback 兜底提取 ----------

class FallbackExtractor:
    """
    JSON 解析失败时的兜底提取器。
    仅提取 items（道具），因为这是 Phase 1-D 确认的核心缺失。
    characters/locations/linkages 的 fallback 复杂度高，暂不覆盖。
    提取的 items 带 source="fallback" 标记，便于数据库区分。
    """

    # 道具关键词模式（中文网文常见）
    ITEM_PATTERNS = [
        r'(?:法宝|神器|灵器|仙器|道器|圣器|帝器)\s*[：:]*\s*[\u4e00-\u9fff]{1,10}',
        r'(?:飞剑|仙剑|灵剑|神剑|魔剑|古剑)[\u4e00-\u9fff]{0,10}',
        r'(?:储物|空间|须弥|乾坤)\s*(?:戒指|手镯|袋|戒|镯)',
        r'[\u4e00-\u9fff]{1,4}(?:丹|药|丸|液|散)',
        r'[\u4e00-\u9fff]{1,4}(?:诀|法|功|术|经|典|谱)',
        r'[\u4e00-\u9fff]{1,4}(?:玉|佩|珠|符|印|镜|鼎|炉|塔|钟|图|卷)',
        r'(?:玄天|混沌|太极|阴阳|五行|九天|万古|太初|混元)[\u4e00-\u9fff]{1,6}',
    ]

    @staticmethod
    async def extract(chapter_text: str, existing_items: list) -> dict:
        """
        从章节文本中兜底提取道具。

        Args:
            chapter_text: 章节正文内容
            existing_items: 已有道具名列表（用于去重）

        Returns:
            {"items": [...]} 格式，每个 item 带 source="fallback"
        """
        items = []
        seen = set(existing_items)

        for pattern in FallbackExtractor.ITEM_PATTERNS:
            for match in re.finditer(pattern, chapter_text):
                name = match.group().strip()
                if name not in seen and len(name) >= 2:
                    items.append({
                        "name": name,
                        "is_new": True,
                        "category": "其他",
                        "rarity": "普通",
                        "action": "获取",
                        "owner_name": "",
                        "status": "已获取",
                        "source": "fallback",
                    })
                    seen.add(name)

        return {"items": items[:20]}


# ---------- 数据库查询辅助 ----------

async def _query_existing_names(
    db, novel_id: int, table: str, name_col: str = "name"
) -> List[str]:
    """查询指定表中已存在的名称列表。"""
    try:
        cursor = await db.execute(
            f"SELECT {name_col} FROM {table} WHERE novel_id = ?", (novel_id,)
        )
        rows = await cursor.fetchall()
        return [row[0] for row in rows if row[0]]
    except Exception as e:
        logger.warning(f"[Silverfish] 查询 {table} 失败: {e}")
        return []


async def _query_character_id_by_name(db, novel_id: int, name: str) -> Optional[int]:
    """根据角色名查询角色 ID，使用 Canonical Resolver。"""
    try:
        # First try direct match
        cursor = await db.execute(
            "SELECT id FROM characters WHERE novel_id = ? AND name = ?",
            (novel_id, name),
        )
        row = await cursor.fetchone()
        if row:
            return row[0]
        
        # Try canonical resolution via entity_dictionary
        cursor = await db.execute(
            "SELECT canonical_name FROM entity_dictionary WHERE novel_id = ? AND (name = ? OR canonical_name = ?) LIMIT 1",
            (novel_id, name, name),
        )
        canonical_row = await cursor.fetchone()
        if canonical_row and canonical_row[0] != name:
            # Try again with canonical name
            cursor = await db.execute(
                "SELECT id FROM characters WHERE novel_id = ? AND name = ?",
                (novel_id, canonical_row[0]),
            )
            row = await cursor.fetchone()
            if row:
                return row[0]
        
        return None
    except Exception as e:
        logger.warning(f"[Silverfish] 查询角色 ID 失败 [{name}]: {e}")
        return None


async def _query_item_id_by_name(db, novel_id: int, name: str) -> Optional[int]:
    """根据道具名查询道具 ID，使用 Canonical Resolver。"""
    try:
        # First try direct match
        cursor = await db.execute(
            "SELECT id FROM items WHERE novel_id = ? AND name = ?",
            (novel_id, name),
        )
        row = await cursor.fetchone()
        if row:
            return row[0]
        
        # Try canonical resolution via entity_dictionary
        cursor = await db.execute(
            "SELECT canonical_name FROM entity_dictionary WHERE novel_id = ? AND (name = ? OR canonical_name = ?) LIMIT 1",
            (novel_id, name, name),
        )
        canonical_row = await cursor.fetchone()
        if canonical_row and canonical_row[0] != name:
            cursor = await db.execute(
                "SELECT id FROM items WHERE novel_id = ? AND name = ?",
                (novel_id, canonical_row[0]),
            )
            row = await cursor.fetchone()
            if row:
                return row[0]
        
        return None
    except Exception as e:
        logger.warning(f"[Silverfish] 查询道具 ID 失败 [{name}]: {e}")
        return None


# ---------- 数据库写入辅助 ----------

async def _insert_character(
    db, novel_id: int, char_data: Dict[str, Any]
) -> None:
    """插入新角色。"""
    name = char_data.get("name", "未命名角色").strip()
    if not name:
        return
    if not is_valid_character_name(name):
        return
    alias = char_data.get("alias", "")
    cognitive_state = char_data.get("cognitive_state", "")
    stress_state = char_data.get("stress_state", "")

    try:
        await db.execute(
            """INSERT INTO characters
               (novel_id, name, alias, cognitive_state, stress_state, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)""",
            (novel_id, name, alias, cognitive_state, stress_state),
        )
        logger.info(f"[Silverfish] 插入新角色: {name}")
    except Exception as e:
        logger.error(f"[Silverfish] 插入角色失败 [{name}]: {e}")


async def _update_character_state(
    db, novel_id: int, name: str, char_data: Dict[str, Any]
) -> None:
    """更新已有角色的认知状态和压力状态。"""
    char_id = await _query_character_id_by_name(db, novel_id, name)
    if char_id is None:
        return

    cognitive_state = char_data.get("cognitive_state", "")
    stress_state = char_data.get("stress_state", "")

    # 仅当字段非空时才更新，避免覆盖已有值
    updates = []
    values = []
    if cognitive_state:
        updates.append("cognitive_state = ?")
        values.append(cognitive_state)
    if stress_state:
        updates.append("stress_state = ?")
        values.append(stress_state)

    if not updates:
        return

    values.extend([novel_id, name])
    try:
        await db.execute(
            f"""UPDATE characters
                SET {', '.join(updates)}, updated_at = CURRENT_TIMESTAMP
                WHERE novel_id = ? AND name = ?""",
            tuple(values),
        )
        logger.info(f"[Silverfish] 更新角色状态: {name}")
    except Exception as e:
        logger.error(f"[Silverfish] 更新角色状态失败 [{name}]: {e}")


async def _insert_location(
    db, novel_id: int, loc_data: Dict[str, Any]
) -> None:
    """插入新地点到 world_settings。"""
    name = loc_data.get("name", "未命名地点").strip()
    if not name:
        return
    category = loc_data.get("category", "general")
    description = loc_data.get("description", "")

    try:
        await db.execute(
            """INSERT INTO world_settings
               (novel_id, category, name, description, created_at, updated_at)
               VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)""",
            (novel_id, category, name, description),
        )
        logger.info(f"[Silverfish] 插入新地点: {name}")
    except Exception as e:
        logger.error(f"[Silverfish] 插入地点失败 [{name}]: {e}")


async def _insert_item(
    db, novel_id: int, item_data: Dict[str, Any]
) -> None:
    """插入新道具到 items。"""
    name = item_data.get("name", "未知道具").strip()
    if not name:
        return
    category = item_data.get("category", "其他")
    rarity = item_data.get("rarity", "普通")
    status = item_data.get("status", "已获取")
    owner_name = item_data.get("owner_name", "")

    # owner_id 留空（后续可通过 owner_name 关联角色 ID）
    owner_id = ""

    try:
        await db.execute(
            """INSERT INTO items
               (novel_id, name, category, rarity, status, owner_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)""",
            (novel_id, name, category, rarity, status, owner_id),
        )
        logger.info(f"[Silverfish] 插入新道具: {name}")
    except Exception as e:
        logger.error(f"[Silverfish] 插入道具失败 [{name}]: {e}")


async def _update_item_owner_status(
    db, novel_id: int, name: str, item_data: Dict[str, Any]
) -> None:
    """更新已有道具的持有者和状态。"""
    item_id = await _query_item_id_by_name(db, novel_id, name)
    if item_id is None:
        return

    owner_name = item_data.get("owner_name", "")
    status = item_data.get("status", "")

    updates = []
    values = []
    if owner_name:
        updates.append("owner_id = ?")
        values.append(owner_name)
    if status:
        updates.append("status = ?")
        values.append(status)

    if not updates:
        return

    values.extend([novel_id, name])
    try:
        await db.execute(
            f"""UPDATE items
                SET {', '.join(updates)}, updated_at = CURRENT_TIMESTAMP
                WHERE novel_id = ? AND name = ?""",
            tuple(values),
        )
        logger.info(f"[Silverfish] 更新道具状态: {name}")
    except Exception as e:
        logger.error(f"[Silverfish] 更新道具状态失败 [{name}]: {e}")


async def _insert_linkage(
    db, novel_id: int, chapter_id: int, link_data: Dict[str, Any]
) -> None:
    """插入联动关系到 creative_linkages。"""
    element_type = link_data.get("element_type", "").strip()
    element_name = link_data.get("element_name", "").strip()
    if not element_type or not element_name:
        return

    associated_event = link_data.get("associated_event", "")
    snippet = link_data.get("snippet", "")

    try:
        await db.execute(
            """INSERT INTO creative_linkages
               (novel_id, chapter_id, element_type, element_id, associated_event, snippet, created_at)
               VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)""",
            (novel_id, chapter_id, element_type, element_name, associated_event, snippet),
        )
        logger.info(f"[Silverfish] 插入联动关系: {element_type}/{element_name}")
    except Exception as e:
        logger.error(f"[Silverfish] 插入联动关系失败 [{element_type}/{element_name}]: {e}")


# ---------- 主入口 ----------

async def trigger_global_scan_task(
    novel_id: int,
    chapter_id: int,
    chapter_content: str,
    db,
) -> None:
    """
    Silverfish 全局扫描任务入口。

    由 BackgroundTasks 异步调用，当章节内容发生变化时触发。
    全程捕获异常并记录日志，确保不影响主流程。

    Args:
        novel_id: 小说 ID
        chapter_id: 章节 ID
        chapter_content: 章节正文内容
        db: 数据库连接（aiosqlite.Connection），调用方负责事务管理
    """
    logger.info(
        f"[Silverfish] 启动全局扫描: novel_id={novel_id}, chapter_id={chapter_id}, "
        f"content_length={len(chapter_content) if chapter_content else 0}"
    )

    try:
        # ========== 1. 查询已有名单（用于增量比对） ==========
        existing_characters = await _query_existing_names(db, novel_id, "characters")
        existing_locations = await _query_existing_names(db, novel_id, "world_settings")
        existing_items = await _query_existing_names(db, novel_id, "items")

        logger.info(
            f"[Silverfish] 已有要素: 角色 {len(existing_characters)} 个, "
            f"地点 {len(existing_locations)} 个, 道具 {len(existing_items)} 个"
        )

        # ========== 2. 构建分析 Prompt ==========
        user_prompt = _build_scan_prompt(
            chapter_content,
            existing_characters,
            existing_locations,
            existing_items,
        )

        messages = [
            {"role": "system", "content": get_prompt("scan_system", _SCAN_SYSTEM_PROMPT_DEFAULT)},
            {"role": "user", "content": user_prompt},
        ]

        # ========== 3. 调用 LLM 获取结构化 JSON ==========
        try:
            llm_raw = await call_llm(
                messages=messages,
                temperature=0.3,
                max_tokens=4000,
            )
        except Exception as e:
            logger.error(f"[Silverfish] LLM 调用失败: {e}")
            return

        # ========== 4. 安全解析 JSON（6 层兜底） + Schema 校验 ==========
        analysis_data = _safe_parse_json(llm_raw)
        if analysis_data is not None:
            # Schema 校验：过滤无效数据（空 name、非 dict 类型等）
            analysis_data = SchemaValidator.validate(analysis_data)
            logger.info(
                f"[Silverfish] 解析结果: 角色 {len(analysis_data.get('characters', []))} 个, "
                f"地点 {len(analysis_data.get('locations', []))} 个, "
                f"道具 {len(analysis_data.get('items', []))} 个, "
                f"联动 {len(analysis_data.get('linkages', []))} 条"
            )
        else:
            # ========== 4b. Fallback 兜底提取（仅 items） ==========
            logger.warning("[Silverfish] JSON 解析 6 层兜底均失败，启用 Fallback 提取")
            fallback_data = await FallbackExtractor.extract(chapter_content, existing_items)
            fallback_items = fallback_data.get("items", [])
            if fallback_items:
                logger.info(f"[Silverfish] Fallback 提取到 {len(fallback_items)} 个道具")
                analysis_data = fallback_data
            else:
                logger.error("[Silverfish] Fallback 也未提取到任何道具，扫描终止")
                return

        # ========== 5. 物理写入数据库 ==========

        # 5a. 角色处理
        for char in analysis_data.get("characters", []):
            name = char.get("name", "").strip()
            if not name:
                continue
            is_new = char.get("is_new", False)
            if is_new or name not in existing_characters:
                await _insert_character(db, novel_id, char)
            else:
                await _update_character_state(db, novel_id, name, char)

        # 5b. 地点处理
        for loc in analysis_data.get("locations", []):
            name = loc.get("name", "").strip()
            if not name:
                continue
            is_new = loc.get("is_new", False)
            if is_new or name not in existing_locations:
                await _insert_location(db, novel_id, loc)

        # [Phase 0-B 诊断] 记录 LLM 返回的 items 数量
        items_raw = analysis_data.get("items", [])
        items_incoming_count = len(items_raw) if items_raw else 0
        logger.info(f"[Phase0-B] trigger_global_scan_task novel={novel_id} llm_items_count={items_incoming_count}")

        # 5c. 道具处理
        for item in items_raw:
            name = item.get("name", "").strip()
            if not name:
                continue
            is_new = item.get("is_new", False)
            if is_new or name not in existing_items:
                await _insert_item(db, novel_id, item)
            else:
                await _update_item_owner_status(db, novel_id, name, item)

        # [Phase 0-B 诊断] 记录道具处理结果
        logger.info(f"[Phase0-B] trigger_global_scan_task novel={novel_id} items_insert_attempt={items_incoming_count}")

        # 5d. 联动关系处理
        for link in analysis_data.get("linkages", []):
            await _insert_linkage(db, novel_id, chapter_id, link)

        # ========== 6. 提交事务 ==========
        await db.commit()
        logger.info(f"[Silverfish] 扫描完成并提交: novel_id={novel_id}, chapter_id={chapter_id}")

    except Exception as e:
        logger.error(f"[Silverfish] 全局扫描任务异常: {e}", exc_info=True)
        # 后台任务不抛异常，避免影响主流程
        # 尝试回滚（如果 db 支持）
        try:
            await db.rollback()
        except Exception as exc:
            logger.debug("[text_scanner] Suppressed: %s", exc)
