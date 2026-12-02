# AI-Reader-V2 数据模型（DATA MODEL）

> 数据层权威硬门槛：**唯一权威数据层 = 梨最好食 World Model**（app.db + world_model.db）。
> AI-Reader-V2 数据全部为运行时/JSON 中间产物，必须经 Adapter 进入梨最好食 schema，**不引入 AI-Reader 独立数据库**。

## 一、AI-Reader-V2 存储形态

| 存储 | 位置 | 内容 |
|------|------|------|
| SQLite | `~/.ai-reader-v2/data.db` | 小说/章节/事实 JSON/词典/覆盖/世界观 JSON/地图布局/任务/聊天 |
| ChromaDB | `~/.ai-reader-v2/chroma` | 章节向量索引（bge-base-zh-v1.5） |
| GeoNames | `data/zh_geonames.tsv` | 中文地名坐标表（需复制到 GEONAMES_DIR） |

### SQLite 表清单（`R\db\sqlite_db.py` L6-193，含 21 项 ALTER 迁移）

| 表 | 关键字段 | 说明 |
|----|---------|------|
| novels | id/title/file_hash/total_chapters/prescan_status/is_sample/synopsis | 文件 hash 去重 |
| chapters | novel_id/chapter_num/volume_num/content/analysis_status/is_excluded/analysis_error | UNIQUE(novel_id,chapter_num) |
| chapter_facts | fact_json/**scenes_json**/llm_model/input_tokens/cost_usd/is_truncated/segment_count | **JSON 中间产物** |
| conversations / messages | sources_json | 聊天 + 引用来源 |
| analysis_tasks | status/chapter_start/end/current_chapter/timing_summary | 可断点续跑 |
| entity_dictionary | name/entity_type/frequency/confidence/**aliases**/source/sample_context | 预扫描产物 |
| entity_overrides | override_type/override_key/override_json | 用户覆盖（merge/split/rename/concept） |
| world_structures | **structure_json**/source_chapters | 世界观 JSON（layer/portal/tier/icon/scale） |
| world_structure_overrides | override_json + auto_snapshot | 世界观用户覆盖 |
| map_layouts / layer_layouts | layout_json/layout_mode/terrain_path/satisfaction_json | 布局 JSON |
| map_user_overrides | x/y/lat/lng/constraint_type/locked_parent | 地图手调 |
| usage_events / benchmark_records | 用量/基准 | 成本追踪 |
| app_settings / user_state / bookmarks | KV/阅读状态 | 迁移补齐 |

## 二、核心数据模型（Pydantic，`R\models\`）

### 章节事实（chapter_fact.py，10 个实体）
- `CharacterFact`：name/new_aliases/attributes/relationships/abilities/items/events/emotions
- `RelationshipFact`：person_a/person_b/relation_type/**evidence**(L42)/chapter
- `LocationFact`：name/type/**parent_evidence**(L49)/parent
- `ItemFact` / `ItemEventFact` / `OrgFact` / `OrgEventFact` / `EventFact` / `SpatialRelationship`（**narrative_evidence** L100）

### 聚合档案（entity_profiles.py）
- `PersonProfile`(L62)：aliases/appearances/abilities/relations/items/experiences/stats
- `RelationChain`(L41)：stages[] 分阶段关系（每 stage 含 chapters/evidences computed L34-38）
- `LocationProfile`(L96) / `ItemProfile`(L122) / `OrgProfile`(L150)

### 世界结构（world_structure.py）
- `WorldStructure`(L98)：多 layer + portal + tier（7 级）+ icon（19 种）+ spatial_scale（9 级）
- `LocationNode`：location_parents（层级）

### 词典（entity_dict.py）
- `EntityDictEntry`：name/entity_type/aliases/confidence/frequency/source/sample_context

## 三、与梨最好食数据结构兼容性映射（融合依据）

### Entity 映射

| AI-Reader 字段 | 梨最好食字段 | 说明 |
|---------------|-------------|------|
| EntityDictEntry.name | world_entities.name / canonical_name | 预扫描词典 → 实体 |
| EntityDictEntry.entity_type | world_entities.entity_type | person→character 等 |
| EntityDictEntry.aliases | world_entities.aliases (JSON) | 直接映射 |
| EntityDictEntry.confidence | world_entities.confidence | 直接映射 |
| EntityDictEntry.frequency | world_entities.importance（归一化） | 频次→重要度 |
| CharacterFact.name/new_aliases | world_entities.name/aliases | 提取期别名 |
| PersonProfile.abilities | world_entities.properties.abilities | 结构化 JSON |
| WorldStructure.location_parents | world_entities.location_parent（新字段） | 或 located_in 关系 |
| WorldStructure.location_tiers | world_entities.location_tier（新字段） | 7 级枚举 |
| WorldStructure.location_icons | world_entities.location_icon（新字段） | 19 种枚举 |
| WorldStructure.spatial_scale | world_entities.spatial_scale（新字段） | 9 级枚举 |
| geo_resolver geo_coords | world_entities.geo_coords（新字段） | {lat,lng} JSON |

### Relationship 映射

| AI-Reader 字段 | 梨最好食字段 | 说明 |
|---------------|-------------|------|
| RelationshipFact.person_a/b | world_relationships.source_id/target_id | 经 alias 解析为实体 ID |
| RelationshipFact.relation_type | world_relationships.relation_type/predicate | 经 relation_utils 归一化 |
| RelationshipFact.evidence | world_relation_evidence.quote + paragraph_index + char_start/end | **梨最好食粒度更细** |
| RelationChain.category（6 类） | world_relationships.polarity | family→positive、hostile→negative 等 |
| RelationChain.stages[].chapters[] | world_relationships.valid_from_chapter/valid_to_chapter | 阶段聚合为时间窗 |
| （AI-Reader 无） | world_relationships.confidence | 梨最好食独有 |
| （AI-Reader 无） | relationship_history/relationship_versions | 梨最好食独有版本链 |

## 四、梨最好食数据层现状（融合目标）

| 库 | 表 | 说明 |
|----|-----|------|
| app.db（backend/data/app.db） | world_entities（id/novel_id/entity_type/name/**canonical_name**/aliases/summary/properties/importance/source_chapters/entity_status） | 多小说共享 |
| app.db | world_relationships + world_relation_evidence（paragraph_index/char_start/char_end） | 证据细粒度优于 AI-Reader |
| app.db | world_entity_positions / world_change_proposals / world_entity_sections | 坐标/提案/分段 |
| world_model.db | entities_index/relationships/relationship_evidence/relationship_history/relationship_versions/events_index | 每小说独立 |
| ChromaDB | backend/data/chromadb/ | 已有向量库（hybrid_search 更强） |

## 五、迁移结论

1. **不引入 AI-Reader 的 SQLite**（无第二套数据库）——所有能力的数据落入梨最好食现有表。
2. 需扩展的字段（幂等 ALTER）：world_entities 增加 location_parent/location_tier/location_icon/spatial_scale/geo_coords（地图与层级能力所需）。
3. `chapter_facts.fact_json`（AI-Reader 中间产物）仅作为提取过程数据，解析后写入梨最好食表。
4. 聚合画像（PersonProfile/RelationChain）→ 运行时内存/缓存，不落库（与 AI-Reader 一致），仅作为算法参考。
5. **已废弃表禁止引用**：`narrative_entities`/`narrative_relations`（M2.5 已废弃，当前 schema 不存在），任何基于这两张表的假设必须重写为 world_entities/world_relationships。
