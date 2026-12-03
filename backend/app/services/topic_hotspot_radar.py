"""
topic_hotspot_radar.py — 题材潜力差额挖掘与趋势分析服务（网文题材 + 通用热点双视角）

核心算法（蓝海差额模型）：
- 热度分（heat_score, 0..100）：题材在榜排名质量 + 阅读/曝光权重；
- 拥挤度（crowding_score, 0..100）：同类作品扎堆占比；
- 潜力差额分（gap_score, 0..100）：热度强劲但尚未过度拥挤的「蓝海起势差额」，
  用于帮助作者或研究者快速发现“高增长/高回报但竞争尚不饱和”的切入点。
"""
from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from typing import Any

logger = logging.getLogger(__name__)

_NOVEL_TAG_STOP = {"连载", "完结", "已完结", "连载中", "签约", "免费", "男频", "女频", "精选", "热门", "新书", "全部分类"}


def _extract_book_topics(book: dict[str, Any]) -> list[str]:
    topics: list[str] = []
    raw_tags = book.get("tags")
    if isinstance(raw_tags, list):
        for t in raw_tags:
            s = str(t or "").strip()
            if s and len(s) <= 12 and s not in _NOVEL_TAG_STOP:
                topics.append(s)
    elif isinstance(raw_tags, str) and raw_tags.strip():
        for seg in re.split(r"[,，/|、\s]+", raw_tags):
            s = seg.strip()
            if s and len(s) <= 12 and s not in _NOVEL_TAG_STOP:
                topics.append(s)

    for field in ("category", "subCategory", "sub_category"):
        val = str(book.get(field) or "").strip()
        if val and len(val) <= 12 and val not in _NOVEL_TAG_STOP and val not in topics:
            topics.append(val)

    if not topics:
        topics.append("综合热榜")
    # 去重保序，每本书最多归入 4 个题材防止刷权重
    dedup: list[str] = []
    for t in topics:
        if t not in dedup:
            dedup.append(t)
    return dedup[:4]


def _classify_stage(heat: int, crowding: int, gap: int) -> str:
    if gap >= 68 and crowding <= 55:
        return "蓝海起势"
    if heat >= 70 and crowding >= 65:
        return "红海拥挤"
    if heat >= 55:
        return "稳健热门"
    return "细分观察"


def mine_novel_topic_gaps(books: list[dict[str, Any]], top_n: int = 12) -> dict[str, Any]:
    """对榜单作品执行纯本地题材聚类与潜力差额评分（毫秒级、零 LLM Token 消耗）。"""
    valid_books = [b for b in (books or []) if isinstance(b, dict)]
    total_books = len(valid_books)
    if total_books == 0:
        return {
            "mode": "novel",
            "total_books": 0,
            "topics": [],
            "summary": "当前榜单暂无可分析作品，请先选择或同步榜单。",
        }

    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for idx, b in enumerate(valid_books):
        rank = int(b.get("rank") or (idx + 1))
        entry = {
            "title": str(b.get("title") or b.get("name") or "").strip(),
            "author": str(b.get("author") or "").strip(),
            "rank": max(1, rank),
            "hot": float(b.get("readCount") or b.get("hot") or b.get("score") or 0),
        }
        for topic in _extract_book_topics(b):
            buckets[topic].append(entry)

    max_count = max((len(v) for v in buckets.values()), default=1)
    scored: list[dict[str, Any]] = []

    for topic, items in buckets.items():
        count = len(items)
        avg_rank = sum(x["rank"] for x in items) / count
        best_rank = min(x["rank"] for x in items)

        # 排名质量分（越靠前越高，0..100）
        rank_quality = max(10.0, min(100.0, 100.0 - (avg_rank - 1.0) * (80.0 / max(total_books, 10))))
        # 频次热度占比
        freq_ratio = count / max_count
        heat_score = int(round(min(100.0, rank_quality * 0.65 + freq_ratio * 35.0)))
        # 拥挤度：作品扎堆越严重，拥挤度越高
        crowding_score = int(round(min(100.0, (count / max(total_books, 1)) * 180.0 + freq_ratio * 35.0)))
        # 蓝海潜力差额：高排名质量 + 高热度 - 拥挤惩罚 + 头部冲榜加成
        top_bonus = 10.0 if best_rank <= 5 else (5.0 if best_rank <= 15 else 0.0)
        raw_gap = rank_quality * 0.72 + top_bonus - crowding_score * 0.42 + 22.0
        gap_score = int(round(max(5.0, min(99.0, raw_gap))))

        stage = _classify_stage(heat_score, crowding_score, gap_score)
        # 基于排位分布构造 7 点势能曲线（用于卡片 Sparkline 展示）
        base_pt = max(15, heat_score - 18)
        step = (gap_score - base_pt) / 6.0
        trend = [
            int(round(max(8, min(98, base_pt + step * i + ((i % 2) * 3 - 1)))))
            for i in range(7)
        ]

        sorted_samples = sorted(items, key=lambda x: x["rank"])[:3]
        scored.append({
            "topic": topic,
            "stage": stage,
            "heat_score": heat_score,
            "crowding_score": crowding_score,
            "gap_score": gap_score,
            "book_count": count,
            "best_rank": best_rank,
            "avg_rank": round(avg_rank, 1),
            "trend": trend,
            "samples": [s["title"] for s in sorted_samples if s["title"]],
            "opportunity": (
                f"均值排名第 {round(avg_rank, 1)} 位、在榜 {count} 本，"
                + ("竞争尚不拥挤，适合切入差异化新书。" if stage == "蓝海起势"
                   else "头部扎堆竞争激烈，需强反套路微创新。" if stage == "红海拥挤"
                   else "受众稳定，适合结合复合标签提升辨识度。")
            ),
            "risk": "注意避免同质化开篇，前 3 章需快速立住核心卖点。",
        })

    scored.sort(key=lambda x: (-x["gap_score"], -x["heat_score"], x["avg_rank"]))
    top_items = scored[: max(1, min(top_n, 24))]
    blue_count = sum(1 for x in top_items if x["stage"] == "蓝海起势")
    return {
        "mode": "novel",
        "total_books": total_books,
        "topics": top_items,
        "summary": f"已聚类 {len(buckets)} 个题材，识别出 {blue_count} 个「蓝海起势」高潜力差额方向。",
    }


def _parse_general_json(raw_text: str) -> dict[str, Any] | None:
    text = str(raw_text or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fenced:
        text = fenced.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


async def mine_general_topic_gaps(
    query: str,
    context_text: str = "",
    model_id: str = "",
) -> dict[str, Any]:
    """通用热点/行业/研究题材潜力差额挖掘（统一走 app.core.llm_helper.call_llm）。"""
    q = str(query or "").strip()
    if not q:
        raise ValueError("请输入要挖掘的热点或研究主题")

    from app.core.llm_helper import call_llm

    system_prompt = (
        "你是资深热点与题材差额分析师。请针对用户给定的主题，拆解 4~6 个最具代表性的细分题材/赛道，"
        "严格输出纯 JSON（不要多余解释），格式如下：\n"
        '{"summary":"一句话总览","topics":[{"topic":"细分题材名","stage":"蓝海起势|稳健热门|红海拥挤|细分观察",'
        '"heat_score":75,"crowding_score":40,"gap_score":82,"trend":[45,52,58,64,70,76,82],'
        '"opportunity":"具体切入机会（说人话，禁空洞套话）","risk":"核心风险与避坑点","samples":["代表案例1","代表案例2"]}]}'
    )
    user_prompt = f"研究主题：{q}"
    if context_text.strip():
        user_prompt += f"\n\n参考素材：\n{context_text.strip()[:3000]}"

    kwargs: dict[str, Any] = {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.4,
    }
    if model_id.strip():
        kwargs["model_id"] = model_id.strip()

    resp = await call_llm(**kwargs)
    raw = resp if isinstance(resp, str) else str((resp or {}).get("content") or resp or "")
    parsed = _parse_general_json(raw)
    if not parsed or not isinstance(parsed.get("topics"), list):
        raise ValueError("模型未返回有效的结构化题材数据，请稍后重试或切换模型")

    normalized: list[dict[str, Any]] = []
    for item in parsed["topics"][:8]:
        if not isinstance(item, dict) or not str(item.get("topic") or "").strip():
            continue
        heat = max(0, min(100, int(item.get("heat_score") or 60)))
        crowd = max(0, min(100, int(item.get("crowding_score") or 50)))
        gap = max(0, min(100, int(item.get("gap_score") or max(10, heat - int(crowd * 0.4) + 25))))
        raw_trend = item.get("trend")
        trend = (
            [max(0, min(100, int(v))) for v in raw_trend[:7]]
            if isinstance(raw_trend, list) and len(raw_trend) >= 3
            else [max(10, heat - 15), max(10, heat - 10), heat - 5, heat, min(98, gap)]
        )
        normalized.append({
            "topic": str(item.get("topic")).strip(),
            "stage": str(item.get("stage") or _classify_stage(heat, crowd, gap)).strip(),
            "heat_score": heat,
            "crowding_score": crowd,
            "gap_score": gap,
            "trend": trend,
            "opportunity": str(item.get("opportunity") or "").strip(),
            "risk": str(item.get("risk") or "").strip(),
            "samples": [str(s).strip() for s in (item.get("samples") or []) if str(s).strip()][:3],
        })

    normalized.sort(key=lambda x: (-x["gap_score"], -x["heat_score"]))
    return {
        "mode": "general",
        "query": q,
        "summary": str(parsed.get("summary") or f"已围绕「{q}」拆解 {len(normalized)} 个细分方向。"),
        "topics": normalized,
    }
