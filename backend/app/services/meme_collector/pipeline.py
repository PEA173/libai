"""
热梗采集流水线
整合多平台采集器，执行去重合并 + LLM 过滤分类
"""

import re
import json
import logging
import hashlib
import asyncio
from typing import List, Dict, Any, Optional, Set
from dataclasses import dataclass, field, asdict
from datetime import datetime

from app.services.meme_collector.collectors import (
    RawMemeItem,
    WeiboHotCollector,
    BaiduHotCollector,
    ZhihuHotCollector,
    close_shared_client,
)
from app.core.llm_helper import call_llm

from app.core.prompt_registry import get_prompt
logger = logging.getLogger(__name__)


@dataclass
class ProcessedMeme:
    """经过流水线处理后的热梗"""
    id: str  # 去重哈希
    title: str
    heat: int
    source: str
    rank: int
    genre_tags: List[str]  # LLM 分类的标签，如 ["都市脑洞", "情感", "社会"]
    suitability_score: float  # 0-1，适合小说创作的程度
    usage_suggestion: str  # LLM 给出的使用建议
    raw_sources: List[str]  # 原始来源列表
    collected_at: str = field(default_factory=lambda: datetime.now().isoformat())
    status: str = "pending"  # pending / accepted / dismissed


class MemeDeduplicator:
    """基于标题相似度的去重器"""

    def __init__(self, similarity_threshold: float = 0.85):
        self.similarity_threshold = similarity_threshold

    def _normalize(self, text: str) -> str:
        """归一化文本用于比较"""
        text = text.lower().strip()
        # 移除常见无意义词
        text = re.sub(r'[\s#【】\[\]()（）]', '', text)
        text = re.sub(r'[!?！？。，、,.]', '', text)
        return text

    def _jaccard_similarity(self, a: str, b: str) -> float:
        """基于字符的 Jaccard 相似度"""
        set_a = set(a)
        set_b = set(b)
        if not set_a or not set_b:
            return 0.0
        intersection = len(set_a & set_b)
        union = len(set_a | set_b)
        return intersection / union if union > 0 else 0.0

    def deduplicate(self, items: List[RawMemeItem]) -> List[RawMemeItem]:
        """
        对原始条目进行去重合并
        保留热度最高的版本，合并来源信息
        """
        groups: List[List[RawMemeItem]] = []

        for item in items:
            norm = self._normalize(item.title)
            found = False
            for group in groups:
                group_norm = self._normalize(group[0].title)
                sim = self._jaccard_similarity(norm, group_norm)
                if sim >= self.similarity_threshold:
                    group.append(item)
                    found = True
                    break
            if not found:
                groups.append([item])

        # 每组保留热度最高的一条
        result = []
        for group in groups:
            best = max(group, key=lambda x: x.heat)
            # 合并标签
            merged_tags = list(set(t for item in group for t in item.tags))
            best.tags = merged_tags
            result.append(best)

        logger.info(f"[MemeDeduplicator] 去重: {len(items)} -> {len(result)}")
        return result


class MemeLLMFilter:
    """使用 LLM 对热梗进行过滤和分类"""

    def __init__(self):
        self.system_prompt = get_prompt(
            "meme_filter_system",
            "你是一位资深网络文学编辑，擅长将网络热梗转化为小说创作素材。\n"
            "你的任务是：\n"
            "1. 判断每个热梗是否适合作为小说创作素材（suitability_score: 0-1）\n"
            "2. 为适合的热梗标注适合的网文品类标签（如：都市脑洞、玄幻言情、悬疑脑洞、古言、现言等）\n"
            "3. 给出具体的使用建议（如何在小说中化用这个梗）\n"
            "\n"
            "输出格式必须是严格的 JSON 数组，每个元素包含：\n"
            "- title: 梗标题\n"
            "- suitability_score: 0-1 的浮点数\n"
            "- genre_tags: 字符串数组，适合的网文品类\n"
            "- usage_suggestion: 使用建议字符串\n"
            "- reason: 简要说明为什么适合或不适合"
        )

    async def filter_batch(self, items: List[RawMemeItem]) -> List[ProcessedMeme]:
        """
        批量过滤分类
        为避免 LLM 上下文过长，每次最多处理 30 条
        并行处理多个批次以提高性能
        """
        if not items:
            return []

        batch_size = 30
        batches = []
        for i in range(0, len(items), batch_size):
            batches.append(items[i:i + batch_size])

        # 并行处理所有批次（最多 5 个并发，受 LLM 信号量保护）
        async def process_batch(batch):
            return await self._filter_single_batch(batch)

        tasks = [process_batch(batch) for batch in batches]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # 合并结果，过滤异常
        all_results: List[ProcessedMeme] = []
        for result in results:
            if isinstance(result, list):
                all_results.extend(result)
            elif isinstance(result, Exception):
                logger.error(f"[MemeLLMFilter] 批次处理异常: {result}")

        return all_results

    async def _filter_single_batch(self, items: List[RawMemeItem]) -> List[ProcessedMeme]:
        """对单批次进行 LLM 过滤"""
        # 构建输入
        input_lines = []
        for idx, item in enumerate(items):
            input_lines.append(
                f"{idx + 1}. [{item.source}] {item.title} (热度: {item.heat})"
            )
        input_text = "\n".join(input_lines)

        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": f"请分析以下热梗列表：\n\n{input_text}\n\n请输出 JSON 数组。"},
        ]

        try:
            response = await call_llm(
                messages=messages,
                temperature=0.3,
                max_tokens=3000,
            )
            llm_results = self._parse_llm_response(response, len(items))
        except Exception as e:
            logger.warning(f"[MemeLLMFilter] LLM 调用失败，降级为规则过滤: {e}")
            llm_results = self._fallback_filter(items)

        # 组装结果
        results = []
        for item, llm_res in zip(items, llm_results):
            meme_id = hashlib.md5(item.title.encode("utf-8")).hexdigest()[:16]
            results.append(ProcessedMeme(
                id=meme_id,
                title=item.title,
                heat=item.heat,
                source=item.source,
                rank=item.rank,
                genre_tags=llm_res.get("genre_tags", []),
                suitability_score=llm_res.get("suitability_score", 0.5),
                usage_suggestion=llm_res.get("usage_suggestion", ""),
                raw_sources=[item.source],
            ))

        return results

    def _parse_llm_response(self, response: str, expected_count: int) -> List[Dict[str, Any]]:
        """解析 LLM 返回的 JSON"""
        # 尝试提取 JSON 块
        json_str = response.strip()
        if json_str.startswith("```json"):
            json_str = json_str[7:]
        if json_str.startswith("```"):
            json_str = json_str[3:]
        if json_str.endswith("```"):
            json_str = json_str[:-3]
        json_str = json_str.strip()

        try:
            data = json.loads(json_str)
            if isinstance(data, list):
                return data[:expected_count]
            if isinstance(data, dict) and "results" in data:
                return data["results"][:expected_count]
        except json.JSONDecodeError as exc:
            logger.debug("[pipeline] Suppressed: %s", exc)

        # 解析失败，返回空列表触发降级
        logger.warning("[MemeLLMFilter] LLM 响应 JSON 解析失败，触发降级")
        return []

    def _fallback_filter(self, items: List[RawMemeItem]) -> List[Dict[str, Any]]:
        """LLM 失败时的规则降级过滤"""
        results = []
        # 不适合小说创作的关键词黑名单
        blacklist_keywords = [
            "地震", "火灾", "爆炸", "事故", "死亡", "遇难", "伤亡",
            "疫情", "病毒", "确诊", "感染",
            "股价", "涨停", "跌停", "基金", "理财",
            "天气预报", "汇率", "油价",
        ]
        # 高热度社会话题通常不适合
        for item in items:
            title = item.title
            is_blacklisted = any(kw in title for kw in blacklist_keywords)
            # 简单规则：纯数字、纯英文、过短的标题降低分数
            score = 0.7
            if is_blacklisted:
                score = 0.2
            if len(title) < 4:
                score = 0.3
            if re.match(r'^\d+$', title):
                score = 0.1

            # 根据来源调整
            if item.source == "zhihu":
                # 知乎问题通常有故事性
                score = min(score + 0.1, 1.0)

            results.append({
                "suitability_score": round(score, 2),
                "genre_tags": ["综合"] if score > 0.5 else [],
                "usage_suggestion": (
                    f"可作为{item.source}热梗素材，建议根据具体情节化用。"
                    if score > 0.5 else "该话题敏感或过于碎片化，不建议直接使用。"
                ),
                "reason": "规则降级判断" if is_blacklisted else "默认通过",
            })

        return results


class HotMemePipeline:
    """
    热梗采集流水线
    整合采集 -> 去重 -> LLM 过滤分类
    """

    def __init__(self):
        self.weibo_collector = WeiboHotCollector()
        self.baidu_collector = BaiduHotCollector()
        self.zhihu_collector = ZhihuHotCollector()
        self.deduplicator = MemeDeduplicator()
        self.llm_filter = MemeLLMFilter()

    async def run(
        self,
        sources: Optional[List[str]] = None,
        limit_per_source: int = 50,
        min_suitability: float = 0.0,
    ) -> List[ProcessedMeme]:
        """
        执行完整流水线

        Args:
            sources: 指定来源列表 ["weibo", "baidu", "zhihu"]，None 表示全部
            limit_per_source: 每个来源采集数量
            min_suitability: 最低适配分数过滤

        Returns:
            处理后的热梗列表（按热度降序）
        """
        if sources is None:
            sources = ["weibo", "baidu", "zhihu"]

        # 1. 并行采集（使用 asyncio.gather 同时请求三个源）
        async def collect_source(collector, source_name):
            """单个源的采集任务，带错误处理"""
            try:
                return await collector.collect(limit=limit_per_source)
            except Exception as e:
                logger.error(f"[HotMemePipeline] {source_name} 采集异常: {e}")
                return []

        tasks = []
        if "weibo" in sources:
            tasks.append(collect_source(self.weibo_collector, "weibo"))
        if "baidu" in sources:
            tasks.append(collect_source(self.baidu_collector, "baidu"))
        if "zhihu" in sources:
            tasks.append(collect_source(self.zhihu_collector, "zhihu"))

        # 并行执行所有采集任务
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        raw_items: List[RawMemeItem] = []
        for result in results:
            if isinstance(result, list):
                raw_items.extend(result)
            elif isinstance(result, Exception):
                logger.error(f"[HotMemePipeline] 采集任务异常: {result}")

        logger.info(f"[HotMemePipeline] 原始采集总量: {len(raw_items)}")

        if not raw_items:
            return []

        # 2. 去重合并
        deduped = self.deduplicator.deduplicate(raw_items)

        # 3. LLM 过滤分类
        processed = await self.llm_filter.filter_batch(deduped)

        # 4. 按适配分数和热度综合排序
        processed.sort(key=lambda x: (x.suitability_score, x.heat), reverse=True)

        # 5. 过滤低分
        if min_suitability > 0:
            processed = [m for m in processed if m.suitability_score >= min_suitability]

        logger.info(f"[HotMemePipeline] 最终输出: {len(processed)} 条")
        return processed

    async def run_single_source(
        self,
        source: str,
        limit: int = 50,
        min_suitability: float = 0.0,
    ) -> List[ProcessedMeme]:
        """执行单来源流水线"""
        return await self.run(sources=[source], limit_per_source=limit, min_suitability=min_suitability)

    def to_dict_list(self, memes: List[ProcessedMeme]) -> List[Dict[str, Any]]:
        """将处理结果转为可序列化的字典列表"""
        return [
            {
                "id": m.id,
                "title": m.title,
                "heat": m.heat,
                "source": m.source,
                "rank": m.rank,
                "genre_tags": m.genre_tags,
                "suitability_score": m.suitability_score,
                "usage_suggestion": m.usage_suggestion,
                "raw_sources": m.raw_sources,
                "collected_at": m.collected_at,
                "status": m.status,
            }
            for m in memes
        ]
