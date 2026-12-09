"""Series Bible export endpoint."""

import logging
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

router = APIRouter(prefix="/novels", tags=["series-bible"])

logger = logging.getLogger(__name__)


class SeriesBibleRequest(BaseModel):
    modules: list[str] | None = None
    template: str = "complete"  # "complete" | "author"
    format: str = "markdown"  # "markdown" | "docx" | "xlsx" | "pdf"
    chapter_start: int | None = None
    chapter_end: int | None = None
    export_all: bool = False  # True = all entities/relations/events (slow on large novels)
    # save_to_disk: 是否同时写入后端本地导出目录并落 export_records 记录。
    #  True  → 返回 JSON {files:[...]}（配合导出记录/路径管理面板）
    #  False → 保持原流式下载行为（兼容旧调用方）
    save_to_disk: bool = False


@router.post("/{novel_id}/series-bible/export")
async def export_series_bible(novel_id: str, req: SeriesBibleRequest | None = None):
    """Export Series Bible as Markdown, Word, Excel, or PDF file."""
    from app.reader_v2.services.series_bible_renderer import TEMPLATES, render_markdown
    from app.reader_v2.services.series_bible_service import collect_data

    body = req or SeriesBibleRequest()
    template = body.template if body.template in TEMPLATES else "complete"

    try:
        data = await collect_data(
            novel_id=novel_id,
            modules=body.modules,
            chapter_start=body.chapter_start,
            chapter_end=body.chapter_end,
            export_all=body.export_all,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    tpl_name = TEMPLATES[template]["name"]

    # Build filename with optional chapter range suffix
    range_suffix = ""
    if body.chapter_start is not None or body.chapter_end is not None:
        cs = body.chapter_start or data.chapter_range[0]
        ce = body.chapter_end or data.chapter_range[1]
        range_suffix = f"_Ch{cs}-{ce}"

    try:
        if body.format == "docx":
            from app.reader_v2.services.docx_renderer import render_docx

            buf = render_docx(data, template=template, export_all=body.export_all)
            filename = f"{data.novel_title}_{tpl_name}{range_suffix}.docx"
            content = buf.read()
            media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        elif body.format == "xlsx":
            from app.reader_v2.services.xlsx_renderer import render_xlsx

            buf = render_xlsx(data, template=template, export_all=body.export_all)
            filename = f"{data.novel_title}_{tpl_name}{range_suffix}.xlsx"
            content = buf.read()
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        elif body.format == "pdf":
            from app.reader_v2.services.pdf_renderer import render_pdf

            buf = render_pdf(data, template=template, export_all=body.export_all)
            filename = f"{data.novel_title}_{tpl_name}{range_suffix}.pdf"
            content = buf.read()
            media_type = "application/pdf"
        elif body.format == "json":
            import json
            from app.services.production_bible_service import ProductionBibleService
            prod_data = ProductionBibleService.compile_bible(novel_id=novel_id)
            filename = f"{data.novel_title}_{tpl_name}{range_suffix}.json"
            content = json.dumps(prod_data, ensure_ascii=False, indent=2).encode("utf-8")
            media_type = "application/json; charset=utf-8"
        else:
            filename = f"{data.novel_title}_{tpl_name}{range_suffix}.md"
            if template == "production":
                from app.services.production_bible_service import ProductionBibleService
                prod_data = ProductionBibleService.compile_bible(novel_id=novel_id)
                content = ProductionBibleService.render_markdown(prod_data).encode("utf-8")
            else:
                content = render_markdown(data, template=template, export_all=body.export_all).encode("utf-8")
            media_type = "text/markdown; charset=utf-8"
    except ImportError as e:
        # 依赖缺失（python-docx/openpyxl/reportlab）时不得把包名透给用户
        logger.error("SeriesBible 导出依赖缺失: %s", e)
        raise HTTPException(status_code=503, detail="该导出格式暂不可用，请稍后再试")

    # V23: 写入本地导出目录 + 落 export_records 记录，返回文件列表供路径管理面板展示
    if body.save_to_disk:
        from app.reader_v2.services import export_path_service as eps

        try:
            files = []
            file_info = await eps.write_export_file(
                novel_id=novel_id,
                novel_title=data.novel_title,
                export_type="bible",
                filename=filename,
                content=content,
            )
            files.append(file_info)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"导出写入失败: {e}")
        root = await eps.get_export_root_dir()
        return {
            "code": 0,
            "message": "success",
            "data": {"files": files, "root": str(root)},
        }

    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        },
    )


@router.get("/{novel_id}/series-bible/templates")
async def get_templates(novel_id: str):
    """Return available export templates."""
    from app.reader_v2.services.series_bible_renderer import get_template_info

    return {"templates": get_template_info()}
