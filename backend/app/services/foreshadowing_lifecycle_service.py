"""
foreshadowing_lifecycle_service.py
伏笔全生命周期闭环校验与状态机自检服务（阶段 M.3）

基于作品伏笔档案与全书章节流，进行全生命周期闭环校验：
1. 伏笔生命周期状态机自检（planted 埋设 -> fermenting 发酵 -> resolved 已回收 -> abandoned 废弃）
2. 埋设与回收章节逻辑自洽性校验（防止穿越埋设或未来回收）
3. 长期休眠线索预警（跨度超过 25 章未呼应）
4. 全书伏笔闭环健康指数评分（0~100 分）
"""

import logging
import re
from typing import Any, Dict, List, Optional


def _parse_chapter_no(value: Any) -> Optional[int]:
    """plant_chapter/resolve_chapter 是 TEXT：可能是 '3'、'第3章' 或章名；取首个数字。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) or None
    m = re.search(r"\d+", str(value))
    return int(m.group()) if m else None

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


class ForeshadowingLifecycleService:
    """伏笔全生命周期自检与健康度评估服务"""

    @classmethod
    async def check_lifecycle(cls, novel_id: str) -> Dict[str, Any]:
        """对指定作品的伏笔网络进行全生命周期自检。"""
        clean_id = str(novel_id).replace("bridge-", "") if str(novel_id).startswith("bridge-") else str(novel_id)
        bridge_id = f"bridge-{clean_id}"
        id_candidates = (str(novel_id), clean_id, bridge_id)

        db = await get_standalone_db()
        try:
            # 1. 查询作品信息
            cur = await db.execute(
                "SELECT id, title FROM novels WHERE id IN (?, ?, ?) ORDER BY id ASC LIMIT 1",
                id_candidates,
            )
            n_row = await cur.fetchone()
            if not n_row:
                raise ValueError(f"作品不存在 (ID: {novel_id})")

            # 2. 查询章节最大章节序号与总章数
            cur = await db.execute(
                """SELECT MAX(chapter_number), COUNT(id)
                   FROM chapters WHERE novel_id IN (?, ?, ?)""",
                id_candidates,
            )
            c_stat = await cur.fetchone()
            max_chapter_num = c_stat[0] or 0
            total_chapters = c_stat[1] or 0

            # 3. 查询伏笔列表
            # 真表列名（database.py 建表）：description / plant_chapter / resolve_chapter，
            # 此前查 content/planted_chapter/resolved_chapter 必 500 no such column。
            cur = await db.execute(
                """SELECT id, title, description, plant_chapter, resolve_chapter, status, created_at
                   FROM foreshadowings WHERE novel_id IN (?, ?, ?)
                   ORDER BY id ASC""",
                id_candidates,
            )
            f_rows = await cur.fetchall()
        finally:
            await db.close()

        total_foreshadowings = len(f_rows)
        if total_foreshadowings == 0:
            return {
                "novel_id": str(novel_id),
                "total_count": 0,
                "score": 100,
                "health_level": "healthy",
                "status_distribution": {"planted": 0, "fermenting": 0, "resolved": 0, "abandoned": 0},
                "dormant_count": 0,
                "issues": [],
                "items": [],
                "summary": "当前作品暂未登记伏笔记录，故事主线处于自由展开状态。",
            }

        status_counts = {"planted": 0, "fermenting": 0, "resolved": 0, "abandoned": 0}
        dormant_items: List[Dict[str, Any]] = []
        issues: List[Dict[str, Any]] = []
        detailed_items: List[Dict[str, Any]] = []

        for r in f_rows:
            f_id = r[0]
            title = r[1] or "未命名线索"
            content = r[2] or ""
            planted = _parse_chapter_no(r[3]) or 1
            resolved = _parse_chapter_no(r[4])
            raw_status = (r[5] or "planted").lower()

            # 状态归一化
            if raw_status in {"resolved", "completed"}:
                state = "resolved"
            elif raw_status in {"abandoned", "discarded"}:
                state = "abandoned"
            elif raw_status in {"fermenting", "in_progress"}:
                state = "fermenting"
            else:
                # 若跨越章节 > 5 则视为发酵中
                state = "fermenting" if (max_chapter_num - planted >= 5 and not resolved) else "planted"

            status_counts[state] = status_counts.get(state, 0) + 1

            # 校验规则 1：埋设章节超出当前已写章节
            if planted > max_chapter_num and max_chapter_num > 0:
                issues.append({
                    "foreshadowing_id": f_id,
                    "title": title,
                    "severity": "warning",
                    "code": "PLANTED_FUTURE",
                    "message": f"埋设章节（第{planted}章）超出当前作品最新章节（第{max_chapter_num}章），疑似设定超前或草稿孤岛。",
                })

            # 校验规则 2：回收章节早于埋设章节
            if resolved and resolved < planted:
                issues.append({
                    "foreshadowing_id": f_id,
                    "title": title,
                    "severity": "error",
                    "code": "RESOLVED_BEFORE_PLANTED",
                    "message": f"回收章节（第{resolved}章）早于埋设章节（第{planted}章），时序因果倒置。",
                })

            # 校验规则 3：长期休眠伏笔（埋设已超 25 章仍未回收）
            is_dormant = False
            span_chapters = max_chapter_num - planted
            if state != "resolved" and state != "abandoned" and span_chapters >= 25:
                is_dormant = True
                dormant_items.append({
                    "id": f_id,
                    "title": title,
                    "planted_chapter": planted,
                    "span": span_chapters,
                })
                issues.append({
                    "foreshadowing_id": f_id,
                    "title": title,
                    "severity": "info",
                    "code": "LONG_DORMANT",
                    "message": f"线索已休眠跨越 {span_chapters} 章尚未呼应或收束，注意适度给予读者心理回响。",
                })

            detailed_items.append({
                "id": f_id,
                "title": title,
                "content": content,
                "planted_chapter": planted,
                "resolved_chapter": resolved,
                "lifecycle_state": state,
                "is_dormant": is_dormant,
                "span_chapters": span_chapters if state != "resolved" else (resolved - planted if resolved else 0),
            })

        # 健康度评分计算：基准 100 分，严重扣 15，警告扣 8，休眠扣 3
        deductions = 0
        for iss in issues:
            if iss["severity"] == "error":
                deductions += 15
            elif iss["severity"] == "warning":
                deductions += 8
            elif iss["severity"] == "info":
                deductions += 3

        resolved_ratio = status_counts["resolved"] / total_foreshadowings if total_foreshadowings > 0 else 0
        score = max(30, min(100, 100 - deductions))

        health_level = "healthy"
        if score < 60:
            health_level = "critical"
        elif score < 80:
            health_level = "warning"

        summary = (
            f"共登记 {total_foreshadowings} 条伏笔，已收束 {status_counts['resolved']} 条 "
            f"({round(resolved_ratio * 100)}%)，发酵中 {status_counts['fermenting']} 条，"
            f"休眠线索 {len(dormant_items)} 项，故事线索闭环评分 {score}/100。"
        )

        return {
            "novel_id": str(novel_id),
            "total_count": total_foreshadowings,
            "score": score,
            "health_level": health_level,
            "status_distribution": status_counts,
            "dormant_count": len(dormant_items),
            "issues": issues,
            "items": detailed_items,
            "summary": summary,
        }
