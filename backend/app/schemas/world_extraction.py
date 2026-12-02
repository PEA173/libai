"""
世界观提取 Pydantic 强校验 Schema(V24.0)

职责:对 LLM/规则提取的实体与关系结果进行 Schema 级强校验,杜绝脏数据落库。
- 校验失败的条目逐条 drop + 日志(非整批丢弃,最大化召回)
- confidence 阈值由环境变量 WORLD_EXTRACT_MIN_CONFIDENCE 控制(默认 0.7)

满足 workspace rule 3:涉及 JSONB/LLM 结构化输出的读写必须用 Pydantic 强校验。
"""
import logging
import os
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field, ValidationError, confloat, conint

logger = logging.getLogger(__name__)

# 实体类型白名单(与 world_entities.entity_type 对齐)
EntityType = Literal["character", "faction", "location", "artifact", "event", "concept", "creature"]

# 关系极性白名单
Polarity = Literal["positive", "negative", "neutral", "mixed"]

# 实体来源(用于追溯)
EntitySource = Literal["local_match", "jieba_discovery", "llm"]

# 可配置的置信度门槛:低于此值的实体/关系直接丢弃
MIN_CONFIDENCE: float = float(os.environ.get("WORLD_EXTRACT_MIN_CONFIDENCE", "0.7"))


class ExtractedEntitySchema(BaseModel):
    """单条提取实体的强校验模型。"""
    name: str = Field(..., min_length=2, max_length=40, description="标准名,2-40 字")
    type: EntityType = Field(..., description="实体类型白名单")
    aliases: List[str] = Field(default_factory=list, description="别名列表")
    summary: str = Field(default="", max_length=500, description="简要描述")
    confidence: confloat(ge=0.0, le=1.0) = Field(..., description="置信度 0-1")
    source: EntitySource = Field(default="llm", description="来源")

    model_config = {"extra": "ignore"}


class ExtractedRelationshipSchema(BaseModel):
    """单条提取关系的强校验模型。"""
    source: str = Field(..., min_length=2, max_length=40, description="源实体名")
    target: str = Field(..., min_length=2, max_length=40, description="目标实体名")
    predicate: str = Field(..., min_length=2, max_length=40, description="关系谓词")
    label: str = Field(default="", max_length=40, description="关系标签")
    polarity: Polarity = Field(default="neutral", description="极性")
    weight: conint(ge=1, le=10) = Field(default=5, description="权重 1-10")
    confidence: confloat(ge=0.0, le=1.0) = Field(..., description="置信度 0-1")
    valid_from_chapter: Optional[int] = Field(default=None, ge=0, description="起始章节")
    evidence: Dict[str, Any] = Field(default_factory=dict, description="证据片段")

    model_config = {"extra": "ignore"}


class LLMExtractionResultSchema(BaseModel):
    """LLM 提取整体结果校验模型。"""
    entities: List[ExtractedEntitySchema] = Field(default_factory=list)
    relationships: List[ExtractedRelationshipSchema] = Field(default_factory=list)

    model_config = {"extra": "ignore"}


def validate_entities(raw_entities: List[Any]) -> List[Dict[str, Any]]:
    """
    逐条校验实体列表,返回通过校验且达到置信度门槛的实体(原始 dict 形式)。

    校验失败的条目 drop 并记 info 日志(非整批丢弃)。
    返回值保持 dict 形式,便于下游直接消费(避免反复 model_dump)。
    """
    valid: List[Dict[str, Any]] = []
    if not isinstance(raw_entities, list):
        logger.warning("[schema] entities 非列表,跳过校验: %r", type(raw_entities))
        return valid
    for idx, raw in enumerate(raw_entities):
        if not isinstance(raw, dict):
            continue
        try:
            ent = ExtractedEntitySchema.model_validate(raw)
        except ValidationError as e:
            logger.info("[schema] 拒绝实体 #%d %r: %s", idx, raw.get("name", "?"), str(e).splitlines()[0])
            continue
        if ent.confidence < MIN_CONFIDENCE:
            logger.info("[schema] 丢弃低置信实体 %s (conf=%.2f < %.2f)", ent.name, ent.confidence, MIN_CONFIDENCE)
            continue
        valid.append(ent.model_dump())
    return valid


def validate_relationships(raw_relations: List[Any]) -> List[Dict[str, Any]]:
    """逐条校验关系列表,返回通过校验且达到置信度门槛的关系(原始 dict 形式)。"""
    valid: List[Dict[str, Any]] = []
    if not isinstance(raw_relations, list):
        logger.warning("[schema] relationships 非列表,跳过校验: %r", type(raw_relations))
        return valid
    for idx, raw in enumerate(raw_relations):
        if not isinstance(raw, dict):
            continue
        try:
            rel = ExtractedRelationshipSchema.model_validate(raw)
        except ValidationError as e:
            logger.info("[schema] 拒绝关系 #%d %r: %s", idx, raw.get("predicate", "?"), str(e).splitlines()[0])
            continue
        if rel.confidence < MIN_CONFIDENCE:
            logger.info("[schema] 丢弃低置信关系 %s->%s (conf=%.2f < %.2f)",
                        rel.source, rel.target, rel.confidence, MIN_CONFIDENCE)
            continue
        valid.append(rel.model_dump())
    return valid


def validate_extraction_result(raw: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    校验完整 LLM 提取结果 {entities, relationships}。

    Returns:
        (valid_entities, valid_relations): 通过校验的实体与关系列表(dict 形式)。
    """
    if not isinstance(raw, dict):
        return [], []
    entities = validate_entities(raw.get("entities", []))
    relationships = validate_relationships(raw.get("relationships", []))
    return entities, relationships
