"""
comment_export.py - 段评/书评导出数据喂入与 TXT 渲染（下载与导出域）

背景：设置页段评 9 项此前只有 EPUB exporter 侧的渲染逻辑，TXT 导出无段评
代码、EPUB 端点从不抓段评/书评喂入，开关开了也不产出。本模块补齐数据链：

1. fetch_paragraph_comments_for_chapters：按章解析番茄 item_id（离线 manifest
   优先、在线目录兜底），逐章取段评计数，按正文顺序取前 30 个有评段落，
   再逐段抓热门段评，写入 chapter["comments"] / chapter["comment_counts"]，
   供 EPUB exporter 与 TXT 渲染共用同一份数据。
2. fetch_book_reviews：抓热门书评供 EPUB 书评页。
3. render_txt_chapter_comments：TXT 段评块渲染，消费最低点赞/每段条数/
   分隔线/标题/章节说明/实际条数 6 项设置（标记样式仅 EPUB）。

无数据与抓取失败必须明示：非番茄书、解析不到 item_id、接口失败都写入
chapter["comment_fetch_note"] 与返回 stats，导出文件里如实写出，不假装有段评。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

# 每章最多收录的有评段落数（与设置页文案、EPUB exporter 上限一致）
MAX_COMMENT_PARAGRAPHS_PER_CHAPTER = 30
# 逐段抓取条数：多于每段导出上限，给最低点赞过滤留候选
_FETCH_COUNT_PER_PARAGRAPH = 50
# 并发抓取上限，避免整本导出时把接口打满
_FETCH_CONCURRENCY = 6


def filter_paragraph_comments(
    raw_list: Any,
    min_likes: int,
    max_per_para: int,
) -> List[Dict[str, Any]]:
    """标准化并过滤单段评论列表，按点赞数从高到低截取（TXT/EPUB 共用）。"""
    normalized: List[Dict[str, Any]] = []
    if not isinstance(raw_list, list):
        return normalized
    for item in raw_list:
        if isinstance(item, dict):
            text = str(item.get("content") or item.get("text") or "").strip()
            try:
                likes = int(item.get("digg_count") or item.get("likes") or 0)
            except (TypeError, ValueError):
                likes = 0
            user = str(item.get("user_name") or item.get("author") or "").strip()
        else:
            text = str(item or "").strip()
            likes = 0
            user = ""
        if not text:
            continue
        if min_likes > 0 and likes < min_likes:
            continue
        normalized.append({"text": text, "likes": likes, "user": user})
    normalized.sort(key=lambda x: x["likes"], reverse=True)
    return normalized[: max(1, min(20, max_per_para))]


def _clean_fanqie_book_id(book_id: str) -> str:
    """番茄 book_id 为纯数字；带平台前缀（qidian_ 等）或非数字视为不支持段评。"""
    clean = str(book_id or "").replace("fanqie_", "").strip()
    return clean if clean.isdigit() else ""


async def _resolve_item_id_map(client: Any, clean_book_id: str) -> Dict[int, str]:
    """章号 -> item_id：离线 manifest 优先，在线目录兜底（整本只拉一次）。"""
    mapping: Dict[int, str] = {}
    try:
        manifest = client.get_offline_book_manifest(clean_book_id)
    except Exception:
        manifest = None
    chaps = ((manifest or {}).get("directory") or {}).get("chapters") or []
    for idx, ch in enumerate(chaps):
        item_id = str((ch or {}).get("item_id") or "").strip()
        if item_id:
            mapping[idx + 1] = item_id
    if mapping:
        return mapping
    try:
        online = await client.get_online_directory(clean_book_id)
    except Exception as exc:
        logger.warning(f"[CommentExport] 在线目录拉取失败 book={clean_book_id}: {exc}")
        online = []
    for ch in online or []:
        try:
            num = int(ch.get("chapter_number") or 0)
        except (TypeError, ValueError):
            continue
        item_id = str(ch.get("item_id") or "").strip()
        if num > 0 and item_id:
            mapping[num] = item_id
    return mapping


async def fetch_paragraph_comments_for_chapters(
    chapters: List[Dict[str, Any]],
    book_id: str,
    settings: Optional[Dict[str, Any]] = None,
    client: Any = None,
) -> Dict[str, Any]:
    """为章节列表抓取段评并原地写入 comments/comment_counts。

    返回 stats：{supported, reason, chapters_total, chapters_with_comments,
    paragraphs, comments, failed_chapters}。不支持/失败时每章写入
    comment_fetch_note 明示原因。
    """
    stats: Dict[str, Any] = {
        "supported": False,
        "reason": "",
        "chapters_total": len(chapters),
        "chapters_with_comments": 0,
        "paragraphs": 0,
        "comments": 0,
        "failed_chapters": 0,
    }
    clean_book_id = _clean_fanqie_book_id(book_id)
    if not clean_book_id:
        stats["reason"] = "本书不是番茄来源，暂不支持段评导出，本次未附带段评。"
        for ch in chapters:
            ch["comment_fetch_note"] = stats["reason"]
        return stats
    if client is None:
        from app.services.fanqie_app_client import fanqie_app_client

        client = fanqie_app_client
    stats["supported"] = True

    item_map = await _resolve_item_id_map(client, clean_book_id)
    semaphore = asyncio.Semaphore(_FETCH_CONCURRENCY)

    async def _fetch_chapter(ch: Dict[str, Any]) -> None:
        item_id = str(ch.get("item_id") or "").strip()
        if not item_id:
            try:
                num = int(ch.get("chapter_number") or 0)
            except (TypeError, ValueError):
                num = 0
            item_id = item_map.get(num, "")
        if not item_id:
            ch["comment_fetch_note"] = "本章未能解析番茄章节 ID，段评未取到。"
            stats["failed_chapters"] += 1
            return
        async with semaphore:
            counts, ok = await client.get_chapter_paragraph_comment_counts_result(
                item_id, book_id=clean_book_id
            )
            if not ok:
                ch["comment_fetch_note"] = "本章段评抓取失败（接口无响应），本次未附带段评。"
                stats["failed_chapters"] += 1
                return
            para_idxs = sorted(idx for idx, cnt in counts.items() if cnt > 0)[
                :MAX_COMMENT_PARAGRAPHS_PER_CHAPTER
            ]
            comments: Dict[int, List[Dict[str, Any]]] = {}
            failed_paras = 0
            for p_idx in para_idxs:
                lst, p_ok = await client.get_paragraph_comments_result(
                    item_id,
                    p_idx,
                    offset=0,
                    count=_FETCH_COUNT_PER_PARAGRAPH,
                    book_id=clean_book_id,
                )
                if not p_ok:
                    failed_paras += 1
                    continue
                if lst:
                    comments[p_idx] = lst
        if comments:
            ch["comments"] = comments
            ch["comment_counts"] = {idx: counts.get(idx, len(v)) for idx, v in comments.items()}
            stats["chapters_with_comments"] += 1
            stats["paragraphs"] += len(comments)
            stats["comments"] += sum(len(v) for v in comments.values())
        if failed_paras:
            ch["comment_fetch_note"] = (
                f"本章有 {failed_paras} 个段落的段评抓取失败，已收录其余段落。"
                if comments
                else "本章段评抓取失败（接口无响应），本次未附带段评。"
            )
            if not comments:
                stats["failed_chapters"] += 1

    await asyncio.gather(*(_fetch_chapter(ch) for ch in chapters))
    if stats["failed_chapters"] and stats["chapters_with_comments"] == 0:
        stats["reason"] = "段评抓取失败或无可用章节 ID，本次未附带段评。"
    logger.info(
        "[CommentExport] 段评抓取完成 book=%s 章=%s 有评章=%s 段=%s 条=%s 失败章=%s",
        clean_book_id,
        stats["chapters_total"],
        stats["chapters_with_comments"],
        stats["paragraphs"],
        stats["comments"],
        stats["failed_chapters"],
    )
    return stats


async def fetch_book_reviews(
    book_id: str,
    client: Any = None,
    count: int = 50,
) -> Tuple[List[Dict[str, Any]], str]:
    """抓热门书评。返回 (reviews, note)；note 非空表示未取到及原因，须明示。"""
    clean_book_id = _clean_fanqie_book_id(book_id)
    if not clean_book_id:
        return [], "本书不是番茄来源，暂不支持书评导出。"
    if client is None:
        from app.services.fanqie_app_client import fanqie_app_client

        client = fanqie_app_client
    reviews, ok = await client.get_book_reviews_result(clean_book_id, count=count)
    if not ok:
        return [], "书评抓取失败（接口无响应），本次未附带书评。"
    if not reviews:
        return [], "当前书籍暂无可收录的公开热门书评。"
    return reviews, ""


def render_txt_chapter_comments(
    chapter: Dict[str, Any],
    settings: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], int, int]:
    """渲染一章的 TXT 段评块。返回 (lines, 收录段落数, 收录条数)。

    消费设置：comment_min_likes / comment_max_per_paragraph / comment_divider /
    comment_heading_style / comment_write_chapter_note /
    comment_show_exported_count。抓取失败说明（comment_fetch_note）不受
    章节说明开关影响，始终写出（设置页文案承诺）。
    """
    cfg = settings or {}
    min_likes = int(cfg.get("comment_min_likes", 0) or 0)
    max_per_para = int(cfg.get("comment_max_per_paragraph", 5) or 5)
    divider = str(cfg.get("comment_divider", "none") or "none")
    heading = str(cfg.get("comment_heading_style", "index_with_orig") or "index_with_orig")
    write_note = bool(cfg.get("comment_write_chapter_note", True))
    show_count = bool(cfg.get("comment_show_exported_count", False))

    para_comments = chapter.get("comments") or {}
    lines: List[str] = []
    exported_para = 0
    exported_num = 0

    def _key(k: Any) -> int:
        try:
            return int(k)
        except (TypeError, ValueError):
            return 0

    for p_idx in sorted(para_comments.keys(), key=_key):
        if exported_para >= MAX_COMMENT_PARAGRAPHS_PER_CHAPTER:
            break
        filtered = filter_paragraph_comments(para_comments.get(p_idx), min_likes, max_per_para)
        if not filtered:
            continue
        exported_para += 1
        exported_num += len(filtered)
        if heading == "index_with_orig":
            lines.append(f"【段评{exported_para}（原始段索引：{_key(p_idx)}）】")
        elif heading == "index_only":
            lines.append(f"【段评{exported_para}】")
        else:
            lines.append(f"[段评{exported_para}]")
        for c_i, c in enumerate(filtered):
            if c_i > 0:
                if divider == "dashed":
                    lines.append("---")
                elif divider == "solid":
                    lines.append("———")
                elif divider == "blank_line":
                    lines.append("")
            user_prefix = f"{c['user']}：" if c["user"] else ""
            like_suffix = f"（👍 {c['likes']}）" if c["likes"] > 0 else ""
            lines.append(f"　　{user_prefix}{c['text']}{like_suffix}")
        lines.append("")

    fetch_note = str(chapter.get("comment_fetch_note") or "").strip()
    if exported_para:
        if write_note:
            lines.append(
                f"段评导出说明：本章按正文顺序收录 {exported_para} 个有评段落，"
                f"共 {exported_num} 条热门段评（每段最多 {max_per_para} 条"
                f"{f'，最低点赞 ≥ {min_likes}' if min_likes > 0 else ''}）。"
            )
        if show_count:
            lines.append(f"本章实际收录 {exported_para} 个段落，共 {exported_num} 条段评。")
    elif write_note and not fetch_note:
        lines.append("段评导出说明：本章未取到可收录的段评。")
    if fetch_note:
        lines.append(f"段评导出说明：{fetch_note}")
    return lines, exported_para, exported_num
