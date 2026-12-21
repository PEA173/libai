"""导出记录 / 路径管理端点（V23）。

导出文件写入后端本地导出目录后，这里提供：
- GET/PUT /settings/export-root          查看/修改导出根目录（持久化，重启不丢）
- GET  /novels/{id}/export/records       导出历史记录（新→旧）
- POST /export/records/{rid}/download    单文件下载（流式 FileResponse）
- POST /export/records/zip               选定记录打包 zip 下载
- POST /novels/{id}/export/zip           某本书全部导出记录打包 zip 下载
- POST /novels/{id}/export/open-dir      打开本地导出目录（Windows 资源管理器）
"""

from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from app.reader_v2.db import novel_store
from app.reader_v2.services import export_path_service as eps

router = APIRouter(prefix="", tags=["export-records"])


class ExportRootRequest(BaseModel):
    """导出根目录设置请求"""
    root: str


class ZipRequest(BaseModel):
    """打包 zip 请求：记录 id 列表"""
    record_ids: list[int]


@router.get("/settings/export-root")
async def get_export_root():
    """查询当前导出根目录（含可写状态）。"""
    root = await eps.get_export_root_dir()
    try:
        root.mkdir(parents=True, exist_ok=True)
        writable = True
    except OSError:
        writable = False
    # is_default：默认目录是程序数据目录下的 exports，界面只说「程序数据目录/exports」，
    # 不把服务器绝对路径摆给用户；用户自设目录才原样显示（那是他自己的路径管理）。
    return {"root": str(root), "writable": writable,
            "is_default": root.resolve() == eps.DEFAULT_EXPORT_ROOT.resolve()}


@router.put("/settings/export-root")
async def set_export_root(req: ExportRootRequest):
    """修改导出根目录（校验路径可写并持久化到 app_settings 表）。"""
    try:
        root = await eps.set_export_root_dir(req.root)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"root": str(root), "writable": True,
            "is_default": root.resolve() == eps.DEFAULT_EXPORT_ROOT.resolve()}


@router.get("/novels/{novel_id}/export/records")
async def list_export_records(novel_id: str):
    """查询一本书的导出历史记录（新→旧）。"""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")
    records = await eps.list_export_records(novel_id)
    return {"records": records, "total": len(records)}


def _record_or_404(rec: dict | None) -> dict:
    if not rec:
        raise HTTPException(status_code=404, detail="导出记录不存在")
    return rec


@router.post("/export/records/{record_id}/download")
async def download_export_record(record_id: int):
    """下载一条导出记录对应的文件（校验在导出根目录内）。"""
    rec = _record_or_404(await eps.get_export_record(record_id))
    try:
        src = eps._guard_path(rec["filepath"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not src.is_file():
        raise HTTPException(status_code=404, detail="导出文件已丢失")
    filename = rec["filename"]
    encoded = quote(filename)
    return FileResponse(
        path=str(src),
        media_type="application/octet-stream",
        filename=filename,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/export/records/zip")
async def zip_export_records(req: ZipRequest):
    """将选定导出记录打包为一个 zip 下载。"""
    if not req.record_ids:
        raise HTTPException(status_code=400, detail="请至少选择一条导出记录")
    try:
        buf = await eps.build_zip(req.record_ids)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    encoded = quote("export_records.zip")
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/novels/{novel_id}/export/zip")
async def zip_novel_exports(novel_id: str):
    """将一本书的全部导出记录打包为一个 zip 下载。"""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")
    records = await eps.list_export_records(novel_id)
    if not records:
        raise HTTPException(status_code=400, detail="该书暂无导出记录")
    buf = await eps.build_zip([r["id"] for r in records])
    filename = f"{eps.safe_filename(novel['title'])}_导出归档.zip"
    encoded = quote(filename)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/novels/{novel_id}/export/open-dir")
async def open_export_dir(novel_id: str):
    """打开一本书的导出目录（仅本地运行可用，Windows 打开资源管理器）。"""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")
    return await eps.open_export_dir(novel["title"])
