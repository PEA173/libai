"""
梗库导出API路由
"""
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from typing import Literal
import json
import os
import logging

from app.services.meme_export import MemeExportService, ExportFormat

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/meme", tags=["梗库导出"])

# 导出服务实例
export_service = MemeExportService()

# 数据目录
UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "data", "uploads")


@router.get("/export/{novel_id}")
async def export_meme_analysis(
    novel_id: str,
    format: Literal["json", "excel", "csv", "markdown", "txt"] = Query(
        default="json",
        description="导出格式: json, excel, csv, markdown, txt"
    )
):
    """
    导出梗库分析结果
    
    - **novel_id**: 小说ID（对应上传目录名）
    - **format**: 导出格式（json/excel/csv/markdown/txt）
    """
    try:
        # 读取分析结果
        analysis_file = os.path.join(UPLOAD_DIR, novel_id, "analysis.json")
        
        if not os.path.exists(analysis_file):
            raise HTTPException(status_code=404, detail=f"未找到小说 {novel_id} 的分析结果")
        
        with open(analysis_file, "r", encoding="utf-8") as f:
            analysis_data = json.load(f)
        
        # 导出
        content, filename, mime_type = export_service.export(
            analysis_data,
            format,
            novel_id
        )
        
        # 返回文件
        return Response(
            content=content,
            media_type=mime_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"'
            }
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"导出失败: {e}")
        raise HTTPException(status_code=500, detail=f"导出失败: {str(e)}")


@router.get("/export-batch")
async def export_batch_analysis(
    novel_ids: str = Query(..., description="小说ID列表，逗号分隔"),
    format: Literal["json", "csv", "markdown", "txt"] = Query(default="json")
):
    """
    批量导出多本小说的分析结果（合并为一个文件）
    """
    try:
        ids = [id.strip() for id in novel_ids.split(",") if id.strip()]
        
        if not ids:
            raise HTTPException(status_code=400, detail="请提供至少一个小说ID")
        
        # 收集所有分析数据
        all_data = {
            "novels": [],
            "statistics": {
                "total_novels": len(ids),
                "total_memes": 0,
                "total_technique_cards": 0
            }
        }
        
        for novel_id in ids:
            analysis_file = os.path.join(UPLOAD_DIR, novel_id, "analysis.json")
            if os.path.exists(analysis_file):
                with open(analysis_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    all_data["novels"].append(data)
                    
                    # 统计
                    meme_count = len(data.get("memes", []))
                    if not meme_count and data.get("meme_pipeline"):
                        meme_count = data.get("meme_pipeline", {}).get("memes_count", 0)
                    all_data["statistics"]["total_memes"] += meme_count
                    
                    card_count = len(data.get("technique_cards", []))
                    if not card_count and data.get("meme_pipeline"):
                        card_count = len(data.get("meme_pipeline", {}).get("technique_cards", []))
                    all_data["statistics"]["total_technique_cards"] += card_count
        
        if not all_data["novels"]:
            raise HTTPException(status_code=404, detail="未找到任何有效的分析结果")
        
        # 导出
        content, filename, mime_type = export_service.export(
            all_data,
            format,
            f"batch_{len(ids)}_novels"
        )
        
        return Response(
            content=content,
            media_type=mime_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"'
            }
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"批量导出失败: {e}")
        raise HTTPException(status_code=500, detail=f"批量导出失败: {str(e)}")


@router.get("/formats")
async def get_supported_formats():
    """获取支持的导出格式列表"""
    return {
        "formats": [
            {"value": "json", "label": "JSON", "description": "结构化数据，便于程序处理"},
            {"value": "csv", "label": "CSV", "description": "表格格式，便于Excel查看"},
            {"value": "markdown", "label": "Markdown", "description": "文档格式，便于阅读分享"},
            {"value": "txt", "label": "TXT", "description": "纯文本格式，通用性强"},
        ]
    }
