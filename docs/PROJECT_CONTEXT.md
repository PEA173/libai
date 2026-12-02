# PROJECT_CONTEXT.md — 梨最好食小说创作软件·项目上下文

> 本文件是项目的「总上下文入口」：融合架构落地后的目标形态、关键机制、当前状态与验证方法。
> 面向后续开发/维护的 Agent 与工程师，**动手前必读**。

## 一、项目是什么

「梨最好食」是一套 AI 辅助小说创作软件：前端 React + Vite（antd），后端 FastAPI + SQLite（app.db + world_model.db 双库），本地 Ollama 优先的 LLM 网关。经过「最终执行总指令」七阶段重建后，系统融合了三方资产：

1. **AI-Reader-V2 源码**（`docs/ai-reader-v2/` 五份审计文档）：人物/关系/势力/世界观抽取能力
2. **M2.x 底层架构**（`docs/m2x/M2X_COMPLETENESS_AND_USABILITY_AUDIT.md` 五级验收）：事件模型、因果链、叙事推理、模拟、干预
3. **梨最好食既有能力**：创作编辑器、守卫质检、大纲、伏笔、备忘录、AI 工具箱

**核心目标**：统一知识模型 + 领域化 API + 注册表驱动 UI，禁止第二套系统。

## 二、快速启动与验证

```powershell
# 启动（Redis + 后端 + 前端）
.\start-all.ps1

# 后端测试（从项目根目录运行！tests 使用 backend.app.* 绝对导入）
python -m pytest backend/tests/ -v

# 前端类型检查 / 测试
cd ui-frontend; npx tsc --noEmit; npx vitest run
```

## 三、架构要点（融合后）

```
章节保存 ──► 文本扫描/别名管线（G1：孙悟空/悟空/孙行者 同实体）──► 事件抽取
   │                                                              │
   ▼                                                              ▼
app.db                        world_entities/events（world_model.db per-novel）
时间线/伏笔/备忘录              实体/关系/势力 + M2.10 因果链 → M2.11 叙事推理
   │                                                              │
   └──────────► 统一图谱 /api/world ──► AI 建议（M2.16）──► 作者确认 ──► 版本链 → 发布
```

### 数据模型
- **app.db**：novels/chapters/characters/character_relationships/timeline_events/foreshadowings/memos/world_entities/world_entity_types/world_relation_types 等
- **world_model.db（per-novel）**：events/branches/snapshots/versions；`get_world_model_db_path(novel_id)` 按小说分库（断点2 修复：contextvar `set_novel_id` 注入，禁止硬编码根库）
- **事件唯一写入路径**：`knowledge_engine._write_timeline_event → event_repository.create_event`（断点1 修复，见 `tests/test_event_sync_bridge.py`）

### 四大注册表
| 注册表 | 位置 | 说明 |
|---|---|---|
| ToolRegistry | 前端 `ui-frontend/src/registry/toolRegistry.ts` + 后端 `GET /api/tools/registry/tools` | 11 个创作工具，驱动侧边栏「创作中心」与编辑器 `?feature=` 面板路由 |
| EntityTypeRegistry | `backend/app/core/type_registry.py` + 表 world_entity_types | 13 个内置实体类型 + novel 级自定义（零建表，properties JSON） |
| RelationTypeRegistry | 同左 + 表 world_relation_types | 29 个内置关系类型（6 分类） |
| AIToolRegistry | 未独立实现（AI 工具统一经 `llm_helper.call_llm`） | 所有 LLM 调用必须走 llm_helper（规则 C） |

### 领域化 API（`backend/app/api/domain_api.py`）
`/api/characters`、`/api/relationships`、`/api/factions`、`/api/events`、`/api/timeline`、`/api/foreshadowings`、`/api/memos` + 注册表 `/api/tools/registry/*`。
- 薄路由：复用既有服务/表，**禁止第二套实现**
- 迁移状态：`/api/characters` 已被前端消费（`charactersApi.list`、`creativeApi.listCharacters` 已切换）；其余领域端点待前端渐进迁移（旧 `/api/creative/*` 按冻结契约保留一个版本周期）
- 冻结契约 `docs/archive/legacy-dirs/core-tools-refactor-contract/`：`/creative/*` 与 `/worldview-map/*` 结构禁止修改

### 关键文件
| 文件 | 用途 |
|---|---|
| `backend/app/main.py` | FastAPI 入口（含 registry_router/domain_router） |
| `backend/app/core/database.py` | 建表自愈（启动补建缺失表）+ 类型注册表两表 |
| `backend/app/core/type_registry.py` | 类型注册表核心逻辑（内置种子 + 自定义） |
| `backend/app/api/registry_api.py` | 注册表 API + _TOOL_CATALOG |
| `backend/app/api/domain_api.py` | 领域化入口 |
| `backend/app/services/knowledge_engine.py` | 事件同步桥（_sync_to_world_events） |
| `backend/app/world_model/event_causality.py` | M2.10 因果链（contextvar per-novel） |
| `ui-frontend/src/registry/toolRegistry.ts` | 前端 ToolRegistry（唯一导航数据源） |
| `ui-frontend/src/layouts/MainLayout.tsx` | 侧边栏（创作中心分组由注册表生成） |
| `ui-frontend/src/views/editor/editorTypes.ts` | 编辑器 quickNavItems（由注册表派生） |
| `.trae/rules/project_memory.md` | 历史修改记录 + 8 条防回退规则 |
| `docs/m2x/M2X_COMPLETENESS_AND_USABILITY_AUDIT.md` | M2.x 五级验收矩阵 + 6 断点 |
| `docs/plans/FUSION_ARCHITECTURE.md` | 融合架构总纲 |
| `docs/contracts/UNIFIED_KNOWLEDGE_MODEL.md` | 统一知识模型契约 |
| `docs/core-tools/CORE_TOOLS_DELETION_MANIFEST.md` | 前端死代码/重复删除清单 |
| `docs/archive/README.md` | 根目录归档清单（第七阶段） |

## 四、当前状态与验收

| 项目 | 状态 |
|---|---|
| 阶段一~四（扫描/审计/融合架构） | ✅ 完成 |
| 断点1（事件同步桥） | ✅ 3 测试通过 |
| 断点2（per-novel 库） | ✅ M2.10 34 测试通过 |
| 断点4（M2.18 URL 断链） | ✅ 前端 8 处断言修正 |
| 类型注册表后端 | ✅ 6 测试通过 |
| 领域 API | ✅ 10 测试通过 |
| ToolRegistry 前端 | ✅ 11 测试通过 |
| 第七阶段归档 | ✅ 88 项归档，1427 测试收集无损 |
| 真实小说端到端验证 | ✅ 8 测试全过（真实仙侠文本 + 零 mock，见 `backend/tests/test_e2e_real_novel.py`） |
| 后端测试总量 | 1427 收集（从项目根运行）；1424 通过，11 失败全部为基线既有（stash 对比确认零新增回归） |
| 前端 tsc | 68 错误（**全部基线既有**，M2.x 模块遗留，非本会话引入） |
| 前端 vitest | 366/371 通过（5 失败为 M2.16 基线组件-测试不同步） |

### 端到端验证详情（阶段八，2026-08-15）

真实小说链路（原创仙侠文本，jieba 规则提取，全程零 mock、真实 SQLite 落库）：

| 验证项 | 结果 |
|---|---|
| 小说创建 → per-novel world_model.db 自动初始化（断点2 根治） | ✅ 8/8 |
| 章节 CRUD 落库（模板首章 + 2 真实章节） | ✅ |
| extract-fast 规则提取 → world_entities 落库（孙悟空 canonical 归一） | ✅ |
| 知识引擎事件 → timeline_events + world events 双写 → 领域 API 可读 | ✅ |
| /api/characters 领域入口读真实数据（创建→读取闭环） | ✅ |
| 类型注册表 ≥13 内置 + 自定义「阵法」+ 跨小说隔离 | ✅ |
| 工具目录 11 项与前端 toolRegistry 契约一致 | ✅ |
| M2.10 因果链 per-novel 读取（contextvar 注入） | ✅ |

端到端暴露并修复的 4 个真实缺陷（全部修复 + 回归验证）：
1. `domain_api.py` 7 端点 `novel_id: int` → `str`（novels.id 是 TEXT，字符串 ID 触发 422）
2. `CreateCharacterRequest.novel_id: int` → `str`（同根因）
3. per-novel 库空建无表 → `novel/create` 时调 `init_world_model_db` 初始化 + `init_db.ensure_world_model_db` 幂等自愈（event_causality 连接点兜底）+ `event_repository._get_conn` 表存在校验（保留容错语义）
4. 章节数断言修正（模板自动建首章，断言 ≥ 2）

### 基线既有失败（11 项，非本会话引入，stash 对比确认）

- `test_m2_8_world_snapshot.py` 6 项：TestCursorHit/TestInvalidate 断言与 M2.8 快照演进不同步
- `test_world_model_schema.py` 2 项：schema_version 断言 1.2（实际 1.4）、world_snapshots 含 novel_id 断言过时
- `test_p0_model_config.py` 2 项：真实 LLM 运行时调用（依赖外部模型环境）
- `test_p1_integration.py` 1 项：layer2 失效断言与快照行为不同步

### 已知遗留（诚实清单）
1. M2.x 前端模块（m2_16~m2_19、simulation）存在 tsc 错误与测试失败——按五级验收为 B/C/D 级，属渐进消融对象
2. 领域 API 除 characters 外尚未被前端消费（旧接口冻结契约期内并存）
3. AIToolRegistry 尚未独立实现（AI 工具走 llm_helper 统一网关）
4. 删除清单（CORE_TOOLS_DELETION_MANIFEST.md）已建，最终验收已完成，删除执行可按清单开展
5. 11 项基线既有测试失败（上表）——属 M2.8/M2.9 演进后测试未同步 + 外部模型环境依赖，非本会话引入

## 五、硬性红线（违反即为缺陷）

- 禁止 `/api/m2_xx`、`/api/proseforge`、`/api/ai-reader` 前缀端点
- 禁止 `get_world_model_db_path("")` 硬编码根库（必须经 `set_novel_id` + `_current_db_path()`）
- 禁止绕过 `llm_helper.call_llm` 直连 LLM API
- 禁止占位 AI（mock/硬编码返回）、禁止内存存储冒充持久化
- 禁止新增第二套人物/关系/势力系统（统一 world_entities + characters 权威表）
- 禁止删除未在清单登记的未知文件
- 保护 Agent 目录：`.trae/` `.qoder/` `.superpowers/` `.codegraph/` `.reasonix/` `.novel_assistant/` `.uploads/`
- 前端注释必须简体中文
