"""
人物关系梳理服务 - 基于 Silverfish 架构（异步版）
分块并行提取 + 递归聚合 + 角色定性后处理
"""
import asyncio
import json
from typing import Dict, Any, List, Optional, Callable, Awaitable

import logging
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


EXTRACTOR_PROMPT_DEFAULT = (
"""你是一位拥有"上帝视角"的文学档案员。你的核心任务是**无差别地**记录文本中出现的**每一个**人物及其关系，构建一份绝对完整的档案。

请遵循"**零遗漏**"原则：
1. **地毯式搜索实体**：
   - 提取**所有**出现名字的人物，无论他是主角、配角、仅有一句台词的路人，还是仅被提及名字的背景人物。
   - **不要**预判人物的重要性。任何出现的人名都是重要的。
   - 包含昵称、尊称、代号（如"首长"、"老张"、"师姐"）。
2. **微观关系挖掘**：
   - 不仅要提取显而易见的亲友仇敌关系，还要捕捉**隐式互动**（如眼神交流、心理活动中的看法）。
   - 捕捉**单向关系**（如 A 对 B 的单相思，A 对 B 的单方面嫉妒）。
   - 如果两人同处一室但无直接对话，只要有互动描述，也应记录为 social 关系。
3. **精准证据**：
   - 提取的 evidence 必须是原文的直接引用或精准概括。
4. **属性补全**：
   - 尽可能从上下文中推断人物的身份、阵营或性格，填入 description。

输出 JSON 结构：
{
    "entities": [
        {"id": "标准名", "type": "person", "aliases": ["别名"], "description": "身份/性格/关键行为"}
    ],
    "relationships": [
        {
            "source": "人物A",
            "target": "人物B",
            "relation": "具体关系描述",
            "type": "family/social/romance/conflict/work",
            "weight": 1-10,
            "evidence": "原文证据"
        }
    ]
}

再次强调：**宁可提取出一千个无用的小人物，也不要漏掉一个可能伏笔。不要进行任何过滤！**"""
)
AGGREGATOR_PROMPT_DEFAULT = (
"""你是一位追求完美的数据归纳专家。你的任务是将碎片化的关系数据拼凑成一张**完整且无损**的宏大网络。

**最高指令：保留一切细节，严禁主观剔除！**

你的工作流程：
1. **实体对齐 (Entity Resolution)**：
   - 极其谨慎地合并同一人物（如 "萧云" 和 "萧师兄"）。
   - **如果不确定是否为同一人，请保留两个独立实体，不要强行合并**。
   - 合并后，将所有描述信息整合到 description 中，不要丢失细节。

2. **关系叠加 (Relationship Stacking)**：
   - 对于同一对人物，如果存在多种类型的关系（如既是"师徒"又是"敌人"），**必须全部保留**，不要简化为一种。
   - 累加重复关系的权重（weight），最大不超过 10。
   - 合并证据链，形成完整的人物互动历史。

3. **网络完整性 (Network Integrity)**：
   - **保留孤立节点**：如果某个人物没有与其他人物产生连线，但他确实存在于输入中，**必须保留**该实体。
   - 确保输出包含输入中的**所有**实体和关系，除非它们被确认为完全重复的垃圾数据。

4. **角色定性 (Role Classification)**：
   - 基于全局网络更新 type：protagonist (核心), antagonist (对立核心), supporting (重要配角), neutral (普通角色)。
   - 即使是 neutral 角色，也**绝对不能**从列表中删除。

请输出标准的 JSON 格式，包含完整的 "entities" 和 "relationships" 列表。"""
)

def _chunk_text(text: str, chunk_size: int = 4500, overlap: int = 800) -> List[str]:
    """文本分块：按句子边界分割，带重叠"""
    if len(text) <= chunk_size:
        return [text] if text.strip() else []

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


def _normalize_result(data: Dict[str, Any]) -> Dict[str, Any]:
    """标准化提取结果"""
    if not data:
        return {"entities": [], "relationships": []}

    entities = data.get('entities') or []
    relationships = data.get('relationships') or []

    def norm_name(value):
        if not isinstance(value, str):
            return None
        name = value.strip()
        return name if name else None

    entity_map = {}
    for e in entities:
        if not isinstance(e, dict):
            continue
        eid = norm_name(e.get('id'))
        if not eid:
            continue
        aliases_raw = e.get('aliases') or []
        if isinstance(aliases_raw, str):
            aliases_raw = [aliases_raw]
        aliases = []
        for a in aliases_raw:
            alias = norm_name(a)
            if alias and alias != eid:
                aliases.append(alias)
        desc = e.get('description', '')
        desc = desc.strip() if isinstance(desc, str) else ''
        etype = e.get('type') or 'person'
        if eid not in entity_map:
            entity_map[eid] = {"id": eid, "type": etype, "aliases": aliases, "description": desc}
        else:
            existing = entity_map[eid]
            if aliases:
                merged_aliases = existing.get('aliases', [])
                for a in aliases:
                    if a not in merged_aliases and a != eid:
                        merged_aliases.append(a)
                existing['aliases'] = merged_aliases
            if not existing.get('description') and desc:
                existing['description'] = desc

    normalized_relationships = []
    for r in relationships:
        if not isinstance(r, dict):
            continue
        src = norm_name(r.get('source'))
        tgt = norm_name(r.get('target'))
        if not src or not tgt or src == tgt:
            continue
        relation = r.get('relation', '')
        relation = relation.strip() if isinstance(relation, str) else None
        rtype = r.get('type', 'social')
        rtype = rtype.strip().lower() if isinstance(rtype, str) else 'social'
        evidence = r.get('evidence', '')
        evidence = evidence.strip() if isinstance(evidence, str) else None
        weight = r.get('weight') or 1
        try:
            weight = int(weight)
        except Exception:
            weight = 1
        weight = max(1, min(weight, 10))

        normalized_relationships.append({
            "source": src, "target": tgt, "relation": relation,
            "type": rtype, "weight": weight, "evidence": evidence
        })

        if src not in entity_map:
            entity_map[src] = {"id": src, "type": "person", "aliases": [], "description": ""}
        if tgt not in entity_map:
            entity_map[tgt] = {"id": tgt, "type": "person", "aliases": [], "description": ""}

    return {"entities": list(entity_map.values()), "relationships": normalized_relationships}


def _fast_merge_results(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """代码级快速合并（不调用LLM）"""
    merged_entities = {}
    alias_to_id = {}
    merged_relationships = {}

    for r in results:
        for e in r.get('entities', []) or []:
            eid = e.get('id')
            if not eid:
                continue
            target_id = alias_to_id.get(eid, eid)
            if target_id not in merged_entities:
                merged_entities[target_id] = {
                    "id": target_id, "type": e.get('type', 'person'),
                    "aliases": set(e.get('aliases', []) or []),
                    "description": e.get('description', '')
                }
            else:
                existing = merged_entities[target_id]
                if e.get('description') and e.get('description') not in existing['description']:
                    existing['description'] = (existing['description'] + " " + e.get('description')).strip()
                if e.get('aliases'):
                    existing['aliases'].update(e.get('aliases'))
            for alias in merged_entities[target_id]['aliases']:
                alias_to_id[alias] = target_id
            alias_to_id[eid] = target_id

    for r in results:
        for rel in r.get('relationships', []) or []:
            src, tgt = rel.get('source'), rel.get('target')
            if not src or not tgt:
                continue
            src = alias_to_id.get(src, src)
            tgt = alias_to_id.get(tgt, tgt)
            if src == tgt:
                continue
            rtype = (rel.get('type') or 'social').lower()
            key = tuple(sorted([src, tgt])) + (rtype,)
            weight = rel.get('weight') or 1
            try:
                weight = int(weight)
            except Exception:
                weight = 1

            if key not in merged_relationships:
                merged_relationships[key] = {
                    "source": src, "target": tgt,
                    "relation": rel.get('relation') or '互动',
                    "type": rtype, "weight": min(weight, 10),
                    "evidence": [rel.get('evidence')] if rel.get('evidence') else []
                }
            else:
                merged = merged_relationships[key]
                merged["weight"] = min((merged.get("weight") or 1) + weight, 10)
                if rel.get('evidence') and rel.get('evidence') not in merged["evidence"]:
                    merged["evidence"].append(rel.get('evidence'))
                rname = rel.get('relation') or '互动'
                if rname != merged["relation"] and rname not in merged["relation"]:
                    merged["relation"] += "、" + rname

    final_entities = []
    for e in merged_entities.values():
        e['aliases'] = list(e['aliases'])
        final_entities.append(e)

    final_relationships = []
    for rel in merged_relationships.values():
        rel['evidence'] = " | ".join(rel['evidence'][:3])
        final_relationships.append(rel)

    return {"entities": final_entities, "relationships": final_relationships}


async def _recursive_aggregate(results: List[Dict[str, Any]], llm_call_fn) -> Dict[str, Any]:
    """异步递归分层聚合"""
    if not results:
        return {"entities": [], "relationships": []}
    if len(results) == 1:
        return results[0]

    # 先用代码快速合并大批量
    if len(results) > 20:
        merged_batches = []
        for i in range(0, len(results), 8):
            merged_batches.append(_fast_merge_results(results[i:i + 8]))
        results = merged_batches

    total_chars = sum(len(json.dumps(r, ensure_ascii=False)) for r in results)

    # 如果数据量小，直接调LLM聚合
    if total_chars < 40000 and len(results) <= 4:
        try:
            combined_input = json.dumps(results, ensure_ascii=False)
            merged = await llm_call_fn(get_prompt("aggregator", AGGREGATOR_PROMPT_DEFAULT), f"请合并以下提取结果：\n{combined_input}")
            return merged
        except Exception as e:
            logger.warning(f"LLM聚合失败，使用代码合并: {e}")
            return _fast_merge_results(results)

    # 分批处理
    batch_size = 4
    batches = [results[i:i + batch_size] for i in range(0, len(results), batch_size)]

    async def aggregate_batch(batch):
        try:
            combined = json.dumps(batch, ensure_ascii=False)
            return await llm_call_fn(get_prompt("aggregator", AGGREGATOR_PROMPT_DEFAULT), f"请合并以下提取结果：\n{combined}")
        except Exception:
            return _fast_merge_results(batch)

    intermediate_results = await asyncio.gather(*[aggregate_batch(b) for b in batches])
    intermediate_results = [r for r in intermediate_results if r and (r.get('entities') or r.get('relationships'))]

    return await _recursive_aggregate(intermediate_results, llm_call_fn)


def _post_process_roles(data: Dict[str, Any]) -> Dict[str, Any]:
    """后处理：确保主角和反派存在"""
    if not data or 'entities' not in data or 'relationships' not in data:
        return data

    entities = data['entities']
    relationships = data['relationships']

    node_degrees = {e['id']: 0 for e in entities}
    for r in relationships:
        src, tgt = r.get('source'), r.get('target')
        if src in node_degrees:
            node_degrees[src] += 1
        if tgt in node_degrees:
            node_degrees[tgt] += 1

    protagonists = [e for e in entities if e.get('type') == 'protagonist']
    if not protagonists and entities:
        new_protagonist = max(entities, key=lambda e: node_degrees.get(e['id'], 0))
        new_protagonist['type'] = 'protagonist'

    antagonists = [e for e in entities if e.get('type') == 'antagonist']
    if not antagonists and protagonists:
        main_id = protagonists[0]['id']
        candidates = []
        for r in relationships:
            if r.get('type') == 'conflict':
                if r['source'] == main_id:
                    candidates.append(r['target'])
                elif r['target'] == main_id:
                    candidates.append(r['source'])
        if candidates:
            target_id = max(candidates, key=lambda x: node_degrees.get(x, 0))
        else:
            others = [e for e in entities if e['id'] != main_id]
            target_id = max(others, key=lambda e: node_degrees.get(e['id'], 0))['id'] if others else None
        if target_id:
            for e in entities:
                if e['id'] == target_id:
                    e['type'] = 'antagonist'
                    break

    return data


async def analyze_novel_relationships(
    full_text: str,
    llm_call_fn: Callable[[str, str], Awaitable[Dict[str, Any]]],
    max_chars: int = 300000,
    progress_callback=None
) -> Dict[str, Any]:
    """
    异步分析小说人物关系（Silverfish架构）

    Args:
        full_text: 小说全文
        llm_call_fn: 异步LLM调用函数，签名 (system_prompt, user_content) -> dict
        max_chars: 最大分析字数
        progress_callback: 进度回调 (progress: int, msg: str)

    Returns:
        {"entities": [...], "relationships": [...]}
    """
    if not full_text or not full_text.strip():
        return {"entities": [], "relationships": []}

    if len(full_text) > max_chars:
        full_text = full_text[:max_chars]

    # 1. 分块
    chunks = _chunk_text(full_text, chunk_size=4500, overlap=800)
    total_chunks = len(chunks)
    logger.info(f"文本切分为 {total_chunks} 个片段")

    if progress_callback:
        progress_callback(5, f"文本已切分为 {total_chunks} 个片段")

    # 2. 并行异步提取
    extracted_results = []
    completed_chunks = 0

    async def process_chunk(index, chunk_text):
        return await llm_call_fn(get_prompt("extractor", EXTRACTOR_PROMPT_DEFAULT), f"请深度分析以下文本片段（片段 {index+1}/{total_chunks}），不放过任何一个有名字的人物：\n\n{chunk_text}")

    # 控制并发数
    max_concurrent = min(8, total_chunks)
    semaphore = asyncio.Semaphore(max_concurrent)

    async def bounded_process(index, chunk_text):
        async with semaphore:
            return await process_chunk(index, chunk_text)

    tasks = [bounded_process(i, chunk) for i, chunk in enumerate(chunks)]

    for i, coro in enumerate(asyncio.as_completed(tasks)):
        try:
            result = await coro
            normalized = _normalize_result(result)
            if normalized.get('entities') or normalized.get('relationships'):
                extracted_results.append(normalized)
            completed_chunks += 1
            progress = min(int((completed_chunks / total_chunks) * 80), 79)
            if progress_callback:
                progress_callback(progress, f"正在提取关系: {completed_chunks}/{total_chunks} 个片段")
        except Exception as e:
            logger.error(f"片段处理失败: {e}")
            completed_chunks += 1

    if not extracted_results:
        return {"entities": [], "relationships": []}

    # 3. 递归聚合
    if progress_callback:
        progress_callback(85, "正在整合所有发现...")
    final_result = await _recursive_aggregate(extracted_results, llm_call_fn)

    # 4. 后处理
    final_result = _post_process_roles(final_result)

    if progress_callback:
        progress_callback(100, "分析完成")

    return final_result
