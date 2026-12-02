"""
世界观快速规则提取服务（V24.0 性能优化 - 阶段1）

职责（单一职责原则）：
- 秒级扫描全部章节，仅用规则（jieba分词 + 已知实体命中 + 触发词 + 共现）提取实体和关系
- 直接落库到 world_entities / world_relationships（高置信），不调用 LLM、不生成 proposals
- 用户导入小说后立即看到基础人物图谱和世界观地图，无需等待

性能目标：
- 100章约 3~8 秒
- 500章约 15~40 秒
- 全程 CPU 本地计算，0 token 消耗

与阶段2（batch_llm_extract）的关系：
- 阶段1 负责秒级铺底，阶段2 在后台做 LLM 深度精炼
- 两者写入同一张表，upsert 按 canonical_name / 关系去重键幂等，可安全叠加
"""

import asyncio
import logging
import time
from typing import Any, Dict, List, Tuple

from app.core.database import get_standalone_db
from app.services.world_incremental_extractor import (
    LOCATION_SUFFIXES,
    _is_relation_type_compatible,
    _local_rule_extract,
)

logger = logging.getLogger(__name__)

# 并发批次大小：每批并行处理的章节数（平衡内存与CPU）
_BATCH_SIZE = 20
# 直接落库的置信度门禁（规则提取通常 0.85~0.95）
_DIRECT_UPSERT_CONFIDENCE = 0.8


async def fast_extract_all(novel_id: str) -> Dict[str, Any]:
    """秒级快速提取：并行扫描全部章节，规则提取后直接落库。

    流程：
    1. 一次查询加载全部章节（chapter_no, content）
    2. 按 _BATCH_SIZE 分批，批内 asyncio.gather 并行执行 _local_rule_extract
    3. 跨批次积累 known_entities，让后续章节命中已知实体
    4. 每批结果经类型净化后，高置信实体/关系直接 upsert 落库
    5. 返回统计摘要

    Args:
        novel_id: 小说ID

    Returns:
        {"chapters": N, "entities": M, "relations": K, "elapsed_seconds": float}
    """
    t0 = time.time()
    logger.info(f"[快速提取] 开始 novel={novel_id}")

    # 1. 一次性加载全部章节
    chapters = await _load_all_chapters(novel_id)
    if not chapters:
        logger.info(f"[快速提取] 无章节可提取 novel={novel_id}")
        return {"chapters": 0, "entities": 0, "relations": 0, "elapsed_seconds": 0.0}

    total_entities = 0
    total_relations = 0

    # 2. 初始 known_entities 从数据库加载（支持增量场景：已有部分实体时补全）
    known_entities: Dict[str, Dict] = await _load_known_entities(novel_id)

    # 3. 分批并行处理
    for batch_start in range(0, len(chapters), _BATCH_SIZE):
        batch = chapters[batch_start: batch_start + _BATCH_SIZE]

        # 批内并行规则提取（_local_rule_extract 是纯CPU同步函数，用 run_in_executor 避免阻塞事件循环）
        loop = asyncio.get_event_loop()
        tasks = [
            loop.run_in_executor(
                None,
                _local_rule_extract,
                ch_content,
                ch_no,
                dict(known_entities),  # 快照，避免并发写
            )
            for (ch_no, ch_content) in batch
        ]
        results: List[Tuple[List[Dict], List[Dict], List[Dict]]] = await asyncio.gather(*tasks, return_exceptions=True)

        # 4. 合并结果、净化、落库
        for idx, result in enumerate(results):
            if isinstance(result, Exception):
                logger.warning(f"[快速提取] 批次章节提取异常 novel={novel_id}: {result}")
                continue
            ch_no, _ = batch[idx]
            # 三元组解包：low_conf 候选(conf<=0.68)是弱信号，仅作 LLM 触发用；
            # 快速路径无 LLM 且落库门禁 0.8，直接丢弃（下方净化环节同样拦截）。
            local_entities, local_relations, _ = result

            # 净化：实体类型纠正（末字为地点后缀的 character -> location）
            purified_entities = _purify_entities(local_entities)
            # 净化：关系端点类型校验
            type_index = _build_type_index(known_entities, purified_entities)
            purified_relations = _purify_relations(local_relations, type_index)

            # v4.1 #17 P1 缝合: 别名解析 + canonical 名称统一
            # 复用 SER 同款 entity_normalizer (AliasResolver/NameResolver/PersonKnowledgePrior),
            # 使规则提取路径同样合并别名 (悟空→孙悟空), 避免人物图谱重复节点。
            if purified_entities:
                from app.services.entity_normalizer import normalize_extraction
                purified_entities, purified_relations, _ = await normalize_extraction(
                    novel_id, purified_entities, purified_relations
                )
                # canonical 名称变化后重建类型索引
                type_index = _build_type_index(known_entities, purified_entities)

            # v4.1 #22 P1 缝合: FactValidator 业务语义校验（快速规则路径同样生效）
            # AI-Reader-V2 fact_validator: 枚举/地理后缀/名称归一化/泛称过滤,
            # 在别名归一化后逐条过滤非法条目, 防止脏数据直接落库。
            from app.services.fact_validator import validate_extraction as _fact_validate
            purified_entities, purified_relations, _ = _fact_validate(
                purified_entities, purified_relations
            )

            # 直接落库高置信实体
            name_to_id = await _direct_upsert_entities(novel_id, ch_no, purified_entities)
            # 更新 known_entities 供后续批次使用
            for name, eid in name_to_id.items():
                etype = type_index.get(name, "character")
                known_entities[name] = {"id": eid, "name": name, "type": etype, "importance": 3}

            # 直接落库高置信关系
            rel_count = await _direct_upsert_relations(novel_id, ch_no, purified_relations, name_to_id, known_entities)
            total_entities += len(name_to_id)
            total_relations += rel_count

        logger.info(
            f"[快速提取] 进度 novel={novel_id}: {min(batch_start + _BATCH_SIZE, len(chapters))}/{len(chapters)} 章, "
            f"累计实体={total_entities} 关系={total_relations}"
        )

    elapsed = round(time.time() - t0, 2)
    logger.info(
        f"[快速提取] 完成 novel={novel_id}: {len(chapters)}章, 实体={total_entities}, "
        f"关系={total_relations}, 耗时={elapsed}s"
    )
    return {
        "chapters": len(chapters),
        "entities": total_entities,
        "relations": total_relations,
        "elapsed_seconds": elapsed,
    }


async def _load_all_chapters(novel_id: str) -> List[Tuple[int, str]]:
    """一次性加载小说全部章节的 (chapter_no, content)。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT chapter_number, content FROM chapters WHERE novel_id = ? AND content IS NOT NULL AND TRIM(content) != '' ORDER BY chapter_number",
            (novel_id,),
        )
        rows = await cursor.fetchall()
        return [(row[0] or 0, row[1] or "") for row in rows]
    finally:
        await db.close()


async def _load_known_entities(novel_id: str) -> Dict[str, Dict]:
    """从数据库加载已有实体（支持增量场景）。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT id, name, canonical_name, aliases, entity_type, importance "
            "FROM world_entities WHERE novel_id=? AND entity_status='active'",
            (novel_id,),
        )
        entities: Dict[str, Dict] = {}
        for row in await cursor.fetchall():
            info = {"id": row[0], "name": row[1], "type": row[4], "importance": row[5]}
            entities[row[1]] = info
            if row[2] and row[2] != row[1]:
                entities[row[2]] = info
            import json as _json
            try:
                for alias in _json.loads(row[3]) if row[3] else []:
                    entities[alias] = info
            except (ValueError, TypeError) as exc:
                logger.debug("[world_fast_extractor] Suppressed: %s", exc)

        # v4.1 #15 P1 缝合: 预扫描词典 (entity_dictionary) 作为候选种子
        # AI-Reader-V2 EntityPreScanner 候选并入 known_entities 提升召回,
        # 标记 pre_scan=True, 由 _local_rule_extract 降置信处理, 不直接落库。
        try:
            cur2 = await db.execute(
                "SELECT name, entity_type, frequency, confidence FROM entity_dictionary "
                "WHERE novel_id=? ORDER BY frequency DESC LIMIT 200",
                (novel_id,),
            )
            for row2 in await cur2.fetchall():
                name2 = row2[0]
                if name2 and name2 not in entities:
                    entities[name2] = {
                        "id": None, "name": name2, "type": row2[1] or "character",
                        "importance": 0, "pre_scan": True, "confidence": row2[3] or 0.5,
                    }
        except Exception as e:
            logger.warning(f"[快速提取] 预扫描词典加载失败 novel={novel_id}: {e}")
        return entities
    finally:
        await db.close()


def _purify_entities(entities: List[Dict]) -> List[Dict]:
    """实体类型净化：末字为地点后缀的 character 纠正为 location。"""
    purified = []
    for ent in entities:
        name = ent.get("name", "")
        etype = ent.get("type", "character")
        if etype == "character" and name and name[-1] in LOCATION_SUFFIXES:
            ent["type"] = "location"
        if ent.get("confidence", 0) < _DIRECT_UPSERT_CONFIDENCE:
            continue
        purified.append(ent)
    return purified


def _build_type_index(known_entities: Dict[str, Dict], new_entities: List[Dict]) -> Dict[str, str]:
    """构建 名称->类型 索引，供关系端点类型校验使用。"""
    type_index: Dict[str, str] = {}
    for name, info in known_entities.items():
        type_index[name] = info.get("type") or "character"
    for ent in new_entities:
        type_index[ent.get("name", "")] = ent.get("type") or "character"
    return type_index


def _purify_relations(relations: List[Dict], type_index: Dict[str, str]) -> List[Dict]:
    """关系净化：端点类型校验 + 置信度门禁。"""
    purified = []
    for rel in relations:
        if rel.get("confidence", 0) < _DIRECT_UPSERT_CONFIDENCE:
            continue
        if not _is_relation_type_compatible(
            rel.get("predicate", ""),
            type_index.get(rel.get("source", ""), "character"),
            type_index.get(rel.get("target", ""), "character"),
        ):
            continue
        purified.append(rel)
    return purified


async def _direct_upsert_entities(
    novel_id: str, chapter_no: int, entities: List[Dict]
) -> Dict[str, int]:
    """直接落库高置信实体，返回 名称->entity_id 映射。"""
    from app.services.world_engine import upsert_entity

    name_to_id: Dict[str, int] = {}
    for ent in entities:
        name = ent.get("name", "")
        if not name:
            continue
        try:
            eid = await upsert_entity(
                novel_id,
                name,
                ent.get("type", "character"),
                {
                    **ent,
                    "provenance": "rule_fast",
                    "user_confirmed": 0,
                    "source_chapters": [chapter_no],
                    "last_seen_chapter": chapter_no,
                    "importance": ent.get("importance", 3),
                    "confidence": ent.get("confidence", 0.85),
                },
            )
            name_to_id[name] = eid
        except Exception as e:
            logger.warning(f"[快速提取] 实体落库失败 {name}: {e}")
    return name_to_id


async def _direct_upsert_relations(
    novel_id: str,
    chapter_no: int,
    relations: List[Dict],
    name_to_id: Dict[str, int],
    known_entities: Dict[str, Dict],
) -> int:
    """直接落库高置信关系，返回成功落库的数量。"""
    from app.services.world_engine import upsert_relationship

    # 合并已知实体ID映射
    full_name_to_id: Dict[str, int] = {}
    for name, info in known_entities.items():
        if info.get("id"):
            full_name_to_id[name] = info["id"]
    full_name_to_id.update(name_to_id)

    count = 0
    for rel in relations:
        src_name = rel.get("source", "")
        tgt_name = rel.get("target", "")
        src_id = full_name_to_id.get(src_name)
        tgt_id = full_name_to_id.get(tgt_name)
        if not src_id or not tgt_id:
            continue
        try:
            await upsert_relationship(
                novel_id,
                src_id,
                tgt_id,
                rel.get("predicate", "related_to"),
                rel.get("label", ""),
                {
                    **rel,
                    "provenance": "rule_fast",
                    "user_confirmed": 0,
                    "valid_from_chapter": rel.get("valid_from_chapter", chapter_no),
                },
                [rel.get("evidence", {})] if rel.get("evidence") else None,
            )
            count += 1
        except Exception as e:
            logger.warning(f"[快速提取] 关系落库失败 {src_name}->{tgt_name} {rel.get('predicate')}: {e}")
    return count
