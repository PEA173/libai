"""
图谱抽取服务 - 自动从文本中提取实体（人物/阵营/物品/地点）及关系
分块并行提取 + 递归聚合 + 中心性/角色后处理
"""
import asyncio
import json
import logging
from collections import defaultdict
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

EXTRACTOR_SYSTEM_PROMPT_DEFAULT = (
"""你是一位拥有"上帝视角"的文学档案员。请从以下文本片段中提取所有出现的实体及其关系。

【实体类型判定规则（必须严格遵守）】
- person（人物）：必须有人的特征（说话/动作/情感/称谓），姓名通常为2-4字中文，首字为姓氏。
  · 末字为地点后缀（城/谷/山/门/宗/阁/殿/宫/国/州/郡/岛/湖/河/关/营/塔/寺/院/林/海/漠/原/峡/渊/境/界/域/镇/村/寨/池）的【必须】判为 location，禁止判为 person（如"锦城""青云山""天罗宗"）。
  · 禁止将叙事片段当人名：只见/但见/忽见/却见/怒吼/咆哮/低吼/怎么/没人/谁知/还是/刚要/二话不
  · 禁止将代词/虚词开头的词当人名：我/你/他/她/它/这/那/谁/没/不/就/只/又/也/还
  · 禁止将动作后缀结尾的词当人名：说道/问道/笑道/怒道/点头/摇头/一愣/一惊/无语/无奈
- faction（阵营/势力）：组织/门派/势力名，如"青云门""司耀厅""第七大队"。
- location（地点/地名）：地名通常以"城/谷/山/门/宗/阁/殿/宫/国/州/郡/岛/湖/河/关/营/塔/寺/院/林/海/漠/原/峡/渊/境/界/域/镇/村/寨/池"结尾。
- item（物品/法宝）：法宝/兵器/灵物，必须是正式命名（如"诛仙剑""乾坤圈"），禁止用通用名词（如"剑""丹药""灵石"）。

【关系判定规则】
- 人际关系（type=family/social/romance/conflict）：source 和 target 【必须都是 person】。地名/门派/物品不得作为人际关系端点。
- 空间关系（type=locates）：至少一方必须是 location 或 faction。
- 关系类型白名单：family（家庭）、social（社交）、romance（情感）、conflict（冲突）、work（同僚/师徒）、ownership（持有）、locates（位于）。

【质量要求】
- 宁准勿漏：只提取文本中【明确提及】的实体和关系，禁止脑补/猜测。
- 不要为了凑数而提取不确定的实体；不确定的不提取。

输出纯 JSON：
{
  "entities": [
    {"name": "张三", "type": "person", "aliases": ["张哥"], "description": "主角，性格坚毅"}
  ],
  "relationships": [
    {"source": "张三", "target": "青云门", "relation": "拜入", "type": "work", "weight": 8}
  ]
}"""
)

AGGREGATOR_SYSTEM_PROMPT_DEFAULT = (
"""你是一位追求完美的数据归纳专家。请将多组碎片化的实体关系数据合并为一张完整且无损的网络。

合并规则：
1. 实体对齐：极度谨慎地合并同一实体（如"萧云"和"萧师兄"）。不确定时保留两个独立实体。
2. 关系叠加：同一对实体间的多种关系全部保留，累加权重（上限10）。
3. 网络完整性：保留所有孤立节点和所有关系，不得删除任何实体。
4. 最终为每个 entity 增加 centrality_score（0-100，基于连接数估算）和 role（protagonist/antagonist/supporting/minor）。

输出纯 JSON 格式，包含 "entities" 和 "relationships" 列表。"""
)

def _chunk_text(text: str, chunk_size: int = 4000, overlap: int = 800) -> List[str]:
    """按句子边界分块，带重叠"""
    if not text or not text.strip():
        return []
    if len(text) <= chunk_size:
        return [text.strip()]

    chunks = []
    start = 0
    text_len = len(text)
    separators = ['\n\n', '。', '！', '？', '.\n', '!\n', '?\n', '. ', '! ', '? ']

    while start < text_len:
        end = min(start + chunk_size, text_len)
        if end < text_len:
            search_text = text[start:end]
            last_sep = search_text.rfind('\n\n')
            if last_sep != -1 and last_sep > chunk_size * 0.5:
                end = start + last_sep + 2
            else:
                for sep in separators[1:]:
                    last_sep = search_text.rfind(sep)
                    if last_sep != -1 and last_sep > chunk_size * 0.5:
                        end = start + last_sep + len(sep)
                        break

        chunk = text[start:end].strip()
        if chunk and len(chunk) > 10:
            chunks.append(chunk)

        if end >= text_len:
            break
        start = end - overlap

    return chunks


def _normalize_extract(data: Dict[str, Any]) -> Dict[str, Any]:
    """标准化单次提取结果

    V24.0 加严:
    1. person 名末字为地点后缀的纠正为 location
    2. person 名用 character_name_validator 强校验,过滤叙事片段/代词/虚词
    3. 人际关系端点必须都是 person,否则丢弃
    """
    if not data:
        return {"entities": [], "relationships": []}

    # 与 world_incremental_extractor 保持单一来源的地名后缀常量
    _LOCATION_SUFFIXES = frozenset(
        "城谷山门宗阁殿宫国州郡岛湖河关营塔寺院林海漠原峡渊境界域镇村寨池"
    )
    # 人际关系类型:端点必须都是 person
    _PERSON_RELATION_TYPES = frozenset({"family", "social", "romance", "conflict"})

    from app.services.character_name_validator import is_valid_character_name

    entities_raw = data.get("entities") or []
    rels_raw = data.get("relationships") or []

    entity_map: Dict[str, Dict] = {}
    name_set: set = set()
    rejected = 0

    def _norm_name(v: Any) -> Optional[str]:
        if not isinstance(v, str):
            return None
        s = v.strip()
        return s if s else None

    def _normalize_type(raw_type: Any, name: str) -> str:
        """类型归一化:统一 person->person,并纠正地名后缀的 person 为 location。"""
        t = (str(raw_type or "person")).strip().lower()
        # 兼容旧类型名 person/character -> person
        if t in ("person", "character"):
            # 末字为地点后缀的纠正为 location
            if name and name[-1] in _LOCATION_SUFFIXES:
                logger.info(f"[graph_extractor] 纠正实体类型 {name}: person -> location (末字为地点后缀)")
                return "location"
            return "person"
        if t in ("faction", "organization", "group"):
            return "faction"
        if t in ("location", "place"):
            return "location"
        if t in ("item", "artifact", "weapon"):
            return "item"
        return t

    for e in entities_raw:
        if not isinstance(e, dict):
            continue
        name = _norm_name(e.get("name") or e.get("id"))
        if not name:
            continue
        etype = _normalize_type(e.get("type"), name)

        # person 强校验:过滤叙事片段/代词/虚词等非法人名
        if etype == "person" and not is_valid_character_name(name):
            rejected += 1
            logger.info(f"[graph_extractor] 拒绝非法人名: {name!r}")
            continue

        if name not in entity_map:
            entity_map[name] = {
                "name": name,
                "type": etype,
                "aliases": [],
                "description": (e.get("description") or "").strip(),
            }
            name_set.add(name)
        else:
            desc = (e.get("description") or "").strip()
            if desc and desc not in entity_map[name]["description"]:
                entity_map[name]["description"] = (
                    (entity_map[name]["description"] + " " + desc).strip()
                )
        aliases_raw = e.get("aliases") or []
        if isinstance(aliases_raw, str):
            aliases_raw = [aliases_raw]
        for a in aliases_raw:
            a_clean = _norm_name(a)
            if a_clean and a_clean != name and a_clean not in entity_map[name]["aliases"]:
                entity_map[name]["aliases"].append(a_clean)

    if rejected:
        logger.info(f"[graph_extractor] _normalize_extract 拒绝非法人名 {rejected} 条")

    norm_rels = []
    for r in rels_raw:
        if not isinstance(r, dict):
            continue
        src = _norm_name(r.get("source"))
        tgt = _norm_name(r.get("target"))
        if not src or not tgt or src == tgt:
            continue
        rtype = (r.get("type") or "social").strip().lower()
        relation = (r.get("relation") or "互动").strip()
        try:
            weight = max(1, min(int(r.get("weight") or 1), 10))
        except (ValueError, TypeError):
            weight = 1
        evidence = (r.get("evidence") or "").strip() or None

        if src not in entity_map:
            entity_map[src] = {"name": src, "type": "person", "aliases": [], "description": ""}
        if tgt not in entity_map:
            entity_map[tgt] = {"name": tgt, "type": "person", "aliases": [], "description": ""}

        # 人际关系端点类型校验:family/social/romance/conflict 的两端必须都是 person
        if rtype in _PERSON_RELATION_TYPES:
            src_type = entity_map[src].get("type", "person")
            tgt_type = entity_map[tgt].get("type", "person")
            if src_type != "person" or tgt_type != "person":
                logger.info(
                    f"[graph_extractor] 丢弃类型不符的人际关系 {rtype}: "
                    f"{src}({src_type})->{tgt}({tgt_type}) 非 person"
                )
                continue

        norm_rels.append({
            "source": src, "target": tgt,
            "relation": relation, "type": rtype,
            "weight": weight, "evidence": evidence,
        })

    return {"entities": list(entity_map.values()), "relationships": norm_rels}


def _fast_merge(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """代码级快速合并（不调 LLM）"""
    merged_entities: Dict[str, Dict] = {}
    alias_to_name: Dict[str, str] = {}
    merged_rels: Dict[tuple, Dict] = {}

    for r in results:
        for e in r.get("entities", []):
            name = e.get("name")
            if not name:
                continue
            target_name = alias_to_name.get(name, name)
            if target_name not in merged_entities:
                merged_entities[target_name] = {
                    "name": target_name,
                    "type": e.get("type", "person"),
                    "aliases": set(e.get("aliases", [])),
                    "description": e.get("description", ""),
                }
            else:
                existing = merged_entities[target_name]
                desc = e.get("description", "")
                if desc and desc not in existing["description"]:
                    existing["description"] = (existing["description"] + " " + desc).strip()
                existing["aliases"].update(e.get("aliases", []))
            for alias in merged_entities[target_name]["aliases"]:
                alias_to_name[alias] = target_name
            alias_to_name[name] = target_name

    for r in results:
        for rel in r.get("relationships", []):
            src = alias_to_name.get(rel.get("source"), rel.get("source"))
            tgt = alias_to_name.get(rel.get("target"), rel.get("target"))
            if not src or not tgt or src == tgt:
                continue
            rtype = (rel.get("type") or "social").lower()
            key = tuple(sorted([src, tgt])) + (rtype,)
            weight = rel.get("weight") or 1
            try:
                weight = int(weight)
            except (ValueError, TypeError):
                weight = 1

            if key not in merged_rels:
                merged_rels[key] = {
                    "source": src, "target": tgt,
                    "relation": rel.get("relation") or "互动",
                    "type": rtype,
                    "weight": min(weight, 10),
                    "evidence": [rel.get("evidence")] if rel.get("evidence") else [],
                }
            else:
                m = merged_rels[key]
                m["weight"] = min((m.get("weight") or 1) + weight, 10)
                ev = rel.get("evidence")
                if ev and ev not in m["evidence"]:
                    m["evidence"].append(ev)
                rname = rel.get("relation") or "互动"
                if rname != m["relation"] and rname not in m["relation"]:
                    m["relation"] += "、" + rname

    final_entities = []
    for e in merged_entities.values():
        e["aliases"] = list(e["aliases"])
        final_entities.append(e)

    final_rels = []
    for rel in merged_rels.values():
        rel["evidence"] = " | ".join(rel["evidence"][:3])
        final_rels.append(rel)

    return {"entities": final_entities, "relationships": final_rels}


async def _recursive_aggregate(
    results: List[Dict[str, Any]],
    llm_call_fn: Callable[[str, str], Awaitable[Dict[str, Any]]],
) -> Dict[str, Any]:
    """递归分层聚合 — 默认使用快速合并，仅在结果数少且存在模糊合并时调用LLM"""
    if not results:
        return {"entities": [], "relationships": []}
    if len(results) == 1:
        return results[0]

    if len(results) > 20:
        merged_batches = []
        for i in range(0, len(results), 8):
            merged_batches.append(_fast_merge(results[i:i + 8]))
        results = merged_batches

    if len(results) < 4 and _has_ambiguous_merges(results):
        try:
            combined = json.dumps(results, ensure_ascii=False)
            return await llm_call_fn(get_prompt("aggregator_system", AGGREGATOR_SYSTEM_PROMPT_DEFAULT), f"请合并以下提取结果：\n{combined}")
        except Exception as e:
            logger.warning(f"LLM聚合失败，使用代码合并: {e}")

    return _fast_merge(results)


def _post_process(data: Dict[str, Any]) -> Dict[str, Any]:
    """后处理：计算中心性、分配角色"""
    if not data or "entities" not in data:
        return data

    entities = data.get("entities", [])
    relationships = data.get("relationships", [])

    degree: Dict[str, int] = defaultdict(int)
    for r in relationships:
        degree[r.get("source", "")] += 1
        degree[r.get("target", "")] += 1

    max_degree = max(degree.values()) if degree else 1

    for e in entities:
        name = e.get("name", "")
        d = degree.get(name, 0)
        e["centrality_score"] = round(min(d / max_degree * 100, 100)) if max_degree > 0 else 0
        if not e.get("role") or e.get("role") in ("person", ""):
            if d >= max_degree * 0.6:
                e["role"] = "protagonist"
            elif d >= max_degree * 0.3:
                e["role"] = "supporting"
            elif d >= max_degree * 0.1:
                e["role"] = "minor"
            else:
                e["role"] = "minor"

    has_protagonist = any(e.get("role") == "protagonist" for e in entities)
    if not has_protagonist and entities:
        best = max(entities, key=lambda e: e.get("centrality_score", 0))
        best["role"] = "protagonist"

    return data


def _has_ambiguous_merges(results: List[Dict[str, Any]], threshold: float = 0.7) -> bool:
    """检测轻量级合并结果中是否存在可能需要LLM仲裁的模糊合并"""
    all_names: List[str] = []
    for r in results:
        for e in r.get("entities", []):
            name = e.get("name", "")
            if name and name not in all_names:
                all_names.append(name)

    if len(all_names) < 2:
        return False

    for i in range(len(all_names)):
        for j in range(i + 1, len(all_names)):
            n1, n2 = all_names[i], all_names[j]
            if n1 == n2:
                continue
            min_len = min(len(n1), len(n2))
            if min_len == 0:
                continue
            overlap = sum(1 for c in n1 if c in n2)
            if overlap / min_len >= threshold and n1 != n2:
                return True

    return False


class GraphExtractor:
    """小说实体/关系图谱自动抽取服务"""

    def __init__(self):
        pass

    async def _call_llm(
        self, system_prompt: str, user_content: str
    ) -> Dict[str, Any]:
        """统一 LLM 调用，返回解析后的 JSON"""
        from app.core.llm_helper import call_llm

        response = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.1,
            max_tokens=8192,
        )
        text = response.strip()
        code_start = text.find("{")
        code_end = text.rfind("}")
        if code_start != -1 and code_end != -1:
            text = text[code_start : code_end + 1]
        return json.loads(text)

    async def _extract_full(self, text: str) -> Dict[str, Any]:
        """全量LLM提取（原extract方法）"""
        if not text or not text.strip():
            return {"entities": [], "relationships": []}

        chunks = _chunk_text(text, chunk_size=4000, overlap=800)
        total_chunks = len(chunks)
        logger.info(f"[GraphExtractor] 全量模式: 文本切分为 {total_chunks} 个片段")

        if total_chunks == 0:
            return {"entities": [], "relationships": []}

        sem = asyncio.Semaphore(min(8, total_chunks))
        extracted: List[Dict[str, Any]] = []

        async def process_one(idx: int, chunk: str) -> Optional[Dict]:
            async with sem:
                try:
                    result = await self._call_llm(
                        get_prompt("extractor_system", EXTRACTOR_SYSTEM_PROMPT_DEFAULT),
                        f"请深度分析以下文本片段（片段 {idx + 1}/{total_chunks}）：\n\n{chunk}",
                    )
                    return _normalize_extract(result)
                except Exception as e:
                    logger.error(f"[GraphExtractor] 片段 {idx + 1} 失败: {e}")
                    return None

        tasks = [process_one(i, c) for i, c in enumerate(chunks)]
        for coro in asyncio.as_completed(tasks):
            result = await coro
            if result and (result.get("entities") or result.get("relationships")):
                extracted.append(result)

        if not extracted:
            return {"entities": [], "relationships": []}

        merged = await _recursive_aggregate(extracted, self._call_llm)
        merged = _post_process(merged)

        logger.info(
            f"[GraphExtractor] 全量模式完成: {len(merged.get('entities', []))} 实体, "
            f"{len(merged.get('relationships', []))} 关系"
        )
        return merged

    async def _extract_fast(self, text: str) -> Dict[str, Any]:
        """快速模式：仅使用轻量级抽取器，0次LLM调用"""
        from app.services.lightweight_extractor import (
            extract_chapter_lightweight,
            fast_merge_extractions,
        )

        if not text or not text.strip():
            return {"entities": [], "relationships": []}

        chunks = _chunk_text(text, chunk_size=4000, overlap=800)
        total_chunks = len(chunks)
        logger.info(f"[GraphExtractor] 快速模式: 文本切分为 {total_chunks} 个片段")

        if total_chunks == 0:
            return {"entities": [], "relationships": []}

        extracted: List[Dict[str, Any]] = []
        for i, chunk in enumerate(chunks):
            result = extract_chapter_lightweight(chunk, i + 1)
            if result and (result.get("entities") or result.get("relationships")):
                extracted.append(result)

        if not extracted:
            return {"entities": [], "relationships": []}

        merged = fast_merge_extractions(extracted)
        merged = _post_process(merged)

        logger.info(
            f"[GraphExtractor] 快速模式完成: {len(merged.get('entities', []))} 实体, "
            f"{len(merged.get('relationships', []))} 关系"
        )
        return merged

    async def _extract_balanced(self, text: str) -> Dict[str, Any]:
        """均衡模式：轻量级抽取 + LLM合并模糊合并"""
        from app.services.lightweight_extractor import (
            extract_chapter_lightweight,
            fast_merge_extractions,
        )

        if not text or not text.strip():
            return {"entities": [], "relationships": []}

        chunks = _chunk_text(text, chunk_size=4000, overlap=800)
        total_chunks = len(chunks)
        logger.info(f"[GraphExtractor] 均衡模式: 文本切分为 {total_chunks} 个片段")

        if total_chunks == 0:
            return {"entities": [], "relationships": []}

        extracted: List[Dict[str, Any]] = []
        for i, chunk in enumerate(chunks):
            result = extract_chapter_lightweight(chunk, i + 1)
            if result and (result.get("entities") or result.get("relationships")):
                extracted.append(result)

        if not extracted:
            return {"entities": [], "relationships": []}

        has_ambiguous = _has_ambiguous_merges(extracted)

        if has_ambiguous:
            logger.info("[GraphExtractor] 均衡模式: 检测到模糊合并，使用LLM聚合")
            merged = await _recursive_aggregate(extracted, self._call_llm)
        else:
            logger.info("[GraphExtractor] 均衡模式: 无模糊合并，使用代码聚合")
            merged = fast_merge_extractions(extracted)

        merged = _post_process(merged)

        logger.info(
            f"[GraphExtractor] 均衡模式完成: {len(merged.get('entities', []))} 实体, "
            f"{len(merged.get('relationships', []))} 关系"
        )
        return merged

    async def extract_entities(
        self, text: str, mode: Literal["fast", "balanced", "full"] = "full"
    ) -> Dict[str, Any]:
        """
        从文本中提取实体和关系图谱（混合模式入口）。

        Args:
            text: 待提取文本
            mode: 提取模式
                - "fast": 仅轻量级抽取，0次LLM调用，最快
                - "balanced": 轻量级抽取+LLM合并模糊合并，性价比高
                - "full": 全量LLM提取，最准但最慢

        Returns:
            {"entities": [...], "relationships": [...]}
        """
        if mode == "fast":
            return await self._extract_fast(text)
        elif mode == "balanced":
            return await self._extract_balanced(text)
        else:
            return await self._extract_full(text)

    async def extract(self, text: str) -> Dict[str, Any]:
        """兼容旧接口，默认使用full模式"""
        return await self.extract_entities(text, mode="full")

    async def extract_and_cache(
        self, novel_id: str, mode: Literal["fast", "balanced", "full"] = "full"
    ) -> Dict[str, Any]:
        """
        从指定小说的全部章节中提取图谱并缓存到 novel_analysis_cache。

        Args:
            novel_id: 小说 ID
            mode: 提取模式 ("fast" / "balanced" / "full")

        Returns:
            {"entities": [...], "relationships": [...]}
        """
        from app.core.database import get_standalone_db

        db = await get_standalone_db()
        try:
            cache_key = f"graph_{novel_id}_{mode}"

            # 检查缓存
            try:
                cursor = await db.execute(
                    "SELECT result_json, chapter_count FROM novel_analysis_cache "
                    "WHERE novel_id=? AND analysis_type=?",
                    (novel_id, cache_key),
                )
                cache_row = await cursor.fetchone()
                if cache_row:
                    cached = json.loads(cache_row[0])
                    cached_chapters = cache_row[1] or 0

                    ch_cursor = await db.execute(
                        "SELECT COUNT(*) FROM chapters WHERE novel_id=?", (novel_id,)
                    )
                    current_count_row = await ch_cursor.fetchone()
                    current_count = current_count_row[0] if current_count_row else 0

                    if cached_chapters >= current_count:
                        logger.info(f"[GraphExtractor] 使用缓存 (novel_id={novel_id})")
                        return cached
            except Exception as e:
                logger.warning(f"[GraphExtractor] 缓存读取失败: {e}")

            # 拼接全文
            cursor = await db.execute(
                "SELECT title, content, chapter_number FROM chapters "
                "WHERE novel_id=? ORDER BY chapter_number ASC",
                (novel_id,),
            )
            chapters = await cursor.fetchall()
            if not chapters:
                return {"entities": [], "relationships": []}

            full_text = ""
            for ch in chapters:
                ch_dict = dict(ch)
                title = ch_dict["title"] or f"第{ch_dict['chapter_number']}章"
                content = ch_dict.get("content") or ""
                full_text += f"\n\n=== {title} ===\n{content}"

            chapter_count = len(chapters)
            max_chars = 300000
            if len(full_text) > max_chars:
                full_text = full_text[:max_chars]

            result = await self.extract_entities(full_text, mode=mode)

            # 写入缓存
            try:
                await db.execute(
                    "DELETE FROM novel_analysis_cache WHERE novel_id=? AND analysis_type=?",
                    (novel_id, cache_key),
                )
                await db.execute(
                    "INSERT INTO novel_analysis_cache "
                    "(novel_id, analysis_type, result_json, chapter_count, char_count) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        novel_id,
                        cache_key,
                        json.dumps(result, ensure_ascii=False),
                        chapter_count,
                        len(full_text),
                    ),
                )
                await db.commit()
            except Exception as e:
                logger.warning(f"[GraphExtractor] 缓存写入失败: {e}")

            return result
        finally:
            await db.close()
