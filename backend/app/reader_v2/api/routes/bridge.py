"""创作数据桥接 API：创作软件书架/章节 ↔ AI-Reader 分析库同步。"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.reader_v2.services import bridge_service

router = APIRouter(tags=["reader-bridge"])


class ImportFromNovelRequest(BaseModel):
    novel_id: str
    # purpose: 作品用途标签。creative=创作作品（用户逐章写，可自动分析）；
    #          reference=参考作品（导入的大神书，仅作检索参考，永不自动分析）。
    #          不传（None）= 保持已有用途，自动同步不得覆盖用户标的参考作品。
    purpose: str | None = None


@router.post("/import-from-novel")
async def import_from_novel(req: ImportFromNovelRequest):
    """将创作软件中的小说（novels+chapters 表）增量同步到 AI-Reader 分析库。

    幂等：重复调用会基于章节内容 hash 跳过未变化的章节，内容变化或新增的
    章节写入 reader 库并重置为待分析状态。返回导入统计。
    """
    try:
        return await bridge_service.sync_novel_from_creative(
            req.novel_id, purpose=req.purpose
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/import-status/{creative_novel_id}")
async def import_status(creative_novel_id: str):
    """查询创作小说是否已桥接到 reader 库（工具页首次使用引导用）。"""
    try:
        return await bridge_service.get_import_status(creative_novel_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))