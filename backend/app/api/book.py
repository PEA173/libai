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
