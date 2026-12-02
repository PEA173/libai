# 融合架构总设计（FUSION ARCHITECTURE）

- **日期**：2026-08-15
- **输入**：AI-Reader-V2 源码审计（docs/ai-reader-v2/ 五份）+ M2.x 完整性审计（docs/m2x/M2X_COMPLETENESS_AND_USABILITY_AUDIT.md）+ 项目根扫描（docs/audits/PROJECT_ROOT_SCAN.md）
- **配套契约**：docs/contracts/UNIFIED_KNOWLEDGE_MODEL.md（数据层唯一权威）

---

## 一、目标形态

**一句话**：把 AI-Reader-V2 的创作分析能力、M2.x 的世界模型底座、梨最好食既有的编辑器与 AI 管线，融合为**一套**「梨最好食小说创作」核心创作系统——用户在 UI 上只看到 人物/关系/势力/世界观/事件/时间线/伏笔/备忘录/AI辅助 等统一工具，感知不到任何系统代号（AI-Reader-V2 / M2.x / 旧工具 / 新工具）。

**判定标准**：
1. UI 无任何编号命名（无 m2_16、无 AI-Reader 字样）
2. API 全部领域化（/api/characters、/api/world…），无 /api/m2_16、/api/proseforge、/api/ai-reader 前缀
3. 数据单一权威：app.db + vaults/{novel_id}/world_model.db（统一知识模型），无第二套数据库
4. 前端统一注册表（ToolRegistry）驱动侧边栏/路由，禁止散落硬编码
5. 所有 LLM 调用经 `llm_helper.call_llm()`

---

## 二、融合决策总表

### 2.1 AI-Reader-V2 资产处置（详见 TECH_ASSET_MAP）

| 类别 | 处置 | 代表资产 |
|---|---|---|
| A 直接迁移 | 已移植 7 服务保留 | alias_resolver / name_authority / name_resolver / entity_pre_scanner / person_knowledge_prior / relation_utils |
| B 小幅改造 | 吸收进统一工具 | 关系归一化、势力层级、地点层级、事件阶段聚合、StorylineView 设计、EntityCardDrawer 交互体系 |
| C 重构 | 能力合入，代码不整体搬 | 章节事实抽取（需补规则兜底）、RAG 检索（接统一知识模型）、JSON 修复/thinking 剥离（并入 llm_helper） |
| D 参考 | 仅吸收设计 | 3D 图谱（不采用，梨最好食已有 CharacterGraph3D）、MapLibre（停用） |

### 2.2 M2.x 资产处置（详见 M2X 审计）

| 处置 | 模块 | 动作 |
|---|---|---|
| 吸收为底座 | M2.8（schema/版本/分支/快照/变更处理）| 修复双库错位；补事件写入路径（断点1/2）|
| 吸收为能力 | M2.10 因果、M2.14 图谱 | 接真实事件流；图谱保留 /api/world |
| 吸收为能力 | M2.12/15 模拟、M2.16 干预状态机 | 接真实快照 + 真实持久化；_call_ai 替换为 llm_helper（断点3/4/5）|
| 吸收为能力 | M2.18 LLM 分析器、M2.19 情节候选领域层、M2.20 版本/发布领域层 | 修 URL 断链；实现真实 API；持久化替换内存 |
| 吸收为能力 | M2.11/M2.17 叙事分析器（规则实现）| 补前端，融入叙事工具 |
| 底层库 | M2.13 导入管线 | 作为世界观导入工具底座 |

### 2.3 强制修复硬伤（融合前提，全部来自审计实证）

1. 双库错位：M2.10/M2.11 硬编码 `get_world_model_db_path("")` → per-novel 库
2. M2.16 `snapshot_resolver=None` + MagicMock 端口 → 注入真实快照解析器
3. M2.16 `_call_ai` 占位 → `llm_helper.call_llm()` 真实调用
4. M2.12 `base_snapshot={}` → 读真实世界快照
5. M2.19 API not_implemented → 真实路由（修 CharacterResponse 未定义 bug）
6. M2.18 前端 `API_BASE='/api/m2_18'` → 后端实际前缀（或后端改领域前缀）
7. M2.20 内存存储 → 持久化
8. 测试红（test_intervention_lifecycle 18 failed，import 不存在的 intervention_bridge）→ 修复或删除，禁止放宽断言

---

## 三、目标架构（分层）

```
┌─────────────────────────────────────────────────────────────┐
│  前端（React + TS，简体中文注释，统一设计语言）               │
│  创作台/编辑器 + 人物/关系/势力/世界观/事件/时间线/伏笔/       │
│  备忘录/AI辅助 工具面板 + 图谱 + 模拟工作台                    │
│  ToolRegistry 驱动导航与路由；AIToolRegistry 驱动 AI 工具列表  │
└──────────────┬──────────────────────────────────────────────┘
               │ axios client（60s）/ aiClient（300s）
┌──────────────▼──────────────────────────────────────────────┐
│  API 层（FastAPI，领域化前缀，统一错误中文翻译）              │
│  /api/characters /api/relationships /api/factions            │
│  /api/world /api/events /api/timeline /api/foreshadowings    │
│  /api/memos /api/graph /api/creative /api/ai /api/tools      │
│  /api/novel /api/guard（既有保留）                            │
└──────────────┬──────────────────────────────────────────────┘
               │
┌──────────────▼──────────────────────────────────────────────┐
│  服务层（业务编排，全部经 llm_helper 网关）                   │
│  别名管线：EntityPreScanner→AliasResolver→NameAuthority→    │
│            NameResolver→落库（G1，接入文本提取管线）          │
│  事件管线：章节保存→事件抽取→events 表→因果链→叙事推理        │
│  模拟管线：世界快照→干预→diff→提交→版本链→快照               │
│  AI 工具：一致性/冲突/文风/节奏/战力/质量/商业化（统一接口）   │
└──────────────┬──────────────────────────────────────────────┘
               │
┌──────────────▼──────────────────────────────────────────────┐
│  数据层（唯一权威）                                           │
│  app.db（小说/章节/角色/伏笔/备忘录/时间线 timeline_events）  │
│  vaults/{novel_id}/world_model.db（实体/关系/事件/版本/快照/  │
│   分支 — M2.8 schema 25 表，修复双库错位后唯一路径）          │
└─────────────────────────────────────────────────────────────┘
```

---

## 四、统一知识模型

见 `docs/contracts/UNIFIED_KNOWLEDGE_MODEL.md`（唯一权威）。要点：

- 实体：world_entities（canonical_name + aliases + entity_status + confidence + 扩展字段）
- 关系：world_relationships（polarity + confidence + valid_from/to_chapter）+ world_relation_evidence 细粒度证据
- 事件：world_model.db events（M2.8 表，补写入路径）+ app.db timeline_events 同步
- 快照/版本/分支：M2.8 versioning/change_processor/world_snapshot_repository（真实可用，纳入创作闭环）
- 别名统一：孙悟空/悟空/孙行者/行者孙/者行孙 → 单实体（并查集合并，禁止重复实体）

---

## 五、API 领域化设计

| 领域 | 前缀 | 内容 | 来源 |
|---|---|---|---|
| 人物 | `/api/characters` | 人物 CRUD/合并/别名管理/重要性 | creative 角色 + AI-Reader 合并能力 |
| 关系 | `/api/relationships` | 关系 CRUD/归一化类型/证据/时间窗 | relation_utils + world_relationships |
| 势力 | `/api/factions` | 势力 CRUD/层级/成员/立场 | AI-Reader Factions + 既有 worldview_map |
| 世界观 | `/api/world` | 图谱/实体详情/类型注册表（既有 /api/world 保留扩展）| M2.14 + EntityTypeRegistry |
| 事件 | `/api/events` | 事件 CRUD/因果链/参与实体 | M2.8 event_repository + M2.10 |
| 时间线 | `/api/timeline` | 时间线查询/泳道/过滤 | timeline_events + StorylineView 设计 |
| 伏笔 | `/api/foreshadowings` | 伏笔 CRUD/状态/回收（既有保留）| 既有 creative |
| 备忘录 | `/api/memos` | 备忘录 CRUD/标签/关联（既有保留）| 既有 |
| 图谱 | `/api/graph` | 统一图谱查询/路径/聚焦（或并入 /api/world）| 融合入口 |
| 创作分析 | `/api/creative` | 审读/改写/弧线/大纲/voice（既有保留）| 既有 |
| AI 工具 | `/api/ai` | 一致性/冲突/文风/节奏/战力/质量/商业化 | AIToolRegistry 统一接入 |
| 工具注册 | `/api/tools` | 注册表查询/启停/实验性标记 | ToolRegistry 后端支撑 |

**铁律**：禁止新增任何 `m2_xx`、`proseforge`、`ai-reader` 前缀端点；既有内部路由逐步迁移（见第六阶段），迁移期间旧路由以兼容别名保留一个版本周期。

---

## 六、注册表扩展机制

| 注册表 | 位置 | 能力 |
|---|---|---|
| ToolRegistry | 前端 `src/registry/toolRegistry.ts` + 后端 `/api/tools` | 工具 ID/名称/图标/路由/分类/权限/排序/启用/实验性标记/页面组件映射；Sidebar 与 Router 由注册表生成 |
| EntityTypeRegistry | 后端类型表 + 前端元数据 | 注册人物/势力/地点/物品/事件/概念/组织/种族/职业/功法/宝物/世界规则…；新类型零建表（JSON properties 承载）|
| RelationTypeRegistry | 后端类型表 | 注册自定义关系类型；relation_utils 归一化表为内置种子 |
| AIToolRegistry | 后端 + 前端 | 注册 AI 工具（ID/名称/描述/参数 schema/后端处理函数）；统一经 llm_helper 调用；前端面板自动生成 |

---

## 七、修复后的创作链路（目标）

```
章节保存 ──► 文本扫描/别名管线（G1）──► 事件抽取（断点1修复）
   │                                        │
   │              ┌─────────────────────────┤
   ▼              ▼                         ▼
app.db           world_entities          events（world_model.db）
时间线/伏笔      实体/关系/势力            │（断点2修复：per-novel 库）
   │                                      ▼
   │                                M2.10 因果链 → M2.11 叙事推理
   │                                      ▼
   └──────────►  统一图谱 /api/world      世界快照（M2.8，真实）
                                             │
                     ┌───────────────────────┤
                     ▼                       ▼
              AI 建议（M2.16 _call_ai  情节模拟（M2.12/15 真实快照
              经 llm_helper，断点4）        干预 diff 持久化，断点3/5）
                     │                       │
                     └──────────┬────────────┘
                                ▼
                    作者确认 → change_processor 版本链 → 快照 → M2.20 发布产物
                                ▼
                         继续创作（闭环）
```

---

## 八、实施路线（与总指令阶段衔接）

| 阶段 | 交付 | 状态 |
|---|---|---|
| 一 项目扫描 | docs/audits/PROJECT_ROOT_SCAN.md | ✅ |
| 二 AI-Reader-V2 审计 | docs/ai-reader-v2/ 五份 | ✅ |
| 三 M2.x 审计 | docs/m2x/M2X_COMPLETENESS_AND_USABILITY_AUDIT.md | ✅ |
| 四 融合架构+统一知识模型 | 本文档 + UNIFIED_KNOWLEDGE_MODEL.md | ✅ |
| 五 删除清单 | docs/core-tools/CORE_TOOLS_DELETION_MANIFEST.md | ✅ 清单已建（删除执行待终验） |
| 六 核心工具重建 | 人物/关系/势力/世界观/事件/时间线/伏笔/备忘录/AI辅助 + UI/UX P0 | ✅ 后端注册表+领域API+前端ToolRegistry（见下） |
| 七 资料归档 | docs/archive/（不删除）| ✅ 已完成（见 docs/archive/README.md） |
| 八 端到端验证 | 真实小说全链路 + docs/PROJECT_CONTEXT.md | ⬜ |

第六阶段执行顺序（对齐 UNIFIED_KNOWLEDGE_MODEL 实施顺序）：
1. G1 别名管线接入提取管线（实体去重 P0）
2. world_entities 扩展字段 ALTER
3. EntityTypeRegistry / RelationTypeRegistry 后端落地
4. 断点修复（1/2 优先，3/4/5 随模块重建）
5. 核心工具重建（人物→关系→势力→世界观→事件→时间线→伏笔→备忘录）
6. ToolRegistry + AIToolRegistry 前端落地
7. API 领域化重组
8. UI/UX P0 统一设计语言 + 页面状态完整（Loading/Empty/Error/Success/Partial/No Result/AI处理中）+ 简体中文注释 + 响应式（1920×1080→1366×768）
9. 真实小说端到端验证（禁止 mock）

---

*本文档为第四阶段交付物，是第五/六/七/八阶段的执行依据。*
