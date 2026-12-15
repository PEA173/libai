"""
书库导出/导入 API
提供 .lybook 格式的导出和导入功能
"""

import os
import logging
from pathlib import Path
from fastapi import APIRouter, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from typing import Optional

from app.core import locality
from app.core.config import settings
from app.services.book_exporter import BookExporter, export_novel, import_novel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/book", tags=["书库管理"])

# 导出文件下载路由（独立注册，路径 /api/exports/{filename}，供前端导出后直接下载）
exports_download_router = APIRouter(tags=["书库导出"])

ALLOWED_EXPORT_EXTS = {".lybook", ".docx", ".txt", ".md", ".zip", ".epub", ".lzhbook"}
MEDIA_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".zip": "application/zip",
    ".lybook": "application/zip",
    ".epub": "application/epub+zip",
    ".lzhbook": "application/zip",
}


@exports_download_router.get("/exports/{filename}")
async def download_export_file(filename: str):
    """下载导出的排版稿件或 .lybook 备份文件。

    安全约束：校验文件后缀与路径，解析后的路径必须位于 exports 目录内（严格防路径穿越）。
    """
    name = Path(filename).name
    ext = Path(filename).suffix.lower()
    if name != filename or ext not in ALLOWED_EXPORT_EXTS:
        raise HTTPException(status_code=400, detail="非法的导出文件名")
    exports_dir = (settings.data_path / "exports").resolve()
    file_path = (exports_dir / name).resolve()
    # 同时允许 exports 根目录与其以作品名归档的子目录
    if not file_path.exists() or not file_path.is_file():
        candidates = list(exports_dir.glob(f"*/{name}"))
        if candidates and candidates[0].is_file():
            file_path = candidates[0].resolve()

    if not str(file_path).startswith(str(exports_dir)):
        raise HTTPException(status_code=400, detail="非法的导出文件路径")
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="导出文件不存在或已清理")
    return FileResponse(
        path=str(file_path),
        filename=name,
        media_type=MEDIA_TYPES.get(ext, "application/octet-stream"),
    )


# ========== 请求/响应模型 ==========

class ManuscriptExportRequest(BaseModel):
    """正文稿件标准化排版导出请求"""
    novel_id: str = Field(..., description="小说ID")
    format: str = Field("docx", description="导出格式: docx | txt | md | epub")
    platform: Optional[str] = Field(None, description="投稿平台格式: fanqie | qidian | qimao（指定后输出投稿专用TXT）")
    typesetting_preset: Optional[str] = Field("classic", description="版心排版预设: classic (经典文学) | modern (现代小说) | compact (网文精排)")
    include_toc: bool = Field(True, description="是否包含章节目录")
    include_synopsis: bool = Field(True, description="是否包含作品简介")
    page_break: bool = Field(True, description="Word 文档章节间是否分页")
    editorial_mode: Optional[str] = Field("clean", description="审校模式: clean (纯净终审出版稿) | annotated (审校双轨稿，保留批注)")
    chapter_ids: Optional[list[int]] = Field(None, description="指定导出的章节ID列表（为空则导出全书）")

class ExportRequest(BaseModel):
    """导出请求"""
    novel_id: str = Field(..., description="小说ID")


class ExportResponse(BaseModel):
    """导出响应"""
    code: int = Field(0, description="状态码")
    message: str = Field("success", description="状态消息")
    data: dict = Field(..., description="导出结果")


class ImportResponse(BaseModel):
    """导入响应"""
    code: int = Field(0, description="状态码")
    message: str = Field("success", description="状态消息")
    data: dict = Field(..., description="导入结果")


# ========== API 端点 ==========

@router.post("/export-manuscript")
async def export_manuscript_endpoint(req: ManuscriptExportRequest):
    """
    正文稿件标准化排版导出端点
    支持将全书或指定章节导出为规范排版的 Word (.docx)、纯文本带缩进 (.txt) 或 Markdown (.md)。
    """
    try:
        from app.services.manuscript_export_service import ManuscriptExportService
        result = await ManuscriptExportService.export(
            novel_id=req.novel_id,
            export_format=req.format,
            include_toc=req.include_toc,
            include_synopsis=req.include_synopsis,
            page_break=req.page_break,
            chapter_ids=req.chapter_ids,
            platform=req.platform,
            typesetting_preset=req.typesetting_preset or "classic",
            editorial_mode=req.editorial_mode or "clean",
        )
        return {
            "code": 0,
            "message": "success",
            "data": result,
        }
    except ImportError as e:
        # 依赖缺失（如 python-docx/openpyxl/reportlab）时不得把包名透给用户
        logger.error(f"[ManuscriptExport] 导出依赖缺失: {e}")
        raise HTTPException(status_code=503, detail="该导出格式暂不可用，请稍后再试")
    except ValueError as e:
        logger.warning(f"[ManuscriptExport] 参数校验失败: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[ManuscriptExport] 导出异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"正文排版导出失败: {str(e)}")


@router.post("/export", response_model=ExportResponse)
async def export_book(request: ExportRequest):
    """
    导出小说为 .lybook 格式

    - **novel_id**: 要导出的小说ID

    返回导出的文件路径和下载信息
    """
    try:
        exporter = BookExporter()
        file_path = await exporter.export(request.novel_id)

        return ExportResponse(
            code=0,
            message="success",
            data={
                "novel_id": request.novel_id,
                "file_path": file_path,
                "filename": Path(file_path).name,
            },
        )
    except ValueError as e:
        logger.warning(f"[BookExport] 导出失败: {e}")
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[BookExport] 导出异常: {e}")
        raise HTTPException(status_code=500, detail=f"导出失败: {str(e)}")


@router.post("/import", response_model=ImportResponse)
async def import_book(file: UploadFile = File(...)):
    """
    导入 .lybook 文件

    - **file**: .lybook 格式的 ZIP 文件

    返回导入的小说ID和基本信息
    """
    try:
        # 验证文件类型
        filename = file.filename or ""
        if not filename.endswith(".lybook"):
            raise HTTPException(status_code=400, detail="仅支持 .lybook 格式文件")

        # 验证文件大小 (50MB)
        content = await file.read()
        if len(content) > 50 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="文件大小不能超过 50MB")

        # 保存到临时文件（落点固定在本软件目录内：审计 A6 / 规矩 D-25）
        temp_dir = locality.tmp_dir()
        temp_path = temp_dir / f"import_{os.urandom(8).hex()}.lybook"
        with open(temp_path, "wb") as f:
            f.write(content)

        try:
            result = await import_novel(str(temp_path))
            return ImportResponse(
                code=0,
                message="success",
                data=result,
            )
        finally:
            # 清理临时文件
            if temp_path.exists():
                temp_path.unlink()

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[BookImport] 导入异常: {e}")
        raise HTTPException(status_code=500, detail=f"导入失败: {str(e)}")


# ========== 全维度极端容灾热快照归档与恢复端点 (K.1 & K.2) ==========

@router.post("/novels/{novel_id}/archive")
async def create_novel_snapshot_archive(novel_id: str):
    """
    一键生成指定作品的全维度极端容灾热快照归档包 (.lzhbook)。
    包含作品核心元数据、正文全部章节、大纲结构、人物档案、关系拓扑、伏笔、因果链与 SHA256 防篡改散列清单。
    """
    try:
        from app.services.novel_snapshot_archive_service import NovelSnapshotArchiveService
        result = await NovelSnapshotArchiveService.archive(novel_id=novel_id)
        return {
            "code": 0,
            "message": "success",
            "data": result,
        }
    except ValueError as e:
        logger.warning(f"[SnapshotArchive] 参数校验失败: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[SnapshotArchive] 归档异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"生成容灾快照失败: {str(e)}")


@router.post("/archive/verify")
async def verify_snapshot_archive(file: UploadFile = File(...)):
    """
    校验上传的 .lzhbook 快照归档文件的安全性与 SHA256 散列完整性。
    """
    try:
        filename = file.filename or ""
        if not (filename.endswith(".lzhbook") or filename.endswith(".lybook")):
            raise HTTPException(status_code=400, detail="仅支持 .lzhbook / .lybook 格式快照文件")

        content = await file.read()
        if len(content) > 100 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="文件大小不能超过 100MB")

        temp_dir = locality.tmp_dir()
        temp_path = temp_dir / f"verify_{os.urandom(8).hex()}.lzhbook"
        temp_path.write_bytes(content)

        try:
            from app.services.novel_snapshot_archive_service import NovelSnapshotArchiveService
            result = NovelSnapshotArchiveService.verify_archive(str(temp_path))
            return {
                "code": 0,
                "message": "success",
                "data": result,
            }
        finally:
            if temp_path.exists():
                temp_path.unlink()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[SnapshotVerify] 校验异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"快照校验失败: {str(e)}")


@router.post("/archive/restore")
async def restore_snapshot_archive(
    file: UploadFile = File(...),
    overwrite: bool = False,
):
    """
    从 .lzhbook 快照归档文件中还原作品及其全维度创作资产。
    支持事务隔离与损坏降级自愈。
    """
    try:
        filename = file.filename or ""
        if not (filename.endswith(".lzhbook") or filename.endswith(".lybook")):
            raise HTTPException(status_code=400, detail="仅支持 .lzhbook / .lybook 格式快照文件")

        content = await file.read()
        if len(content) > 100 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="文件大小不能超过 100MB")

        temp_dir = locality.tmp_dir()
        temp_path = temp_dir / f"restore_{os.urandom(8).hex()}.lzhbook"
        temp_path.write_bytes(content)

        try:
            from app.services.novel_snapshot_archive_service import NovelSnapshotArchiveService
            result = await NovelSnapshotArchiveService.restore_archive(
                file_path=str(temp_path),
                overwrite=overwrite,
            )
            return {
                "code": 0,
                "message": "success",
                "data": result,
            }
        finally:
            if temp_path.exists():
                temp_path.unlink()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[SnapshotRestore] 恢复异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"快照还原失败: {str(e)}")


class BookPackRequest(BaseModel):
    mode: str = Field("long", description="long（长篇建书包）| short（短故事投稿包）")


@router.post("/novels/{novel_id}/book-pack")
async def generate_book_pack_endpoint(novel_id: str, req: Optional[BookPackRequest] = None):
    """一键建书包：产出 5 个 ≤15 字书名 + 3 版首屏不折叠简介 + 推荐标签。"""
    import json as _json
    import re as _re
    from app.core.database import get_standalone_db

    mode = (req.mode if req else "long") or "long"
    db = await get_standalone_db()
    try:
        cur = await db.execute(
            "SELECT id, title, genre, description FROM novels WHERE id = ? LIMIT 1",
            (str(novel_id),),
        )
        n_row = await cur.fetchone()
        if not n_row:
            raise HTTPException(status_code=404, detail="作品不存在")
        novel_title = n_row[1] or "未命名作品"
        genre = n_row[2] or "网文"
        desc = n_row[3] or ""

        ch_cur = await db.execute(
            "SELECT title, content FROM chapters WHERE novel_id = ? ORDER BY chapter_num ASC, id ASC LIMIT 3",
            (str(novel_id),),
        )
        ch_rows = await ch_cur.fetchall()
    finally:
        await db.close()

    excerpt = "\n\n".join(
        f"{r[0] or ''}\n{(r[1] or '')[:600]}" for r in ch_rows if (r[1] or "").strip()
    )[:1800]

    # 保底结果（无模型/超时时依然返回合规结构）
    base_name = novel_title[:12]
    fallback_titles = [
        f"{base_name}"[:15],
        f"开局{base_name}"[:15],
        f"{genre}：{base_name}"[:15],
        f"逆命{base_name}"[:15],
        f"从零开始的{base_name}"[:15],
    ]
    fallback_synopses = [
        (desc or f"【{genre}·强冲突开局】{novel_title}，一朝变故打破平静，主角手握底牌步步逆袭，揭开尘封真相。").strip()[:260],
        f"所有人都以为他只是个弃子，直到那天真相揭开……（《{novel_title}》高能反转版简介）"[:260],
        f"如果重来一次，绝不再退让半步。{genre}热血爽文，节奏紧凑无尿点。"[:260],
    ]
    fallback_tags = [t for t in [genre, "强冲突", "快节奏", "反转", "无敌流" if mode == "long" else "短篇爽文"] if t][:5]

    titles = fallback_titles
    synopses = fallback_synopses
    tags = fallback_tags

    try:
        from app.core.llm_helper import call_llm
        prompt = (
            f"你是番茄/起点资深签约责编。请为这部{'短故事' if mode == 'short' else '长篇网文'}生成一键建书包，严格输出 JSON：\n"
            '{"titles": ["5个15字以内吸睛书名"], "synopses": ["3版120-220字手机首屏不折叠强钩子简介"], "tags": ["5个平台热门标签"]}\n'
            f"原书名：{novel_title}\n题材：{genre}\n现有简介：{desc[:300]}\n前3章节选：\n{excerpt}"
        )
        out = await call_llm(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
            max_tokens=900,
        )
        if isinstance(out, str) and "{" in out:
            m = _re.search(r"\{[\s\S]*\}", out)
            if m:
                parsed = _json.loads(m.group(0))
                if isinstance(parsed.get("titles"), list) and parsed["titles"]:
                    titles = [str(t).strip()[:15] for t in parsed["titles"] if str(t).strip()][:5]
                if isinstance(parsed.get("synopses"), list) and parsed["synopses"]:
                    synopses = [str(s).strip()[:320] for s in parsed["synopses"] if str(s).strip()][:3]
                if isinstance(parsed.get("tags"), list) and parsed["tags"]:
                    tags = [str(t).strip()[:16] for t in parsed["tags"] if str(t).strip()][:6]
    except Exception as e:
        logger.warning(f"[BookPack] LLM 生成建书包降级为规则版: {e}")

    return {
        "code": 0,
        "message": "success",
        "data": {
            "novel_id": str(novel_id),
            "mode": mode,
            "titles": titles,
            "synopses": synopses,
            "tags": tags,
        },
    }


@router.post("/novels/{novel_id}/submission-zip")
async def export_submission_zip_endpoint(novel_id: str):
    """
    一键导出带 900×1200 封面的投稿资料包 ZIP：
    1. 01_书名与简介.txt
    2. 02_全书正文_分卷排版.txt
    3. 03_全书正文.docx
    4. 04_封面_900x1200.jpg（若无封面自动生成 900×1200 规范底图）
    """
    import io
    import zipfile
    from datetime import datetime
    from app.core.database import get_standalone_db
    from app.services.manuscript_export_service import ManuscriptExportService

    db = await get_standalone_db()
    try:
        col_cur = await db.execute("PRAGMA table_info(novels)")
        novel_cols = {r[1] for r in await col_cur.fetchall()}
        cover_expr = "cover_url" if "cover_url" in novel_cols else ("cover" if "cover" in novel_cols else "''")
        cur = await db.execute(
            f"SELECT id, title, genre, description, {cover_expr} FROM novels WHERE id = ? LIMIT 1",
            (str(novel_id),),
        )
        n_row = await cur.fetchone()
        if not n_row:
            raise HTTPException(status_code=404, detail="作品不存在")
        novel_title = (n_row[1] or "未命名作品").strip()
        genre = (n_row[2] or "").strip()
        desc = (n_row[3] or "").strip()
        cover_ref = (n_row[4] or "").strip()
    finally:
        await db.close()

    # 1. 生成规范 TXT 与 Word（复用 ManuscriptExportService）
    txt_res = await ManuscriptExportService.export(novel_id=str(novel_id), export_format="txt", platform="fanqie")
    docx_res = await ManuscriptExportService.export(novel_id=str(novel_id), export_format="docx", platform="fanqie")

    txt_path = Path(txt_res.get("filepath") or txt_res.get("file_path") or "")
    docx_path = Path(docx_res.get("filepath") or docx_res.get("file_path") or "")

    # 2. 生成 900×1200 封面 JPG（优先缩放已有封面，否则 Pillow 生成规范纯色封面）
    cover_bytes = b""
    try:
        from PIL import Image, ImageDraw
        img = None
        if cover_ref:
            candidate = Path(cover_ref)
            if not candidate.is_absolute():
                candidate = Path(__file__).resolve().parents[2] / cover_ref.lstrip("/\\")
            if candidate.exists() and candidate.is_file():
                img = Image.open(candidate).convert("RGB")
        if img is None:
            img = Image.new("RGB", (900, 1200), color=(34, 42, 58))
            draw = ImageDraw.Draw(img)
            draw.rectangle([(48, 48), (852, 1152)], outline=(196, 164, 108), width=4)
        else:
            # 居中裁剪并缩放至 900x1200
            target_ratio = 900 / 1200
            w, h = img.size
            cur_ratio = w / max(1, h)
            if cur_ratio > target_ratio:
                new_w = int(h * target_ratio)
                left = (w - new_w) // 2
                img = img.crop((left, 0, left + new_w, h))
            else:
                new_h = int(w / target_ratio)
                top = (h - new_h) // 2
                img = img.crop((0, top, w, top + new_h))
            img = img.resize((900, 1200), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        cover_bytes = buf.getvalue()
    except Exception as e:
        logger.warning(f"[SubmissionZip] 封面处理降级: {e}")

    exports_dir = Path(__file__).resolve().parents[2] / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    safe_title = "".join(c for c in novel_title if c not in r'\/:*?"<>|')[:30] or "novel"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_name = f"{safe_title}_投稿资料包_{ts}.zip"
    zip_path = exports_dir / zip_name

    intro_text = (
        f"书名：{novel_title}\n"
        f"题材：{genre or '未分类'}\n"
        f"导出时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
        f"【作品简介】\n{desc or '（尚未填写简介）'}\n"
    )

    files_included: List[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("01_书名与简介.txt", intro_text.encode("utf-8"))
        files_included.append("01_书名与简介.txt")
        if txt_path.exists():
            zf.write(txt_path, arcname="02_全书正文_分卷排版.txt")
            files_included.append("02_全书正文_分卷排版.txt")
        if docx_path.exists():
            zf.write(docx_path, arcname="03_全书正文.docx")
            files_included.append("03_全书正文.docx")
        if cover_bytes:
            zf.writestr("04_封面_900x1200.jpg", cover_bytes)
            files_included.append("04_封面_900x1200.jpg")

    return {
        "code": 0,
        "message": "success",
        "data": {
            "novel_id": str(novel_id),
            "filename": zip_name,
            "file_path": str(zip_path),
            "download_url": f"/api/exports/{zip_name}",
            "size_bytes": zip_path.stat().st_size,
            "files": files_included,
            "cover_size": "900x1200" if cover_bytes else None,
        },
    }
