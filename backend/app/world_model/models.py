"""世界模型 Pydantic Schema（per-novel world_model.db 的强校验层）。

字段与 docs/superpowers/specs/sqlite-schema.md 一一对应。
所有模型使用 Pydantic v2 + ConfigDict(extra='forbid') 防止多余字段（项目硬约束 3）。
JSON 字段（aliases/source_chapters 等）用 list 类型，Pydantic 自动强校验。
时间戳字段统一用 Optional[str]（SQLite TIMESTAMP 读出为 str）。
"""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


# id 格式：{type}_{nanoid}。前缀取自 char/loc/evt/faction/item/rel/prop/mr/ver/ebr。
# 后缀用 [A-Za-z0-9_]+ 接受任意长度 nanoid（生产用 12 位，测试 fixture 用 6 位），
# 仍能拒绝 "invalid_id" 等无合法前缀的 id（硬约束 1：普适逻辑，非硬编码）。
# 下划线允许：rel_zs_ls / char_zs 等关系/实体 id 后缀含下划线。
# M2.1 新增前缀：ver=entity_versions，ebr=entity_branches（与 world_branches 的 sim_/draft_ 区分）
# M2.6 新增前缀：evt=events（事件时间线），eim=event_impacts（事件影响）
# M2.8 新增前缀：wsn=world_snapshots（世界状态物化缓存）
# M2.9 新增前缀：rv=relationship_versions（关系世界状态版本化）
_ENTITY_ID_PATTERN = r"^(char|loc|evt|faction|item|rel|prop|mr|ver|ebr|eim|wsn|rv)_[A-Za-z0-9_]+$"

# Document.id 走单独的宽松校验：chap_001 / outline_001 / draft_001 / note_xxx / setting_xxx
_DOC_ID_PATTERN = r"^[a-z]+_[A-Za-z0-9]+$"


class WorldMeta(BaseModel):
    """world_meta——db 元信息（per-novel 归属标识），单行表 id 固定为 1。"""

    model_config = ConfigDict(extra="forbid")

    id: int = Field(default=1)
    novel_id: str
    novel_name: str
    schema_version: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class Entity(BaseModel):
    """entities_index——实体索引。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    entity_type: Literal["character", "location", "event", "faction", "item"]
    name: str
    aliases: list[str] = Field(default_factory=list)
    branch_id: str = "main"
    origin_entity_id: Optional[str] = None
    file_path: Optional[str] = None
    importance: Optional[int] = None
    status: Optional[str] = None
    approval_status: Literal["pending", "approved", "rejected"] = "approved"
    proposed_by: Optional[str] = None
    source_chapters: list[int] = Field(default_factory=list)
    confidence: Optional[float] = None
    content_hash: Optional[str] = None
    parsed_at: Optional[str] = None


class Relationship(BaseModel):
    """relationships——图谱边的唯一真源。证据实体化到 RelationshipEvidence。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    source_id: str
    target_id: str
    relation_type: Optional[str] = None  # 未分类时 NULL
    relation_group: Optional[str] = None
    classification_status: Literal[
        "classified", "unclassified", "ambiguous", "rejected"
    ] = "classified"
    strength: Optional[float] = None
    status: Optional[str] = None
    start_chapter: Optional[int] = None
    end_chapter: Optional[int] = None
    branch_id: str = "main"
    origin_relation_id: Optional[str] = None
    confidence: Optional[float] = None
    proposed_by: Optional[str] = None
    approval_status: Literal["pending", "approved", "rejected"] = "approved"
    source_file: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class RelationshipHistory(BaseModel):
    """relationship_history——关系变化历史，支撑演变播放。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    relationship_id: str
    change_type: Literal[
        "create", "modify", "strength_change", "status_change", "end"
    ]
    from_value: Optional[str] = None
    to_value: Optional[str] = None
    change_chapter: Optional[int] = None
    actor_type: Optional[str] = None
    actor_id: Optional[str] = None
    timestamp: Optional[str] = None


class RelationshipEvidence(BaseModel):
    """relationship_evidence——关系证据（实体化，替代 JSON）。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    relationship_id: str
    document_id: Optional[str] = None
    chapter: Optional[int] = None
    quote: str = ""
    paragraph_index: Optional[int] = None
    char_start: Optional[int] = None
    char_end: Optional[int] = None
    extraction_note: Optional[str] = None
    confidence: float = 1.0
    created_by: Optional[str] = None
    created_at: Optional[str] = None


class Event(BaseModel):
    """events_index——事件索引，因果推演核心。含 time_label/era/sort_order。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    name: str
    event_type: Optional[
        Literal[
            "meeting",
            "battle",
            "death",
            "birth",
            "betrayal",
            "discovery",
            "breakthrough",
            "coronation",
            "other",
        ]
    ] = None
    branch_id: str = "main"
    time_point: Optional[int] = None
    time_label: Optional[str] = None
    era: Optional[str] = None
    sort_order: Optional[float] = None
    parent_event_id: Optional[str] = None
    caused_by_event_id: Optional[str] = None
    impact: Optional[str] = None
    location_id: Optional[str] = None
    origin_entity_id: Optional[str] = None
    approval_status: Literal["pending", "approved", "rejected"] = "approved"
    proposed_by: Optional[str] = None
    source_chapters: list[int] = Field(default_factory=list)
    confidence: Optional[float] = None


class EventParticipant(BaseModel):
    """event_participants——事件参与者（实体化，替代 JSON）。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    event_id: str
    entity_id: str
    role: Optional[str] = None
    branch_id: str = "main"


class CausalLink(BaseModel):
    """causal_links——因果链，what-if 推演核心。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    source_event_id: str
    target_event_id: str
    relation: Literal["causes", "prevents", "enables", "leads_to", "contradicts"]
    probability: Optional[float] = None
    confidence: Optional[float] = None
    branch_id: str = "main"
    evidence: Optional[str] = None


class Document(BaseModel):
    """documents_index——文档索引（Chapter 降为 Document）。id 走宽松校验。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_DOC_ID_PATTERN)
    doc_type: Literal["chapter", "outline", "draft", "ai_note", "setting"]
    title: str
    file_path: str
    branch_id: str = "main"
    status: Optional[str] = None
    word_count: Optional[int] = None
    volume: Optional[str] = None
    chapter_number: Optional[int] = None
    content_hash: Optional[str] = None
    summary: Optional[str] = None
    parsed_at: Optional[str] = None


class DocumentEntity(BaseModel):
    """document_entities——文档-实体关联（实体化，替代 JSON）。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    document_id: str
    entity_id: str
    mention_count: Optional[int] = None
    first_position: Optional[int] = None
    branch_id: str = "main"


class FileIndex(BaseModel):
    """file_index——id↔文件名映射，支撑改名/移动。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    entity_id: str
    file_path: str
    file_name: str
    content_hash: Optional[str] = None
    file_mtime: Optional[str] = None
    parsed_at: Optional[str] = None


class ExtractionJob(BaseModel):
    """extraction_jobs——提取任务追踪。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    job_type: Literal[
        "parse_markdown", "llm_extract", "rule_extract", "migrate", "index_sync"
    ]
    target: Optional[str] = None
    status: Literal["pending", "running", "completed", "failed"] = "pending"
    model: Optional[str] = None
    prompt_hash: Optional[str] = None
    result_hash: Optional[str] = None
    result_summary: Optional[str] = None
    error: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class GraphLayoutPosition(BaseModel):
    """graph_layout_positions——3D/2D 坐标持久化。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    node_id: str
    node_type: Literal["entity", "event", "faction"]
    branch_id: str = "main"
    x: Optional[float] = None
    y: Optional[float] = None
    z: Optional[float] = None
    pinned: int = 0
    layout_version: Optional[str] = None
    updated_at: Optional[str] = None


class Branch(BaseModel):
    """world_branches——分支树，支持无限分叉。id 可为 'main' 或 sim_/draft_ 前缀。"""

    model_config = ConfigDict(extra="forbid")

    id: str  # 'main' 或 sim_{nanoid}/draft_{nanoid}，不强制 pattern 以允许 'main'
    name: str
    parent_branch_id: Optional[str] = None
    fork_event_id: Optional[str] = None
    branch_type: Literal["canon", "simulation", "draft"]
    status: Literal["active", "archived", "merged"] = "active"
    description: Optional[str] = None
    created_at: Optional[str] = None


class EntityOverride(BaseModel):
    """entity_overrides——实体分支差异（继承不复制）。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    branch_id: str
    entity_id: str
    field_name: str
    override_value: Optional[str] = None
    override_type: Literal["modify", "delete", "add_property"]


class RelationshipOverride(BaseModel):
    """relationship_overrides——关系分支差异。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    branch_id: str
    relationship_id: Optional[str] = None
    operation: Literal["modify", "delete", "add"]
    override_value: Optional[str] = None
    new_relation_data: Optional[str] = None


class BranchSnapshot(BaseModel):
    """branch_snapshots——分支快照，用户确认保存时落盘。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    branch_id: str
    snapshot_path: str
    snapshot_type: Literal["full", "incremental"]
    entity_count: Optional[int] = None
    relation_count: Optional[int] = None
    created_at: Optional[str] = None


class Proposal(BaseModel):
    """world_change_proposals——Agent 写权限核心。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    branch_id: str
    proposed_by: str
    proposal_type: Literal[
        "create_entity",
        "modify_entity",
        "delete_entity",
        "create_relation",
        "modify_relation",
        "create_event",
        "merge_branch",
        "snapshot_branch",
    ]
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    before_snapshot: Optional[str] = None
    after_snapshot: Optional[str] = None
    approval_status: Literal["pending", "approved", "rejected"] = "pending"
    approved_by: Optional[str] = None
    created_at: Optional[str] = None
    reviewed_at: Optional[str] = None
    review_note: Optional[str] = None


class AuditLog(BaseModel):
    """audit_log——所有变更追踪。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    action: Literal[
        "create", "update", "delete", "merge", "approve", "reject", "fork", "snapshot"
    ]
    actor_type: Literal["user", "agent", "system"]
    actor_id: Optional[str] = None
    target_type: str
    target_id: Optional[str] = None
    branch_id: Optional[str] = None
    before: Optional[str] = None
    after: Optional[str] = None
    proposal_id: Optional[str] = None
    timestamp: str


class MergeRequest(BaseModel):
    """world_merge_requests——分支合并（Git 式 merge 回 Vault）。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    source_branch_id: str
    target_branch_id: str
    diff_summary: Optional[str] = None
    conflict_report: Optional[str] = None
    status: Literal["open", "merged", "rejected", "conflict"] = "open"
    requested_by: Optional[str] = None
    merged_by: Optional[str] = None
    created_at: Optional[str] = None
    merged_at: Optional[str] = None
    merge_note: Optional[str] = None


class LegacyIdMap(BaseModel):
    """legacy_id_map——旧数据迁移映射。"""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    old_table: str
    old_id: str
    new_id: str
    entity_type: Optional[str] = None
    migrated_at: Optional[str] = None


# ============================================================
# M2.1: 版本化世界模型
# 设计原则：snapshot 存结构化 JSON（name/entity_type/attributes），
#          不存 Markdown 全文。Markdown 是 Source，SQLite 是 Projection；
#          版本系统需快速 diff，存全量 Markdown 会让 diff 退化为文本比对。
# ============================================================


class EntitySnapshot(BaseModel):
    """entity_versions.snapshot 字段的强校验 Schema。

    用 Pydantic 强校验（项目硬约束 3：JSONB 读写必须用 Pydantic Schema 校验）。
    注意：attributes 是开放字典（实体属性因 entity_type 而异），但必须是 dict[str, Any]。
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    entity_type: Literal["character", "location", "event", "faction", "item"]
    attributes: dict = Field(default_factory=dict)


class EntityVersion(BaseModel):
    """entity_versions——实体版本（版本化世界模型核心）。

    支持同一实体多版本、平行世界、时间线修改、AI 推演分支、merge。
    UNIQUE(entity_id, branch_id, version) 保证同分支版本号不重复。
    parent_version_id 形成版本链，支撑 branch fork 与 merge。
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    entity_id: str = Field(pattern=_ENTITY_ID_PATTERN)
    branch_id: str = "main"
    version: int = Field(ge=1)
    parent_version_id: Optional[str] = Field(default=None, pattern=_ENTITY_ID_PATTERN)
    # snapshot 在 db 中以 TEXT(JSON) 存储，出入库由 versioning.py 强校验为 EntitySnapshot
    snapshot: EntitySnapshot
    change_type: Optional[
        Literal[
            "create",
            "modify",
            "attribute_change",
            "branch_fork",
            "merge",
            "rollback",
            "ai_simulate",
            "delete",  # M2.3-T2：文件删除事件对应的版本类型（snapshot.attributes={'status':'deleted'}）
            "event_triggered",  # M2.6：事件触发版本（trigger_event_id 指向 events 表）
        ]
    ] = None
    created_at: Optional[str] = None


class EntityBranch(BaseModel):
    """entity_branches——实体级分支树。

    与 world_branches（世界级分支）互补：world_branches 跟踪整本小说的世界线分叉，
    entity_branches 跟踪单个实体的版本分叉（如「张三」在 dark_world 分支独立演化）。
    fork_version_id 指向分叉点的具体版本，支撑精确的 branch resolver（M2.2）。

    parent_branch_id 不强制 pattern：可引用 world_branches.id（如 'main'/'sim_xxx'）
    或另一 entity_branches.id（'ebr_xxx'），与 Branch.parent_branch_id 设计一致。
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    entity_id: str = Field(pattern=_ENTITY_ID_PATTERN)
    name: str
    parent_branch_id: Optional[str] = None
    fork_version_id: Optional[str] = Field(default=None, pattern=_ENTITY_ID_PATTERN)
    created_at: Optional[str] = None


class EntityTag(BaseModel):
    """entity_tags——实体标签（跨实体搜索）。

    典型用例：所有「背叛者」、所有「北方势力」、所有「禁地」。
    category 区分标签类别（如 identity/faction/location/plot_flag）。
    created_by 区分用户手打标签与 Agent 推荐标签（Agent 标签需 approval）。
    """

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = None
    entity_id: str = Field(pattern=_ENTITY_ID_PATTERN)
    tag: str
    category: Optional[str] = None
    created_by: Optional[str] = None
    created_at: Optional[str] = None


# ============================================================
# M2.4 版本感知图谱 API（graph_builder 投影模型）
# ============================================================


class GraphNode(BaseModel):
    """图谱节点（前端 WorldGraphNode 简化形状，M2.4）。

    字段决策（用户决策 3）：
    - id: string（新世界模型 nanoid，替代旧 integer entityId）
    - 丢弃旧字段 role/imageUrl/polarity/evidenceCount（前端 T4 适配）
    - attributes: 版本感知的全量属性字典（含 status/importance/source_chapters 等）
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    entity_type: Literal["character", "location", "event", "faction", "item"]
    importance: int = 3
    status: Optional[str] = None
    attributes: dict = Field(default_factory=dict)


class GraphLink(BaseModel):
    """图谱边（M2.4）。新增 start_chapter/end_chapter 供前端时序高亮。"""

    model_config = ConfigDict(extra="forbid")

    source: str
    target: str
    relation_type: str = "related"
    strength: float = 1.0
    start_chapter: Optional[int] = None
    end_chapter: Optional[int] = None


class GraphMeta(BaseModel):
    """图谱元信息（前端 T4 时间轴/分支选择器消费，M2.4）。

    history_precision:
    - exact: 实体与关系均精确（current/branch 视图）
    - chapter: 关系按章节过滤（chapter 视图）
    - mixed: 实体版本精确 + 关系当前 main（version 视图，无 relationship_versions）
    """

    model_config = ConfigDict(extra="forbid")

    view: Literal["current", "chapter", "branch", "version"]
    branch_id: str
    version: Optional[int] = None
    at_chapter: Optional[int] = None
    history_precision: Literal["exact", "chapter", "mixed"]
    relationship_versioning: bool = False


class GraphProjection(BaseModel):
    """图谱投影结果（graph_builder.build_graph 返回类型，M2.4）。"""

    model_config = ConfigDict(extra="forbid")

    nodes: list[GraphNode] = Field(default_factory=list)
    links: list[GraphLink] = Field(default_factory=list)
    meta: GraphMeta


class RelationshipPatch(BaseModel):
    """relationship_overrides.override_value 的强校验 Schema（modify 操作，M2.4）。

    所有字段可选（局部覆盖）；与 Relationship 字段对应但允许部分提供。
    Pydantic 强校验（硬约束 3）防止脏字段入库。
    """

    model_config = ConfigDict(extra="forbid")

    relation_type: Optional[str] = None
    relation_group: Optional[str] = None
    classification_status: Optional[Literal[
        "classified", "unclassified", "ambiguous", "rejected"]] = None
    strength: Optional[float] = None
    status: Optional[str] = None
    start_chapter: Optional[int] = None
    end_chapter: Optional[int] = None


# ============================================================
# M2.7 StoryPosition（故事位置形式化）
# ============================================================


class StoryPosition(BaseModel):
    """故事位置（形式化 story_position 字段）。

    M2.6 中 story_position 为自由 dict，M2.7 形式化为 Pydantic 模型。
    extra="allow" 保持向后兼容（旧数据可能含额外字段），同时支持未来扩展：
    year, timeline_id, era, flashback_depth, parallel_world_id 等。

    排序规则（StoryPositionComparator 使用）：
    chapter_id → scene_id → sequence
    """

    model_config = ConfigDict(extra="allow")

    chapter_id: int = Field(ge=0)
    scene_id: int = Field(default=0, ge=0)
    sequence: int = Field(default=0, ge=0)


# ============================================================
# M2.6 Event Timeline Model（事件溯源核心模型）
# ============================================================


class TimelineEvent(BaseModel):
    """events——事件时间线（Event Sourcing 核心，不可变）。

    事件是因果链的源头，entity/relationship 是事件的投影结果。
    事件主体不存 subject/object，通过 event_impacts 中间表关联。

    parent_event_id：事件分支链（同构 entity_versions.parent_version_id）
    supersedes_event_id：不可变修正链（Tombstone 模式）
    status：active / superseded / deleted。不可 DELETE，修正通过新事件 + supersedes_event_id。

    双时间模型：
    - story_position：结构化排序（JSON: {chapter_id, scene_id, sequence}）
    - occurred_at：灵活文本（"2025-01-01" / "第三章" / "Scene 5"）
    - created_at：真实时间（审计/创建顺序）
    - event_sequence：分支内单调递增序号（M2.8 新增，用于 world_snapshot cursor）
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    novel_id: str
    branch_id: str = "main"
    event_type: str  # 自由文本，非枚举（battle/betrayal/death/discovery/meeting...）
    occurred_at: Optional[str] = None
    story_position: Optional[dict] = None  # JSON: {chapter_id, scene_id, sequence}
    description: str
    parent_event_id: Optional[str] = None
    supersedes_event_id: Optional[str] = None
    status: Literal["active", "superseded", "deleted"] = "active"
    metadata: dict = Field(default_factory=dict)
    created_at: Optional[str] = None
    event_sequence: Optional[int] = Field(default=None, ge=1)  # M2.8 新增：分支内单调递增序号


class EventImpact(BaseModel):
    """event_impacts——事件影响（事件→世界变化的桥接层）。

    一个事件可影响多个实体/关系。
    target_type：entity / relationship
    impact_type：attribute_change / relationship_change / status_change
    before_state/after_state：JSON 变更前后状态，支撑事件回放。
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    event_id: str = Field(pattern=_ENTITY_ID_PATTERN)
    target_type: Literal["entity", "relationship"]
    target_id: str
    impact_type: Literal["attribute_change", "relationship_change", "status_change"]
    before_state: Optional[dict] = None
    after_state: Optional[dict] = None
    description: str = ""
    created_at: Optional[str] = None


class EventCreate(BaseModel):
    """创建事件请求（不含 id，由 repository 生成）。"""

    model_config = ConfigDict(extra="forbid")

    novel_id: str
    branch_id: str = "main"
    event_type: str
    occurred_at: Optional[str] = None
    story_position: Optional[dict] = None
    description: str
    parent_event_id: Optional[str] = None
    impacts: list["EventImpactCreate"] = Field(default_factory=list)


class EventImpactCreate(BaseModel):
    """事件影响声明（创建时不含 id）。"""

    model_config = ConfigDict(extra="forbid")

    target_type: Literal["entity", "relationship"]
    target_id: str
    impact_type: Literal["attribute_change", "relationship_change", "status_change"]
    before_state: Optional[dict] = None
    after_state: Optional[dict] = None
    description: str = ""


# ============================================================
# M2.8 World Materialization（世界状态物化缓存）
# ============================================================


class WorldSnapshot(BaseModel):
    """world_snapshots——世界状态物化缓存（M2.8）。

    存储 WorldProjection 的序列化结果，避免重复重建。
    快照身份：(novel_id, branch_id, chapter, event_cursor)

    event_cursor: 该快照已消费到的最后 event_sequence（INTEGER，可 O(1) 比较）
    fork_event_cursor: 分支继承点（what_if 分支从 main 的哪个 event_sequence 分叉）
    parent_snapshot_id: 分支继承的父快照（用于追溯继承链）
    is_valid: 新事件创建后标记失效，查询时只取 is_valid=True
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    novel_id: str
    branch_id: str = "main"
    chapter: Optional[int] = None
    event_cursor: int = Field(ge=0)
    projection_data: dict
    content_hash: str
    parent_snapshot_id: Optional[str] = None
    fork_event_cursor: Optional[int] = None
    is_valid: bool = True
    created_at: Optional[str] = None


# ============================================================
# M2.9 Relationship World State（关系世界状态版本化）
# ============================================================


class RelationshipSnapshot(BaseModel):
    """relationship_versions 的 snapshot 字段强校验 Schema。

    用 Pydantic 强校验（项目硬约束 3：JSONB 读写必须用 Pydantic Schema 校验）。
    用途：
    - WorldProjection.relationship_state 列表元素
    - ImpactResolver 的 relationship impact 输出
    - HistoricalStateResolver 的版本化解析结果
    """

    model_config = ConfigDict(extra="forbid")

    source_entity_id: str = Field(pattern=_ENTITY_ID_PATTERN)
    target_entity_id: str = Field(pattern=_ENTITY_ID_PATTERN)
    relation_type: Optional[str] = None
    relation_group: Optional[str] = None
    strength: Optional[float] = None
    status: Optional[str] = None
    start_chapter: Optional[int] = None
    end_chapter: Optional[int] = None


class RelationshipVersion(BaseModel):
    """relationship_versions——关系世界状态版本。

    字段对齐 entity_versions：
    - id: rv_{nanoid}
    - relationship_id ↔ entity_id（多态）
    - branch_id / version / parent_version_id
    - snapshot: RelationshipSnapshot（强校验）
    - change_type / trigger_event_id（溯源）

    Entity 管状态演化，Relationship 管关系演化，形成平行结构。
    UNIQUE(relationship_id, branch_id, version) 保证同分支版本号不重复。
    parent_version_id 形成版本链，支撑 branch fork 与 merge。
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ENTITY_ID_PATTERN)
    relationship_id: str = Field(pattern=_ENTITY_ID_PATTERN)
    branch_id: str = "main"
    version: int = Field(ge=1)
    parent_version_id: Optional[str] = Field(default=None, pattern=_ENTITY_ID_PATTERN)
    snapshot: RelationshipSnapshot
    change_type: Optional[
        Literal[
            "create",
            "modify",
            "strength_change",
            "status_change",
            "end",
            "branch_fork",
            "merge",
            "rollback",
            "event_triggered",
        ]
    ] = None
    trigger_event_id: Optional[str] = Field(default=None, pattern=_ENTITY_ID_PATTERN)
    created_at: Optional[str] = None


__all__ = [
    "WorldMeta",
    "Entity",
    "Relationship",
    "RelationshipHistory",
    "RelationshipEvidence",
    "Event",
    "EventParticipant",
    "CausalLink",
    "Document",
    "DocumentEntity",
    "FileIndex",
    "ExtractionJob",
    "GraphLayoutPosition",
    "Branch",
    "EntityOverride",
    "RelationshipOverride",
    "BranchSnapshot",
    "Proposal",
    "AuditLog",
    "MergeRequest",
    "LegacyIdMap",
    # M2.1 版本化世界模型
    "EntitySnapshot",
    "EntityVersion",
    "EntityBranch",
    "EntityTag",
    # M2.4 版本感知图谱
    "GraphNode",
    "GraphLink",
    "GraphMeta",
    "GraphProjection",
    "RelationshipPatch",
    # M2.6 Event Timeline Model
    "TimelineEvent",
    "EventImpact",
    "EventCreate",
    "EventImpactCreate",
    # M2.7 StoryPosition
    "StoryPosition",
    # M2.8 World Materialization
    "WorldSnapshot",
    # M2.9 Relationship World State
    "RelationshipSnapshot",
    "RelationshipVersion",
]
