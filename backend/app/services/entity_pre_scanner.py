"""
实体预扫描服务（v4.1 #15 P1 缝合）

来源: AI-Reader-V2 backend/src/services/entity_pre_scanner.py
（jieba + n-gram + 对话/命名/后缀正则 + LLM 分类, 全管线仅 1 处 LLM）

职责（单一职责）:
- 全书级预扫描: 在 SER 提取前, 扫描全部章节产出候选实体词典 (entity_dictionary)
- Phase 1（统计扫描, 0 token）: jieba 词性 + n-gram 频次 + 对话归属 + 命名/后缀正则
- Phase 2（LLM 分类, 可选）: 对低置信候选做 LLM 类型分类（真实权重缺失时 BLOCKED, 代码路径完整）

与现有链路关系:
- 预扫描词典 → world_incremental_extractor / world_fast_extractor 的 known_entities 种子
- 输出写入 entity_dictionary 表（幂等 upsert）
- 不直接落库 world_entities（预扫描只是候选, 由 SER 提取阶段确认）
"""
import asyncio
import json
import logging
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from app.core.database import get_standalone_db
from app.services.fact_validator import (
    classify_location_tier,
    is_generic_name,
    is_likely_location,
    is_nickname_or_title,
    pick_canonical,
)
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

# ============ 常量 ============

# 候选实体最小频次（全书级, 低于此值不进入词典）
MIN_FREQUENCY = 3
# 单次预扫描最大候选数（防止词典膨胀）
MAX_CANDIDATES = 300
# 并发批次大小
_BATCH_SIZE = 20

# 常见姓氏（单姓，10-3 补充小说高频缺失姓：萧/楚/洛/祁/燕/凌/慕/岳/章/易/关/华/卓/纪/康/童/荣/温/裴/阎）
# 注意：与 world_incremental_extractor._SURNAMES 必须保持同步（双份副本，防 import 循环）
_SURNAMES = set("李王张刘陈杨黄赵周吴徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦傅方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤"
                "萧楚洛祁燕凌慕岳章易关华卓纪康童荣温裴阎单舒") | {
    # v4.1 #15 补充: 猪八戒场景里 孙悟空一头一尾两个角色的姓均为稀有姓,
    # 不进列表会导致对话归属对"猪八戒"漏检; 这里以包含形式补充, 不收任何单
    # 字族氏以外的不安全别名词。
    "猪",
}

# 复姓（前两字命中即为姓氏开头，与 world_incremental_extractor 同步）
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

# 对话归属正则: "XX说/道/问/答/喊" 前的人名
# 非贪婪 {2,4}? + 长后缀优先：避免"萧炎沉声道"被贪婪量词截成"萧炎沉声"
_DIALOGUE_RE = re.compile(r'([\u4e00-\u9fff]{2,4}?)(?:沉声道|低声道|冷声道|说|道|问|答|喊|叫|喝|叹|笑|怒|惊)')

# 命名正则: 姓氏 + 1-2 字名（2-4 字）
_NAME_RE = re.compile(r'([\u4e00-\u9fff]{2,4})')

# 地点后缀（与 world_incremental_extractor.LOCATION_SUFFIXES 同源）
_LOCATION_SUFFIXES = frozenset(
    "城谷山门宗阁殿宫国州郡岛湖河关营塔寺院林海漠原峡渊境界域镇村寨池"
    "峰岭岳崖岩坡江洋湾港堡庙观"
)

# 泛称/亲属（复用 fact_validator 规则, 此处仅做快速预筛）
_GENERIC = frozenset(
    "众人 大家 人们 百姓 民众 群众 路人 那人 此人 某人 他人 旁人 别人 人家 自己 "
    "老人 老者 少年 青年 中年 女子 男子 姑娘 小伙 小孩 孩子 孩童 婴儿 壮汉 大汉 "
    "汉子 小厮 丫鬟 仆人 下人 侍卫 护卫 士兵 将士 官兵 群妖 众妖 小妖 妖怪 妖兽 "
    "魔兽 灵兽 神兽 凡人 修士 武者 妈妈 爸爸 母亲 父亲 哥哥 姐姐 弟弟 妹妹 爷爷 "
    "奶奶 叔叔 阿姨 舅舅 姑姑 儿子 女儿 丈夫 妻子 师父 师傅 徒弟 弟子 恩人 仇人 "
    "情人 恋人 老伴".split()
)


# ============ Phase 1: 统计扫描 ============

def _scan_chapter(content: str, chapter_no: int) -> Dict[str, Dict[str, Any]]:
    """单章统计扫描: jieba 词性 + n-gram + 对话归属 + 命名/后缀正则。

    返回 {name: {name, type, frequency, chapter_no, source}}
    """
    candidates: Dict[str, Dict[str, Any]] = {}

    def _bump(name: str, etype: str, source: str, weight: int = 1) -> None:
        if not name or len(name) < 2 or len(name) > 6:
            return
        if name in _GENERIC:
            return
        if not all('\u4e00' <= c <= '\u9fff' for c in name):
            return
        if name in candidates:
            candidates[name]["frequency"] += weight
            return
        candidates[name] = {
            "name": name, "type": etype, "frequency": weight,
            "chapter_no": chapter_no, "source": source,
        }

    # 1. jieba 词性标注（nr=人名, ns=地名, nt=机构）
    try:
        import jieba.posseg as pseg
        for word, flag in pseg.cut(content):
            if len(word) < 2 or len(word) > 4:
                continue
            if flag == "nr" and _starts_with_surname(word):
                etype = "location" if word[-1] in _LOCATION_SUFFIXES else "character"
                _bump(word, etype, "jieba")
            elif flag == "ns":
                _bump(word, "location", "jieba")
            elif flag == "nt":
                _bump(word, "faction", "jieba")
    except ImportError as exc:
        logger.debug("[entity_pre_scanner] Suppressed: %s", exc)

    # 2. 对话归属正则（"XX说/道" 前的人名）
    for m in _DIALOGUE_RE.finditer(content):
        name = m.group(1)
        if _starts_with_surname(name):
            _bump(name, "character", "dialogue")

    # 3. n-gram 频次（2-4 字窗口, 统计高频词）
    freq: Counter = Counter()
    for m in _NAME_RE.finditer(content):
        w = m.group(1)
        if _starts_with_surname(w):
            freq[w] += 1
    for name, count in freq.items():
        if count >= 2 and name not in candidates:
            etype = "location" if name[-1] in _LOCATION_SUFFIXES else "character"
            _bump(name, etype, "ngram", weight=count)

    return candidates


async def _load_all_chapters(novel_id: str) -> List[Tuple[int, str]]:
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


def _aggregate_candidates(
    chapter_results: List[Dict[str, Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """跨章节聚合候选: 频次累加 + 类型投票 + 置信度计算。"""
    merged: Dict[str, Dict[str, Any]] = {}
    for chapter_cands in chapter_results:
        for name, info in chapter_cands.items():
            if name not in merged:
                merged[name] = {
                    "name": name, "type": info["type"], "frequency": 0,
                    "type_votes": Counter(), "last_seen_chapter": 0,
                    "sources": set(),
                }
            merged[name]["frequency"] += info["frequency"]
            merged[name]["type_votes"][info["type"]] += 1
            merged[name]["last_seen_chapter"] = max(
                merged[name]["last_seen_chapter"], info["chapter_no"]
            )
            merged[name]["sources"].add(info["source"])

    results: List[Dict[str, Any]] = []
    for name, agg in merged.items():
        if agg["frequency"] < MIN_FREQUENCY:
            continue
        # 类型投票: 最高票类型胜出
        etype = agg["type_votes"].most_common(1)[0][0]
        # 置信度: 频次归一化（10 次以上接近 1.0）
        confidence = min(0.95, 0.5 + agg["frequency"] / 20)
        results.append({
            "name": name,
            "type": etype,
            "frequency": agg["frequency"],
            "confidence": round(confidence, 2),
            "aliases": [],
            "source": ",".join(sorted(agg["sources"])) or "pre_scan",
            "tier": classify_location_tier(name) if etype == "location" else "",
            "last_seen_chapter": agg["last_seen_chapter"],
        })
    results.sort(key=lambda r: r["frequency"], reverse=True)
    return results[:MAX_CANDIDATES]


async def pre_scan_novel(novel_id: str) -> Dict[str, Any]:
    """全书级实体预扫描（Phase 1 统计扫描, 0 token）。

    流程:
    1. 加载全部章节
    2. 分批并行 _scan_chapter
    3. 跨章节聚合候选（频次 + 类型投票 + 置信度）
    4. 写入 entity_dictionary（幂等 upsert）
    5. 返回统计摘要

    Args:
        novel_id: 小说ID

    Returns:
        {"chapters": N, "candidates": M, "dictionary": K, "elapsed_seconds": float}
    """
    import time as _time
    t0 = _time.time()
    logger.info(f"[实体预扫描] 开始 novel={novel_id}")

    chapters = await _load_all_chapters(novel_id)
    if not chapters:
        logger.info(f"[实体预扫描] 无章节 novel={novel_id}")
        return {"chapters": 0, "candidates": 0, "dictionary": 0, "elapsed_seconds": 0.0}

    # 分批并行扫描
    loop = asyncio.get_event_loop()
    chapter_results: List[Dict[str, Dict[str, Any]]] = []
    for batch_start in range(0, len(chapters), _BATCH_SIZE):
        batch = chapters[batch_start: batch_start + _BATCH_SIZE]
        tasks = [
            loop.run_in_executor(None, _scan_chapter, ch_content, ch_no)
            for (ch_no, ch_content) in batch
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, Exception):
                logger.warning(f"[实体预扫描] 章节扫描异常 novel={novel_id}: {r}")
                continue
            chapter_results.append(r)

    # 聚合候选
    candidates = _aggregate_candidates(chapter_results)

    # 写入 entity_dictionary（幂等 upsert）
    dict_count = await _upsert_dictionary(novel_id, candidates)

    elapsed = round(_time.time() - t0, 2)
    logger.info(
        f"[实体预扫描] 完成 novel={novel_id}: {len(chapters)}章, "
        f"候选={len(candidates)}, 词典={dict_count}, 耗时={elapsed}s"
    )
    return {
        "chapters": len(chapters),
        "candidates": len(candidates),
        "dictionary": dict_count,
        "elapsed_seconds": elapsed,
    }


async def _upsert_dictionary(novel_id: str, candidates: List[Dict[str, Any]]) -> int:
    """幂等写入 entity_dictionary, 返回写入条数。"""
    if not candidates:
        return 0
    db = await get_standalone_db()
    count = 0
    try:
        for cand in candidates:
            try:
                await db.execute(
                    "INSERT INTO entity_dictionary "
                    "(novel_id, name, entity_type, frequency, confidence, aliases, source, tier, last_seen_chapter) "
                    "VALUES (?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(novel_id, name) DO UPDATE SET "
                    "entity_type=excluded.entity_type, frequency=excluded.frequency, "
                    "confidence=excluded.confidence, source=excluded.source, "
                    "tier=excluded.tier, last_seen_chapter=excluded.last_seen_chapter, "
                    "updated_at=CURRENT_TIMESTAMP",
                    (
                        novel_id, cand["name"], cand["type"], cand["frequency"],
                        cand["confidence"], json.dumps(cand.get("aliases", []), ensure_ascii=False),
                        cand.get("source", "pre_scan"), cand.get("tier", ""),
                        cand.get("last_seen_chapter"),
                    ),
                )
                count += 1
            except Exception as e:
                logger.warning(f"[实体预扫描] 词典写入失败 {cand.get('name')}: {e}")
        await db.commit()
    finally:
        await db.close()
    return count


async def load_dictionary_entities(novel_id: str) -> List[Dict[str, Any]]:
    """加载预扫描词典（供 SER 提取阶段作为 known_entities 种子）。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT name, entity_type, frequency, confidence, aliases, tier "
            "FROM entity_dictionary WHERE novel_id=? ORDER BY frequency DESC",
            (novel_id,),
        )
        rows = await cursor.fetchall()
        result = []
        for row in rows:
            try:
                aliases = json.loads(row[4]) if row[4] else []
            except (ValueError, TypeError):
                aliases = []
            result.append({
                "name": row[0], "type": row[1], "frequency": row[2],
                "confidence": row[3], "aliases": aliases, "tier": row[5],
            })
        return result
    finally:
        await db.close()


# ============ Phase 2: LLM 分类（真实权重缺失时 BLOCKED, 代码路径完整） ============

async def classify_with_llm(novel_id: str, candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """对低置信候选做 LLM 类型分类（AI-Reader entity_pre_scanner L649 唯一 LLM 调用）。

    真实 Qwen2.5 1.5B 权重缺失 → 返回原候选（BLOCKED 语义, 不假装已分类）。
    代码链路完整: 一旦 Runtime READY, 此函数即被调用。

    Args:
        novel_id: 小说ID
        candidates: 预扫描候选列表

    Returns:
        分类后的候选列表（LLM 不可用时原样返回）
    """
    from app.core.llm_helper import has_user_configured_default_model
    if not has_user_configured_default_model():
        logger.info("[实体预扫描] 未配置默认模型, 跳过 LLM 分类（Phase 1 统计扫描已铺底）")
        return candidates

    # 仅对低置信候选（confidence < 0.8）做 LLM 分类
    low_conf = [c for c in candidates if c.get("confidence", 0) < 0.8]
    if not low_conf:
        return candidates

    try:
        from app.core.llm_helper import call_llm
        names = [c["name"] for c in low_conf]
        system_prompt = (
            get_prompt("entity_pre_scanner_system", "你是小说实体分类器。对给定名称列表, 判断每个名称的实体类型: "
            "character(人物)/location(地点)/faction(势力)/artifact(物品)/event(事件)/concept(概念)。"
            "地名通常以城/山/谷/门/宗/阁/殿/宫/国/州/郡/岛/湖/河/关/营/塔/寺/院/林/海/漠/原/峡/渊/境/界/域/镇/村/寨结尾。"
            "直接输出JSON: {\"classifications\":[{\"name\":\"...\",\"type\":\"...\"}]}"
)        )
        user_prompt = f"名称列表: {', '.join(names)}\n请直接输出JSON:"
        result_str = await call_llm(
            messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            temperature=0.0, max_tokens=4096, feature_domain="entity_pre_scan", novel_id=novel_id,
        )
        data = _parse_llm_json(result_str)
        type_map = {}
        for item in (data.get("classifications") or []):
            if isinstance(item, dict) and item.get("name") and item.get("type"):
                type_map[item["name"]] = item["type"]
        for c in candidates:
            if c["name"] in type_map:
                c["type"] = type_map[c["name"]]
                c["confidence"] = min(0.95, c.get("confidence", 0.5) + 0.15)
        return candidates
    except Exception as e:
        logger.warning(f"[实体预扫描] LLM 分类失败, 保留统计扫描结果: {e}")
        return candidates


def _parse_llm_json(text: str) -> Dict[str, Any]:
    """从 LLM 返回文本提取 JSON（复用大括号配对法）。"""
    if not text:
        return {}
    text = text.strip()
    if text.startswith("```"):
        lines = [l for l in text.split("\n") if not l.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        logger.debug("[entity_pre_scanner] Suppressed: %s", exc)
    start = text.find("{")
    if start < 0:
        return {}
    depth = 0
    in_string = False
    escape = False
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
                try:
                    return json.loads(text[start:i + 1])
                except json.JSONDecodeError:
                    return {}
    return {}
