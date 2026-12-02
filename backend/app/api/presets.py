"""
题材/风格预设 API - 从 Novel-Forge 移植
提供25种题材和19种风格的预设数据
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from ..data.genre_presets import GENRE_PRESETS, get_genre_preset, list_all_genres, get_genre_keywords
from ..data.style_presets import STYLE_PRESETS, get_style_preset, list_all_styles, get_style_keywords


router = APIRouter(prefix="/presets", tags=["题材/风格预设"])


# ========== 响应模型 ==========

class GenrePresetResponse(BaseModel):
    """题材预设响应"""
    key: str = Field(..., description="题材键名")
    name: str = Field(..., description="题材名称")
    description: str = Field(..., description="题材描述")
    core_promises: List[str] = Field(..., description="核心承诺")
    reader_expectations: List[str] = Field(..., description="读者期待")
    common_conflicts: List[str] = Field(..., description="常见冲突")
    character_archetypes: List[str] = Field(..., description="角色原型")
    genre_protections: List[str] = Field(..., description="类型防护")
    forbidden_patterns: List[str] = Field(..., description="禁用模式")
    keywords: List[str] = Field(..., description="关键词")


class StylePresetResponse(BaseModel):
    """风格预设响应"""
    key: str = Field(..., description="风格键名")
    name: str = Field(..., description="风格名称")
    description: str = Field(..., description="风格描述")
    narrative_features: List[str] = Field(..., description="叙事特征")
    language_features: List[str] = Field(..., description="语言特征")
    allowed_patterns: List[str] = Field(..., description="允许模式")
    forbidden_patterns: List[str] = Field(..., description="禁用模式")
    keywords: List[str] = Field(..., description="关键词")


class GenreListResponse(BaseModel):
    """题材列表响应"""
    genres: List[Dict[str, str]] = Field(..., description="题材列表")


class StyleListResponse(BaseModel):
    """风格列表响应"""
    styles: List[Dict[str, str]] = Field(..., description="风格列表")


# ========== API 端点 ==========

@router.get("/genres", response_model=GenreListResponse)
async def get_all_genres():
    """
    获取所有题材预设列表
    
    返回25种网络文学题材的名称和描述
    """
    genres = list_all_genres()
    return GenreListResponse(genres=genres)


@router.get("/genres/{genre_key}", response_model=GenrePresetResponse)
async def get_genre_detail(genre_key: str):
    """
    获取指定题材的详细预设
    
    - **genre_key**: 题材键名 (如 xianxia, wuxia, urban 等)
    
    返回该题材的核心承诺、读者期待、常见冲突、角色原型等详细信息
    """
    preset = get_genre_preset(genre_key)
    if not preset:
        raise HTTPException(status_code=404, detail=f"题材 '{genre_key}' 不存在")
    
    return GenrePresetResponse(
        key=genre_key,
        **preset
    )


@router.get("/genres/{genre_key}/keywords")
async def get_genre_keywords_endpoint(genre_key: str):
    """
    获取指定题材的关键词
    
    - **genre_key**: 题材键名
    
    返回该题材的关键词列表
    """
    keywords = get_genre_keywords(genre_key)
    if not keywords:
        raise HTTPException(status_code=404, detail=f"题材 '{genre_key}' 不存在")
    
    return {"genre": genre_key, "keywords": keywords}


@router.get("/styles", response_model=StyleListResponse)
async def get_all_styles():
    """
    获取所有风格预设列表
    
    返回19种网络文学风格的名称和描述
    """
    styles = list_all_styles()
    return StyleListResponse(styles=styles)


@router.get("/styles/{style_key}", response_model=StylePresetResponse)
async def get_style_detail(style_key: str):
    """
    获取指定风格的详细预设
    
    - **style_key**: 风格键名 (如 minimalist, web_novel, literary 等)
    
    返回该风格的叙事特征、语言特征、允许模式、禁用模式等详细信息
    """
    preset = get_style_preset(style_key)
    if not preset:
        raise HTTPException(status_code=404, detail=f"风格 '{style_key}' 不存在")
    
    return StylePresetResponse(
        key=style_key,
        **preset
    )


@router.get("/styles/{style_key}/keywords")
async def get_style_keywords_endpoint(style_key: str):
    """
    获取指定风格的关键词
    
    - **style_key**: 风格键名
    
    返回该风格的关键词列表
    """
    keywords = get_style_keywords(style_key)
    if not keywords:
        raise HTTPException(status_code=404, detail=f"风格 '{style_key}' 不存在")
    
    return {"style": style_key, "keywords": keywords}
