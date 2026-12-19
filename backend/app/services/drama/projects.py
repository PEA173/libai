"""漫剧工坊 · 项目服务

批 2 前半只做三件事：三种输入源立项、项目列表、项目详情的「真正生效的量」。
设计依据：docs/product-analysis/AI漫剧_业务对象与数据库设计_v1.md §3.1/§3.2/§7/§10.1

计数口径（不得对最终字符串回捞）：
- requested  已发起过生成的镜头数（attempts > 0）
- success    status='success'
- failed     status='failed'
- effective  status='success' AND qa_status='passed'   ← 唯一可进时间线的量
- generating status IN ('generating','retrying')
- pending    status='pending'（尚未发起）
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any, Dict, List, Optional

import aiosqlite

from app.core.paths import CRAWLER_DB_PATH, DATABASE_PATH

logger = logging.getLogger(__name__)

SOURCE_TYPES = ("novel", "ranking", "import")
RIGHTS_STATUSES = ("unknown", "open_ip", "licensed", "owned", "public_domain", "expired")

_PROJECT_COLUMNS = (
    "id, novel_id, text_store, source_type, source_ref, title, author, word_count, aspect_ratio, "
    "target_episode_seconds, target_total_seconds, style_asset_id, style_candidates, "
    "rights_status, budget_cents, spent_cents, status, created_at, updated_at"
)


def _now() -> int:
    return int(time.time())


def _new_id() -> str:
    return uuid.uuid4().hex


def _rows_to_dicts(cursor: aiosqlite.Cursor, rows: List[Any]) -> List[Dict[str, Any]]:
    keys = [d[0] for d in cursor.description]
    return [dict(zip(keys, row)) for row in rows]


async def _fetchall(path: str, sql: str, params: tuple = ()) -> tuple[List[str], List[Any]]:
    """只读连接取数据；调用方拿到 (列名, 字典行)"""
    async with aiosqlite.connect(f"file:{path}?mode=ro", uri=True, timeout=15.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(sql, params) as cur:
            rows = await cur.fetchall()
            keys = [d[0] for d in cur.description]
    return keys, [dict(zip(keys, r)) for r in rows]


# ========== 输入源解析（三源都必须真实存在，不许凭空立项）==========

async def resolve_novel_source(novel_id: str) -> Dict[str, Any]:
    """A 源：站内已有作品（app.db.novels + chapters 汇总字数）"""
    keys, rows = await _fetchall(
        str(DATABASE_PATH),
        "SELECT id, title FROM novels WHERE id = ?",
        (str(novel_id),),
    )
    if not rows:
        raise ValueError(f"站内作品不存在：novel_id={novel_id}")
    _, ch = await _fetchall(
        str(DATABASE_PATH),
        "SELECT COUNT(*) AS c, COALESCE(SUM(word_count), 0) AS w FROM chapters WHERE novel_id = ?",
        (str(novel_id),),
    )
    return {
        "source_type": "novel",
        "source_ref": str(novel_id),
        "novel_id": str(novel_id),
        "title": rows[0]["title"],
        "author": "",
        "word_count": int(ch[0]["w"] or 0),
        "chapter_count": int(ch[0]["c"] or 0),
    }


def _library_db_path() -> str:
    """下载书库的库文件（`novel_assistant.db`，与创作侧 app.db 是**两个 store**）。

    走 `get_novel_database().db_path` 而不是再拼一次路径 —— 书库位置只有下载器说了算。
    """
    from app.services.novel_database import get_novel_database

    return str(get_novel_database().db_path)


async def find_local_novel(*, book_id: str = "", title: str = "") -> Optional[Dict[str, Any]]:
    """在**两个 store** 里找这本书的正文：创作侧 app.db 与下载书库 novel_assistant.db。

    2026-10-04 实测纠正：只查 app.db 会得出"榜上 0/12 有正文"的错误结论 ——
    下载书库里 9 本全都有 `source_book_id`，榜上 2220 本里 8 本早已抓过（357MB / 3923 章），
    两库 novel id 交集为 0。所以"抓正文"的第一步必须是查书库，不是打番茄。

    返回带 `store`（app|library）与完整度，供上层决定 直接绑定 / 补缺章 / 整本抓。
    """
    bare = str(book_id or "").split("_")[-1]
    found: List[Dict[str, Any]] = []

    _, app_rows = await _fetchall(
        str(DATABASE_PATH),
        "SELECT n.id, n.title, n.author, n.source_book_id,"
        " (SELECT COUNT(*) FROM chapters c WHERE c.novel_id = n.id) AS chapter_count,"
        " (SELECT COALESCE(SUM(c.word_count), 0) FROM chapters c WHERE c.novel_id = n.id) AS text_words"
        " FROM novels n"
        " WHERE (COALESCE(n.source_book_id,'') <> '' AND n.source_book_id IN (?, ?))"
        "    OR (? <> '' AND n.title = ?)"
        " ORDER BY chapter_count DESC LIMIT 1",
        (str(book_id or ""), bare, str(title or ""), str(title or "")),
    )
    for r in app_rows:
        found.append({**r, "store": "app", "status": "unknown",
                      "total_chapters": int(r["chapter_count"] or 0)})

    # 书库永远要查：它才是"抓正文"的落点，榜上的书大多在这里而不在 app.db
    try:
        _, lib_rows = await _fetchall(
            _library_db_path(),
            "SELECT n.id, n.title, n.author, n.source_book_id, n.status,"
            " n.downloaded_chapters, n.total_chapters,"
            " (SELECT COUNT(*) FROM chapters c WHERE c.novel_id = n.id) AS chapter_count,"
            " (SELECT COALESCE(SUM(c.word_count), 0) FROM chapters c WHERE c.novel_id = n.id) AS text_words"
            " FROM novels n"
            " WHERE n.source_book_id IN (?, ?)"
            "    OR (? <> '' AND n.title = ?)"
            " ORDER BY chapter_count DESC LIMIT 1",
            (str(book_id or ""), bare, str(title or ""), str(title or "")),
        )
        found.extend({**r, "store": "library"} for r in lib_rows)
    except Exception as exc:  # noqa: BLE001 - 书库不可用要说"没查到"，不能让立项整条炸
        logger.warning("[漫剧工坊] 下载书库探测失败（按未入库处理）: %s", exc)

    if not found:
        return None
    best = max(found, key=lambda r: int(r["chapter_count"] or 0))
    have = int(best["chapter_count"] or 0)
    total = int(best.get("total_chapters") or 0)
    # 完整度按**章数**判，不信 novels.status：实测《末日生存方案供应商》status='completed'
    # 但本地 1234 章 / 官方目录 1272 章，仍缺 38 章（后加章与残章）。status 只在没有
    # 官方目录数可比时当兜底。
    if best["store"] == "app":
        complete = have > 0
    elif total > 0:
        complete = have >= total
    else:
        complete = str(best.get("status") or "") == "completed" and have > 0
    best["complete"] = complete
    best["missing_chapters"] = max(0, total - have) if best["store"] == "library" else 0
    best["candidates"] = [
        {"store": f["store"], "novel_id": f["id"], "chapter_count": int(f["chapter_count"] or 0)}
        for f in found]
    return best


async def resolve_ranking_source(book_id: str) -> Dict[str, Any]:
    """B 源：AI 扫榜库里的作品（crawler.db.ranking_books，只读）+ 本地正文探测"""
    _, rows = await _fetchall(
        str(CRAWLER_DB_PATH),
        "SELECT book_id, name, author, words, status, platform, category "
        "FROM ranking_books WHERE book_id = ? ORDER BY id DESC LIMIT 1",
        (str(book_id),),
    )
    if not rows:
        raise ValueError(f"榜上作品不存在：book_id={book_id}")
    r = rows[0]
    from app.services.pua_mapping import clean_ranking_text as _clean

    clean_title = _clean(r["name"] or "")
    local = await find_local_novel(book_id=str(book_id), title=clean_title)
    return {
        "source_type": "ranking",
        "source_ref": str(book_id),
        "novel_id": str(local["id"]) if local else "",
        "text_store": local["store"] if local else "",
        "has_text": bool(local and int(local["chapter_count"] or 0) > 0),
        "text_complete": bool(local and local.get("complete")),
        "chapter_count": int(local["chapter_count"]) if local else 0,
        "missing_chapters": int(local.get("missing_chapters") or 0) if local else 0,
        "library_status": str(local.get("status") or "") if local else "",
        "title": clean_title,
        "author": _clean(r["author"] or ""),
        "word_count": int(r["words"] or 0),
        "platform": r["platform"],
        "category": _clean(r["category"] or ""),
        "serial_status": _clean(r["status"] or ""),
    }


def resolve_import_source(filename: str, content: str) -> Dict[str, Any]:
    """C 源：用户自己导入的小说文本。正文在 create_project 里落成站内作品，这里只验长度。"""
    text = (content or "").strip()
    if len(text) < 200:
        raise ValueError(f"导入文本过短（{len(text)} 字），至少 200 字才够立项")
    return {
        "source_type": "import",
        "source_ref": filename or "imported.txt",
        "novel_id": "",
        "title": (filename or "imported.txt").rsplit(".", 1)[0][:80],
        "author": "",
        "word_count": len(text),
        "content": text,
    }


async def materialize_imported_text(title: str, author: str, content: str) -> Dict[str, Any]:
    """把导入的整包文本落成**站内作品**（novels + chapters），否则解析步永远读不到正文。

    切章复用 `txt_site_source.split_txt_into_chapters`（已处理站点头部/广告行/中文数字章号），
    不在这里再写一份切分规则。切不出章就把整包当一章落库并如实报 chapter_count=1。
    """
    from app.services.txt_site_source import split_txt_into_chapters

    chapters = split_txt_into_chapters(content or "")
    if not chapters:
        body = (content or "").strip()
        chapters = [{"no": 1, "title": "全文", "content": body}] if body else []
    if not chapters:
        raise ValueError("导入文本切不出任何正文，拒绝立项")

    novel_id = _new_id()
    now = _now()
    total = 0
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=30.0) as db:
        await db.execute(
            "INSERT INTO novels (id, title, author, description, genre, status, word_count,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (novel_id, title[:200], author or "", "漫剧工坊导入", "", "imported", 0, now, now),
        )
        for ch in chapters:
            words = len((ch.get("content") or "").strip())
            total += words
            await db.execute(
                "INSERT INTO chapters (id, novel_id, title, content, chapter_number,"
                " word_count, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (_new_id(), novel_id, str(ch.get("title") or f"第{ch.get('no')}章"),
                 ch.get("content") or "", int(ch.get("no") or 1), words, "draft", now, now),
            )
        await db.execute("UPDATE novels SET word_count=? WHERE id=?", (total, novel_id))
        await db.commit()
    logger.info("[漫剧工坊] 导入正文落库 %s｜《%s》%d 章 %d 字", novel_id, title, len(chapters), total)
    return {"novel_id": novel_id, "chapter_count": len(chapters), "word_count": total}


async def link_project_text(project_id: str) -> Dict[str, Any]:
    """抓完正文后重新绑定：按 book_id / 标题找本地作品，找到就写进项目。"""
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=30.0) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM drama_projects WHERE id=?", (project_id,))
        project = await cur.fetchone()
        if not project:
            raise ValueError(f"漫剧项目不存在：{project_id}")
        if project["novel_id"]:
            return {"linked": True, "novel_id": project["novel_id"], "already": True}
        local = await find_local_novel(book_id=project["source_ref"] or "",
                                       title=project["title"] or "")
        if not local:
            raise ValueError(
                f"本地仍然没有《{project['title']}》的正文（按书名与 book_id 都没匹配到）。"
                f"抓正文的任务要跑到「完成」才会入库，这里不提前绑定。")
        await db.execute(
            "UPDATE drama_projects SET novel_id=?, text_store=?, status='draft', updated_at=?"
            " WHERE id=?",
            (str(local["id"]), local["store"], _now(), project_id),
        )
        await db.commit()
    logger.info("[漫剧工坊] 正文绑定成功 %s -> %s 库 novel_id=%s（%d 章）",
                project_id[:8], local["store"], local["id"], local["chapter_count"])
    return {"linked": True, "novel_id": str(local["id"]), "text_store": local["store"],
            "chapter_count": int(local["chapter_count"]),
            "text_complete": bool(local.get("complete")),
            "missing_chapters": int(local.get("missing_chapters") or 0),
            "already": False}


# ========== 立项 ==========

async def create_project(
    *,
    source: Dict[str, Any],
    aspect_ratio: str = "9:16",
    target_episode_seconds: int = 120,
    target_total_seconds: int = 7200,
    rights_status: str = "unknown",
    budget_cents: int = 0,
    rights: Optional[Dict[str, Any]] = None,
) -> str:
    if source["source_type"] not in SOURCE_TYPES:
        raise ValueError(f"未知输入源类型：{source['source_type']}")
    if rights_status not in RIGHTS_STATUSES:
        raise ValueError(f"未知权利状态：{rights_status}")
    if not (30 <= target_episode_seconds <= 300):
        raise ValueError(f"单集时长 {target_episode_seconds}s 越界（平台口径单集 ≤5 分钟）")
    if not (600 <= target_total_seconds <= 12000):
        raise ValueError(f"单部总时长 {target_total_seconds}s 越界（平台口径 100~150 分钟）")

    project_id = _new_id()
    now = _now()
    source = dict(source)
    if source["source_type"] == "import" and not source.get("novel_id"):
        made = await materialize_imported_text(source["title"], source.get("author", ""),
                                              source.pop("content", ""))
        source.update(made)
        source["word_count"] = made["word_count"]
        source["text_store"] = "app"
    if source["source_type"] == "novel":
        source.setdefault("text_store", "app")
    # AI 扫榜来的作品一律直接放行：榜上的书都在平台 IP 库内，确权由平台侧处理，
    # 这里不再要求用户填授权证据（也不出黄牌）。用户显式选了更高级别（自有/已授权）则保留。
    if source["source_type"] == "ranking" and rights_status == "unknown":
        rights_status = "open_ip"
    # 没有正文的项目不能进生产，但也不硬拦（用户口径：权利/资格类不硬拦）——
    # 用 needs_text 把状态摆明，界面出黄牌 + 抓正文入口，而不是等点「解析原著」才炸。
    initial_status = "draft" if source.get("novel_id") else "needs_text"
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=30.0) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            "INSERT INTO drama_projects ("
            "id, novel_id, text_store, source_type, source_ref, title, author, word_count,"
            "aspect_ratio, target_episode_seconds, target_total_seconds, rights_status,"
            "budget_cents, spent_cents, status, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                project_id, source["novel_id"], source.get("text_store") or "app",
                source["source_type"], source["source_ref"],
                source["title"], source["author"], source["word_count"], aspect_ratio,
                target_episode_seconds, target_total_seconds, rights_status, budget_cents,
                0, initial_status, now, now,
            ),
        )
        if rights:
            await db.execute(
                "INSERT INTO drama_rights ("
                "id, project_id, rights_holder, authorization_type, evidence_path, scope,"
                "territory, media_type, start_at, end_at, verification_status, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    _new_id(), project_id,
                    rights.get("rights_holder", ""), rights.get("authorization_type", ""),
                    rights.get("evidence_path", ""), rights.get("scope", ""),
                    rights.get("territory", "CN"), rights.get("media_type", "comic_drama"),
                    int(rights.get("start_at", 0)), int(rights.get("end_at", 0)),
                    rights.get("verification_status", "unverified"), now,
                ),
            )
        await db.commit()
    logger.info(
        "[漫剧工坊] 立项成功 %s｜源=%s｜《%s》｜权利=%s｜阶段=%s",
        project_id[:8], source["source_type"], source["title"], rights_status, initial_status,
    )
    return project_id


async def add_rights_record(project_id: str, rights: Dict[str, Any],
                            rights_status: str = "") -> Dict[str, Any]:
    """补录一条权利记录（黄牌的消解路径）。项目不存在/内容全空直接报错，不假成功。"""
    if rights_status and rights_status not in RIGHTS_STATUSES:
        raise ValueError(f"未知权利状态：{rights_status}")
    holder = str(rights.get("rights_holder") or "").strip()
    auth_type = str(rights.get("authorization_type") or "").strip()
    evidence = str(rights.get("evidence_path") or "").strip()
    if not (holder or auth_type or evidence):
        raise ValueError("权利人、授权类型、证据至少填一项")
    record_id = _new_id()
    now = _now()
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=30.0) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT id FROM drama_projects WHERE id=?", (project_id,))
        if await cur.fetchone() is None:
            raise ValueError(f"漫剧项目不存在：{project_id}")
        await db.execute(
            "INSERT INTO drama_rights ("
            "id, project_id, rights_holder, authorization_type, evidence_path, scope,"
            "territory, media_type, start_at, end_at, verification_status, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, project_id, holder, auth_type, evidence,
             str(rights.get("scope") or ""), str(rights.get("territory") or "CN"),
             str(rights.get("media_type") or "comic_drama"),
             int(rights.get("start_at") or 0), int(rights.get("end_at") or 0),
             str(rights.get("verification_status") or "unverified"), now),
        )
        if rights_status:
            await db.execute(
                "UPDATE drama_projects SET rights_status=?, updated_at=? WHERE id=?",
                (rights_status, now, project_id),
            )
        await db.commit()
    return {"id": record_id, "project_id": project_id, "rights_status": rights_status or None}


# ========== 查询 ==========

async def list_projects(limit: int = 50) -> List[Dict[str, Any]]:
    _, rows = await _fetchall(
        str(DATABASE_PATH),
        f"SELECT {_PROJECT_COLUMNS} FROM drama_projects ORDER BY created_at DESC LIMIT ?",
        (limit,),
    )
    for r in rows:
        r["counts"] = await shot_counts(r["id"])
    return rows


async def get_project(project_id: str) -> Optional[Dict[str, Any]]:
    _, rows = await _fetchall(
        str(DATABASE_PATH),
        f"SELECT {_PROJECT_COLUMNS} FROM drama_projects WHERE id = ?",
        (project_id,),
    )
    if not rows:
        return None
    project = rows[0]
    project["counts"] = await shot_counts(project_id)
    project["episodes"] = await _episode_summary(project_id)
    _, rights = await _fetchall(
        str(DATABASE_PATH),
        "SELECT id, rights_holder, authorization_type, scope, territory, media_type,"
        " start_at, end_at, verification_status, evidence_path FROM drama_rights"
        " WHERE project_id = ? ORDER BY created_at DESC",
        (project_id,),
    )
    project["rights_records"] = rights
    # 正文在哪个库、缺不缺章，是解析步的前置条件；界面据此出黄牌，不让用户点了「解析」才知道没料
    store = project["text_store"] or "app"
    if project["novel_id"]:
        path = _library_db_path() if store == "library" else str(DATABASE_PATH)
        _, ch = await _fetchall(
            path,
            "SELECT COUNT(*) AS c, COALESCE(SUM(word_count),0) AS w FROM chapters WHERE novel_id=?",
            (project["novel_id"],),
        )
        have = int(ch[0]["c"] or 0)
        # 已绑定到书库时也要报缺几章：不读 novels.total_chapters 的话，
        # "下了 7 章/共 1200 章"会显示成"正文已在库"，把用户骗去点解析。
        total = have
        lib_status = ""
        if store == "library":
            _, meta = await _fetchall(
                path,
                "SELECT status, downloaded_chapters, total_chapters FROM novels WHERE id=?",
                (project["novel_id"],),
            )
            if meta:
                lib_status = str(meta[0]["status"] or "")
                total = max(int(meta[0]["total_chapters"] or 0), have)
        project["text_status"] = {
            "store": store,
            "has_text": have > 0,
            "chapter_count": have,
            "text_words": int(ch[0]["w"] or 0),
            "novel_id": project["novel_id"],
            "total_chapters": total,
            "missing_chapters": max(0, total - have),
            "library_status": lib_status,
        }
    else:
        local = await find_local_novel(book_id=project["source_ref"] or "",
                                       title=project["title"] or "")
        project["text_status"] = {
            "store": None,
            "has_text": False,
            "chapter_count": 0,
            "text_words": 0,
            "novel_id": None,
            "bindable_novel_id": str(local["id"]) if local else None,
            "bindable_store": local["store"] if local else None,
            "missing_chapters": int(local.get("missing_chapters") or 0) if local else 0,
            "library_status": str(local.get("status") or "") if local else "",
        }
    return project


async def shot_counts(project_id: str) -> Dict[str, Any]:
    """四级计数 —— 只从 drama_shots 的 status/qa_status 数，不做任何字符串回捞"""
    _, rows = await _fetchall(
        str(DATABASE_PATH),
        "SELECT COUNT(*) AS total,"
        " SUM(CASE WHEN s.attempts > 0 THEN 1 ELSE 0 END) AS requested,"
        " SUM(CASE WHEN s.status = 'success' THEN 1 ELSE 0 END) AS success,"
        " SUM(CASE WHEN s.status = 'failed' THEN 1 ELSE 0 END) AS failed,"
        " SUM(CASE WHEN s.status IN ('generating','retrying') THEN 1 ELSE 0 END) AS generating,"
        " SUM(CASE WHEN s.status = 'pending' THEN 1 ELSE 0 END) AS pending,"
        " SUM(CASE WHEN s.status = 'success' AND s.qa_status = 'passed' THEN 1 ELSE 0 END) AS effective"
        " FROM drama_shots s"
        " JOIN drama_episodes e ON e.id = s.episode_id"
        " WHERE e.project_id = ?",
        (project_id,),
    )
    r = rows[0]
    counts = {k: int(r[k] or 0) for k in
              ("total", "requested", "success", "failed", "generating", "pending", "effective")}
    counts["shots_total"] = counts["total"]
    counts["episodes_total"] = await _count("drama_episodes", project_id)
    # 资产缺口表（drama_asset_refs）属批 3，未上线时如实报 None，前端必须点名而不是显示 0
    counts["asset_gap"] = await _asset_gap_or_none(project_id)
    return counts


async def _count(table: str, project_id: str) -> int:
    _, rows = await _fetchall(
        str(DATABASE_PATH),
        f"SELECT COUNT(*) AS c FROM {table} WHERE project_id = ?",
        (project_id,),
    )
    return int(rows[0]["c"] or 0)


async def _episode_summary(project_id: str) -> List[Dict[str, Any]]:
    _, rows = await _fetchall(
        str(DATABASE_PATH),
        "SELECT id, seq, title, duration_seconds, duration_override, status"
        " FROM drama_episodes WHERE project_id = ? ORDER BY seq",
        (project_id,),
    )
    return rows


async def _asset_gap_or_none(project_id: str) -> Optional[int]:
    """drama_asset_refs 未建表时返回 None（= 未知），不返回 0 冒充「没有缺口」"""
    _, exists = await _fetchall(
        str(DATABASE_PATH),
        "SELECT name FROM sqlite_master WHERE type='table' AND name='drama_asset_refs'",
    )
    if not exists:
        return None
    _, rows = await _fetchall(
        str(DATABASE_PATH),
        "SELECT COUNT(*) AS c FROM drama_asset_refs ar"
        " JOIN drama_shots s ON s.id = ar.shot_id"
        " JOIN drama_episodes e ON e.id = s.episode_id"
        " WHERE e.project_id = ? AND ar.ref_class = 'PLAN_*'",
        (project_id,),
    )
    return int(rows[0]["c"] or 0)


# ========== 选源列表（给前端下拉用，只读）==========

async def list_novel_sources(limit: int = 100) -> List[Dict[str, Any]]:
    _, rows = await _fetchall(
        str(DATABASE_PATH),
        "SELECT n.id, n.title, COUNT(c.id) AS chapter_count"
        " FROM novels n LEFT JOIN chapters c ON c.novel_id = n.id"
        " GROUP BY n.id ORDER BY n.rowid DESC LIMIT ?",
        (limit,),
    )
    return rows

# 榜单候选不在这里读：前端复用 services/rankingApi（走 /api/v1/ranking/fanqie 的
# 四级降级 + isFresh/dataAsOf 口径）。本模块曾有一份 GROUP BY book_id 的 crawler.db 直读，
# 与它并存在同一界面上会产生两个"榜的真相"（名次/榜型/新鲜度都对不上），已删除。
