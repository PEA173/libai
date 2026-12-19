# 梨最好食小说创作软件 - Agent 指南

> **开工前必读 `docs/AI协作SOP.md` 与 `ai-handoff/HANDOFF.md`**（所有 AI 工具统一遵守：十一条铁律、6 阶段流程、7 条闭环判据、证据规格、交接协议；跨 AI 切换指路目录见 `ai-handoff/INDEX.md`）。
> 任务结束前按该文件 §7 检查是否需要更新 SOP；梨白内核相关的实测事实与未闭环清单见 `docs/DSH二开-完整修复清单.md`（文件名保留内部代号） 的「交接须知」。

## 跨 AI 交接与额度保护纪律（所有 AI 强制执行）

1. **里程碑实时更新 `ai-handoff/HANDOFF.md`**：禁止等全部任务做完才写交接单；每完成 **1 个独立修复或验证里程碑**（如修完 1 个 Bug、跑通 1 组测试），在进入下一项前**必须立刻更新 `ai-handoff/HANDOFF.md`**，确保随时断额度都不会丢失已完成进度。
2. **高消耗任务动工前先报体量（额度门禁）**：遇到高消耗任务（一次改动超过 3 个文件、执行前端构建 + PyInstaller 打包、运行 `release.ps1` 发版、或跑大范围测试）时，**禁止直接执行**；必须先用 2 行说明任务体量与预计步骤，提示用户确认当前客户端剩余额度充足并回复「继续」后再动手（若用户明确表示额度不足则拒绝执行，改为只做最小前置准备并更新 `HANDOFF.md`）。
3. **紧急口令 `存盘交接`**：一旦用户发送「存盘交接」（或表示额度快耗尽），**立刻停止一切新改动与耗时命令**，仅将当前已改文件、已跑测试、未完成断点与精确下一步命令写入 `ai-handoff/HANDOFF.md` 后结束本轮。
4. **有同类功能 ≠ 已达标（竞品对照铁律，2026-12-17 新增）**：当竞品/同类软件有同名功能，或用户提到「我们软件里已经有这个功能」时，**禁止**用「搜到文件/接口存在」就判定「不需要优化」。默认假设对方可能做得更完整、更好用，必须按实现深度逐项对比（覆盖范围、默认参数、是否真双模型/真落库/真持久化、失败与降级路径、交互完整度、导出与门禁）后才可下结论；没做深度对比的写「未核查」，不得写「已对齐/不用补」。用户一旦纠正，立刻重查并改正结论，不得辩解。

## 快速启动

```powershell
# 一键启动所有服务（Redis + 后端 + 前端）
.\start-all.ps1

# 或分别启动：
.\start-redis.ps1                          # Redis (port 6379)
cd backend; python -m uvicorn app.main:app --reload --port 8000 --reload-dir app --loop asyncio.windows_events:ProactorEventLoop  # 后端 (port 8000)
cd ui-frontend; npm run dev                # 前端 (port 5200)
```

## 验证命令

```bash
# 后端测试（实测 4322 个用例被收集；**不是 177**——旧文档这个数字是错的，已于 2026-10-25 更正）
# 注意：全量跑约 40 分钟；且有一批与本仓库环境相关（DB/网络/ACL）的既有失败，
# 因此改动验收请用「定向文件」而不是全量：
#   cd backend; python -m pytest tests/<相关文件>.py -q
cd backend; python -m pytest tests/ -q -p no:cacheprovider

# TypeScript 类型检查
cd ui-frontend; npx tsc --noEmit

# 前端构建
cd ui-frontend; npm run build

# 视觉令牌棘轮：硬编码颜色 + z-index 字面量（基线 verify_style_baseline.json，任何文件新增即退出码 1）
python verify_style.py

# 业务逻辑棘轮：空 catch 等（基线 verify_baseline.json，任何文件新增即退出码 1）
python verify_logic.py

# 系统体检
python verify_system.py
```

> 三个脚本都是**棘轮**：只拦"新增"，不要求一次清完历史债。
> 确实清少了东西时用 `--update-baseline` 收紧基线。

## 核心规则

### API 路径（最重要）
- 前端 axios `client` 的 baseURL 已是 `/api`
- **禁止**在 `client.get()`/`client.post()` 路径中加 `/api` 前缀
- 正确：`client.get('/creative/causality/list')` → 实际请求 `/api/creative/causality/list`
- 错误：`client.get('/api/creative/causality/list')` → 会变成 `/api/api/...` 导致 404

### 前后端字段转换
- 后端用 `snake_case`，前端用 `camelCase`
- `src/api/client.ts` 中 axios 拦截器自动转换，不要破坏

### React Hooks
- 必须在组件顶层调用，禁止在条件/循环/嵌套中调用
- 修复 Hooks 崩溃时，先将所有 Hooks 提取到条件渲染之前

### API 响应防御
```typescript
// 必须检查类型
if (Array.isArray(data)) {
  data.map(item => ...)
}
// 或提供默认值
const items = Array.isArray(data) ? data : [];
```

### antd 组件
- 使用 `<App>` 包裹获取 `message`/`notification`/`Modal` 上下文
- Drawer 使用 `size` 属性（不要用已废弃的 `width`）
- Alert 使用 `description` 属性（不要用已废弃的 `message`）

### 代码质量红线
- **禁止**保留 TODO/FIXME 超过 1 个版本周期，必须实现或删除
- **禁止**在生产代码中使用 `console.log`，仅允许 `console.error` 和 `console.warn`
- **禁止**空 catch 块，必须至少记录错误
  - 这条由 `python verify_logic.py` 做**棘轮式拦截**：基线记在 `verify_baseline.json`
    （按文件计数，行号漂移不误报），任何文件**新增**即 FAIL、退出码 1。
    存量 448 处是历史债，不要求一次清完；但把新代码写成 `except: pass` 会被直接拦下。
    确实清少了东西时跑 `python verify_logic.py --update-baseline` 收紧。

### 界面文案纪律（用户明确要求，优先于"如实告知"）

- **能用的才展示**：用不了的功能整块不渲染 —— 不显示禁用按钮+解释、不显示「某某未开启」警告、不广告「装了没用」的东西。
- **不解释内部历史**：界面不得出现「已下线」「旧兼容层」「T-030」「§10.2」「PLUGIN_NATIVE」这类字样。
- **不引用第三方框架名**：界面不得出现「Claude Code」「Hermes」「OpenClaw」等品牌名（只允许写在代码注释与内部文档里）。
- **失败提示中性化**：一律「请稍后再试」级别的人话，不回显开关名/端点名/内部错误码。

> 原因：用户原话「我不希望软件中出现这样的声明。只要功能能正常使用即可」。
> 诚实体现在**不撒谎**（不放假按钮、不编数字、不报假成功），不体现在给用户看施工说明书 —— 解释写进 `docs/改造执行方案.md`，不写进界面。

### CSS z-index 规范（以 `DS_Z` 为唯一真源）

**不要在代码里写数字 z-index**，从 `ui-frontend/src/design-system/tokens/layers.ts` 取 `DS_Z.*`：

| 键 | 值 | 用途 |
|---|---|---|
| `DS_Z.fab` | 1000 | 悬浮按钮 / 常驻 HUD |
| `DS_Z.drawer` | 1001 | 抽屉（Sheet） |
| `DS_Z.modal` | 1002 | 对话框（Dialog） |
| `DS_Z.panel` | 1003 | 悬浮面板 |
| `DS_Z.antdPopupBase` / `inPanel` / `slashMenu` | 1010 / 1040 / 1100 | antd 弹层家族 |
| `DS_Z.topmostBackdrop` / `topmost` | 2090 / 2100 | 最顶层（**必须高于 antd notification 的 2050**） |

本文件早期写的"五条层带 / ≤1003"是**错的**（会盖住 antd 的全局 notification），已作废；新代码一律用 `DS_Z`，`python verify_style.py` 会拦新增的数字 z-index。

## 关键文件

| 文件 | 用途 |
|------|------|
| `backend/app/main.py` | FastAPI 入口 |
| `backend/app/api/v1/pipeline.py` | API 路由定义 |
| `backend/app/services/` | 业务逻辑 |
| `ui-frontend/src/App.tsx` | 前端入口 |
| `ui-frontend/src/api/client.ts` | axios 客户端（含 aiClient 300s 超时） |
| `ui-frontend/src/stores/useNovelStore.ts` | 小说/章节数据 Store |
| `ui-frontend/src/views/editor/ChapterEditor.tsx` | 章节编辑器（核心） |
| `backend/app/services/proseforge/` | ProseForge 集成模块（守卫/改写引擎实现，API 已消融进原生路由） |
| `backend/app/services/model_recommend_engine.py` | 本地 GGUF 模型推荐引擎 |
| `backend/app/core/llm_helper.py` | LLM 调用网关（300s read 超时） |
| `ui-frontend/src/components/ModelStatusIndicator.tsx` | 模型活性信号灯 |
| `ui-frontend/src/components/TokenUsagePanel.tsx` | Token 用量大盘 |
| `.trae/rules/project_memory.md` | 历史修改记录（避坑天书） |
| `.trae/rules/code_standards.md` | 代码美学红线 |

## API 端点速查

| 功能 | 端点 |
|------|------|
| 小说列表 | `GET /api/novel/list` |
| 创建小说 | `POST /api/novel` |
| 章节列表 | `GET /api/novel/{id}/chapters` |
| 因果链 | `GET /api/creative/causality/list` |
| 伏笔列表 | `GET /api/creative/foreshadowings/list` |

### ProseForge 集成端点（已消融，30个）

> ⚠️ 所有 ProseForge 功能已合流至原生路由。**禁止**使用 `/api/proseforge/*` 前缀。

**守卫系统** (`/api/guard/`):
| 功能 | 端点 |
|------|------|
| 守卫列表 | `GET /api/guard/list` |
| 运行模式 | `GET /api/guard/modes` |
| 守卫检查 | `POST /api/guard/check` |
| 按层级运行 | `POST /api/guard/run-level` |
| 单个守卫 | `POST /api/guard/run-single` |

**创意中心** (`/api/creative/`):
| 功能 | 端点 |
|------|------|
| 故事健康 | `GET /api/creative/story/health/{novel_id}` |
| 生成合同 | `POST /api/creative/story/contract` |
| 提交记录 | `POST /api/creative/story/commit` |
| 弧线检查 | `POST /api/creative/story/arc-check` |
| 物理连续性 | `POST /api/creative/story/arc-check/physical` |
| 情感连续性 | `POST /api/creative/story/arc-check/emotional` |
| 物品弧线 | `POST /api/creative/story/arc-check/items` |
| 伏笔对齐 | `POST /api/creative/story/arc-check/promises` |
| 线索休眠 | `POST /api/creative/story/arc-check/threads` |
| 多Agent审读 | `POST /api/creative/pipeline/review` |
| Agent输出适配 | `POST /api/creative/revision/adapt` |
| 生成改写计划 | `POST /api/creative/revision/plan` |
| 执行改写 | `POST /api/creative/revision/execute` |
| 完整改写管线 | `POST /api/creative/revision/full-run` |
| Voice Pack列表 | `GET /api/creative/voice/list` |
| 获取Voice Pack | `GET /api/creative/voice/{pack_id}` |
| 验证Voice Pack | `POST /api/creative/voice/validate` |
| 验证全部Voice Pack | `POST /api/creative/voice/validate-all` |
| 添加大纲 | `POST /api/creative/outline-versions/add` |
| 大纲列表 | `GET /api/creative/outline-versions/list/{novel_id}` |
| 当前大纲 | `GET /api/creative/outline-versions/current/{novel_id}` |
| 切换大纲 | `POST /api/creative/outline-versions/switch` |
| 对比大纲 | `POST /api/creative/outline-versions/diff` |
| 回滚版本 | `POST /api/creative/outline-versions/rollback` |
| 相似度检测 | `POST /api/creative/outline-versions/similarity` |

### AI 能力管理端点（`/api/ai-caps/*`，规则 B 独立新域）

> Prompt Registry 版本控制 + 评测引擎的控制面（详见 `backend/app/api/prompt_ops.py`）。
> 同时有 **13 个** Agent 工具挂在工具总线（`ai_capability_tools.py`，原 9 + ④ proposal 4，
> READ 7 个静默执行、WRITE 6 个走确认门），AI 在对话里就能完成「建版→评测→发布/回滚」
> 自我维护闭环；④ 提案流（simulate → list → confirm/reject）**只走 Agent 工具总线**，
> 其 HTTP 控制面已于 2026-10-26 删除（前端零引用，见 T-070）：需要它就在对话里让 AI 做，
> 不要再按老文档去调 `/api/ai-caps/proposals*`。

| 功能 | 端点 |
|------|------|
| Prompt 列表（含磁盘同步） | `GET /api/ai-caps/prompts` |
| Prompt 详情+版本概览 | `GET /api/ai-caps/prompts/{id}` |
| 版本历史 | `GET /api/ai-caps/prompts/{id}/versions` |
| 两版 Diff | `GET /api/ai-caps/prompts/{id}/diff?base=&target=` |
| 创建 draft 版本 | `POST /api/ai-caps/prompts/{id}/versions` |
| 发布（可要求过评测门禁） | `POST /api/ai-caps/prompts/{id}/publish` |
| 回滚到历史版本 | `POST /api/ai-caps/prompts/{id}/rollback` |
| 跑评测（回填 eval_score） | `POST /api/ai-caps/prompts/{id}/evaluate` |
| 基线 vs 候选回归对比 | `POST /api/ai-caps/prompts/{id}/compare` |
| 评测用例增查 | `GET/POST /api/ai-caps/eval-cases` |
| 评测运行记录 | `GET /api/ai-caps/eval-runs` |
| Prompt 操作审计 | `GET /api/ai-caps/audit` |


## 架构集成与消融规范（最高红线）

> ⚠️ 所有功能开发必须遵守以下规则，违反即为架构缺陷。

### 规则 A：同质功能必须深度消融

新功能若属于已有业务域（质检/角色/大纲/AI写作等），**禁止**隔离式开发：
- **禁用独立 API 前缀**：合入 `/api/guard/*`、`/api/creative/*`、`/api/novel/*`
- **禁用独立 Store**：合入 `useNovelStore` 或现有 Store
- **禁用独立守卫注册**：统一在 `guard_registry.py` 注册

### 规则 B：异质功能独立封装

不属于已有业务域的新功能，使用独立前缀（如 `/api/experimental/*`），成熟后按规则 A 消融。

### 规则 C：AI 统一网关

所有 LLM 调用必须通过 `app.core.llm_helper.call_llm()`，禁止直连 API。

### 规则 D：AI 超时分离（V1.3）

- 后端 `llm_helper.py` httpx 连接池 `read` 超时 = **300s**（5分钟）
- 前端 `client.ts` 导出两个 axios 实例：
  - `client`（默认 60s）：普通 CRUD API
  - `aiClient`（300s）：AI 推理端点（graphApi / pipelineApi / revisionApi / arcApi / aiApi）
- **禁止**在 AI 端点使用默认 `client`

### 规则 E：图谱格式兼容

后端 `_normalize_for_frontend` 输出 `{nodes, links}` 格式。前端 `CharacterGraph3D.tsx` 必须同时兼容：
- 新格式：`{nodes, links}`
- 旧格式：`{entities, relationships}`
- 使用 `any[]` 类型 + 可选字段处理联合类型冲突

### 提交前验证清单

- [ ] 后端路由无 `/api/proseforge/*` 前缀
- [ ] 前端无独立 `useProseForgeStore`
- [ ] 守卫仅在 `guard_registry.py` 注册
- [ ] LLM 调用通过 `llm_helper`
- [ ] TypeScript 编译无新增错误

## 正式版打包与私有 GitHub 发布

> 当用户要求「打包正式版 / 发布新版本 / 覆盖更新 vX.Y.Z / 推送到私有 GitHub Releases」时，**必读 `docs/发布流程.md`** 并使用仓库内置脚本：
> - 一键打包上传：`scripts/release/release.ps1`（支持 `-Version`、`-Notes` / `-NotesFile`、`-SkipFrontend`、`-SkipBackend`、`-UploadOnly`）
> - 仅上传器：`scripts/release/publish_gh_release.py`（自动生成 SHA-512 `latest.yml`、网络抖动自动重试、复核 Cloudflare Worker 更新代理）
> - 目标仓库：`https://github.com/PEA173/libai`（低曝光公开分发仓库；发版自动经 `scripts/release/sync_source_to_gh.py` 脱敏扫描后同步源码，严禁上传密钥/数据/大体积二进制）
> - 令牌纪律：**严禁将 `GH_TOKEN` 写入任何仓库文件**；优先读取系统环境变量 `$env:GH_TOKEN`，若未配置再向用户索取并仅在进程内存中传入。

## Git 故障处置（本仓库已知问题）

**症状**：`git status` 把全仓文件显示成 `A`（新增），`git log` 报 `your current branch appears to be broken` / `ambiguous argument HEAD`。

**成因**：提交写入过程中宿主机被重启/杀进程 —— 提交对象已落盘，但 `refs/heads/<branch>` 被写成空白。**不是数据丢失。**

**恢复（一条命令）**：

```bash
python backend/scripts/git_ref_repair.py          # 只诊断
python backend/scripts/git_ref_repair.py --fix    # 写入 ref 并 git reset 对齐索引
```

**另外两条纪律**：
- 每次 `git commit` 之后立刻 `git rev-parse --short HEAD` 复核；空输出就是 ref 被截断。
- 不要对这个仓库跑 `git gc --prune=now`：历史里有一批旧对象缺失（10 处 broken link，2026-10-25 已记录），prune 会把缺失永久化。

## 梨白内核（内部代号 dsh）

本仓库底层 AI agent 层为梨白内核（内部代号 dsh，用户可见处一律称「梨白内核」，不出现上游名称），**唯一执行依据是 `docs/改造执行方案.md`**（任务台账、决策 D-01..D-19、问答 Q-01..Q-19）。改 AI 相关代码前先读它，不要另立方案。

| 事实 | 值 |
|---|---|
DSH 源码（固定，勿移动） | `G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3` |
实测用 DSH_HOME | `G:\梨最好食\.dsh-probe\dsh-home` |
助手 profile（按权限档分工） | profile-brain（只读档：13 个梨侧工具 + 8 个内核原生只读工具）/ profile-kernel（5 个只读工具）；full 档工具全开、写操作走工单确认。档位由服务端按入口裁决，不来自请求参数 |
Python 侧桥 | `backend/app/core/dsh_bridge.py`（`run_dsh_task` / `dsh_available`） |
开关 | 梨白内核为唯一 Agent 对话主引擎（`ASSISTANT_ENGINE` 未设即 dsh，`=legacy` 仅作显式回滚）；梨白内核失败默认不回落旧循环，仅 `LZH_LLM_FALLBACK_ON_DSH_ERROR=1` 或请求显式声明时才允许；`AGENT_TIER_ENFORCEMENT`、`CREATIVE_AI_TIER_ENTRY`、`INCUBATE_TOOL_LOOP` 见代码 |
pnpm 说明 | 本机 `corepack enable` 无权写 Program Files，用 `G:\梨最好食\.dsh-probe\shims` 里的 `pnpm` / `pnpm.cmd` 壳 |

> 安装梨白内核插件：`desktop` profile **只能由桌面应用的「插件」页安装**（CLI 会拒），装完点「立即启用」并重启。

## 交付与验收铁律（用户明确要求，最高优先级）

1. **禁止自动打包/发版**：任何改动完成后只做本地自检与汇报，**严禁自动运行 `release.ps1` 或上传 GitHub Releases**；必须等用户明确说出「打包」/「发版」后才执行。
2. **同类问题全仓通搜一次修齐**：修复任何 UI 或逻辑缺陷前，必须先全仓搜索所有同类入口与调用点（例如 Ollama 启动入口同时存在 `ModelConfig` 与 `OllamaStatusPopover`），禁止只修一处漏另一处。
3. **真实环境 + 异常态双验收**：
   - 前端弹层/交互/布局改动必须使用**真实 Electron 45 内核 + `prefers-reduced-motion: reduce`** 验收坐标与可见性，不能仅用默认 Edge/Chromium 代替；
   - 后端与接口改动必须同时验证成功态与失败态（如 503 预热、401/403 鉴权失败、空态、超时）。
4. **交付前先过 MuseLink 独立复核**：重要改动或新功能在向用户汇报验收前，先通过 Muse 对接本机代码做一次独立复核，将 P0/P1 拦截在用户动手测试之前。

## 开发流程

1. 修改前先读 `.trae/rules/project_memory.md` 历史记录
2. 遵守代码标准（`.trae/rules/code_standards.md`）
3. 修改后运行 `python verify_system.py` 和 `python verify_logic.py`
4. 在 `project_memory.md` 追加修改记录（防回退规则 + 验证方法）

---

## 桌宠 / AI 伙伴系统（已整体移除）

**移除日期**: 2026-10-02

原「AI Companion 冻结基线（FROZEN）」一节连同它约束的四角色（Robot/Cat/Dragon/Planet）
已随桌宠功能一并删除，**不要再按 93–99px / CSS scale 基线去调角色尺寸——那些角色已经不存在**。

一并移除的东西（回归时若发现有人重新引入，按本表核对；合计 646 个文件 / 13,841 行）：

- 前端：`src/components/AICompanion/`（67 文件 / 7,290 行）、`src/components/vpet/`、
  `src/api/vpet.ts`、`src/stores/useVPetStore.ts`、`src/stores/useDiscoveryStore.ts`（两个孤儿 store）、
  `api/discovery.ts` 里的桌宠下载源、设置页「AI 伙伴」标签 + 快捷入口里指向它的死按钮
- 后端：`app/vpet/`（41 文件 / 3,064 行）、`/api/vpet/*` 25 条路由、启动时的 MOD 磁盘扫描
- 设置项：`useSettingsStore` 的 9 个 `companion*/vpet*/petV4*` 字段（老用户 localStorage 里的
  同名键会在 merge 时被清掉）；`SETTINGS_TAB_KEYS` 里的 `'companion'`
- 资产：`public/vpet-default`(26MB)、`AICompanion/assets`(41MB)、`public/companions`(4MB)、
  `public/pets/`、`fixtures/vpet`
- 测试：11 个 vitest 文件、**14 个 e2e spec**（`vpet-cold-start`、`debug-touch`、
  `verify-{fixes,gallery,native,say,stability,workshop,stage2*,stage3-t*}`）、
  `backend/tests/vpet/`(26 文件) + 2 个 `test_vpet_*.py` + `debug_vpet.py`

文档与本地数据也已一并清除（2026-10-02 第二轮）：`docs/audit/ai-companion-v4/` 8 份审计报告、
`docs/v3-size-normalization-report.md`（四角色尺寸归一化报告）、
本地 `backend/data/vpet/`（7 个创意工坊 MOD，50MB）与 `data/vpet/`（128 个状态 JSON，1MB）。
MOD 工坊 ID：3021011952 / 3021039118 / 3021088484 / 3021378674 / 3021479884 / 3021749175 / 3021973229
（需要时可从 VPet 创意工坊重新下载）。
