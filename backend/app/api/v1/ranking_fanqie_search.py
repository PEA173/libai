"""
T-421 番茄全站搜索路由（融合源选书用）。

GET /api/v1/ranking/fanqie/search?keyword=&page=0&page_size=10

为什么要单独一条：融合源弹窗以前在「已拉取的榜单数据」里做本地过滤，
榜单外的书永远搜不到。这里改问番茄自己的全站搜索，榜单之外的书也能搜到。

返回契约（前端据此区分两种空态）：
    · ok=true  + items=[]  → 真没搜到（「没有找到这本书，换个关键词试试」）
    · ok=false + error≠null → 搜索失败（「搜索暂时不可用，请稍后再试」+ 重试）
失败绝不伪装成空结果。
"""
import logging

from fastapi import APIRouter, HTTPException, Query

from app.services.fanqie_site_search_service import (
    NEUTRAL_ERROR_MESSAGE,
    fanqie_site_search,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ranking", tags=["番茄全站搜索"])


@router.get("/fanqie/search")
async def search_fanqie_books(
    keyword: str = Query(..., description="关键词（书名/作者），原样传给番茄，含标点不清洗"),
    page: int = Query(0, ge=0, description="页码，0 起"),
    page_size: int = Query(10, ge=1, le=30, description="每页条数（番茄站内固定 10 条）"),
):
    """番茄全站搜索：榜单之外的书同样能搜到；支持翻页。"""
    kw = (keyword or "").strip()
    if not kw:
        # 空关键词不是错误：前端此时应该还在"榜单浏览"模式
        return {
            "ok": True,
            "keyword": "",
            "effective_keyword": "",
            "page": page,
            "page_size": page_size,
            "total": None,
            "has_more": False,
            "items": [],
            "error": None,
            "message": "",
        }
    try:
        result = await fanqie_site_search.search(kw, page=page, page_size=page_size)
    except Exception as exc:  # noqa: BLE001 - 任何异常都按"搜索失败"中性上报
        logger.error(f"[FanqieSearchAPI] 搜索异常 [{kw}]: {exc}", exc_info=True)
        raise HTTPException(status_code=503, detail=NEUTRAL_ERROR_MESSAGE) from exc
    return result.to_dict()
