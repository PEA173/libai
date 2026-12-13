# P1 验收证据：v1.0.66 原创灵感单卡合并 — 真模型端到端与 Electron 45 真机观感

日期：2026-12-14　环境：后端 `127.0.0.1:8000`（`warmup.ready=true`）、前端 `127.0.0.1:5200`、Electron `45.2.1`（`prefers-reduced-motion: reduce` = `true`，窗口 `1366×860` / 视口 `1354×754`）、默认活动模型 `google / Gemini 3.8 Flash`（未修改 `model_config.json`）。

---

## 1. 验收目标与结论

| 项目 | 结论 | 核心发现 |
|---|---|---|
| **P1-1 真模型端到端**（抓榜 → 输入 → AI 围绕这段扩展 → 落库） | **未闭环（发现 2 个 P0 阻断缺陷）** | 前端拼装与不重复抓榜正常，但：① 用户当前默认模型 `google / Gemini 3.8 Flash` 因 `llm_helper.py` 下发 `chat_template_kwargs` 被 Google API **HTTP 400 拒收**；② 真实工作台标签页内 `useParams().projectId` 为 `undefined`，点击「记下这个想法」报错 `undefined 不在当前数据源中，素材未保存`，无法落库。进程内备用模型探针成功产出 3 张原创方案卡（无照抄）。 |
| **P1-2 Electron 45 首屏与折叠观感** | **主结构通过，存在 2 项观感/文案问题** | 单输入框、数量常显、素材库默认折叠、单卡收敛与底部完成按钮均符合设计；但 ① `1366×860` 视口下因顶部「分类与标签」卡片偏高，灵感输入框顶边落在 `y=738.35px`（压在首屏最底边）；② 页面出现 `当前定位：male` 未中文化，且失败 Alert 裸露了原始 HTTP 400 JSON 错误体。 |

---

## 2. 基线校验（验收前实测，0 代码改动）

```text
1) ui-frontend: npx.cmd tsc --noEmit                         → 0 errors (PASS)
2) ui-frontend: vitest IdeationMerged / Benchmark / QuickAdd → 3 files, 12 passed, 0 failed (4+5+3)
3) verify_style.py                                           → 通过 11 · 警告 0 · 失败 0
4) verify_logic.py                                           → 通过 6 · 警告 2 · 失败 0
5) start-all.ps1 + 健康检查                                   → 8000 LISTENING (/api/health 200, warmup.ready=true), 5200 LISTENING (200), 6379 CLOSED (Redis 未独立安装，自动降级 SQLite)
```

---

## 3. P1-1 真机 / 真模型实测证据

### 3.1 前端抓榜与请求拼装（Electron 45 真实点击）
- 抓榜结果：`男频 · 4 个榜单 · 20 本 · 榜单时间 12-14 02:22`（番茄在读 / 七猫热度 / 起点月票 / 飞卢月票 Top5 齐全）。
- 输入框填字前主按钮文案：`AI 自由发散`；填入灵感句后切换为：`AI 围绕这段扩展`。
- 防重复抓榜：`rankingCallsBeforeGenerate = 0`，`rankingCallsAfterGenerate = 0`（`noDuplicateRankingGrab = true`）。
- 发出请求：`POST /api/incubate/pool-source/stream`（`streamStatus = 200`），请求体 `custom_prompt` 同时包含用户输入（`customPromptContainsUserIdea = true`）与 20 本爆款对标清单（`customPromptContainsBenchmark = true`）。

### 3.2 P0 阻断缺陷 #1：`google` 提供商被注入 `chat_template_kwargs` 导致 HTTP 400
- 实测界面 Alert 原文（见 `p1_03_after_ai_expand.png`）：
  ```text
  AI 构思生成失败
  生成失败：API错误 (HTTP 400): [{
    "error": {
      "code": 400,
      "message": "Invalid JSON payload received. Unknown name \"chat_template_kwargs\": Cannot find field.",
      "status": "INVALID_ARGUMENT", ...
  ```
- 代码根因：`backend/app/core/llm_helper.py` 第 3793 行与第 4297 行仅写 `_supports_template_kwargs = provider not in (STRATA_PROVIDER, "custom")`，漏排除了 `"google"`（与 `effort_declaration.py` 第 153 行注释矛盾）。
- 附带问题：原始 HTTP 400 JSON 错误体直接暴露给前端用户（违反 AGENTS.md 界面文案纪律）。

### 3.3 P0 阻断缺陷 #2：`projectId` 为 `undefined` 导致「记下这个想法」无法落库
- 实测界面 Toast 原文（见 `p1_04_material_library_expanded.png` 顶部）：
  `undefined 不在当前数据源中（页面可能还未加载完），素材未保存`
- 数据库复核：`GET /api/incubate/sync/projects` 返回 `found=true, sourceCardCount=0`。
- 代码根因：`ui-frontend/src/views/incubation/InspirationIdeationWorkbench.tsx` 第 1645 行仅使用 `const { projectId } = useParams<{ projectId: string }>()`，未用 `project.project_id` 兜底；在真实工作台标签壳中 `useParams().projectId` 为 `undefined`，导致所有 `appendSourceCards(projectId!, ...)` 均失败。

### 3.4 进程内备用模型探针（不改 `model_config.json`）
- 探针使用上述完全相同的 `custom_prompt`（用户输入 + 20 本真实榜单）与 `count=3` 调用 `pool_source`，进程内切换候选（`ly` 401 后自动回退至可用云端模型），返回 `code=0, cards_count=3`（详件 `p1_1_inprocess_model_output.json`）：
  1. `world_variable`：《临期超市空间锚点》
  2. `gold_finger`：《菜市场SSS炼金术》
  3. `character`：《流浪厨师的道德囤货》
- 质量判读：3 张卡紧扣用户灵感、结构完整且含机制代价/选择压力，**无照抄榜单书名与桥段**；但 `evidence` 为空数组，未显性标出化用了榜单哪些卖点。

---

## 4. P1-2 Electron 45 首屏与折叠观感证据

- 运行环境：`electronVersion = "45.2.1"`，`matchMedia('(prefers-reduced-motion: reduce)').matches = true`，视口 `1354×754`。
- DOM 坐标与断言（详件 `raw_report.json`）：
  - `textareaCountOnPage = 1`（整页仅 1 个输入框）
  - `[data-testid="inspiration-note"]`：`x=350.4, y=738.35, w=896, h=55.4`（顶边紧贴 `754px` 视口底部）
  - `抓今日爆款榜对标`：`x=629, y=801.75`；`选对标书`：`x=786.6, y=801.75`
  - `[data-testid="benchmark-result"]`：`x=337.6, y=918.95, h=36`
  - `[data-testid="ideation-generate"]`：`x=501.6, y=1134.15`，初始文案 `AI 自由发散`，填字后 `AI 围绕这段扩展`
  - `[data-testid="ideation-complete"]`：`x=1111.45, y=1374.55`，与生成按钮同处一张 `<Card>`（`genInsideSameCard=true, completeInsideSameCard=true`）
  - `素材库` 折叠条：`x=337.6, y=1412.55`，默认折叠（`materialCollapseExpanded=0`），点击后展开（`collapseExpandedAfterClick=true`）
- 截图清单（均位于本目录）：
  - `p1_01_initial_first_screen.png`：首屏（`1354×754`），可见顶部「分类与标签」卡片占主要高度，灵感卡顶边压在视口最底部
  - `p1_02_after_grab_and_input.png`：抓榜与填字后状态，数量选择器「6 个」、主按钮「AI 围绕这段扩展」、「已引用今日爆款 20 本」、底部「完成本步并继续 →」清晰可见，副标题露出英文 `当前定位：male`
  - `p1_03_after_ai_expand.png`：Google 模型 HTTP 400 失败态收在单卡内，但裸露了原始 JSON 错误体
  - `p1_04_material_library_expanded.png`：素材库折叠条展开正常，顶部残留 `undefined 不在当前数据源中` 错误 Toast

---

## 5. 清理

- 临时孵化项目 `p1-accept-1797186386034` 已在脚本 `finally` 中调用 `DELETE /api/incubate/sync/projects/p1-accept-1797186386034` 删除（HTTP 200），二次 `GET /api/incubate/sync/projects` 核对 `verifiedGone = true`（已清理）。
- 未修改任何业务代码与全局 `model_config.json`。


---

## 6. 修复与复验记录（批次 AH，2026-12-14 02:48）

### 6.1 改动清单
| 文件 | 改动 |
|---|---|
| `backend/app/core/llm_helper.py` | 非流式（L3793）与流式（L4297）两处 `_supports_template_kwargs` 排除 `google` / `gemini` / `anthropic` / `openai` 及 `googleapis.com` URL，不再下发 `chat_template_kwargs` |
| `backend/app/api/incubate.py` | `pool_source_stream` 向 `_stream_with_key_rotation` 透传 `provider=_prov`，并在首字前流式失败时走统一网关 `_call_llm_active` 触发用户已配置的 `fallbackChain` |
| `ui-frontend/src/views/incubation/InspirationIdeationWorkbench.tsx` | ① `projectId` 改为 `routeProjectId || project?.project_id`；② `当前定位：male/female` 映射为「男频/女频」；③ `genError` 过滤原始 HTTP JSON/堆栈与硬编码厂商名，改为中性人话 |
| `ui-frontend/src/views/incubation/AIIdeationSourceProcessor.tsx`、`BookAnalysisSourceProcessor.tsx`、`InspirationSourceProcessor.tsx` | 同类入口通搜补齐 `routeProjectId || project?.project_id` 兜底 |

### 6.2 修复后校验与 Electron 45 复验结果
- **静态与单测**：`py_compile` PASS；`npx tsc --noEmit` 0 错；`vitest`（IdeationMerged 4 + InspirationBenchmark 5 + InspirationQuickAdd 3）12/12 PASS；`verify_style.py` 11/0/0 PASS；`verify_logic.py` 6/6 静态项 PASS（仅既有的无鉴权端点探针 `/api/incubate/sync/projects` 401）。
- **P0-1 复验**：向 `google / gemini-3.8-flash` 发送流式请求后，不再报 `Unknown name "chat_template_kwargs"`（改为清晰返回本机 Google Key 失效 `Please pass a valid API key`）；随后 `pool_source_stream` 自动触发 `fallbackChain` 走通真实云端回退模型（`count=3` 探针已产出 3 张原创卡；`count=6` 在 30B 回退模型上偶发 JSON 截断，界面按中性文案提示「AI 未返回卡片，请稍后再试」，零原始 JSON 泄漏，见 `p1_after_fix_03_ai_expand.png`）。
- **P0-2 复验**：Electron `45.2.1` 中点击「记下这个想法」不再报 `undefined 不在当前数据源中`，`GET /api/incubate/sync/projects` 实测 `sourceCardCount = 1`（`末世降临前三天，主角发现自己能把菜市场捡来的特价`），界面 `当前定位：男频 · 都市...` 中文化生效（见 `raw_report_after_fix.json`、`p1_after_fix_04_material_library.png`）。
- **清理**：复验临时项目 `p1-accept-1797187570410` 已删除并复核 `verifiedGone = true`（已清理）。
