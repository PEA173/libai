"""
MemeLibrary V3 - 核心数据模型扩展

V3 在 V2 (Source → Meme → Variant) 基础上原地演进，新增"证据 → 机制 → 认知结构 → 应用模式"完整链路：

  ContentAnalysisInput(统一入口)
    → SourceBundle(一批上传) → SourceNode(单个证据节点)
    → MemeFormationCluster(局部聚合) → FormationEdge(关系) → MechanismHypothesis(机制假设)
    → Evidence(证据绑定) → Meme(梗实体，带 EffectInvariants / KnowledgeState / ApplicationPattern)
    → Variant(使用形态) → ReaderMigration(读者认知迁移) → ApplicationPlan(应用方案) → ReverseValidation(反向验证)

核心原则（V3）：
  - 识别的不是"这个词是什么梗"，而是"这个现象为什么成立"。
  - 应用的不是"把原梗搬进小说"，而是"把产生原梗效果所必需的结构迁移到当前作品"。
  - 原始内容永远不直接变 Meme，必须先经过证据层。
  - 从 LLM 总结到机制之间必须有证据绑定，禁止无证据直接生成机制。
"""

from __future__ import annotations

import uuid
import json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional


# ─── V3 生命周期 ─────────────────────────────────────────────────────────────


class MemeV3Lifecycle(str, Enum):
    """Meme 生命周期（V3 状态机）"""
    CANDIDATE = "candidate"          # 候选（用户上传后未确认）
    FORMING = "forming"              # 形成中（证据正在聚合）
    CONFIRMED = "confirmed"          # 已确认（用户确认入正式梗库）
    TRENDING = "trending"            # 流行中（有传播证据）
    COOLING = "cooling"              # 降温期
    LONG_TAIL = "longtail"           # 长尾（稳定流传）
    HISTORICAL = "historical"        # 历史沉淀（不删除，可再次被检索）

    @classmethod
    def from_legacy(cls, value: str) -> "MemeV3Lifecycle":
        """兼容 V2 生命周期枚举 → V3"""
        mapping = {
            "emerging": cls.CANDIDATE,
            "rising": cls.TRENDING,
            "peak": cls.TRENDING,
            "declining": cls.COOLING,
            "classic": cls.LONG_TAIL,
        }
        return mapping.get(value, cls.CANDIDATE)


class MarketEvidenceLevel(str, Enum):
    """市场流传性证据等级：区分"已证实传播/上传样本显示传播/无法确认" """
    CONFIRMED = "confirmed"          # 已证实传播（跨平台/多用户/多帖子等硬证据）
    SAMPLE_ONLY = "sample_only"      # 仅上传样本中显示传播
    UNCONFIRMABLE = "unconfirmable"  # 无法确认


class ContentInputType(str, Enum):
    """统一内容入口的输入类型"""
    SINGLE_SCREENSHOT = "single_screenshot"        # 单张截图
    MULTI_SCREENSHOT = "multi_screenshot"          # 多张截图
    THREAD_SCREENSHOTS = "thread_screenshots"      # 评论区连续截图
    POST_PLUS_COMMENTS = "post_plus_comments"      # 帖子+评论
    TEXT_PASTE = "text_paste"                      # 文本粘贴
    VIDEO_SCREENCAST = "video_screencast"          # 视频/录屏
    AI_SCAN_RESULT = "ai_scan_result"              # 已有 AI 扫榜产生的内容


class ContentNodeType(str, Enum):
    """SourceNode 内容类型"""
    POST = "post"                  # 主帖
    COMMENT = "comment"            # 评论
    REPLY = "reply"                # 回复
    QUOTE = "quote"                # 引用/转发
    IMAGE = "image"                # 图片
    VIDEO = "video"                # 视频


class FormationType(str, Enum):
    """梗形成方式"""
    SINGLE_UTTERANCE = "single_utterance"          # 单句形成
    MULTI_COMMENT_COCREATE = "multi_comment_co_create"  # 多评论共创
    REPLY_CHAIN = "reply_chain"                    # 回复链形成
    MULTI_VARIANT_AGGREGATE = "multi_variant_aggregate"  # 多条变体聚合
    CROSS_POST_REPEAT = "cross_post_repeat"        # 跨帖子重复
    CROSS_PLATFORM_REPEAT = "cross_platform_repeat"  # 跨平台重复


class RelationType(str, Enum):
    """FormationEdge 关系类型"""
    REPLY = "reply"                # 回复
    EXTEND = "extend"              # 扩展
    TRANSFORM = "transform"        # 变形
    QUOTE = "quote"                # 引用
    COUNTER = "counter"            # 反驳
    COPY = "copy"                  # 复制
    VARIANT = "variant"            # 变体


class MechanismCategory(str, Enum):
    """机制分类（V3 精准识别的核心）"""
    # —— 认知反差类 ——
    PUBLIC_KNOWLEDGE_GAP = "public_knowledge_gap"        # 公共知识缺失（韦一敏型）
    ROLE_KNOWLEDGE_ASYMMETRY = "role_knowledge_asymmetry"  # 角色知识不对称
    READER_PREVIEW_ASYM = "reader_preview_asym"          # 读者预知不对称
    # —— 语言与语义类 ——
    SEMANTIC_AMBIGUITY = "semantic_ambiguity"            # 普通语义歧义（无害歧义）
    PARAPRAXIS = "parapraxis"                            # 口误/笔误
    CHUNKING_ERROR = "chunking_error"                    # 断句/切分错误
    # —— 结构类 ——
    EXPECTATION_VIOLATION = "expectation_violation"      # 预期违背
    CONTEXT_ABSURDITY = "context_absurdity"              # 语境荒诞
    REVERSAL = "reversal"                                # 反转
    POWER_IMBALANCE = "power_imbalance"                  # 权力不对等
    SELF_OWN_GOAL = "self_own_goal"                      # 自摆乌龙
    # —— 状态类 ——
    KNOWLEDGE_STATE_CONTRAST = "knowledge_state_contrast"  # 多状态认知反差（泛化）
    OTHER = "other"                                      # 其他/未判定


class ReaderMigrationClass(str, Enum):
    """读者认知迁移三类"""
    DIRECT = "direct"                # 可直接迁移：目标读者天然共享该知识
    SHELL_SWAP = "shell_swap"        # 需要换壳迁移：换等价文化对象，保留机制
    UNMIGRATABLE = "unmigratable"    # 不可迁移：效果强依赖原始文化背景

    def cn(self) -> str:
        return {
            ReaderMigrationClass.DIRECT: "可直接迁移",
            ReaderMigrationClass.SHELL_SWAP: "需要换壳迁移",
            ReaderMigrationClass.UNMIGRATABLE: "不可迁移",
        }.get(self, "")


class AdoptionV3Method(str, Enum):
    """V3 承接方式（无硬门禁，提供多种）"""
    DIRECT_USE = "direct_use"                # 直接使用
    REWRITE_USE = "rewrite_use"              # 改写后使用
    INTO_EXISTING_PLOT = "into_existing_plot"  # 放入现有剧情
    REWORK_EXISTING_SCENE = "rework_existing_scene"  # 改造现有场景
    NEW_PLOT_BRIDGE = "new_plot_bridge"      # 新增剧情承接
    INSPIRATION_ONLY = "inspiration_only"    # 仅作为灵感
    NOT_RECOMMENDED = "not_recommended"      # 当前不建议应用


class ValidationVerdict(str, Enum):
    """应用反向验证结论"""
    VALIDATED = "validated"                          # 通过验证
    MECHANISM_SIMILAR_ONLY = "mechanism_similar_only"  # 机制相似，但无法保证产生原梗效果


class KnowledgeActorType(str, Enum):
    """"信息状态"中的认知主体类型"""
    CHARACTER = "character"          # 角色
    PUBLIC = "public"                # 大众/公共
    READER = "reader"                # 读者


# ─── 统一内容入口 ────────────────────────────────────────────────────────────


@dataclass
class ContentAnalysisInput:
    """
    统一市场内容输入（缓存层，也可被自动采集复用，无需重构后端）。
    所有入口（截图/多图/评论区/文本/视频/AI扫榜）最终都归一化为本对象。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    input_type: ContentInputType = ContentInputType.TEXT_PASTE
    title: str = ""                                  # 可选标题/上下文
    platform: str = ""                               # 平台标识
    raw_items: List[Dict[str, Any]] = field(default_factory=list)  # 原始条目（见 to_nodes）
    posted_at: Optional[datetime] = None
    media_refs: List[str] = field(default_factory=list)   # 图片/视频路径或 URI
    source_note: str = ""                            # 来源备注
    created_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if isinstance(self.input_type, str):
            self.input_type = ContentInputType(self.input_type)

    def to_nodes(self) -> List["SourceNode"]:
        """把原始条目解析为 SourceNode 序列（原始顺序保留，父评论/回复交由调用方建边）。"""
        nodes: List[SourceNode] = []
        for i, item in enumerate(self.raw_items):
            ct = item.get("content_type", "text")
            try:
                ctype = ContentNodeType(ct) if isinstance(ct, str) and ct in ContentNodeType._value2member_map_ else ContentNodeType.POST
            except Exception:
                ctype = ContentNodeType.POST
            nodes.append(SourceNode(
                bundle_id=self.id,
                seq=i,
                content=item.get("content", ""),
                content_type=ctype,
                platform=self.platform,
                posted_at=item.get("posted_at"),
                user_anon_id=item.get("user"),
                parent_seq=item.get("parent_seq"),
                visibility=item.get("visibility", {}),
                image_url=item.get("image_url"),
            ))
        return nodes

    def to_dict(self) -> dict:
        d = asdict(self)
        d["input_type"] = self.input_type.value
        if self.posted_at:
            d["posted_at"] = self.posted_at.isoformat()
        d["created_at"] = self.created_at.isoformat()
        return d


# ─── 原始证据层 ──────────────────────────────────────────────────────────────


@dataclass
class SourceBundle:
    """一批上传内容（一次 ContentAnalysisInput 的持久化容器）。"""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    input_type: ContentInputType = ContentInputType.TEXT_PASTE
    title: str = ""
    platform: str = ""
    node_count: int = 0
    media_refs: List[str] = field(default_factory=list)
    source_note: str = ""
    created_at: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if isinstance(self.input_type, str):
            self.input_type = ContentInputType(self.input_type)


@dataclass
class SourceNode:
    """
    原始证据节点：保存一切可追溯事实。
    禁止直接把原始内容转换成语义解释，必须先落成证据。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    bundle_id: str = ""
    seq: int = 0                                  # 原始顺序
    content: str = ""                             # 内容（原文）
    content_type: ContentNodeType = ContentNodeType.POST
    platform: str = ""
    posted_at: Optional[datetime] = None
    user_anon_id: str = ""                        # 用户匿名标识
    parent_seq: Optional[int] = None              # 父评论/回复关系（用 seq 表达）
    parent_node_id: Optional[str] = None          # 父节点 id（解析后回填）
    visibility: Dict[str, Any] = field(default_factory=dict)  # 可见互动数据(点赞/评论/转发)
    image_url: str = ""                           # 图片来源
    media_refs: List[str] = field(default_factory=list)  # 图片/视频来源
    reliability: float = 0.5                      # 来源可靠度 0-1
    created_at: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if isinstance(self.content_type, str):
            self.content_type = ContentNodeType(self.content_type)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["content_type"] = self.content_type.value
        if self.posted_at:
            d["posted_at"] = self.posted_at.isoformat()
        d["created_at"] = self.created_at.isoformat()
        return d


# ─── 梗形成分析层 ────────────────────────────────────────────────────────────


@dataclass
class FormationEdge:
    """节点间关系：构成局部聚合的证据链。"""
    from_node_id: str = ""
    to_node_id: str = ""
    relation: RelationType = RelationType.REPLY
    note: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["relation"] = self.relation.value
        return d


@dataclass
class MemeFormationCluster:
    """
    局部聚合：对一次（或多次关联）上传内容中可能共同形成一个梗的内容进行聚合。
    不是全网实时传播图，只利用用户上传内容 + 已有数据形成证据集合。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    bundle_ids: List[str] = field(default_factory=list)
    node_ids: List[str] = field(default_factory=list)
    formation_type: FormationType = FormationType.SINGLE_UTTERANCE
    edges: List[FormationEdge] = field(default_factory=list)   # 关系列表
    evidence_summary: str = ""                      # 证据集摘要
    created_at: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if isinstance(self.formation_type, str):
            self.formation_type = FormationType(self.formation_type)


@dataclass
class MechanismHypothesis:
    """
    机制假设：AI 对"为什么成立"提出的一种可能性。
    必须后续被 Evidence 验证后才可能进入 Meme。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    cluster_id: str = ""
    category: MechanismCategory = MechanismCategory.OTHER
    description: str = ""                           # 假设内容
    explanation: str = ""                           # 该机制如何解释现象
    support_node_ids: List[str] = field(default_factory=list)
    counter_node_ids: List[str] = field(default_factory=list)  # 可能反驳的证据
    counterfactual: str = ""                        # 去掉该条件后原现象是否仍成立
    status: str = "proposed"                        # proposed → validated / rejected
    confidence: float = 0.0                         # 分析置信度 0-1
    created_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if isinstance(self.category, str):
            self.category = MechanismCategory(self.category)


@dataclass
class Evidence:
    """证据绑定：每个机制必须绑定具体 SourceNode。"""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    hypothesis_id: str = ""
    meme_id: Optional[str] = None                   # 候选确认后回填
    node_ids: List[str] = field(default_factory=list)  # 支持证据
    support_text: str = ""                          # 支持说明
    against_text: str = ""                          # 可能的反驳
    removal_consequence: str = ""                   # 去掉此条件后的结果
    weight: float = 1.0                             # 证据权重
    created_at: datetime = field(default_factory=datetime.now)


# ─── 认知结构 KnowledgeState ─────────────────────────────────────────────────


@dataclass
class KnowledgeEntry:
    """某个认知主体对某对象的感知状态。"""
    actor: str = ""                                 # 主体标识（角色名/大众/读者）
    actor_type: KnowledgeActorType = KnowledgeActorType.CHARACTER
    subject: str = ""                               # 认知对象（某个文化对象/信息）
    knows: bool = False                             # 该主体是否知道
    note: str = ""

    def __post_init__(self):
        if isinstance(self.actor_type, str):
            self.actor_type = KnowledgeActorType(self.actor_type)


@dataclass
class KnowledgeState:
    """
    认知结构：记录"谁知道什么 / 谁不知道什么 / 读者预期知道什么"，以及由此产生的不对称与依赖。
    韦一敏效应的强制判定标准落在这里，不能误判为普通语义歧义。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: Optional[str] = None
    entries: List[KnowledgeEntry] = field(default_factory=list)          # 参与者知道什么
    not_known: List[Dict[str, Any]] = field(default_factory=list)         # 明确不知道的
    public_shared: List[Dict[str, Any]] = field(default_factory=list)     # 公共/共享知识
    reader_expected: List[Dict[str, Any]] = field(default_factory=list)   # 读者预期知道什么
    asymmetries: List[Dict[str, Any]] = field(default_factory=list)       # 知识不对称关系
    dependencies: List[Dict[str, Any]] = field(default_factory=list)      # 知识依赖
    mechanism_category: MechanismCategory = MechanismCategory.OTHER       # 由此判定的机制
    summary: str = ""                               # 认知结构说明
    created_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if isinstance(self.mechanism_category, str):
            self.mechanism_category = MechanismCategory(self.mechanism_category)


# ─── 效果不变量 EffectInvariants ─────────────────────────────────────────────


@dataclass
class EffectInvariant:
    """一个"想迁移成功绝对不能丢"的条件。"""
    condition: str = ""                             # 条件描述（必须保留什么）
    category: str = ""                              # 类别: public_knowledge/character_gap/reader_access/structure/emotion
    why_essential: str = ""                         # 为什么不可或缺
    counterfactual: str = ""                        # 若缺失会发生什么（效果失效举例）
    is_hard: bool = True                            # 是否为硬约束


@dataclass
class EffectInvariants:
    """效果不变量集合。"""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: Optional[str] = None
    invariants: List[EffectInvariant] = field(default_factory=list)
    summary: str = ""


# ─── 应用模式 ApplicationPattern ─────────────────────────────────────────────


@dataclass
class ApplicationPattern:
    """
    应用模式：描述"这个梗如何迁移才能在小说里产生类似效果"。
    记录的是迁移动作链（哪个结构必须保留、哪里可替换），而非原梗原文。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: str = ""
    abstract_chain: List[str] = field(default_factory=list)   # 抽象迁移动作链
    variation_slots: List[str] = field(default_factory=list)  # 可变槽位（可替换元素）
    hard_constraints: List[str] = field(default_factory=list)  # 不可替换条件（即效果不变量）
    original_exemplar: str = ""                      # 原梗示例（仅供理解，不用于复制）
    example_usage: str = ""                           # 如何在小说中使用示例
    created_at: datetime = field(default_factory=datetime.now)


# ─── Meme 结果 (候选/正式) ───────────────────────────────────────────────────


@dataclass
class MemeCandidate:
    """
    候选分析结果：识别链路产出的、等待用户确认的半成品。
    用户确认后转为正式 Meme（入库 memes_v2）。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    cluster_id: str = ""
    name: str = ""
    description: str = ""
    original_formation: str = ""                     # 原始形成方式
    core_mechanism: str = ""                         # 核心机制（抽象层）
    mechanism_category: MechanismCategory = MechanismCategory.OTHER
    hypotheses: List[MechanismHypothesis] = field(default_factory=list)
    validated_hypothesis_id: Optional[str] = None    # 通过验证的机制
    evidence_count: int = 0
    formation_type: FormationType = FormationType.SINGLE_UTTERANCE
    effect: str = ""                                 # 效果
    emotion: str = ""                                # 情绪
    propagation_reason: str = ""                     # 传播原因
    surface_carrier: str = ""                        # 表层载体
    confidence: float = 0.0                          # 分析置信度
    status: str = "candidate"                        # candidate / confirmed / rejected
    created_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if isinstance(self.mechanism_category, str):
            self.mechanism_category = MechanismCategory(self.mechanism_category)
        if isinstance(self.formation_type, str):
            self.formation_type = FormationType(self.formation_type)


# ─── 作品模型与匹配 ──────────────────────────────────────────────────────────


@dataclass
class WorkContext:
    """
    作品模型：接入现有作品数据。
    —— 只读作品定位/世界观/人物/大纲/剧情/场景/当前章节/当前正文。
    —— 不读取作者职业、兴趣、经历作为核心匹配依据。
    """
    work_id: str = ""
    work_title: str = ""
    positioning: str = ""                            # 作品定位
    worldview: str = ""                              # 世界观
    core_setting: str = ""                           # 核心设定
    characters: List[Dict[str, Any]] = field(default_factory=list)   # 人物（含需求/目标）
    relations: List[Dict[str, Any]] = field(default_factory=list)    # 人物关系
    reader_positioning: str = ""                     # 读者定位
    outline: str = ""                                # 已有大纲
    storylines: List[str] = field(default_factory=list)   # 故事线
    plot_nodes: List[Dict[str, Any]] = field(default_factory=list)   # 剧情节点
    scenes: List[Dict[str, Any]] = field(default_factory=list)       # 场景
    current_chapter: str = ""                        # 当前章节
    current_text: str = ""                           # 当前正文（片段）
    pending_nodes: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class MemeWorkFit:
    """
    作品匹配：四维独立拆解，绝不只输出一个总分。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: str = ""
    work_id: str = ""
    work_fit_score: float = 0.0        # 作品适配度（长期进入是否合理）
    work_fit_reasons: List[str] = field(default_factory=list)
    opportunity_score: float = 0.0     # 当前机会度（是否有具体落点）
    opportunity_nodes: List[Dict[str, Any]] = field(default_factory=list)  # 具体落点
    fusion_score: float = 0.0          # 融合自然度（是否像作品本身会发生）
    fusion_reasons: List[str] = field(default_factory=list)
    creative_value_score: float = 0.0  # 创作价值（冲突/笑点/反差/爽点/塑造/推进/信息差/推进）
    creative_value_list: List[str] = field(default_factory=list)
    risks: List[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.now)


# ─── 读者认知迁移 ────────────────────────────────────────────────────────────


@dataclass
class ReaderMigration:
    """读者认知迁移分析：判断原梗所需读者知识，目标作品读者是否拥有。"""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: str = ""
    work_id: str = ""
    migration_class: ReaderMigrationClass = ReaderMigrationClass.UNMIGRATABLE
    reader_preknowledge_required: List[str] = field(default_factory=list)
    reader_preknowledge_owned: List[str] = field(default_factory=list)
    target_equivalent_object: str = ""               # 换壳后的等价对象（shell_swap 时给出）
    reason: str = ""

    def __post_init__(self):
        if isinstance(self.migration_class, str):
            self.migration_class = ReaderMigrationClass(self.migration_class)


# ─── 应用方案与反向验证 ──────────────────────────────────────────────────────


@dataclass
class ApplicationPlan:
    """
    应用生成：不直接改正文。
    记录 原梗机制 → 目标作品对应条件 → 推荐落点 → 替换槽位 → 原创应用方案 → 为何保留原效果。
    """
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: str = ""
    work_id: str = ""
    variant_id: Optional[str] = None
    application_pattern_id: Optional[str] = None
    original_mechanism: str = ""                     # 原梗机制
    target_conditions: List[str] = field(default_factory=list)  # 目标作品对应条件
    recommended_node: Dict[str, Any] = field(default_factory=dict)  # 推荐落点
    replacement_slots: List[str] = field(default_factory=list)    # 替换槽位
    original_plan: str = ""                          # 原创应用方案（正文草稿，需作者确认）
    why_effect_preserved: str = ""                   # 为什么仍然保留原效果
    adoption_method: AdoptionV3Method = AdoptionV3Method.INSPIRATION_ONLY
    outcome: str = ""                                # 交付去向：outline/scene/character/inspiration
    target_outline_node_id: Optional[str] = None     # 写入大纲节点 ID
    target_scene_id: Optional[str] = None
    target_character_id: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if isinstance(self.adoption_method, str):
            self.adoption_method = AdoptionV3Method(self.adoption_method)


@dataclass
class ReverseValidation:
    """应用反向验证：AI 生成方案后再验证，不虚假标记"成功迁移"。"""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    plan_id: str = ""
    checks: List[Dict[str, Any]] = field(default_factory=list)  # [{check, pass, note}]
    verdict: ValidationVerdict = ValidationVerdict.VALIDATED
    final_note: str = ""

    def __post_init__(self):
        if isinstance(self.verdict, str):
            self.verdict = ValidationVerdict(self.verdict)


# ─── 市场流传性 ──────────────────────────────────────────────────────────────


@dataclass
class MarketSpread:
    """市场热度与流传性：只利用用户上传中可确认的传播证据，不虚构"全网爆火"。"""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    meme_id: Optional[str] = None
    cluster_id: Optional[str] = None
    evidence_level: MarketEvidenceLevel = MarketEvidenceLevel.UNCONFIRMABLE
    earliest_posted_at: Optional[datetime] = None
    user_count: int = 0                              # 多用户参与
    post_count: int = 0                              # 多帖子出现
    platform_count: int = 0                          # 多平台出现
    variant_count: int = 0                           # 变体数量
    visibility_total: int = 0                        # 可见互动总量
    detail: str = ""                                 # 证据说明
    created_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if isinstance(self.evidence_level, str):
            self.evidence_level = MarketEvidenceLevel(self.evidence_level)


# ─── 数据迁移遗留 ────────────────────────────────────────────────────────────


@dataclass
class LegacyPending:
    """旧梗库中无法可靠判定含义的数据，进入待人工处置区，不伪造机制/层级/来源。"""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    legacy_id: str = ""                              # 旧 memes 表主键
    reason: str = ""                                 # 无法可靠映射的原因
    original_snapshot: Dict[str, Any] = field(default_factory=dict)  # 原始数据快照
    suggestion: str = ""                             # 建议处置
    created_at: datetime = field(default_factory=datetime.now)