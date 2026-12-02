# backend/app/services/m2_18/api/models.py
"""
M2.18 API 请求/响应模型

定义 M2.18 FastAPI 路由使用的请求和响应数据模型。
遵循 Pydantic 强校验原则，确保输入数据的完整性和类型安全。

设计参考: docs/m2_18_llm_intelligence_layer_design.md Section 11.2
"""
from pydantic import BaseModel, Field, ConfigDict
from typing import Optional

from app.services.m2_18.models.enums import AnalysisFocus, AnalysisDepth


class AnalysisRequest(BaseModel):
    """
    分析请求模型

    客户端提交 LLM 分析任务时使用的请求体。

    Attributes:
        analyzer_type: 分析器类型 (emotion | motivation | conflict | summary)
        target_characters: 目标角色 ID 列表
        focus: 分析焦点，默认为 character
        depth: 分析深度，默认为 standard
        prompt_version: Prompt 版本号，默认为 "latest"
        use_llm: 是否使用 LLM，默认为 True
    """
    model_config = ConfigDict(extra="forbid")

    analyzer_type: str = Field(
        ...,
        description="分析器类型: emotion | motivation | conflict | summary",
        examples=["emotion", "motivation", "conflict", "summary"],
    )
    target_characters: list[str] = Field(
        ...,
        description="目标角色 ID 列表",
        examples=[["char_001", "char_002"]],
    )
    focus: AnalysisFocus = Field(
        default=AnalysisFocus.CHARACTER,
        description="分析焦点",
    )
    depth: AnalysisDepth = Field(
        default=AnalysisDepth.STANDARD,
        description="分析深度",
    )
    prompt_version: str = Field(
        default="latest",
        description="Prompt 版本号",
        examples=["latest", "v1", "v2"],
    )
    use_llm: bool = Field(
        default=True,
        description="是否使用 LLM (False 则使用确定性 Fallback)",
    )


class AnalysisResponse(BaseModel):
    """
    分析响应模型

    客户端提交 LLM 分析任务后返回的响应。

    Attributes:
        task_id: Celery 任务 ID
        status: 任务状态 (queued | processing | completed | failed)
        estimated_time_ms: 预估完成时间（毫秒）
    """
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(
        ...,
        description="Celery 任务 ID",
        examples=["test-task-id-12345"],
    )
    status: str = Field(
        ...,
        description="任务状态: queued | processing | completed | failed",
        examples=["queued", "processing", "completed", "failed"],
    )
    estimated_time_ms: Optional[int] = Field(
        default=None,
        description="预估完成时间（毫秒）",
        examples=[5000, 10000],
    )


class CacheStatsResponse(BaseModel):
    """
    缓存统计响应模型

    返回指定小说的 LLM 缓存统计数据。

    Attributes:
        total_entries: 缓存条目总数
        hit_rate: 缓存命中率 (0.0-1.0)
        size_bytes: 缓存大小（字节）
    """
    model_config = ConfigDict(extra="forbid")

    total_entries: int = Field(
        default=0,
        description="缓存条目总数",
        examples=[10, 100],
    )
    hit_rate: float = Field(
        default=0.0,
        description="缓存命中率 (0.0-1.0)",
        ge=0.0,
        le=1.0,
        examples=[0.85, 0.92],
    )
    size_bytes: int = Field(
        default=0,
        description="缓存大小（字节）",
        examples=[1024000, 2048000],
    )


class ClearCacheResponse(BaseModel):
    """
    清除缓存响应模型

    返回清除缓存操作的结果。

    Attributes:
        status: 操作状态
        novel_id: 小说 ID
    """
    model_config = ConfigDict(extra="forbid")

    status: str = Field(
        ...,
        description="操作状态",
        examples=["cleared"],
    )
    novel_id: str = Field(
        ...,
        description="小说 ID",
        examples=["test-novel-001"],
    )


class TaskStatusResponse(BaseModel):
    """
    任务状态响应模型

    返回 Celery 任务的当前状态。

    Attributes:
        task_id: 任务 ID
        status: 任务状态
        result: 任务结果（仅当任务完成时）
    """
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(
        ...,
        description="任务 ID",
        examples=["test-task-id-12345"],
    )
    status: str = Field(
        ...,
        description="任务状态",
        examples=["PENDING", "SUCCESS", "FAILURE"],
    )
    result: Optional[dict] = Field(
        default=None,
        description="任务结果（仅当任务完成时）",
    )


class ErrorResponse(BaseModel):
    """
    错误响应模型

    统一错误响应格式。

    Attributes:
        error: 错误类型
        message: 错误消息
        detail: 错误详情（可选）
    """
    model_config = ConfigDict(extra="forbid")

    error: str = Field(
        ...,
        description="错误类型",
        examples=["ValidationError", "NotFoundError"],
    )
    message: str = Field(
        ...,
        description="错误消息",
        examples=["请求参数校验失败"],
    )
    detail: Optional[dict] = Field(
        default=None,
        description="错误详情",
    )
