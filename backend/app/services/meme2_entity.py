"""
MemeLibrary V2 - 核心数据模型

三层架构:
  Source (原始素材) → Meme (梗实体) → Variant (使用形态)

核心原则:
  - 推荐对象永远是作品，不是作者
  - 表面形式 ≠ 核心机制
  - 一个梗可以有多个 Variant
  - 作品适配度 ≠ 当前机会度
"""

from __future__ import annotations

import uuid
import json
import logging
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)


# ─── 枚举 ────────────────────────────────────────────────────────────────────


class MemeLifecycle(str, Enum):
    """梗生命周期阶段（V2 兼容枚举，V3 以 memes_v2.lifecycle_v3 为准）"""
    EMERGING = "emerging"       # 新兴
    RISING = "rising"           # 上升期
    PEAK = "peak"               # 峰值期
    DECLINING = "declining"     # 衰退期
    CLASSIC = "classic"         # 经典(历史沉淀)


class MemeV3Lifecycle(str, Enum):
    """V3 生命周期状态机：Candidate→Forming→Confirmed→Trending→Cooling→LongTail→Historical"""
    CANDIDATE = "candidate"
    FORMING = "forming"
    CONFIRMED = "confirmed"
    TRENDING = "trending"
    COOLING = "cooling"
    LONG_TAIL = "longtail"
    HISTORICAL = "historical"

    @classmethod
    def from_legacy(cls, value: str) -> "MemeV3Lifecycle":
        mapping = {
            "emerging": cls.CANDIDATE,
            "rising": cls.TRENDING,
            "peak": cls.TRENDING,
            "declining": cls.COOLING,
            "classic": cls.LONG_TAIL,
        }
        return mapping.get(value, cls.CANDIDATE)


class VariantGranularity(str, Enum):
    """Variant 粒度（V3 支持 8 级：作品/题材/剧情/场景/人物/行为/对话/话术）"""
    WORK = "work"           # 作品级
    GENRE = "genre"         # 题材/模式级
    PLOT = "plot"           # 剧情级
    SCENE = "scene"         # 场景级
    CHARACTER = "character" # 人物级
    BEHAVIOR = "behavior"   # 行为级
    DIALOGUE = "dialogue"   # 对话级
    TACTIC = "tactic"       # 话术级 (V3 新增)
    OTHER = "other"         # 其他


class FitLevel(str, Enum):
    """作品适配等级"""
    HIGH = "high"           # 高适配
    MIGRATABLE = "migratable"  # 可迁移
    OPPORTUNITY = "opportunity"  # 当前有机会
    POTENTIAL = "potential"  # 可剧情承接
    NOT_RECOMMENDED = "not_recommended"  # 当前不建议


class AdoptionMethod(str, Enum):
    """承接方式"""
    DIRECT = "direct"             # 直接植入
    ADAPTED = "adapted"          # 改写后植入
    INTEGRATE_EXISTING = "integrate_existing"  # 放入已有剧情
    GENERATE_PLOT = "generate_plot"    # 生成剧情承接
    NEW_NODE = "new_node"        # 新增剧情节点
    INSPIRATION = "inspiration"  # 仅作为创作灵感
    DEFERRED = "deferred"        # 当前暂不推荐


# ─── Source (原始素材) ───────────────────────────────────────────────────────


@dataclass
class Source:
    """
    原始素材：记录市场热点证据和来源，不直接作为梗。
    
    职责：证据 + 来源追溯，是 Meme 的"父母"而非"本人"。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    platform: str = ""                      # 来源平台: weibo/baidu/zhihu/toutiao/fanqie/rank
    keyword: str = ""                       # 热词/搜索词
    raw_text: str = ""                      # 原始文本内容
    source_url: str = ""                    # 来源链接/标识
    collected_at: datetime = field(default_factory=datetime.now)
    heat_score: int = 0                     # 热度数据
    rank: int = 0                           # 排名
    trend_delta: int = 0                    # 排名变化 (正=上升, 负=下降)
    context_snapshot: str = ""              # 原始上下文
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:12]
        if isinstance(self.collected_at, str):
            self.collected_at = datetime.fromisoformat(self.collected_at.replace("Z", "+00:00"))

    def to_dict(self) -> dict:
        d = asdict(self)
        d["collected_at"] = self.collected_at.isoformat()
        return d

    @classmethod
    def from_row(cls, row: tuple) -> "Source":
        keys = [k for k in row.keys()]
        data = dict(row)
        if "collected_at" in data and isinstance(data["collected_at"], str):
            data["collected_at"] = datetime.fromisoformat(data["collected_at"])
        return cls(**data)


# ─── Meme (梗实体) ───────────────────────────────────────────────────────────


@dataclass
class Meme:
    """
    梗实体：从 Source 提炼出的可复用创作单元。
    
    关键区分：表面形式 ≠ 核心机制。
    同一个梗可以有多个 Source（多源聚合），可以有多个 Variant（多粒度）。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = ""                                # 梗名称
    description: str = ""                    # 简介
    core_mechanism: str = ""                 # 核心机制（最关键的抽象层）
    core_emotion: str = ""                   # 核心情绪
    trigger_conditions: List[str] = field(default_factory=list)  # 触发条件
    surface_form: str = ""                   # 表层外壳（表面形式）
    replaceable_elements: List[str] = field(default_factory=list)  # 可替换元素
    lifecycle: MemeLifecycle = MemeLifecycle.EMERGING
    heat_score: int = 0                      # 综合热度
    migratability: float = 0.5              # 可迁移性 0-1
    risks: List[str] = field(default_factory=list)  # 风险/限制
    related_meme_ids: List[str] = field(default_factory=list)  # 相关梗
    synonym_variants: List[str] = field(default_factory=list)  # 同义/变体名称
    source_ids: List[str] = field(default_factory=list)       # 关联 Source ID
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    # ─── V3 扩展字段（向后兼容，默认空） ───
    lifecycle_v3: str = "candidate"           # V3 生命周期状态(dict字符串化)
    original_formation: str = ""              # 原始形成方式
    formation_type: str = ""                  # 形成类型: single_utterance/multi_reply...
    effect: str = ""                          # 效果
    propagation_reason: str = ""              # 传播原因
    surface_carrier: str = ""                 # 表层载体
    immovable_conditions: List[str] = field(default_factory=list)  # 不可替换条件
    reader_cognitive_dependency: str = ""     # 读者认知依赖
    migration_scope: List[str] = field(default_factory=list)       # 可迁移范围
    mechanism_category: str = ""              # 机制分类(见 meme3 MechanismCategory)
    analysis_confidence: float = 0.0          # 分析置信度
    knowledge_state_id: Optional[str] = None  # 关联认知结构
    effect_invariants_id: Optional[str] = None  # 关联效果不变量
    application_pattern_id: Optional[str] = None  # 关联应用模式
    cluster_id: Optional[str] = None          # 关联形成集群
    market_evidence_level: str = "unconfirmable"  # 市场流传性证据等级
    market_spread_detail: str = ""            # 市场传播证据说明

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:12]
        if isinstance(self.created_at, str):
            self.created_at = datetime.fromisoformat(self.created_at.replace("Z", "+00:00"))
        if isinstance(self.updated_at, str):
            self.updated_at = datetime.fromisoformat(self.updated_at.replace("Z", "+00:00"))

    def to_dict(self) -> dict:
        d = asdict(self)
        d["lifecycle"] = self.lifecycle.value
        d["created_at"] = self.created_at.isoformat()
        d["updated_at"] = self.updated_at.isoformat()
        return d

    @classmethod
    def from_row(cls, row: tuple) -> "Meme":
        keys = [k for k in row.keys()]
        data = dict(row)
        for date_key in ("created_at", "updated_at"):
            if date_key in data and isinstance(data[date_key], str):
                try:
                    data[date_key] = datetime.fromisoformat(data[date_key].replace("Z", "+00:00"))
                except Exception as exc:
                    logger.debug("[meme2_entity] Suppressed: %s", exc)
        if "lifecycle" in data and isinstance(data["lifecycle"], str):
            data["lifecycle"] = MemeLifecycle(data["lifecycle"])
        for list_key in ("trigger_conditions", "replaceable_elements", "risks",
                         "related_meme_ids", "synonym_variants", "source_ids", "tags",
                         "immovable_conditions", "migration_scope"):
            if list_key in data and isinstance(data[list_key], str):
                try:
                    data[list_key] = json.loads(data[list_key])
                except Exception:
                    data[list_key] = []
        return cls(**data)


# ─── Variant (使用形态) ──────────────────────────────────────────────────────


@dataclass
class Variant:
    """
    梗的使用形态：同一个梗在不同粒度的具体表达方式。
    
    一个 Meme 可以有多个 Variant，覆盖不同创作粒度。
    不能设计成固定 level 字段——使用 Granularity 枚举。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: str = ""                                       # 所属梗
    granularity: VariantGranularity = VariantGranularity.OTHER  # 粒度
    expression: str = ""                                # 表达内容
    applicable_scenarios: List[str] = field(default_factory=list)  # 适用情境
    trigger_conditions: List[str] = field(default_factory=list)   # 触发条件
    creative_function: str = ""                         # 创作功能
    required_elements: List[str] = field(default_factory=list)   # 必要元素
    replaceable_elements: List[str] = field(default_factory=list)  # 可替换元素
    not_applicable_conditions: List[str] = field(default_factory=list)  # 不适用条件
    migration_scope: List[str] = field(default_factory=list)    # 可迁移范围
    examples: List[str] = field(default_factory=list)          # 示例
    rewrite_degree: float = 0.5                         # 可改写程度 0-1
    notes: str = ""
    created_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:12]
        if isinstance(self.created_at, str):
            self.created_at = datetime.fromisoformat(self.created_at.replace("Z", "+00:00"))
        if isinstance(self.granularity, str):
            self.granularity = VariantGranularity(self.granularity)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["granularity"] = self.granularity.value
        d["created_at"] = self.created_at.isoformat()
        return d

    @classmethod
    def from_row(cls, row: tuple) -> "Variant":
        keys = [k for k in row.keys()]
        data = dict(row)
        if "created_at" in data and isinstance(data["created_at"], str):
            try:
                data["created_at"] = datetime.fromisoformat(data["created_at"].replace("Z", "+00:00"))
            except Exception as exc:
                logger.debug("[meme2_entity] Suppressed: %s", exc)
        if "granularity" in data and isinstance(data["granularity"], str):
            data["granularity"] = VariantGranularity(data["granularity"])
        for list_key in ("applicable_scenarios", "trigger_conditions", "required_elements",
                         "replaceable_elements", "not_applicable_conditions",
                         "migration_scope", "examples"):
            if list_key in data and isinstance(data[list_key], str):
                try:
                    data[list_key] = json.loads(data[list_key])
                except Exception:
                    data[list_key] = []
        return cls(**data)


# ─── WorkFit (作品适配) ──────────────────────────────────────────────────────


@dataclass
class WorkFit:
    """
    作品适配关系：Meme × Work 的适配评估。
    
    判断：这个梗进入这部作品是否长期合理。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: str = ""
    work_id: str = ""
    fit_level: FitLevel = FitLevel.HIGH
    fit_score: float = 0.0                           # 适配度分 0-1
    fit_reasons: List[str] = field(default_factory=list)  # 适配理由
    worldview_compatible: bool = True
    tone_compatible: bool = True
    audience_match: bool = True
    conflicts: List[str] = field(default_factory=list)  # 冲突点
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:12]
        if isinstance(self.fit_level, str):
            self.fit_level = FitLevel(self.fit_level)
        if isinstance(self.created_at, str):
            self.created_at = datetime.fromisoformat(self.created_at.replace("Z", "+00:00"))
        if isinstance(self.updated_at, str):
            self.updated_at = datetime.fromisoformat(self.updated_at.replace("Z", "+00:00"))
        for list_key in ("fit_reasons", "conflicts"):
            if list_key in self.__dict__ and isinstance(self.__dict__[list_key], str):
                try:
                    self.__dict__[list_key] = json.loads(self.__dict__[list_key])
                except Exception:
                    self.__dict__[list_key] = []

    def to_dict(self) -> dict:
        d = asdict(self)
        d["fit_level"] = self.fit_level.value
        d["created_at"] = self.created_at.isoformat()
        d["updated_at"] = self.updated_at.isoformat()
        return d


# ─── PlotOpportunity (剧情机会) ──────────────────────────────────────────────


@dataclass
class PlotOpportunity:
    """
    剧情机会：当前作品中梗可以落地的具体位置。
    
    判断：当前作品有没有具体位置可以使用。
    与 WorkFit 的区别：WorkFit 是长期适配，PlotOpportunity 是当下机会。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: str = ""
    work_id: str = ""
    variant_id: Optional[str] = None                 # 关联的具体 Variant
    opportunity_type: str = ""                       # 来源: outline/scene/conflict/character/status
    location_desc: str = ""                          # 具体位置描述
    confidence: float = 0.0                          # 机会置信度 0-1
    adoption_method: AdoptionMethod = AdoptionMethod.DIRECT
    adoption_notes: str = ""                         # 承接说明
    plot_node_id: Optional[str] = None               # 关联大纲节点 ID
    scene_id: Optional[str] = None                   # 关联场景 ID
    character_id: Optional[str] = None               # 关联角色 ID
    chapter_id: Optional[str] = None                 # 关联章节 ID
    text_ref: Optional[str] = None                   # 正文引用位置
    created_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:12]
        if isinstance(self.created_at, str):
            self.created_at = datetime.fromisoformat(self.created_at.replace("Z", "+00:00"))
        if isinstance(self.adoption_method, str):
            self.adoption_method = AdoptionMethod(self.adoption_method)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["adoption_method"] = self.adoption_method.value
        d["created_at"] = self.created_at.isoformat()
        return d


# ─── UsageTrace (使用追踪) ───────────────────────────────────────────────────


@dataclass
class UsageTrace:
    """
    使用追踪：记录梗从发现到进入正文的完整链路。
    
    链路: Meme → Variant → Work → PlotNode → Scene → Character → Chapter → Text
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: str = ""
    work_id: str = ""
    variant_id: Optional[str] = None
    plot_node_id: Optional[str] = None
    scene_id: Optional[str] = None
    character_id: Optional[str] = None
    chapter_id: Optional[str] = None
    text_segment: str = ""                         # 正文片段引用
    adopted_at: datetime = field(default_factory=datetime.now)
    adopted_by: str = ""                           # 采用者（作者/系统）
    notes: str = ""

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())[:12]
        if isinstance(self.adopted_at, str):
            self.adopted_at = datetime.fromisoformat(self.adopted_at.replace("Z", "+00:00"))

    def to_dict(self) -> dict:
        d = asdict(self)
        d["adopted_at"] = self.adopted_at.isoformat()
        return d

    @classmethod
    def from_row(cls, row: tuple) -> "UsageTrace":
        data = dict(row)
        if "adopted_at" in data and isinstance(data["adopted_at"], str):
            try:
                data["adopted_at"] = datetime.fromisoformat(data["adopted_at"].replace("Z", "+00:00"))
            except Exception:
                data["adopted_at"] = None
        return cls(**data)


# ─── 评分与推荐结果 ──────────────────────────────────────────────────────────


@dataclass
class MemeRecommendResult:
    """
    单条梗的推荐结果：含各维度分数及解释。
    """
    meme_id: str
    meme_name: str
    variant_id: Optional[str] = None
    variant_granularity: str = ""
    
    # 多维评分（每项独立可查）
    market_value: float = 0.0         # 市场价值
    work_fit_score: float = 0.0       # 作品适配度
    opportunity_score: float = 0.0    # 当前机会度
    fusion_score: float = 0.0         # 自然融合度
    creative_value: float = 0.0       # 创作价值
    migration_potential: float = 0.0  # 迁移潜力
    conflict_risk: float = 0.0        # 冲突风险（越低越好）
    
    final_score: float = 0.0          # 综合分（加权）
    
    # 解释字段
    reasons: List[str] = field(default_factory=list)     # 推荐理由
    suitable_granularity: str = ""                        # 适合粒度
    can_place_where: str = ""                            # 可以放在哪里
    how_to_modify: str = ""                              # 可以怎么改
    current_plot_node: str = ""                          # 当前剧情承接位置
    
    # 承接方式
    adoption_method: str = ""
    adoption_notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class IncubationRecommendation:
    """
    孵化阶段推荐：作品尚未有剧情时，从题材定位反向寻找可用梗。
    """
    meme_id: str
    meme_name: str
    core_mechanism: str
    suitable_genres: List[str]
    suggested_conflicts: List[str]     # 可形成的潜在冲突
    suggested_characters: List[str]    # 可进入的人物类型
    suggested_scenes: List[str]        # 可进入的场景类型
    suggested_outline_nodes: List[str] # 可进入的大纲节点类型
    fit_score: float = 0.0
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d
