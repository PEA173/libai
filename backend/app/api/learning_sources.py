# backend/app/api/learning_sources.py
"""
学习来源库 API — 「创作思想与方法学习引擎」的原文层（GPT 方案 §二/§十三）。

通用设计：容纳任何思想/文学/理论来源（经典著作、鲁迅、金庸、叙事学、创作技法…），
不做任何单一作者的专用阅读器。学习内容与作品数据分离：来源不挂 novel_id，
方法提炼（原文 → 方法卡 → 创作技能）是下一步管线，在本层只负责「原文进得来、管得住」。

存储：app.db learning_sources（见 database.py，软删 deleted_at）。
"""
import json
import logging
import re
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, HTTPException, UploadFile, File
from pydantic import BaseModel, Field

logger = logging.getLogger("app")

router = APIRouter(prefix="/api/learning/sources", tags=["learning-sources"])

ALLOWED_EXT = {".txt", ".md"}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 单文件 2MB（一本单篇著作足够）
CATEGORY_DEFAULT = "classic"

# 内容清洗：BOM / \r\n 统一 / 控制字符（保留 \n\t）
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _clean_text(raw: str) -> str:
    text = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return _CTRL_RE.sub("", text).strip()


class SourceCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    author: str = Field(default="", max_length=60)
    category: str = Field(default=CATEGORY_DEFAULT, max_length=24)
    content: str = Field(min_length=1)
    tags: List[str] = Field(default_factory=list)
    notes: str = Field(default="", max_length=500)


class SourceUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=120)
    author: Optional[str] = Field(default=None, max_length=60)
    category: Optional[str] = Field(default=None, max_length=24)
    content: Optional[str] = None
    tags: Optional[List[str]] = None
    notes: Optional[str] = Field(default=None, max_length=500)


def _row_to_item(row) -> dict:
    """列表项：只带 SQL 截好的 200 字预览，绝不全量返回 content"""
    d = dict(row)
    d["content_preview"] = d.get("content_preview") or ""
    d["tags"] = json.loads(d.get("tags") or "[]")
    return d


@router.get("")
async def list_sources(category: str = "", keyword: str = "", limit: int = 100):
    """来源列表（软删除外，按更新时间倒序；category/keyword 过滤）"""
    from app.core.database import get_standalone_db
    db = await get_standalone_db("app")
    try:
        # row_factory 由 get_standalone_db 统一设为 aiosqlite.Row，此处不得覆盖：
        # 早期版本把它覆盖成了 None，取回的是 tuple，dict(row) 当场抛
        # "cannot convert dictionary update sequence element #0 to a sequence"——
        # 空表时 rows=[] 走不到那行，所以列表页一直「看起来正常」，导入第一条就 500。
        sql = ("SELECT id, title, author, category, source_type, char_count, "
               "tags, notes, substr(content, 1, 200) AS content_preview, "
               "created_at, updated_at "
               "FROM learning_sources WHERE deleted_at = ''")
        params: list = []
        if category:
            sql += " AND category = ?"
            params.append(category)
        from app.services.pinyin_search import is_latin_query, pinyin_any_match
        latin_kw = bool(keyword) and is_latin_query(keyword)
        if keyword and not latin_kw:
            sql += " AND (title LIKE ? OR author LIKE ? OR content LIKE ?)"
            kw = f"%{keyword}%"
            params += [kw, kw, kw]
        sql += " ORDER BY updated_at DESC, id DESC"
        if latin_kw:
            # 拼音搜需正文全文参与匹配，列表仍只回 200 字预览
            sql = sql.replace("substr(content, 1, 200) AS content_preview",
                              "substr(content, 1, 200) AS content_preview, content AS _full_content")
        else:
            sql += " LIMIT ?"
            params.append(max(1, min(limit, 300)))
        async with db.execute(sql, params) as cursor:
            rows = await cursor.fetchall()
        if latin_kw:
            rows = [r for r in rows if pinyin_any_match(
                [r["title"], r["author"], r["_full_content"]], keyword)]
            rows = rows[:max(1, min(limit, 300))]
        items = []
        for r in rows:
            d = dict(r); d.pop("_full_content", None)
            items.append(_row_to_item(d))
        return {"code": 0, "message": "success", "data": {"items": items, "total": len(items)}}
    except Exception as e:
        logger.error(f"学习来源列表查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"查询失败: {e}")
    finally:
        await db.close()


@router.get("/{source_id}")
async def get_source(source_id: int):
    """来源详情（含全文）"""
    from app.core.database import get_standalone_db
    db = await get_standalone_db("app")
    try:
        async with db.execute(
            "SELECT * FROM learning_sources WHERE id = ? AND deleted_at = ''",
            (source_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="学习来源不存在")
        d = dict(row)
        d["tags"] = json.loads(d.get("tags") or "[]")
        return {"code": 0, "message": "success", "data": d}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"学习来源详情查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"查询失败: {e}")
    finally:
        await db.close()


@router.post("")
async def create_source(req: SourceCreate):
    """导入来源（粘贴文本）"""
    from app.core.database import get_standalone_db
    content = _clean_text(req.content)
    if not content:
        raise HTTPException(status_code=400, detail="正文为空")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            ("INSERT INTO learning_sources "
             "(title, author, category, source_type, content, char_count, tags, notes, created_at, updated_at) "
             "VALUES (?, ?, ?, 'paste', ?, ?, ?, ?, ?, ?)"),
            (req.title.strip(), req.author.strip(), req.category or CATEGORY_DEFAULT,
             content, len(content), json.dumps(req.tags, ensure_ascii=False),
             req.notes.strip(), now, now),
        )
        await db.commit()
        return {"code": 0, "message": "success", "data": {"id": cursor.lastrowid, "char_count": len(content)}}
    except Exception as e:
        logger.error(f"学习来源导入失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"导入失败: {e}")
    finally:
        await db.close()


@router.post("/upload")
async def upload_source(file: UploadFile = File(...), category: str = CATEGORY_DEFAULT):
    """导入来源（上传 .txt/.md 文件，标题取文件名去扩展名）"""
    from app.core.database import get_standalone_db
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="文件超过 2MB 上限，请拆分后导入")
    ext = ("." + (file.filename or "").rsplit(".", 1)[-1].lower()) if "." in (file.filename or "") else ""
    if ext not in ALLOWED_EXT:
        raise HTTPException(status_code=400, detail=f"仅支持 {'/'.join(sorted(ALLOWED_EXT))} 文件")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = raw.decode("gb18030")  # 本地常见 GBK 文本兜底
        except UnicodeDecodeError:
            raise HTTPException(status_code=400, detail="文件编码无法识别（需 UTF-8 或 GBK）")
    content = _clean_text(text)
    if not content:
        raise HTTPException(status_code=400, detail="文件内容为空")
    title = (file.filename or "未命名来源").rsplit(".", 1)[0][:120]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            ("INSERT INTO learning_sources "
             "(title, author, category, source_type, content, char_count, tags, notes, created_at, updated_at) "
             "VALUES (?, '', ?, 'file', ?, ?, '[]', '', ?, ?)"),
            (title, category or CATEGORY_DEFAULT, content, len(content), now, now),
        )
        await db.commit()
        return {"code": 0, "message": "success", "data": {"id": cursor.lastrowid, "title": title, "char_count": len(content)}}
    except Exception as e:
        logger.error(f"学习来源文件导入失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"导入失败: {e}")
    finally:
        await db.close()


@router.put("/{source_id}")
async def update_source(source_id: int, req: SourceUpdate):
    """更新来源元信息/正文"""
    from app.core.database import get_standalone_db
    sets: list = []
    params: list = []
    if req.title is not None:
        sets.append("title = ?")
        params.append(req.title.strip()[:120])
    if req.author is not None:
        sets.append("author = ?")
        params.append(req.author.strip()[:60])
    if req.category is not None:
        sets.append("category = ?")
        params.append(req.category)
    if req.notes is not None:
        sets.append("notes = ?")
        params.append(req.notes.strip()[:500])
    if req.tags is not None:
        sets.append("tags = ?")
        params.append(json.dumps(req.tags, ensure_ascii=False))
    if req.content is not None:
        content = _clean_text(req.content)
        if not content:
            raise HTTPException(status_code=400, detail="正文为空")
        sets.append("content = ?")
        params.append(content)
        sets.append("char_count = ?")
        params.append(len(content))
    if not sets:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    sets.append("updated_at = ?")
    params.append(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    params.append(source_id)
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            f"UPDATE learning_sources SET {', '.join(sets)} WHERE id = ? AND deleted_at = ''",
            params,
        )
        await db.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="学习来源不存在")
        return {"code": 0, "message": "success", "data": {"id": source_id}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"学习来源更新失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"更新失败: {e}")
    finally:
        await db.close()


@router.delete("/{source_id}")
async def delete_source(source_id: int):
    """软删来源（保留可追溯）"""
    from app.core.database import get_standalone_db
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "UPDATE learning_sources SET deleted_at = ? WHERE id = ? AND deleted_at = ''",
            (now, source_id),
        )
        await db.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="学习来源不存在")
        return {"code": 0, "message": "success", "data": {"id": source_id}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"学习来源删除失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"删除失败: {e}")
    finally:
        await db.close()
