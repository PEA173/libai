"""
P2-B: 市场兼容度 API 路由。
"""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.core.market_compat_calculator import MarketCompatCalculator
from app.services.topic_hotspot_radar import mine_general_topic_gaps, mine_novel_topic_gaps

market_router = APIRouter(prefix="/api/market", tags=["market"])


class NovelTopicRadarRequest(BaseModel):
    books: list[dict] = Field(default_factory=list, description="当前榜单作品列表")
    top_n: int = Field(default=12, ge=1, le=24)


class GeneralTopicRadarRequest(BaseModel):
    query: str = Field(..., description="日常热点/行业/研究主题")
    context_text: str = Field(default="", description="可选补充素材")
    model_id: str = Field(default="", description="可选模型 ID")


@market_router.post("/topic-radar/novel")
async def analyze_novel_topic_radar(req: NovelTopicRadarRequest):
    """网文题材潜力差额挖掘（本地纯计算，零 Token 消耗）"""
    try:
        data = mine_novel_topic_gaps(req.books, top_n=req.top_n)
        return {"success": True, "data": data}
    except Exception as e:
        return {"success": False, "message": "题材差额分析暂时不可用，请稍后再试", "error": str(e)}


@market_router.post("/topic-radar/general")
async def analyze_general_topic_radar(req: GeneralTopicRadarRequest):
    """日常热点/研究题材潜力差额挖掘（统一走 llm_helper）"""
    try:
        data = await mine_general_topic_gaps(req.query, context_text=req.context_text, model_id=req.model_id)
        return {"success": True, "data": data}
    except ValueError as e:
        return {"success": False, "message": str(e)}
    except Exception as e:
        return {"success": False, "message": "热点挖掘暂时不可用，请稍后再试", "error": str(e)}


@market_router.get("/compatibility/{novel_id}")
async def get_market_compatibility(novel_id: str):
    """获取指定小说的市场兼容指数"""
    try:
        calc = MarketCompatCalculator()
        parsed_nid = int(novel_id) if str(novel_id).isdigit() else novel_id
        result = await calc.calculate(parsed_nid)
        return {"success": True, "data": result.model_dump()}
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": f"获取市场兼容度失败: {e}",
        }
