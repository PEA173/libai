"""
P2-B: 市场兼容度 API 路由。
"""
from fastapi import APIRouter

from app.core.market_compat_calculator import MarketCompatCalculator

market_router = APIRouter(prefix="/api/market", tags=["market"])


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
