"""fanqie_short_story.py — 番茄 App 短故事频道采集与落库。

真实上游（2026-12-08 实测）：
    GET https://novel.snssdk.com/api/novel/channel/homepage/new_category/book_list/v1/
        ?aid=1967&app_name=novelapp&device_platform=android
        &gender=1&category_id=<短故事标签ID>&offset=0&limit=30

- `gender=1` 是 App 短故事频道口径（与长篇男/女频 1/0 不是同一套枚举）；
- 条目 `genre=8` 才是短故事；`genre=0` 是长篇，必须过滤掉；
- `read_count` 通常为空，`heat` 写 0 表示“平台未下发”，不伪造在读；
- 短故事频道没有“全部”分类，首访默认用「婚姻家庭」。

落库口径：
- `ranking_books.rank_type='短故事'`、`gender='short'`；
- 同一本书可以出现在多个标签频道下，因此 `category` 存**本次请求的标签名**
  （即用户选中的频道），书的真实主分类写入 `sub_category`，真实标签写入 `tags`；
- 快照 `daily_ranking_snapshots.channel` 不允许 'short'，由 ranking_service 统一映射为 'mixed'。
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from loguru import logger

from app.models.ranking import RankingBook
from app.services.fanqie_app_client import fanqie_app_client, normalize_cover_url

# 番茄 App 短故事频道真实标签 ID（2026-12-08 逐个实测：gender=1 下至少返回 1 条 genre=8）
SHORT_STORY_CATEGORY_IDS: Dict[str, int] = {
    # 短故事专有主分类
    "婚姻家庭": 1379,
    "女生生活": 1380,
    "男生生活": 1381,
    "青春虐恋": 1382,
    "虐心婚恋": 1383,
    "男生情感": 1384,
    "悬疑惊悚": 1385,
    "养崽文": 1386,
    "追夫火葬场": 1387,
    "打脸逆袭": 1389,
    "沙雕搞笑": 1390,
    # 复用长篇分类/标签，但实测在短故事频道有真实短篇内容
    "爽文": 597,
    "现代": 757,
    "大女主": 760,
    "家庭": 125,
    "虐文": 95,
    "救赎": 620,
    "古代": 758,
    "现实情感": 754,
    "甜宠": 96,
    "白月光": 615,
    "追妻火葬场": 616,
    "霸总": 892,
    "玄幻仙侠": 1013,
    "现代言情": 3,
    "职场": 127,
    "励志": 299,
    "先虐后甜": 759,
    "婚恋": 34,
    "现言甜宠": 395,
    "校园": 4,
    "豪门世家": 473,
    "逆袭": 739,
    "古代言情": 5,
    "脑洞": 755,
    "金手指": 617,
    "暗恋": 482,
    "女配": 585,
    "复仇": 776,
    "婆媳": 940,
    "纯爱": 1012,
    "民间奇闻": 933,
    "豪门总裁": 748,
    "宫斗宅斗": 246,
    "其他": 31,
    "青梅竹马": 387,
    "年代": 79,
    "先婚后爱": 265,
    "替身": 470,
    "破镜重圆": 475,
    "古风世情": 1139,
    "真假千金": 844,
    "追妻": 842,
    "病娇": 380,
    "萌宝": 28,
    "科幻": 1092,
    "女性成长": 1048,
    "医生": 487,
    "犯罪": 305,
    "万人迷": 649,
    "女频衍生": 1015,
    "姐弟恋": 762,
    "团宠": 94,
    "玄学": 929,
    "奇妙物语": 931,
    "豪门": 936,
    # 兼容别名（与上面的真实 ID 相同，避免前端旧值报错）
    "现实生活": 754,
    "成功励志": 299,
    "虐恋": 1382,
}

DEFAULT_SHORT_STORY_CATEGORY = "婚姻家庭"
SHORT_STORY_RANK_TYPE = "短故事"
SHORT_STORY_GENDER = "short"
# 同一标签 60 秒内最多打一次上游：频道切换/React 双 effect 不会把 App 接口打爆
SHORT_SYNC_MIN_INTERVAL_SECONDS = 60
_SHORT_SYNC_LAST: Dict[str, float] = {}


def _to_int(value: Any) -> int:
    raw = str(value or "").strip().replace(",", "")
    if not raw:
        return 0
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return 0


def _to_float(value: Any) -> float:
    raw = str(value or "").strip()
    if not raw:
        return 0.0
    try:
        return round(float(raw), 2)
    except (TypeError, ValueError):
        return 0.0


def _parse_tags(item: Dict[str, Any], requested_category: str) -> List[str]:
    """从 category_v2 提取真实标签名，并保证本次频道标签在列表中。"""
    tags: List[str] = []
    raw = item.get("category_v2")
    if raw:
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(parsed, list):
                for entry in parsed:
                    if not isinstance(entry, dict):
                        continue
                    name = str(entry.get("Name") or "").strip()
                    if name and name not in tags:
                        tags.append(name)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            logger.debug(f"[FanqieShortStory] category_v2 解析失败: {exc}")
    if requested_category and requested_category not in tags:
        tags.insert(0, requested_category)
    return tags


def parse_short_story_item(
    item: Dict[str, Any], requested_category: str, rank: int
) -> Optional[RankingBook]:
    """把 App 短故事条目转成 RankingBook；无效条目返回 None。"""
    if not isinstance(item, dict) or str(item.get("genre", "")) != "8":
        return None
    book_id = str(item.get("book_id") or "").strip()
    title = str(item.get("book_name") or item.get("title") or "").strip()
    if not book_id or not title:
        return None

    real_category = str(item.get("category") or "").strip()
    tags = _parse_tags(item, requested_category)
    cover = normalize_cover_url(str(item.get("thumb_url") or item.get("audio_thumb_uri") or ""))
    status = "已完结" if str(item.get("creation_status")) == "0" else "连载中"
    description = str(item.get("abstract") or "").strip()

    return RankingBook(
        book_id=book_id,
        rank=max(int(rank), 1),
        name=title,
        author=str(item.get("author") or "").strip(),
        # 频道口径：本次用户选中的标签就是榜单分类，真实主分类放 sub_category
        category=requested_category,
        sub_category=real_category or None,
        last_chapter_title=str(item.get("first_chapter_title") or "").strip() or None,
        words=_to_int(item.get("word_number")),
        status=status,
        platform="fanqie",
        # read_count 实测为空：0 = 平台未下发，不是“零人在读”
        heat=_to_int(item.get("read_count")),
        heat_trend="stable",
        rank_pos_diff=_to_int(item.get("rank_pos_diff")),
        weekly_clicks=0,
        collection_count=0,
        rating=_to_float(item.get("score")),
        tags=json.dumps(tags, ensure_ascii=False),
        description=description,
        cover_url=cover,
        rank_type=SHORT_STORY_RANK_TYPE,
        gender=SHORT_STORY_GENDER,
    )


def short_story_books_from_page(
    items: List[Dict[str, Any]], requested_category: str, start_rank: int = 1
) -> List[RankingBook]:
    """批量转换并按 book_id 去重（同一页可能重复返回）。"""
    books: List[RankingBook] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        book = parse_short_story_item(item, requested_category, start_rank + index)
        if book is None or book.book_id in seen:
            continue
        seen.add(book.book_id)
        books.append(book)
    return books


async def sync_short_story_channel(category: str, limit: int = 100) -> Dict[str, Any]:
    """抓取并落库一个短故事标签频道。

    返回 {success, total, message, category, category_desc}。
    不写空快照：上游没有短故事时直接按失败返回，不拿旧数据冒充更新。
    """
    cat = str(category or "").strip()
    if cat in ("", "全部分类", "全部"):
        cat = DEFAULT_SHORT_STORY_CATEGORY
    category_id = SHORT_STORY_CATEGORY_IDS.get(cat)
    if not category_id:
        return {
            "success": False,
            "total": 0,
            "message": f"未登记的短故事分类: {cat}",
            "category": cat,
            "category_desc": "",
        }

    now_mono = time.monotonic()
    last_sync = _SHORT_SYNC_LAST.get(cat, 0.0)
    if last_sync and now_mono - last_sync < SHORT_SYNC_MIN_INTERVAL_SECONDS:
        logger.info(f"[FanqieShortStory] {cat} 距上次同步不足 60s，直接读库")
        return {
            "success": True,
            "total": 0,
            "message": "近期已同步",
            "category": cat,
            "category_desc": "",
            "skipped": True,
        }

    target = max(1, min(int(limit or 100), 300))
    collected: List[Dict[str, Any]] = []
    offset = 0
    category_desc = ""
    while len(collected) < target:
        page = await fanqie_app_client.fetch_short_story_page(
            category_id, offset=offset, limit=min(100, target - len(collected))
        )
        page_items = page.get("items") or []
        category_desc = category_desc or str(page.get("category_desc") or "")
        if not page_items:
            break
        collected.extend(page_items)
        if not page.get("has_more"):
            break
        raw_count = int(page.get("raw_count") or len(page_items))
        offset += max(raw_count, 1)

    books = short_story_books_from_page(collected, cat, start_rank=1)
    if not books:
        logger.warning(f"[FanqieShortStory] {cat} 上游未返回短故事（raw={len(collected)}）")
        return {
            "success": False,
            "total": 0,
            "message": f"{cat} 上游暂无短故事数据",
            "category": cat,
            "category_desc": category_desc,
        }

    # 番茄短故事榜单 abstract 通常只重复标题（9~24 字），为前 5 本并发补齐第 1 章完整开篇导语（约 450 字按完整句尾截断）
    try:
        from app.api.v1.downloader import get_chapter_content
        import asyncio as _asyncio

        async def _fill_lead(bk: RankingBook) -> None:
            desc = (bk.description or "").strip()
            if len(desc) > len(bk.name or "") + 12:
                return
            try:
                ch = await _asyncio.wait_for(get_chapter_content(bk.book_id, 1), timeout=8.0)
                raw_c = str((ch or {}).get("content") or "").strip()
                if len(raw_c) < 60:
                    return
                clip = raw_c[:480]
                m_end = max(clip.rfind("。"), clip.rfind("！"), clip.rfind("？"), clip.rfind("”"), clip.rfind("」"))
                bk.description = (clip[: m_end + 1] if m_end >= 120 else clip).strip()
            except Exception as lead_err:
                logger.debug(f"[FanqieShortStory] 短故事导语补全跳过 ({bk.book_id}): {lead_err}")

        await _asyncio.gather(*[_fill_lead(bk) for bk in books[:5]])
    except Exception as enrich_err:
        logger.debug(f"[FanqieShortStory] 批量导语补全跳过: {enrich_err}")

    from app.services.ranking_service import RankingService

    save_ok = await RankingService.save_books(books)
    if save_ok:
        _SHORT_SYNC_LAST[cat] = time.monotonic()
        try:
            await RankingService.record_board_snapshot(
                books,
                platform="fanqie",
                gender=SHORT_STORY_GENDER,
                rank_type=SHORT_STORY_RANK_TYPE,
                category=cat,
                source="fanqie_app_short",
            )
        except Exception as exc:
            # 快照失败不回滚 ranking_books：榜单可读优先，快照只是历史增量
            logger.warning(f"[FanqieShortStory] {cat} 快照落库失败（不影响主榜）: {exc}")
    logger.info(
        f"[FanqieShortStory] {cat}({category_id}) 抓取 {len(collected)} 条，"
        f"落库 {len(books)} 本，save_ok={save_ok}"
    )
    return {
        "success": bool(save_ok),
        "total": len(books),
        "message": f"短故事 {cat} 同步完成，共 {len(books)} 本" if save_ok else "短故事保存失败",
        "category": cat,
        "category_desc": category_desc,
    }
