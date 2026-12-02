"""
世界观增量提取服务（V24.0 低 Token 策略）
先规则后模型，content_hash 去重，AI 结果写 proposals 不覆盖事实。
"""

import hashlib
import json
import logging
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Set, Tuple

import aiosqlite

from app.core.database import get_standalone_db
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

RELATION_TRIGGERS: Dict[str, List[str]] = {
    "parent_of": ["父亲", "母亲", "爹", "娘", "父", "母", "双亲"],
    "child_of": ["儿子", "女儿", "子女", "孩儿"],
    "mentor_of": ["师父", "师傅", "导师", "恩师", "拜师"],
    "disciple_of": ["徒弟", "弟子", "学生", "门下"],
    "spouse_of": ["妻子", "丈夫", "夫人", "夫君", "道侣", "夫妻"],
    "enemy_of": ["仇人", "死敌", "宿敌", "仇敌", "不共戴天"],
    "ally_of": ["盟友", "同盟", "战友", "伙伴"],
    "leader_of": ["宗主", "掌门", "族长", "城主", "国王", "皇帝"],
    "member_of": ["加入", "归属", "隶属于", "投身"],
    "located_in": ["位于", "坐落于", "地处", "境内", "所属地域", "隶属地", "地属"],
    "owns": ["持有", "拥有", "佩戴", "手持", "拿着"],
    "killed_by": ["杀死", "斩杀", "击杀", "诛杀"],
}

# 地点后缀:末字为这些的实体大概率是 location 而非 character(如"锦城""青云山")
LOCATION_SUFFIXES = frozenset(
    "城谷山门宗阁殿宫国州郡岛湖河关营塔寺院林海漠原峡渊境界域镇村寨池"
)

# 人际关系谓词:source 和 target 必须都是 character(防止地名进入 parent_of 等人际关系)
PERSON_RELATIONS = frozenset({
    "parent_of", "child_of", "mentor_of", "disciple_of",
    "spouse_of", "enemy_of", "ally_of", "killed_by",
})

# 空间关系谓词:至少一方必须是 location/faction
SPATIAL_RELATIONS = frozenset({
    "located_in", "contains", "adjacent_to", "route", "portal",
})

MAX_CONTEXT_CHARS = 6000
MAX_ENTITIES_IN_PROMPT = 25
MAX_RELATIONS_IN_PROMPT = 40

# 常见姓氏（单姓，小说高频缺失姓已补：萧/楚/洛/祁/燕/凌/慕/岳/章/易/关/华/卓/纪/康/童/荣/温/裴/阎）
# 注意：与 entity_pre_scanner._SURNAMES 必须保持同步（双份副本，防 import 循环）
_SURNAMES = set("李王张刘陈杨黄赵周吴徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦傅方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤"
                "萧楚洛祁燕凌慕岳章易关华卓纪康童荣温裴阎单舒")

# 复姓（前两字命中即为姓氏开头，如"慕容复""上官婉儿"）
_COMPOUND_SURNAMES = frozenset(
    "慕容 上官 东方 司马 南宫 西门 欧阳 独孤 皇甫 百里 令狐 端木 "
    "尉迟 轩辕 夏侯 诸葛 闻人 赫连 长孙 司徒 太史 濮阳 公冶 闾丘 "
    "东郭 呼延 申屠 钟离 宇文 拓跋 完颜 耶律 慕容".split()
)


def _starts_with_surname(name: str) -> bool:
    """名称是否以姓氏开头（单姓首字 / 复姓前两字）。"""
    if len(name) >= 2 and name[:2] in _COMPOUND_SURNAMES:
        return True
    return bool(name) and name[0] in _SURNAMES

# 黑名单：常见被 jieba 误标为人名的短语
_BLACKLIST = set(
    "不是 不知 谁知 我知 怒吼 一道 怎么 没人 你们 还是 刚要 没人知 那你知不知 谁不知 "
    "为什么会 怎么会 还是会 其就会 他们会 会不会 这该不会 你该不会 环保靠大家 有机会 "
    "只见 跟恶 对恶 那炎 从今天 任杰跟前 任杰的脑海 任杰一个激灵 这些白色高塔 "
    "身体的控制权 民众 蓝星灵 这世界 甲级魔 初次契约魔 只见锦城 只见恶魔 契约恶魔 "
    "炎之恶魔 时空魔渊 一阶觉境 神圣天门 进入一阶觉境 一阶觉境的 二阶 三阶 "
    "不是我 谁知 我知 怒吼 一道 怎么 没人 你们 还是 刚要 那你 谁不 没人知 "
    "实习队 司耀厅 第七大队 司耀厅会 司耀厅第七大队".split()
)

# ============ 10-3 置信度管线：规则层候选发现 → 置信度判定 →（必要时 LLM）→ Proposal → Validation ============

# 对话归属正则（与 entity_pre_scanner._DIALOGUE_RE 同源）："XX说/道/问/答/喊" 前的人名。
# 这是词典外人物名的主发现路径——jieba 默认词典不含小说人物名，nr 标注会失效，
# 而"萧炎说/道"格式几乎不可能误报。
# 非贪婪 {2,4}? + 长后缀优先：避免"萧炎沉声道"被贪婪量词截成"萧炎沉声"（4字窗口+道）。
_DIALOGUE_RE = re.compile(r'([\u4e00-\u9fff]{2,4}?)(?:沉声道|低声道|冷声道|说|道|问|答|喊|叫|喝|叹|笑|怒|惊)')

# n-gram 候选前置拦截：前字为否定/程度副词的窗口大概率是短语（如"不清楚""很明白"）
_NGRAM_PREFIX_BLOCK = frozenset("不很更真太最还也都就再才只刚正要会能可别没无未曾且若既便")

# n-gram 候选后置拦截：末字为虚词/助词/动作动词的窗口不是专名
# （"说了""看着""萧炎走/来/回/想"等；"来/回"等虽有个别名字末字用法，但误报远高于收益）
_NGRAM_SUFFIX_BLOCK = frozenset(
    "了着过呢吗吧啊呀的地得在是有着被把让向从到对跟和与及而或且"
    "就都也又再才只还很太最更会能要想说问道看听说"
    "走来去回进出见想"
)

# 置信度基准（进 proposals 门槛与 app.schemas.MIN_CONFIDENCE=0.7 对齐）
_CONF_DIALOGUE = 0.90       # 对话归属：强信号，freq>=1 即成立（一次"XX说"就足够）
_CONF_JIEBA_FREQ2 = 0.85    # jieba nr + 姓氏，freq>=2
_CONF_JIEBA_FREQ1 = 0.68    # jieba nr + 姓氏，freq=1：单次 nr 标注不可全信（HMM 会把"卓绝"标 nr），走 low_conf
_CONF_NGRAM_FREQ3 = 0.68    # 纯 n-gram freq>=3：弱信号，进 low_conf（不直接进 proposals）
_CONF_NGRAM_FREQ2 = 0.58    # freq=2：低于降级门槛，仅作 LLM 触发信号（无 LLM 时不进 proposals）
_CONF_NGRAM_FREQ1 = 0.55
_CONF_SOURCE_BONUS = 0.05   # 每多一个信号源 +0.05，上限 _CONF_CONF_MAX
_CONF_CONF_MAX = 0.95
_CONF_PROPOSAL_MIN = 0.7    # 进 proposals 门槛（对齐 schema.MIN_CONFIDENCE）
_CONF_DOWNGRADE_MIN = 0.6   # 无 LLM 时降级进 proposals 的最低置信（freq=1 纯 n-gram 不降级）

# 角色名末字拦截：jieba HMM 会把形容词组合误标 nr（如"风姿卓绝"→"卓绝"nr）。
# "绝"作人名末字基本不存在，直接拦截（freq 再高也拦，防止"XX卓绝"反复出现积累误报）。
_REJECTED_CHAR_LAST_CHARS = frozenset("绝")



def compute_content_hash(content: str) -> str:
    """章节内容哈希（sha256 前 16 位），用于保存级变化检测与任务去重。"""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


def classify_content_change(old_content: str, new_content: str) -> str:
    """分级判定章节内容变化（0-token 优先：错别字/标点级不触发 LLM）。

    返回：
      - "unchanged" 文本完全相同（连 hash 都无需重算）
      - "textual"   仅空白/标点/错别字级小改动（字符增删合计 ≤ 2），不触发摄取
      - "semantic"  新增或删除了实质性内容，触发增量提取
    """
    if old_content == new_content:
        return "unchanged"
    if "".join(old_content.split()) == "".join(new_content.split()):
        return "textual"  # 仅空白/换行差异
    if _changed_char_count(old_content, new_content) <= 2:
        return "textual"  # 错别字/标点级
    return "semantic"


def _changed_char_count(old_content: str, new_content: str) -> int:
    """字符级差异量（删除 + 新增字符总数），O(n) 无病态输入。"""
    old_counts, new_counts = Counter(old_content), Counter(new_content)
    additions = sum((new_counts - old_counts).values())
    removals = sum((old_counts - new_counts).values())
    return additions + removals


async def extract_chapter_incremental(
    novel_id: str, chapter_id: int, chapter_no: int, content: str, mode: str = "incremental",
) -> Dict[str, Any]:
    """对单章执行增量世界观提取。"""
    content_hash = compute_content_hash(content)
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT id, status FROM world_extraction_jobs WHERE novel_id = ? AND chapter_id = ? AND content_hash = ?",
            (novel_id, chapter_id, content_hash),
        )
        existing = await cursor.fetchone()
        if existing and existing[1] in ("completed", "running"):
            return {"job_id": existing[0], "status": "skipped", "skipped": True, "reason": "unchanged_content"}
        if existing:
            job_id = existing[0]
            await db.execute("UPDATE world_extraction_jobs SET status='running', progress=0, updated_at=CURRENT_TIMESTAMP WHERE id=?", (job_id,))
        else:
            cursor = await db.execute(
                "INSERT OR IGNORE INTO world_extraction_jobs (novel_id, chapter_id, content_hash, mode, status) VALUES (?,?,?,?,'running')",
                (novel_id, chapter_id, content_hash, mode),
            )
            job_id = cursor.lastrowid
            if job_id is None:
                # 并发同 hash 被其他连接抢先插入（UNIQUE 约束命中）→ 复用该任务
                cursor = await db.execute(
                    "SELECT id, status FROM world_extraction_jobs WHERE novel_id = ? AND chapter_id = ? AND content_hash = ?",
                    (novel_id, chapter_id, content_hash),
                )
                row = await cursor.fetchone()
                if row and row[1] in ("completed", "running"):
                    return {"job_id": row[0], "status": "skipped", "skipped": True, "reason": "concurrent_duplicate"}
                job_id = row[0] if row else job_id
        await db.commit()
    finally:
        await db.close()

    import asyncio
    asyncio.create_task(_run_extraction(novel_id, chapter_id, chapter_no, content, job_id, mode))
    return {"job_id": job_id, "status": "queued", "skipped": False}


async def _run_extraction(novel_id, chapter_id, chapter_no, content, job_id, mode):
    """后台执行提取流程。"""
    db = await get_standalone_db()
    try:
        known_entities = await _load_known_entities(db, novel_id)
        local_entities, local_relations, low_conf_candidates = _local_rule_extract(content, chapter_no, known_entities)
        await _update_job_progress(db, job_id, 0.3)

        need_llm = _should_call_llm(content, known_entities, local_entities, local_relations, mode, low_conf_candidates)
        llm_entities, llm_relations = [], []
        llm_ran = False
        if need_llm:
            from app.core.llm_helper import has_user_configured_default_model
            if not has_user_configured_default_model():
                logger.info(f"[世界观提取] 未配置默认模型，跳过 LLM (novel={novel_id}, ch={chapter_no})")
            else:
                llm_entities, llm_relations = await _llm_extract(novel_id, content, chapter_no, known_entities, db)
                llm_ran = True

        await _update_job_progress(db, job_id, 0.7)
        all_entities = _merge_entities(local_entities, llm_entities)
        all_relations = _merge_relations(local_relations, llm_relations)

        # 10-3 置信度管线：LLM 未执行时，低置信候选降级进 proposals（审批队列兜底，不直接落库）。
        # 有 LLM 时低置信候选已由 LLM 判断（schema 强校验），不再混入。
        if not llm_ran and low_conf_candidates:
            downgraded = [
                {**e, "confidence": _CONF_PROPOSAL_MIN}
                for e in low_conf_candidates if e.get("confidence", 0) >= _CONF_DOWNGRADE_MIN
            ]
            if downgraded:
                all_entities = _merge_entities(all_entities, downgraded)

        # ===== 落库前最终净化（V24.0）=====
        # 1) 实体类型校验：character 名末字为地点后缀的纠正为 location
        from app.schemas import MIN_CONFIDENCE
        purified_entities: List[Dict] = []
        for ent in all_entities:
            name = ent.get("name", "")
            etype = ent.get("type", "character")
            if etype == "character" and name and name[-1] in LOCATION_SUFFIXES:
                logger.info(f"[世界观提取] 纠正实体类型 {name}: character -> location (末字为地点后缀)")
                ent["type"] = "location"
            if ent.get("confidence", 0) < MIN_CONFIDENCE:
                continue
            purified_entities.append(ent)
        all_entities = purified_entities

        # 2) 关系端点类型校验：用全量实体类型索引兜底
        type_index: Dict[str, str] = {}
        for name, info in known_entities.items():
            type_index[name] = info.get("type") or "character"
        for ent in all_entities:
            type_index[ent.get("name", "")] = ent.get("type") or "character"

        purified_relations: List[Dict] = []
        for rel in all_relations:
            if rel.get("confidence", 0) < MIN_CONFIDENCE:
                continue
            if not _is_relation_type_compatible(
                rel.get("predicate", ""),
                type_index.get(rel.get("source", ""), "character"),
                type_index.get(rel.get("target", ""), "character"),
            ):
                continue
            purified_relations.append(rel)
        all_relations = purified_relations

        # ===== v4.1 #17 P1 缝合: 别名解析 + canonical 名称统一 =====
        # AI-Reader-V2 AliasResolver(Union-Find) / NameResolver / PersonKnowledgePrior
        # 进入现有 SER 链路: 将同一角色的不同别名合并为 canonical 名称,
        # 避免人物图谱出现重复节点, 关系端点同步统一。
        from app.services.entity_normalizer import normalize_extraction
        all_entities, all_relations, alias_map = await normalize_extraction(
            novel_id, all_entities, all_relations
        )

        # ===== v4.1 #25 P1 缝合: 幻觉实体过滤 (无 LLM grounding 检查) =====
        # 小型本地 LLM 可能泄漏预训练知识 (把其他小说角色写进当前小说),
        # 对全书原文做子串 grounding 检查即可可靠拦截。
        if need_llm and all_entities:
            from app.services.hallucination_filter import get_ungrounded_persons
            person_names = [
                e.get("name", "") for e in all_entities
                if e.get("type") == "character" and e.get("name")
            ]
            if person_names:
                ungrounded = await get_ungrounded_persons(novel_id, person_names, alias_map)
                if ungrounded:
                    all_entities = [
                        e for e in all_entities if e.get("name") not in ungrounded
                    ]
                    all_relations = [
                        r for r in all_relations
                        if r.get("source") not in ungrounded
                        and r.get("target") not in ungrounded
                    ]
                    logger.info(
                        f"[世界观提取] 幻觉过滤剔除 {len(ungrounded)} 个实体 "
                        f"novel={novel_id} ch={chapter_no}: {sorted(ungrounded)}"
                    )

        # ===== v4.1 #22 P1 缝合: 事实级业务语义校验 (FactValidator) =====
        # AI-Reader-V2 fact_validator: 枚举校验 + 地理后缀 + 名称归一化 + 泛称过滤。
        # 在 Pydantic Schema 校验 + 别名归一化 + 幻觉过滤之后追加业务语义校验,
        # 逐条过滤泛称/亲属/类型错配等非法条目, 杜绝脏数据进入 proposals。
        from app.services.fact_validator import validate_extraction as _fact_validate
        all_entities, all_relations, fact_stats = _fact_validate(all_entities, all_relations)
        if fact_stats["entity_rejected"] or fact_stats["relation_rejected"]:
            logger.info(
                f"[世界观提取] FactValidator 过滤 novel={novel_id} ch={chapter_no}: "
                f"实体拒绝={fact_stats['entity_rejected']} 关系拒绝={fact_stats['relation_rejected']}"
            )

        proposals_created = 0
        if all_entities:
            await _create_proposal(db, novel_id, chapter_id, "entities", {"entities": all_entities}, _avg_confidence(all_entities))
            proposals_created += 1
        if all_relations:
            await _create_proposal(db, novel_id, chapter_id, "relationships", {"relationships": all_relations}, _avg_confidence(all_relations))
            proposals_created += 1

        # 高置信门禁：仅 confidence>=0.9 的实体直接落库,且必须通过类型校验
        for ent in all_entities:
            if ent.get("confidence", 0) >= 0.9:
                from app.services.world_engine import upsert_entity
                await upsert_entity(novel_id, ent["name"], ent.get("type", "character"), {
                    **ent, "provenance": "ai", "user_confirmed": 0,
                    "source_chapters": [chapter_no], "last_seen_chapter": chapter_no,
                })

        # V25 修复：高置信关系(>=0.9)也直接落库,否则图谱只有节点没有边
        # 构建名称→entity_id 索引(已知实体 + 本章新落库实体)
        name_to_id: Dict[str, int] = {}
        for name, info in known_entities.items():
            if info.get("id"):
                name_to_id[info["name"]] = info["id"]
        # 查询本章新落库的实体 ID(刚 upsert 的)
        for ent in all_entities:
            if ent.get("confidence", 0) >= 0.9:
                ent_name = ent.get("name", "")
                if ent_name and ent_name not in name_to_id:
                    cur = await db.execute(
                        "SELECT id FROM world_entities WHERE novel_id=? AND name=? AND entity_status='active'",
                        (novel_id, ent_name),
                    )
                    row = await cur.fetchone()
                    if row:
                        name_to_id[ent_name] = row[0]

        rel_upserted = 0
        for rel in all_relations:
            if rel.get("confidence", 0) < 0.9:
                continue
            src_name = rel.get("source", "")
            tgt_name = rel.get("target", "")
            src_id = name_to_id.get(src_name)
            tgt_id = name_to_id.get(tgt_name)
            if not src_id or not tgt_id:
                continue
            try:
                from app.services.world_engine import upsert_relationship
                await upsert_relationship(
                    novel_id, src_id, tgt_id,
                    rel.get("predicate", "related_to"),
                    rel.get("label", ""),
                    {
                        **rel,
                        "provenance": "ai",
                        "user_confirmed": 0,
                        "valid_from_chapter": rel.get("valid_from_chapter", chapter_no),
                    },
                    [rel.get("evidence", {})] if rel.get("evidence") else None,
                )
                rel_upserted += 1
            except Exception as rel_err:
                logger.warning(f"[世界观提取] 关系落库失败 {src_name}->{tgt_name} {rel.get('predicate')}: {rel_err}")

        if rel_upserted:
            logger.info(f"[世界观提取] 高置信关系直接落库 {rel_upserted} 条 novel={novel_id} ch={chapter_no}")

        await _update_job_progress(db, job_id, 1.0)
        summary = json.dumps({"entities_found": len(all_entities), "relations_found": len(all_relations),
                              "proposals_created": proposals_created, "llm_used": need_llm}, ensure_ascii=False)
        await db.execute("UPDATE world_extraction_jobs SET status='completed', result_summary_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (summary, job_id))
        await db.commit()
        logger.info(f"[世界观提取] 完成 novel={novel_id} ch={chapter_no}: {summary}")
        await _broadcast_extraction_done(novel_id, chapter_id, chapter_no, summary)
    except Exception as e:
        logger.error(f"[世界观提取] 失败 novel={novel_id} ch={chapter_no}: {e}", exc_info=True)
        try:
            await db.execute("UPDATE world_extraction_jobs SET status='failed', error_message=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (str(e)[:500], job_id))
            await db.commit()
        except Exception as exc:
            logger.debug("[WorldIncremental] Suppressed: %s", exc)
        await _broadcast_extraction_done(novel_id, chapter_id, chapter_no, "", error=str(e)[:200])
    finally:
        await db.close()


async def _broadcast_extraction_done(
    novel_id: str, chapter_id: int, chapter_no: int,
    summary_json: str = "", error: str = "",
) -> None:
    """阶段 10-1：提取完成/失败后广播事件，驱动三中心自动刷新。

    payload 形态与 creative.py 的 _broadcast_extract_event 一致：
    {"action": "entity_extraction_done", "data": {...}}
    """
    try:
        from app.services.proactive_conversation import proactive_system
        await proactive_system.broadcast_raw({
            "action": "entity_extraction_done",
            "data": {
                "novel_id": novel_id,
                "chapter_id": chapter_id,
                "chapter_no": chapter_no,
                "summary": json.loads(summary_json) if summary_json else {},
                "error": error or None,
                "source": "chapter_auto_ingestion",
            },
        })
    except Exception as e:
        logger.warning(f"[世界观提取] 事件广播失败 novel={novel_id} ch={chapter_no}: {e}")


async def _load_known_entities(db, novel_id: str) -> Dict[str, Dict]:
    cursor = await db.execute(
        "SELECT id, name, canonical_name, aliases, entity_type, importance FROM world_entities WHERE novel_id=? AND entity_status='active'",
        (novel_id,),
    )
    entities = {}
    for row in await cursor.fetchall():
        info = {"id": row[0], "name": row[1], "type": row[4], "importance": row[5]}
        entities[row[1]] = info
        if row[2] and row[2] != row[1]:
            entities[row[2]] = info
        for alias in _safe_json(row[3], []):
            entities[alias] = info

    # v4.1 #15 P1 缝合: 预扫描词典 (entity_dictionary) 作为候选种子进入 SER
    # AI-Reader-V2 EntityPreScanner 产出的候选实体并入 known_entities,
    # 提升召回 (Phase A 命中 + LLM 上下文), 但标记 pre_scan=True,
    # 由 _local_rule_extract 降置信处理, 不直接落库 (id=None, 由 SER 确认)。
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
        logger.warning(f"[世界观提取] 预扫描词典加载失败 novel={novel_id}: {e}")
    return entities


def _local_rule_extract(content, chapter_no, known_entities):
    """本地规则提取：已知实体命中 + jieba发现 + 关系触发词 + 共现。"""
    found_entities: Dict[str, Dict] = {}
    found_relations: List[Dict] = []

    # Phase A: 已知实体命中
    for name, info in known_entities.items():
        if len(name) >= 2 and name in content:
            if info.get("pre_scan"):
                # v4.1 #15: 预扫描候选命中 → 中置信, 进 proposals 由 SER/用户确认, 不直接落库
                found_entities[name] = {"name": info["name"], "type": info["type"], "confidence": 0.7, "source": "pre_scan_match"}
            else:
                found_entities[name] = {"name": info["name"], "type": info["type"], "confidence": 0.95, "source": "local_match"}

    # Phase B: 规则层候选发现（jieba nr / 对话归属 / n-gram，多信号置信度判定）
    # 低置信候选（纯 n-gram）返回给上层作为 LLM 触发信号 / 无 LLM 时降级进 proposals
    if len(found_entities) < 5:
        new_cands, low_conf_cands = _discover_entity_candidates(content)
        for ent in new_cands:
            if ent["name"] not in found_entities:
                found_entities[ent["name"]] = ent
    else:
        low_conf_cands = []

    # Phase C: 关系触发词
    for predicate, triggers in RELATION_TRIGGERS.items():
        for trigger in triggers:
            if trigger not in content:
                continue
            for m in re.finditer(re.escape(trigger), content):
                window = content[max(0, m.start() - 50):m.start() + 50]
                nearby = [n for n in found_entities if n in window]
                if len(nearby) >= 2:
                    found_relations.append({
                        "source": nearby[0], "target": nearby[1], "predicate": predicate,
                        "label": trigger, "polarity": _predicate_polarity(predicate),
                        "weight": 5, "confidence": 0.7, "valid_from_chapter": chapter_no,
                        "evidence": {"quote": window.strip()[:200], "paragraph_index": None},
                    })

    # Phase D: 共现关系
    char_names = [n for n, e in found_entities.items() if e.get("type") == "character"]
    for i in range(len(char_names)):
        for j in range(i + 1, len(char_names)):
            co = _cooccurrence_count(content, char_names[i], char_names[j])
            if co >= 2:
                found_relations.append({
                    "source": char_names[i], "target": char_names[j], "predicate": "related_to",
                    "label": "同章出现", "polarity": "neutral", "weight": min(co, 8),
                    "confidence": 0.6, "valid_from_chapter": chapter_no,
                    "evidence": {"quote": "", "paragraph_index": None},
                })

    return list(found_entities.values()), found_relations, low_conf_cands


def _iter_ngram_windows(content: str):
    """枚举中文连续段的全部 2/3/4 字子窗口（含偏移）。

    按连续中文段（{2,}）枚举子串，而不是贪婪 {2,4} 分段——
    否则"他走向丹塔"会被切成"他走向丹"+"塔"，跨段的"向丹塔"名字会漏掉。
    由姓氏/前后缀/已知名前缀过滤决定哪些是有效候选。
    """
    for m in re.finditer(r'[\u4e00-\u9fff]{2,}', content):
        seg = m.group()
        seg_len = len(seg)
        for wlen in range(2, min(4, seg_len) + 1):
            for i in range(seg_len - wlen + 1):
                yield seg[i:i + wlen], m.start() + i


def _discover_entity_candidates(content: str) -> Tuple[List[Dict], List[Dict]]:
    """规则层候选发现（0-token，10-3）：jieba 词性 + 对话归属 + n-gram 频次，多信号置信度判定。

    管线：规则层候选发现 → 置信度判定 →（必要时 LLM）→ Proposal → Validation。
    - 强信号（jieba nr / 对话归属）：confidence >= 0.7 → 进 proposals（审批队列）。
      freq>=2 硬门槛取消：对话归属/jieba nr 一次出现即认可（freq=1 不再漏检）。
    - 弱信号（纯 n-gram）：confidence < 0.7 → 进 low_conf，作为 LLM 触发信号；
      无 LLM 时 confidence>=0.6 的候选降级进 proposals（审批兜底）。

    Returns:
        (results, low_conf)：results 可直接进 proposals；low_conf 待 LLM 确认/降级审批。
    """
    # 信号 1: jieba 词性标注（词典内人名/地名/机构）
    freq: Counter = Counter()
    jieba_cands: Dict[str, str] = {}
    try:
        import jieba.posseg as pseg
        for word, flag in pseg.cut(content):
            if len(word) < 2 or len(word) > 4:
                continue
            if word in _BLACKLIST:
                continue
            if flag == "nr" and _starts_with_surname(word):
                freq[word] += 1
                # 反向纠正 jieba:末字为地点后缀的"人名"实为地名(如"锦城""青云山")
                jieba_cands[word] = "location" if word[-1] in LOCATION_SUFFIXES else "character"
            elif flag == "ns" and len(word) >= 2:
                freq[word] += 1
                jieba_cands[word] = "location"
            elif flag == "nt" and len(word) >= 2:
                freq[word] += 1
                jieba_cands[word] = "faction"
    except ImportError as exc:
        logger.debug("[WorldIncremental] Suppressed: %s", exc)

    # 信号 2: 对话归属（词典外人物名主发现路径，一次出现即强信号）
    dialogue_cands: Counter = Counter()
    for m in _DIALOGUE_RE.finditer(content):
        name = m.group(1)
        if _starts_with_surname(name):
            dialogue_cands[name] += 1

    # 信号 3: n-gram 频次（全部子窗口，姓氏开头 + 前后缀拦截降误报）
    # 已由强信号识别的名字前缀过滤：拦截"萧炎抬起""慕容复负"这类"名字+动词"跨词窗口
    known_names = set(jieba_cands) | set(dialogue_cands)
    ngram_cands: Counter = Counter()
    for w, start in _iter_ngram_windows(content):
        if not _starts_with_surname(w):
            continue
        if w in _BLACKLIST or w in known_names:
            continue
        if w in _COMPOUND_SURNAMES:
            continue  # 复姓本身不是完整名字（"慕容"≠"慕容复"）
        if len(w) >= 3 and (w[:-1] in known_names or w[:2] in known_names):
            continue
        if len(w) == 2 and any(w == n[:2] for n in known_names if len(n) >= 3):
            continue  # 2 字窗口是强信号名字的前缀（"楚留"⊂"楚留香"）
        if start > 0 and content[start - 1] in _NGRAM_PREFIX_BLOCK:
            continue
        if w[-1] in _NGRAM_SUFFIX_BLOCK:
            continue
        ngram_cands[w] += 1

    # 片段回剪：丢弃是更长候选前缀的窗口（"楚留"⊂"楚留香"、"萧炎深"⊂"萧炎深深"）。
    # 真实 2/3 字名若与更长名并存（"萧然"与"萧然峰"），由对话归属/jieba 强信号兜底。
    cand_names = list(ngram_cands)
    for w in cand_names:
        if len(w) < 4 and any(w == w2[:len(w)] for w2 in cand_names if len(w2) > len(w)):
            del ngram_cands[w]

    # 合并 + 置信度判定（多信号叠加）
    merged: Dict[str, Dict] = {}

    def _bump(name: str, etype: str, source: str, base_conf: float) -> None:
        if name in merged:
            merged[name]["sources"].add(source)
            # 多信号合并：基准取最高信号（对话归属 0.9 优先于 jieba nr freq=1 的 0.68）
            merged[name]["base_conf"] = max(merged[name]["base_conf"], base_conf)
            return
        merged[name] = {
            "name": name, "type": etype, "sources": {source},
            "base_conf": base_conf,
        }

    for name, etype in jieba_cands.items():
        _bump(name, etype, "jieba", _CONF_JIEBA_FREQ2 if freq[name] >= 2 else _CONF_JIEBA_FREQ1)
    for name in dialogue_cands:
        _bump(name, "location" if name[-1] in LOCATION_SUFFIXES else "character", "dialogue", _CONF_DIALOGUE)
    for name, cnt in ngram_cands.items():
        conf = _CONF_NGRAM_FREQ3 if cnt >= 3 else (_CONF_NGRAM_FREQ2 if cnt == 2 else _CONF_NGRAM_FREQ1)
        _bump(name, "location" if name[-1] in LOCATION_SUFFIXES else "character", "ngram", conf)

    results: List[Dict] = []
    low_conf: List[Dict] = []
    for name, info in merged.items():
        etype = info["type"]
        if not _is_valid_entity_name(name, etype):
            continue
        conf = min(
            _CONF_CONF_MAX,
            info["base_conf"] + _CONF_SOURCE_BONUS * (len(info["sources"]) - 1),
        )
        ent = {
            "name": name, "type": etype, "confidence": round(conf, 2),
            "source": "+".join(sorted(info["sources"])),
        }
        if conf >= _CONF_PROPOSAL_MIN:
            results.append(ent)
        else:
            low_conf.append(ent)

    results.sort(key=lambda e: e["confidence"], reverse=True)
    low_conf.sort(key=lambda e: e["confidence"], reverse=True)
    return results[:30], low_conf[:10]


def _is_valid_entity_name(name: str, etype: str) -> bool:
    """严格验证实体名有效性(character 复用 character_name_validator 单一来源)。"""
    if name in _BLACKLIST:
        return False
    if len(name) < 2 or len(name) > 6:
        return False
    if not all('\u4e00' <= c <= '\u9fff' for c in name):
        return False
    if etype == "character":
        # 复用统一校验器:黑名单/叙事片段/代词开头单一来源,避免两套维护
        from app.services.character_name_validator import is_valid_character_name
        if not is_valid_character_name(name):
            return False
        # 末字为地点后缀的不是角色(如"锦城"),双保险
        if name[-1] in LOCATION_SUFFIXES:
            return False
        # 末字为形容词绝对化字(如"卓绝"被 jieba HMM 误标 nr)的不是角色
        if name[-1] in _REJECTED_CHAR_LAST_CHARS:
            return False
        # 首字必须是姓氏(jieba 预筛已保证,此处双保险)；复姓按前两字判定
        if not _starts_with_surname(name):
            return False
        return True
    # location / faction:放行,由后续 proposal 审批兜底
    return True


def _is_relation_type_compatible(predicate: str, src_type: Optional[str], tgt_type: Optional[str]) -> bool:
    """关系端点类型校验:人际关系端点必须都是 character;空间关系至少一方是 location/faction。

    防止"锦城 parent_of 某人"这类地名误入人际关系。
    """
    if predicate in PERSON_RELATIONS:
        if src_type != "character" or tgt_type != "character":
            logger.info(
                "[世界观提取] 丢弃类型不符的人际关系 %s: 端点类型(%s,%s) 非 character",
                predicate, src_type, tgt_type,
            )
            return False
        return True
    if predicate in SPATIAL_RELATIONS:
        if src_type not in ("location", "faction") and tgt_type not in ("location", "faction"):
            logger.info(
                "[世界观提取] 丢弃类型不符的空间关系 %s: 端点均非 location/faction(%s,%s)",
                predicate, src_type, tgt_type,
            )
            return False
        return True
    return True


def _cooccurrence_count(content: str, a: str, b: str) -> int:
    """计算两个名字在同一句话中共同出现的次数。"""
    sentences = re.split(r'[。！？\n]', content)
    count = 0
    for s in sentences:
        if a in s and b in s:
            count += 1
    return count


def _should_call_llm(content, known_entities, local_entities, local_relations, mode, low_conf=None):
    """判定是否需要 LLM 确认（10-3：新增低置信候选触发，LLM 调用保持克制）。

    触发条件：
    1. force 模式
    2. 姓氏约束的未知专名 >= 2（freq>=2，避免普通词误触发）
    3. 长文（>2000 字）无关系但有实体——关系密度不足，值得 LLM 补关系
    4. 低置信候选 >= 2（纯 n-gram 弱信号，交 LLM 判断而非简单放宽过滤）
    """
    if mode == "force":
        return True
    unknown = _find_unknown_proper_nouns(content, set(known_entities.keys()))
    if len(unknown) >= 2:
        return True
    if len(content) > 2000 and len(local_relations) == 0 and len(local_entities) >= 3:
        return True
    if low_conf and len(low_conf) >= 2:
        return True
    return False


def _find_unknown_proper_nouns(content: str, known: Set[str]) -> List[str]:
    """未知专名发现（10-3 姓氏约束版）：2-4 字窗口 + 姓氏开头 + 前后缀拦截 + freq>=2。

    原实现不筛姓氏，任意高频 2-4 字窗口都会触发 LLM（"怎么会""没人知"等误报率高）。
    姓氏约束后只有真正的候选人名/地名才可能触发 LLM。
    """
    candidates: Dict[str, int] = {}
    for w, start in _iter_ngram_windows(content):
        if not _starts_with_surname(w):
            continue
        if w in known:
            continue
        if w in _BLACKLIST:
            continue
        if start > 0 and content[start - 1] in _NGRAM_PREFIX_BLOCK:
            continue
        if w[-1] in _NGRAM_SUFFIX_BLOCK:
            continue
        candidates[w] = candidates.get(w, 0) + 1
    return [w for w, c in candidates.items() if c >= 2][:10]


async def _llm_extract(novel_id, content, chapter_no, known_entities, db):
    """调用 LLM 精细提取。

    改造要点（V24.0）：
    1. system_prompt 加严：明示 character/faction/location/artifact 的判定标准，
       明示"地名末字带城/山/谷/门等后缀的是 location 不是 character"，
       明示人际关系端点必须都是 character。
    2. LLM 返回结果通过 LLMExtractionResultSchema 强校验，过滤掉非法/低置信/类型不符条目。
    3. 关系端点类型再用 _is_relation_type_compatible 二次兜底，杜绝地名进入人际关系。
    """
    from app.core.llm_helper import call_llm
    from app.schemas import (
        validate_extraction_result,
        validate_entities,
        validate_relationships,
        MIN_CONFIDENCE,
    )
    text_slice = content[:MAX_CONTEXT_CHARS]
    entity_names = list(set(e["name"] for e in known_entities.values()))[:MAX_ENTITIES_IN_PROMPT]
    entity_context = "、".join(entity_names)

    cursor = await db.execute(
        """SELECT r.predicate, r.label, e1.name, e2.name FROM world_relationships r
        JOIN world_entities e1 ON r.source_id=e1.id JOIN world_entities e2 ON r.target_id=e2.id
        WHERE r.novel_id=? AND r.status='active' ORDER BY r.weight DESC LIMIT ?""",
        (novel_id, MAX_RELATIONS_IN_PROMPT),
    )
    rel_rows = await cursor.fetchall()
    rel_context = "\n".join(f"- {r[2]}->{r[3]}: {r[1]}({r[0]})" for r in rel_rows)

    system_prompt = get_prompt("world_incremental_extractor_system", """你是小说世界观分析引擎。从章节文本中提取实体和关系。

【输出强制要求 - 最重要】
你的响应必须直接以 { 开头,以 } 结尾。输出纯JSON对象。
严禁输出任何分析、解释、思考、前言、markdown标记(如 ```json)或其他非JSON文字。
严禁说"让我分析"或"用户要求"等对话性文字。直接输出JSON。

【实体类型判定规则】
- character（人物）：必须有人的特征（说话/动作/情感/称谓），姓名通常为2-4字中文，首字为姓氏。
- location（地点）：地名通常以"城/谷/山/门/宗/阁/殿/宫/国/州/郡/岛/湖/河/关/营/塔/寺/院/林/海/漠/原/峡/渊/境/界/域/镇/村/寨/池"结尾。末字是这些后缀的【必须】判为 location，禁止判为 character（如"锦城""青云山""天罗宗"）。
- faction（阵营/势力）：组织/门派/势力名，如"青云门""司耀厅""第七大队"。
- artifact（法宝/物品）：法宝/兵器/灵物，如"诛仙剑""乾坤圈"。
- event（事件）：重大事件，如"封神之战""天地大劫"。
- concept（概念/境界）：修炼境界/抽象概念，如"觉境""金丹期"。

【关系判定规则】
- 人际关系（parent_of/child_of/mentor_of/disciple_of/spouse_of/enemy_of/ally_of/killed_by）：source 和 target 【必须都是 character】。地名/门派/物品不得作为人际关系端点。
- 空间关系（located_in/contains/adjacent_to）：至少一方必须是 location 或 faction。
- 关系谓词白名单：parent_of, child_of, mentor_of, disciple_of, spouse_of, enemy_of, ally_of, leader_of, member_of, located_in, owns, killed_by, related_to。

【质量要求】
- 只提取文本中【明确提及】的实体和关系，禁止脑补/猜测。
- 不确定的条目 confidence 给 0.3-0.6（会被自动过滤），确定的给 0.8-0.95。
- 禁止将"只见/但见/怒吼/怎么/没人"等叙事片段/副词当作实体名。
- 禁止将代词/虚词开头（我/你/他/这/那/谁/没/不/就）的词当作实体名。

输出格式（直接以{开头,不要任何其他文字）：
{"entities":[{"name":"...","type":"character|faction|location|artifact|event|concept","aliases":[],"summary":"...","confidence":0.0-1.0}],"relationships":[{"source":"...","target":"...","predicate":"...","label":"...","polarity":"positive|negative|neutral|mixed","weight":1-10,"valid_from_chapter":N,"confidence":0.0-1.0,"evidence":{"quote":"原文","paragraph_index":null}}]}"""
)
    user_prompt = f"已知实体：{entity_context}\n已知关系：\n{rel_context or '（无）'}\n当前：第{chapter_no}章\n正文：\n{text_slice}\n\n请直接输出JSON,不要任何分析或解释:"

    # LongCat-2.0 是推理模型,有时会在 reasoning_content 中消耗大量 token 导致 content 为空。
    # 解决方案:1) max_tokens=16384(推理~7K + JSON~9K,充足且不超时)
    #          2) 添加重试逻辑(LongCat 非确定性,重试通常能成功)
    # 注:8192 时推理耗尽 token,content 为空;65536 时推理过长导致 HTTP 超时(>300s);16384 是最佳平衡点
    MAX_RETRIES = 2
    data = None
    for attempt in range(MAX_RETRIES):
        try:
            result_str = await call_llm(
                messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
                temperature=0.1, max_tokens=16384, feature_domain="world_extraction", novel_id=novel_id,
            )
            data = _parse_llm_json(result_str)
            if data:
                break
            if attempt < MAX_RETRIES - 1:
                logger.warning(
                    f"[世界观提取] LLM 返回空数据(尝试 {attempt+1}/{MAX_RETRIES}),重试中... "
                    f"novel={novel_id} ch={chapter_no} result_len={len(result_str) if result_str else 0}"
                )
            else:
                logger.warning(
                    f"[世界观提取] LLM 返回空数据(已重试 {MAX_RETRIES} 次) novel={novel_id} ch={chapter_no} "
                    f"result_len={len(result_str) if result_str else 0}"
                )
        except Exception as call_err:
            if attempt < MAX_RETRIES - 1:
                logger.warning(f"[世界观提取] LLM 调用异常(尝试 {attempt+1}/{MAX_RETRIES}),重试: {call_err}")
            else:
                logger.error(f"[世界观提取] LLM 调用失败: {call_err}", exc_info=True)
                return [], []

    if not data:
        return [], []

    # Pydantic Schema 级强校验：过滤非法/低置信条目（满足 workspace rule 3）
    # validate_extraction_result 内部已对每条做 confidence>=MIN_CONFIDENCE 过滤
    try:
        entities, relationships = validate_extraction_result(data)
    except Exception as schema_err:
        logger.warning(f"[世界观提取] Schema 校验异常,降级逐条过滤: {schema_err}")
        entities = validate_entities(data.get("entities", []))
        relationships = validate_relationships(data.get("relationships", []))

    # 关系端点类型二次校验：用已知实体类型 + 本章实体类型做兜底
    type_index: Dict[str, str] = {}
    for name, info in known_entities.items():
        type_index[name] = info.get("type") or "character"
    for ent in entities:
        type_index[ent.get("name", "")] = ent.get("type") or "character"

    relationships = [
        rel for rel in relationships
        if _is_relation_type_compatible(
            rel.get("predicate", ""),
            type_index.get(rel.get("source", ""), "character"),
            type_index.get(rel.get("target", ""), "character"),
        )
    ]

    # 高置信门禁：低于 MIN_CONFIDENCE 的不输出
    entities = [e for e in entities if e.get("confidence", 0) >= MIN_CONFIDENCE]
    relationships = [r for r in relationships if r.get("confidence", 0) >= MIN_CONFIDENCE]

    logger.info(
        f"[世界观提取] LLM 提取完成 novel={novel_id} ch={chapter_no}: "
        f"entities={len(entities)} relationships={len(relationships)} (经Schema+类型+置信度三重过滤)"
    )
    return entities, relationships


def _merge_entities(local, llm):
    merged: Dict[str, Dict] = {}
    for ent in local + llm:
        name = ent.get("name", "")
        if not name:
            continue
        if name not in merged or ent.get("confidence", 0) > merged[name].get("confidence", 0):
            merged[name] = ent
    return list(merged.values())


def _merge_relations(local, llm):
    merged: Dict[str, Dict] = {}
    for rel in local + llm:
        key = f"{rel.get('source')}|{rel.get('target')}|{rel.get('predicate')}"
        if key not in merged or rel.get("confidence", 0) > merged[key].get("confidence", 0):
            merged[key] = rel
    return list(merged.values())


async def _create_proposal(db, novel_id, chapter_id, proposal_type, payload, confidence):
    await db.execute(
        "INSERT INTO world_change_proposals (novel_id, chapter_id, proposal_type, payload_json, confidence, status) VALUES (?,?,?, ?,?,'pending')",
        (novel_id, chapter_id, proposal_type, json.dumps(payload, ensure_ascii=False), confidence),
    )
    await db.commit()


async def _update_job_progress(db, job_id, progress):
    await db.execute("UPDATE world_extraction_jobs SET progress=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (progress, job_id))
    await db.commit()


def _predicate_polarity(predicate):
    if predicate in {"parent_of", "child_of", "mentor_of", "disciple_of", "spouse_of", "ally_of", "member_of", "leader_of"}:
        return "positive"
    if predicate in {"enemy_of", "killed_by"}:
        return "negative"
    return "neutral"


def _avg_confidence(items):
    if not items:
        return 0.0
    return sum(i.get("confidence", 0.5) for i in items) / len(items)


def _parse_llm_json(text):
    """从 LLM 返回文本中提取 JSON 对象。
    LongCat 等模型可能在 JSON 前后添加推理文字,此函数用大括号配对法提取最外层 JSON。
    """
    if not text:
        return {}
    text = text.strip()

    # 去除 markdown 代码块标记
    if text.startswith("```"):
        lines = [l for l in text.split("\n") if not l.strip().startswith("```")]
        text = "\n".join(lines).strip()

    # 尝试1:整个文本就是合法JSON
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        logger.debug("[WorldIncremental] Suppressed: %s", exc)

    # 尝试2:用大括号配对法找到最外层 { ... } 块
    # (比简单的 find/rfind 更可靠,能处理嵌套大括号和文本中的零散大括号)
    start = text.find("{")
    if start < 0:
        return {}

    depth = 0
    in_string = False
    escape = False
    json_end = -1

    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                json_end = i
                break

    if json_end > start:
        candidate = text[start:json_end + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            # 尝试3:寻找下一个 { 块(可能有多个)
            remaining = text[json_end + 1:]
            next_start = remaining.find("{")
            if next_start >= 0:
                return _parse_llm_json(remaining[next_start:])

    return {}


def _safe_json(raw, default):
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


# ============================================================================
# 阶段2：后台批量 LLM 深度提取（性能优化）
#
# 与阶段1（world_fast_extractor.fast_extract_all）配合：
#   - 阶段1 秒级铺底（规则提取），用户立即看到基础图谱
#   - 阶段2 后台深度精炼（LLM），渐进式丰富实体和关系
#
# 性能策略：
#   1. 章节摘要（前500字+末200字）替代全文，单批 token 消耗降低 ~80%
#   2. 5章/批合并请求，减少 LLM 调用次数 5 倍
#   3. 10路并发，充分利用 LLM 连接池
#   4. 进度追踪写入 world_extraction_jobs（chapter_id=0 哨兵行），前端轮询
# ============================================================================

# 批量提取配置
BATCH_LLM_CHAPTERS_PER_BATCH = 5    # 每批合并章节数
BATCH_LLM_CONCURRENCY = 10          # 最大并发批次数
BATCH_LLM_SUMMARY_HEAD = 500        # 摘要取章节前N字
BATCH_LLM_SUMMARY_TAIL = 200        # 摘要取章节末N字

# 批量任务哨兵：world_extraction_jobs 表中 chapter_id=0, content_hash='batch' 的行代表整本批量任务
_BATCH_SENTINEL_CHAPTER_ID = 0
_BATCH_SENTINEL_HASH = "batch"


async def batch_llm_extract(novel_id: str) -> Dict[str, Any]:
    """后台批量 LLM 深度提取：章节摘要分批 + 高并发 + 增量落库 + 进度追踪。

    本函数应通过 asyncio.create_task 在后台运行（API 层秒回）。

    流程：
    1. 创建/更新批量任务哨兵行（chapter_id=0），状态=running
    2. 加载全部章节，生成摘要（前500+末200字）
    3. 按 5章/批 分组，10路并发处理
    4. 每批：合并摘要文本 -> _llm_extract -> 净化 -> 直接落库高置信结果
    5. 每完成一批更新进度
    6. 全部完成后标记 completed

    Args:
        novel_id: 小说ID

    Returns:
        {"chapters": N, "batches": M, "entities": E, "relations": R}
    """
    import time as _time
    t0 = _time.time()
    logger.info(f"[批量LLM提取] 开始 novel={novel_id}")

    db = await get_standalone_db()
    try:
        # 1. 创建/更新哨兵行
        job_id = await _get_or_create_batch_job(db, novel_id)

        # 2. 检查是否已有批量任务在运行
        cursor = await db.execute(
            "SELECT status FROM world_extraction_jobs WHERE id = ?",
            (job_id,),
        )
        row = await cursor.fetchone()
        if row and row[0] == "running":
            logger.info(f"[批量LLM提取] 已有任务在运行，跳过 novel={novel_id}")
            return {"chapters": 0, "batches": 0, "entities": 0, "relations": 0, "skipped": True}

        await db.execute(
            "UPDATE world_extraction_jobs SET status='running', progress=0.0, error_message=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (job_id,),
        )
        await db.commit()
    finally:
        await db.close()

    try:
        # 3. 加载全部章节
        chapters = await _load_all_chapters_for_batch(novel_id)
        if not chapters:
            logger.info(f"[批量LLM提取] 无章节 novel={novel_id}")
            await _finalize_batch_job(novel_id, "completed", 1.0, {"chapters": 0, "reason": "no_chapters"})
            return {"chapters": 0, "batches": 0, "entities": 0, "relations": 0}

        total_chapters = len(chapters)

        # 未配置模型时直接完成（不阻塞，规则提取已铺底）
        from app.core.llm_helper import has_user_configured_default_model
        if not has_user_configured_default_model():
            logger.info(f"[批量LLM提取] 未配置默认模型，跳过LLM novel={novel_id}")
            await _finalize_batch_job(novel_id, "completed", 1.0, {"chapters": total_chapters, "reason": "no_model"})
            return {"chapters": total_chapters, "batches": 0, "entities": 0, "relations": 0}

        # 4. 生成章节摘要
        summaries = [
            (ch_no, _generate_chapter_summary(content))
            for (ch_no, content) in chapters
        ]

        # 5. 分批
        batches = [
            summaries[i: i + BATCH_LLM_CHAPTERS_PER_BATCH]
            for i in range(0, len(summaries), BATCH_LLM_CHAPTERS_PER_BATCH)
        ]
        total_batches = len(batches)

        # 6. 高并发处理（每 CONCURRENCY 个批次为一组）
        sem = asyncio.Semaphore(BATCH_LLM_CONCURRENCY)
        done_batches = 0
        total_entities = 0
        total_relations = 0

        async def process_one_batch(batch: List[Tuple[int, str]]) -> Tuple[int, int]:
            """处理单个批次：合并摘要 -> LLM提取 -> 净化 -> 落库。返回 (entities, relations) 落库数。"""
            async with sem:
                # 合并摘要文本
                combined = "\n\n".join(
                    f"第{s[0]}章摘要:\n{s[1]}" for s in batch
                )
                first_chapter_no = batch[0][0]

                # 加载已知实体 + LLM 提取（共用同一 db 连接，避免泄漏）
                batch_db = await get_standalone_db()
                try:
                    known_entities = await _load_known_entities(batch_db, novel_id)
                    # LLM 提取（复用现有 _llm_extract，内部已有重试+Schema校验+类型校验）
                    llm_entities, llm_relations = await _llm_extract(
                        novel_id, combined, first_chapter_no, known_entities, batch_db
                    )
                finally:
                    await batch_db.close()

                # 净化：实体类型纠正 + 置信度门禁
                from app.schemas import MIN_CONFIDENCE
                purified_entities: List[Dict] = []
                for ent in llm_entities:
                    name = ent.get("name", "")
                    etype = ent.get("type", "character")
                    if etype == "character" and name and name[-1] in LOCATION_SUFFIXES:
                        ent["type"] = "location"
                    if ent.get("confidence", 0) < MIN_CONFIDENCE:
                        continue
                    purified_entities.append(ent)

                # 净化：关系端点类型校验
                type_index: Dict[str, str] = {}
                for name, info in known_entities.items():
                    type_index[name] = info.get("type") or "character"
                for ent in purified_entities:
                    type_index[ent.get("name", "")] = ent.get("type") or "character"

                purified_relations: List[Dict] = []
                for rel in llm_relations:
                    if rel.get("confidence", 0) < MIN_CONFIDENCE:
                        continue
                    if not _is_relation_type_compatible(
                        rel.get("predicate", ""),
                        type_index.get(rel.get("source", ""), "character"),
                        type_index.get(rel.get("target", ""), "character"),
                    ):
                        continue
                    purified_relations.append(rel)

                # v4.1 #22 P1 缝合: FactValidator 业务语义校验（批量路径同样生效）
                from app.services.fact_validator import validate_extraction as _fact_validate
                purified_entities, purified_relations, _ = _fact_validate(
                    purified_entities, purified_relations
                )

                # 直接落库高置信实体（confidence>=0.9）
                name_to_id: Dict[str, int] = {}
                from app.services.world_engine import upsert_entity, upsert_relationship
                ent_count = 0
                for ent in purified_entities:
                    if ent.get("confidence", 0) < 0.9:
                        continue
                    try:
                        eid = await upsert_entity(
                            novel_id, ent["name"], ent.get("type", "character"),
                            {**ent, "provenance": "ai_batch", "user_confirmed": 0,
                             "source_chapters": [s[0] for s in batch],
                             "last_seen_chapter": batch[-1][0]},
                        )
                        name_to_id[ent["name"]] = eid
                        ent_count += 1
                    except Exception as e:
                        logger.warning(f"[批量LLM提取] 实体落库失败 {ent.get('name')}: {e}")

                # 补全已知实体ID映射
                for name, info in known_entities.items():
                    if info.get("id") and name not in name_to_id:
                        name_to_id[name] = info["id"]

                # 直接落库高置信关系（confidence>=0.9）
                rel_count = 0
                for rel in purified_relations:
                    if rel.get("confidence", 0) < 0.9:
                        continue
                    src_id = name_to_id.get(rel.get("source", ""))
                    tgt_id = name_to_id.get(rel.get("target", ""))
                    if not src_id or not tgt_id:
                        continue
                    try:
                        await upsert_relationship(
                            novel_id, src_id, tgt_id,
                            rel.get("predicate", "related_to"),
                            rel.get("label", ""),
                            {**rel, "provenance": "ai_batch", "user_confirmed": 0,
                             "valid_from_chapter": rel.get("valid_from_chapter", first_chapter_no)},
                            [rel.get("evidence", {})] if rel.get("evidence") else None,
                        )
                        rel_count += 1
                    except Exception as e:
                        logger.warning(f"[批量LLM提取] 关系落库失败: {e}")

                return ent_count, rel_count

        # 分组并发执行（每组 CONCURRENCY 个批次）
        for group_start in range(0, total_batches, BATCH_LLM_CONCURRENCY):
            group = batches[group_start: group_start + BATCH_LLM_CONCURRENCY]
            results = await asyncio.gather(
                *[process_one_batch(b) for b in group],
                return_exceptions=True,
            )
            for r in results:
                if isinstance(r, Exception):
                    logger.warning(f"[批量LLM提取] 批次异常 novel={novel_id}: {r}")
                    continue
                total_entities += r[0]
                total_relations += r[1]

            done_batches += len(group)
            progress = done_batches / total_batches
            await _update_batch_progress(novel_id, progress)
            logger.info(
                f"[批量LLM提取] 进度 novel={novel_id}: {done_batches}/{total_batches} 批 "
                f"({done_batches * BATCH_LLM_CHAPTERS_PER_BATCH}/{total_chapters}章), "
                f"累计实体={total_entities} 关系={total_relations}"
            )

        # v4.1 #21 P1 缝合: 全书级关系类型冲突消解（血缘锁定 + 频次投票）
        # AI-Reader-V2 entity_aggregator: 批量提取完成后, 对同一实体对的
        # 冲突关系类型做血缘锁定(≥3章证据) / 频次投票, 落败关系软删除。
        try:
            from app.services.lineage_lock import resolve_novel_relationship_conflicts
            lineage_stats = await resolve_novel_relationship_conflicts(novel_id)
            logger.info(f"[批量LLM提取] 血缘锁定消解 novel={novel_id}: {lineage_stats}")
        except Exception as lineage_err:
            logger.warning(f"[批量LLM提取] 血缘锁定消解失败 novel={novel_id}: {lineage_err}")

        elapsed = round(_time.time() - t0, 2)
        summary = {
            "chapters": total_chapters,
            "batches": total_batches,
            "entities": total_entities,
            "relations": total_relations,
            "elapsed_seconds": elapsed,
        }
        await _finalize_batch_job(novel_id, "completed", 1.0, summary)
        logger.info(f"[批量LLM提取] 完成 novel={novel_id}: {summary}")
        return summary

    except Exception as e:
        logger.error(f"[批量LLM提取] 失败 novel={novel_id}: {e}", exc_info=True)
        await _finalize_batch_job(novel_id, "failed", 0.0, {"error": str(e)[:500]})
        raise


async def _load_all_chapters_for_batch(novel_id: str) -> List[Tuple[int, str]]:
    """加载全部章节 (chapter_no, content)。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT chapter_number, content FROM chapters "
            "WHERE novel_id = ? AND content IS NOT NULL AND TRIM(content) != '' "
            "ORDER BY chapter_number",
            (novel_id,),
        )
        rows = await cursor.fetchall()
        return [(row[0] or 0, row[1] or "") for row in rows]
    finally:
        await db.close()


def _generate_chapter_summary(content: str) -> str:
    """生成章节摘要：前500字 + ... + 末200字，大幅降低 token 消耗。"""
    if len(content) <= BATCH_LLM_SUMMARY_HEAD + BATCH_LLM_SUMMARY_TAIL:
        return content
    return (
        content[:BATCH_LLM_SUMMARY_HEAD]
        + "\n...(中间略)...\n"
        + content[-BATCH_LLM_SUMMARY_TAIL:]
    )


async def _get_or_create_batch_job(db, novel_id: str) -> int:
    """获取或创建批量任务哨兵行（chapter_id=0, content_hash='batch'）。返回 job_id。"""
    cursor = await db.execute(
        "SELECT id FROM world_extraction_jobs WHERE novel_id=? AND chapter_id=? AND content_hash=?",
        (novel_id, _BATCH_SENTINEL_CHAPTER_ID, _BATCH_SENTINEL_HASH),
    )
    existing = await cursor.fetchone()
    if existing:
        return existing[0]
    cursor = await db.execute(
        "INSERT INTO world_extraction_jobs (novel_id, chapter_id, content_hash, mode, status, progress) "
        "VALUES (?, ?, ?, 'batch_llm', 'running', 0.0)",
        (novel_id, _BATCH_SENTINEL_CHAPTER_ID, _BATCH_SENTINEL_HASH),
    )
    await db.commit()
    return cursor.lastrowid


async def _update_batch_progress(novel_id: str, progress: float):
    """更新批量任务进度（0.0~1.0）。"""
    db = await get_standalone_db()
    try:
        await db.execute(
            "UPDATE world_extraction_jobs SET progress=?, updated_at=CURRENT_TIMESTAMP "
            "WHERE novel_id=? AND chapter_id=? AND content_hash=?",
            (progress, novel_id, _BATCH_SENTINEL_CHAPTER_ID, _BATCH_SENTINEL_HASH),
        )
        await db.commit()
    finally:
        await db.close()


async def _finalize_batch_job(novel_id: str, status: str, progress: float, summary: Dict):
    """完成批量任务：更新状态、进度、摘要。"""
    db = await get_standalone_db()
    try:
        await db.execute(
            "UPDATE world_extraction_jobs SET status=?, progress=?, result_summary_json=?, updated_at=CURRENT_TIMESTAMP "
            "WHERE novel_id=? AND chapter_id=? AND content_hash=?",
            (status, progress, json.dumps(summary, ensure_ascii=False),
             novel_id, _BATCH_SENTINEL_CHAPTER_ID, _BATCH_SENTINEL_HASH),
        )
        await db.commit()
    finally:
        await db.close()


async def get_batch_progress(novel_id: str) -> Dict[str, Any]:
    """查询批量提取进度（供 API 层轮询）。

    Returns:
        {"status": "idle|running|completed|failed", "percentage": 0-100,
         "entities": N, "relations": M, "elapsed_seconds": float}
    """
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT status, progress, result_summary_json, error_message, updated_at "
            "FROM world_extraction_jobs WHERE novel_id=? AND chapter_id=? AND content_hash=?",
            (novel_id, _BATCH_SENTINEL_CHAPTER_ID, _BATCH_SENTINEL_HASH),
        )
        row = await cursor.fetchone()
        if not row:
            return {"status": "idle", "percentage": 0, "entities": 0, "relations": 0}

        status, progress, summary_json, error_msg, _updated = row
        summary = _safe_json(summary_json, {}) if summary_json else {}
        return {
            "status": status or "idle",
            "percentage": round((progress or 0) * 100, 1),
            "entities": summary.get("entities", 0),
            "relations": summary.get("relations", 0),
            "batches": summary.get("batches", 0),
            "chapters": summary.get("chapters", 0),
            "elapsed_seconds": summary.get("elapsed_seconds", 0),
            "error": error_msg,
        }
    finally:
        await db.close()
