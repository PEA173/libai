"""Export / import novel data endpoints."""

import gzip
import json
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response

from app.middleware.auth import require_destructive_auth

from app.reader_v2.db import novel_store
from app.reader_v2.services import export_service

router = APIRouter(prefix="", tags=["export-import"])


def _decode_import_content(raw: bytes) -> dict:
    """Decode import file content — auto-detects gzip (.air) vs plain JSON."""
    # Detect gzip via magic bytes (1f 8b)
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except Exception:
            raise HTTPException(400, "无法解压 .air 文件")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(400, "无效的 JSON 文件")


@router.get("/novels/{novel_id}/export")
async def export_novel(
    novel_id: str,
    format: str = Query("json"),
    save_to_disk: bool = Query(False, description="写入本地导出目录并落 export_records 记录，返回 {files:[...]}"),
):
    """Export a novel with all analysis data.

    format=json (default): plain JSON response
    format=air: gzip-compressed JSON with .air extension
    format=markdown: human-readable per-chapter analysis report (.md)

    save_to_disk=True: 同时写入后端导出目录（根目录/{书名}/）并落记录，
    返回 {code, message, data:{files:[{filename,path,size_bytes,record_id}], root}}。
    """
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(404, "Novel not found")
    try:
        if format == "markdown":
            from app.reader_v2.services.chapter_facts_markdown_renderer import render_novel_markdown

            md, filename = await render_novel_markdown(novel_id)
            content = md.encode("utf-8")
            media_type = "text/markdown; charset=utf-8"
            export_type = "report"
            as_attachment_name = filename
        else:
            data = await export_service.export_novel(novel_id)

            if format == "air":
                json_bytes = json.dumps(data, ensure_ascii=False).encode("utf-8")
                content = gzip.compress(json_bytes, compresslevel=6)
                media_type = "application/x-air+gzip"
                export_type = "air"
                filename = f'{novel["title"]}.air'
                as_attachment_name = filename
            else:
                # Default: plain JSON
                filename = f'{novel["title"]}_export.json'
                content = json.dumps(data, ensure_ascii=False).encode("utf-8")
                media_type = "application/json"
                export_type = "data"
                as_attachment_name = filename

        # V23: 写入本地导出目录 + 落记录，返回文件列表供导出面板路径管理
        if save_to_disk:
            from app.reader_v2.services import export_path_service as eps

            try:
                file_info = await eps.write_export_file(
                    novel_id=novel_id,
                    novel_title=novel["title"],
                    export_type=export_type,
                    filename=filename,
                    content=content,
                )
            except Exception as e:
                raise HTTPException(500, f"Export write failed: {e}")
            root = await eps.get_export_root_dir()
            return JSONResponse(
                status_code=200,
                content={"code": 0, "message": "success", "data": {"files": [file_info], "root": str(root)}},
            )

        # 原流式下载行为（兼容旧调用方）
        encoded = quote(as_attachment_name)
        return Response(
            content=content,
            media_type=media_type,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Export failed: {e}")


@router.post("/novels/import/preview")
async def preview_import(file: UploadFile):
    """Upload an export file (.air or .json) and return a preview of what will be imported."""
    content = await file.read()
    data = _decode_import_content(content)

    try:
        preview = export_service.preview_import(data)
    except ValueError as e:
        raise HTTPException(400, str(e))

    # Enrich with LLM model info from chapter_facts
    facts = data.get("chapter_facts", [])
    if facts:
        models = set(f.get("llm_model") for f in facts if f.get("llm_model"))
        preview["llm_models"] = sorted(models) if models else []
    else:
        preview["llm_models"] = []

    # Check if a novel with the same title or file_hash exists
    from app.reader_v2.db.sqlite_db import get_connection

    novel_data = data.get("novel", {})
    file_hash = novel_data.get("file_hash")

    conn = await get_connection()
    try:
        if file_hash:
            cur = await conn.execute(
                "SELECT id, title FROM novels WHERE title = ? OR file_hash = ?",
                (novel_data.get("title"), file_hash),
            )
        else:
            cur = await conn.execute(
                "SELECT id, title FROM novels WHERE title = ?",
                (novel_data.get("title"),),
            )
        existing = await cur.fetchone()
        preview["existing_novel_id"] = existing["id"] if existing else None
    finally:
        await conn.close()

    return preview


@router.post("/novels/import/confirm", dependencies=[Depends(require_destructive_auth)])
async def confirm_import(file: UploadFile, overwrite: bool = False):
    """Import a novel from an exported file (.air or .json)."""
    content = await file.read()
    data = _decode_import_content(content)

    try:
        result = await export_service.import_novel(data, overwrite=overwrite)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"Import failed: {e}")

    return result
