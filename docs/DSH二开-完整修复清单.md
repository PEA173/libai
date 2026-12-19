# 梨白内核 + 梨最好食 完整修复清单

> 术语：梨白内核（内部代号 dsh）。本文件名为历史文件名保留不改；正文历史批次记录原文不批量改写，现行说明与标题一律称「梨白内核」。

> 基线：2026-11-08 全软件静态审计 + 实机只读核对 + 定向测试。
>
> 通用做事规范（任何 AI 工具都遵守）见 `docs/AI协作SOP.md`。
>
> **接手执行请先读下方「交接须知（下一位执行者先读这一节）」**：那里有当前真实状态、启动/验证命令、硬约束、实测反直觉事实、探针模板、文件地图与下一步顺序。
>
> **执行状态（第 6 批 · P0-7 提醒闭环 + P1-4 会话级模型，2026-11-09）**
> - P0-7 真正闭环：headless 内核**没有** schedule_*（原清单前提有误）⇒ 新增 `backend/app/core/schedule_tools.py` 注册 `lzh_schedule_list/create/update/delete`（原子落盘、网关路径落全局桶），`DshStateTracker` 拆壳投影，`/api/ai/chat/stream` 每轮开跑前 `claim_due()` 到点投递并下发 `schedule` 事件；前端控制动作改发 `lzh_schedule_*`。真模型实跑 create(id `sch_86a4e3a0bf46`)/list、todo/goal 四工具投影一致，到期领取 `delivered` 后已删除测试条目。测试 10+7+14 项通过；证据 `docs/evidence/P0-7/result.md`。
> - P1-4 会话级模型：`_pick_model` 支持 provider 精确消歧、`run_assistant_stream` 真正按请求 model 选候选（此前 DSH 路径的模型选择一直失效）、请求模型 ≠ 常驻默认模型时改走每轮 spawn；前端 `ChatSession.model/modelProvider` + 按会话解析/写回。后端 3 项、前端 3 项、tsc 0；产品 HTTP 端到端实测 `attempts[0]=custom/x-deepseek-v4.1-flash`；证据 `docs/evidence/P1-4/result.md`。
> - 环境缺陷（另案）：午夜 00:00 榜单同步 + 字体全量对账在事件循环里跑，健康接口连续数分钟超时（本次验证用临时「无调度器」入口规避，产品代码未改）。
>
> **执行状态（第 3 批 · P0-8 已完成主链 + enforce）**
> - 后端：新增 `app/services/answer_quality/enforcement.py`（提交裁决纯函数：BLOCKER / 事实与来源类 MAJOR / 零工具却给链接 / 点名的文件不存在 ⇒ 阻断；通用 evidence/completeness MAJOR 只标注不阻断，避免把「提到小说」的正常对话全拦死）。
> - 后端：`ai.py` 新增 `_assess_answer_quality_enforced`；DSH `done` 分支改为强制裁决。严重失败先自动修复一次（LLM 走 `llm_helper`），修复版复检通过才下发 `commit_repaired`；修复失败 ⇒ `commit_action=block`、`allow_commit=false`，原文不写记忆、done 里 `unverified_claims` 归零。
> - 后端：ProseForge 守卫按内容类型选择（创作请求 `pf_draft`，其余 `facts_only`），结果并入 `quality_gate.guards`；守卫失败只附声明，不阻断。
> - 前端：`finalizeMessage` 接入 `applyQualityGateToCommit` —— `allow_commit=false` 用中性占位替换正文（协议清洗后的正文同样不提交）；`commit_repaired` 整段替换为修复版并附「已自动修复」声明；`commit_with_disclaimer` 原文 + 声明。
> - 测试：`backend/tests/test_p08_quality_gate_enforce.py` 16 项通过（含真实 SSE 收尾链路的 block / allow 两例）；`test_answer_quality_observe.py` 5 项、`test_dsh_stream_events.py` 21 项回归通过；`qualityGateCommit.test.ts` 11 项通过；`npx tsc --noEmit` 0 错误。
> - 证据：`docs/evidence/P0-8/result.md`（含测试输出与未做项）。
> - 未完成：真模型编造章节链接的浏览器截图（真模型拒绝编造，阻断路径由确定性 SSE 用例覆盖）；非流式 `/api/ai/chat` 仍为 observe（P0-8 范围只覆盖 DSH 流式 done）。真模型流式 smoke 已用备用配置模型跑通 `quality_gate`（非严重 FAIL 不阻断）。
>
> **执行状态（第 3 批 · P0-9 / P0-10）**
> - P0-9：只读档人设按真实工具面改写并已 materialize；写工具真实门禁拒绝（42 项测试通过）；真模型三问已用备用配置模型完成（21 个本职工具 / grep 真读到文件 / 写操作中性拒绝）。同批修复：用户级全局 `rea-mcp`（~200 个逆向工具）不再进只读档（CLI `--patch` 覆盖层 + 三条 spawn 路径）。证据 `docs/evidence/P0-9/result.md`。
> - P0-10：产品级会话分支完成（`POST /api/ai/chat/fork` + `parent_id`/`fork_turn` + 前端「从这里分叉」+ 列表「分支」标记）；后端 20 项、前端 2 项通过；实机 HTTP 验证从第 2 条分叉且父会话不动；证据 `docs/evidence/P0-10/result.md`。浏览器点击截图未做。
>
> **执行状态（第 4 批 · P1-3 已完成主链）**
> - 工具结果呈现层：后端 `tool_result_view.py` 输出结构化 view（退出码/信号/截断/落点/错误类别）；前端原生工具中文名 + 截断胶囊 + 展开区耗时/路径/产出；后端 10 项、前端 3 项通过；tsc 0。证据 `docs/evidence/P1-3/result.md`。真模型浏览器截图未做。
>
> **执行状态（第 5 批 · P1-1 已完成主链）**
> - 前端：`AgentRuntimePanels`（子代理 / 工作流 / 作业）；2026-11-08 补控制动作：运行中子代理「中断」「发消息」、未终结作业「终止」，都交回对话由内核 `interrupt_agent` / `send_message` / `job_kill` 执行；无事件不渲染，无 `onControl` 不显示按钮。前端 3 项用例通过、tsc 0。证据 `docs/evidence/P1-1/result.md`。子代理中断/发消息、工作流/作业实机未做：2026-11-09 真模型控制探针 240s 超时且无 tool_call，判断是子代理路由继承到当前失效的选中模型（agnes）在 preflight 卡住；按约束未改用户全局模型设置，属环境阻塞而非接线失败。
>
> **执行状态（第 1 批）**
> - P0-4 上下文去重：已完成（`_dsh_turn_prompt`；4 项单测通过）
> - P0-5 前端真流式：已完成（删除二次假打字；17 项 vitest 通过；tsc 0 错误）
> - P0-6 真中断/真插话：已完成（DSH 内核 P-16 cancel/steer + Python/前端接线；14 项单测通过；真内核协议探针 `plan_mode/error` 已通过）
> - P0-3 Ask/Plan：已完成协议与 UI 主链（P-15 answerer + `op:answer`/`op:plan` + `/chat/answer`、`/chat/plan` + 实时 QuestionCard；`/plan` 走 DSH Plan Mode）。**新会话第一次就用 `/plan` 时，若还没有 product session id，会提示“计划模式没有切换成功”；先发一条普通消息后可用。**
> - P-15/P-16 台账：已生成 `dsh/patches/P-15-headless-interactive-source.patch` / `P-16-headless-cancel-steer.patch`，并由 `_gen_p15p16.py` 从 P-13 基线 replay 校验（byte-for-byte）。
>
> **执行状态（第 2 批 · P0-1 已完成主链）**
> - P0-1 工具网关：`POST /api/agent/tools/catalog` + `POST /api/agent/tools/execute`；插件新增 `lzh_tools_search` / `lzh_tools_call`（工具面 11 → 13）；`tool-face.json` 新增 `gateway_tools` 段。
> - 门禁看**内层工具名 + 真实参数**；写/删/系统级走 T-332 工单并当场等待（45s，批准即同轮继续）；放行/拒绝/执行失败都落审计。
> - 实机：catalog 返回 176 个注册表工具；`novels.list` 真执行成功；插件探针 13 tools、未知工具/递归拒绝均符合预期。
> - 同名遮蔽：网关目录与执行入口**排除**内核已有的原生名（`todo_write` / `ask_user_question` / `bash` / `read` … 以及旧总线 `todo_read`），避免模型调到旧总线那份、导致 P0-7 面板永远不更新。
> - 同批修复的安装缺口：`materialize_tier_profile` 只写 `file:` 依赖、不建 `node_modules`，用户级 `DSH_HOME` 下内核会打 `cannot resolve profile bundle "@lzh/lzh-plugin"`、工具面整块归零。现在落盘会幂等建立 junction；已在 `C:\Users\91537\.dsh` 的三份受管 profile 修复，实测 `tool face = 13 tools`。
> - 未完成（不影响主链）：① 前端工具卡中文名映射 —— **已完成**（13 个 `lzh_*` 全部有中文标签，`p01.toolLabels.test.ts` 2 项通过）；② 真模型连跑 10 个代表工具 —— **已完成**（2026-11-08：一次性测试作品上真模型经 `lzh_tools_call` 真实调用 5 读 + 5 写，数据库复核写入落库，作品已级联删除；证据 `docs/evidence/P0-1/result.md`）；③ 可选 P-17 省一次 READ 往返。
- 同批实机修复：用户级全局 `rea-mcp`（~207 个逆向工具）让 auto/full 档请求头工具 schema 达 908KB ≈ 227k tokens，256k 模型直接 `CONTEXT_WINDOW_EXCEEDED`（答两个字就整轮 error）。覆盖层改名 `assistant-overlay.yml`，三档助手 profile 统一 `--patch` 关掉 `rea-mcp`；产品自配 MCP 走受管段不受影响；`LZH_DSH_GLOBAL_MCP=1` 可显式放行。修复后同提示 inputTokens 17,245、turn_end completed。
>
> **执行状态（第 2 批 · P0-2 已完成主链）**
> - 精选清单 `skills/.dsh_catalog.json`（39 个面向作者的技能；内部提示词模板不在其中）。
> - `skills/.dsh_catalog` 由 `dsh_skill_catalog.sync_from_settings()` 幂等生成：合法名（adapt / deconstruct）走 junction；下划线名生成单文件（`name:` 改连字符、正文逐字节保留、带 `lzh_source:` 标记）。
> - 三份 `profile-brain*` 都声明了 `skill-filesystem.customSkillDirs: [skills/.dsh_catalog]`；profile 落盘与技能页启停都会同步。
> - 实测：直接跑 DSH 的 `FileSystemSkillProvider`，看到 **39** 个技能（含 `review-de-ai` 等连字符名），`stderr` 无一条 ignored。
> - 同批发现并修复：DSH 只接受 `^[a-z0-9]+(?:-[a-z0-9]+)*$` 的技能名；产品大量下划线名会被静默忽略（原来 39 个里 37 个不可见）。
> - 未完成：前端技能页点选后的“下一轮真实变化”只做了代码接线与单测，尚未实机点选截图。
>
> **执行状态（第 2 批 · P0-7 主链 + 2026-11-08 提醒闭环）**
> - 后端：`DshStateTracker` 从 `tool_call` / `tool_result` 投影 `todo` / `goal` / `schedule` 事件；常驻内核与每轮 spawn 两条流式路径都接上，`api/ai.py` 原样转发。
> - **内核没有 schedule_\***：`tool-schedule` 依赖 host 服务 `@deepseek-ai/dsh-schedule`（需要 sessionController 等 base bundle 不含的服务），只 insert 条目不注册工具；实测 71 个原生工具一个 schedule_* 都没有。
> - **产品侧补位**：新增 `backend/app/core/schedule_tools.py` 注册 `lzh_schedule_list/create/update/delete`（`DATA_DIR/schedule_tasks.json` 原子落盘），经 P0-1 网关 `lzh_tools_call` 给模型；写工具走 T-332 工单，list 为 READ。**常驻内核在多会话间共享进程、插件不带会话 id ⇒ 网关路径的提醒落全局桶（所有会话可见）；显式传 `session_id` 的调用方仍按会话隔离。**
> - **网关会话注入**：`/api/agent/tools/execute` 只对显式声明 `session_id` 形参的工具补请求里的会话 id（`AgentToolRegistry.accepts_argument`），会话参数不暴露在 schema 里。
> - **投影拆壳**：`DshStateTracker` 识别 `lzh_tools_call` 内层 `lzh_schedule_*`，结果从 `data.result` 解包，投影成与内核 schedule_* 同形的 `schedule` 事件。
> - **到点投递**：下一轮 `/api/ai/chat/stream` 开跑前 `claim_due()` 领取到期提醒（一次性→delivered；重复→推进下一次），作为本轮系统指令交给模型，同时下发 `schedule` 事件刷新抽屉。没有后台定时器假装实时推送。
> - 前端：`AgentTaskStrip` + `AgentScheduleDrawer`；控制动作改为明确的 `lzh_schedule_*` 请求（不再调用不存在的内核 `schedule_*`）。
> - 测试：`test_p07_schedule_tools.py` 10 项（含真实 SSE 投递）、`test_p07_state_tracker.py` 7 项、`test_p01_tool_gateway.py` 14 项、`AgentTaskPanels.test.tsx` 3 项通过；tsc 0 错误。
> - 真模型实机（备用探针模型）：`lzh_tools_search` → `lzh_schedule_create`（id `sch_86a4e3a0bf46`）→ `lzh_schedule_list`（count=1）全部成功；`todo_write` / `create_goal` / `get_goal` / `update_goal` 的 `todo` / `goal` 投影逐项一致；到期领取 `delivered` 后已删除测试条目。
> - 未完成：浏览器 UI 截图（任务条 / 目标状态 / 提醒抽屉）。
> 目标：**DSH 本体能力可用 + 梨最好食创作能力全部接入 DSH + 三个 AI 入口真实闭环**。
> 本清单不是愿望清单：每一项都带“问题 / 修复 / 闭环判据 / 证据 / 依赖”，未通过闭环判据的一律按“未完成”计。

---

## 交接须知（下一位执行者先读这一节）

> 本节写给接手的人/AI（zcode）。读完这一节再动代码；下面的 P0/P1/P2 明细是历史台账，口径以本节为准。

### A. 当前真实状态（一句话版）

P0-1 ~ P0-10 主链全部完成；P1-1 / P1-2 / P1-3 / P1-4 / P1-5 / **P1-6** 主链完成；P1-7 / P1-8 / P1-9、P2、P3 **未开始**。
“主链完成”= 后端端点/事件/权限链 + 前端入口 + 单测/集成测试都有；**不等于**全部有浏览器截图或真模型实机证据，缺证据的项在各小节“未完成”里逐条列了。

未闭环清单（按优先级）：

| 项 | 缺什么 | 阻塞原因 |
|---|---|---|
| P1-1 子代理中断/发消息/job_kill | 真模型实机执行 | 子代理路由继承了当前失效的选中模型（agnes），240s 超时、零 tool_call；换可用模型后可复跑探针 |
| P0-6 / P0-10 / P1-3 | 浏览器 UI 截图 | 需要真实会话数据；fork 需先有含消息的会话 |
| P0-7 | 浏览器 UI 截图（任务条/目标/提醒抽屉） | 接口与 SSE 已实测，UI 截图未采 |
| P1-2 | 技能页点选后“下一轮真实变化”实机点选 | 只做了接线与单测 |
| P1-4 | 两会话不同模型的 UI 截图；历史对话页 provider 列 | 主对话路径已闭环 |
| P1-5 | 真实两窗口并发流式 | 协议层已由 `test_t456_session_permission.py` 钉住 |
| P1-6 浏览器自动化 | ✅ 全部闭环 | 四条动作 + 门禁/审计 + 界面中文名 + 真内核七步链路 + **真模型三连**（`nvidia/nemotron-3.5-lightning-30b-a3b` status=ok；`ollama/qwen2.5:7b` 三个工具也全成功但 300s 超时收尾）。证据 `docs/evidence/P1-6/result.md` |
| P1-7/8/9 | 整体未开始 | 见各小节 |

### B. 启动与验证（本机 PowerShell）

```powershell
# 后端（开发热更；改 backend 代码后必须等它 reload 完成）
cd backend
.\venv_win\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app --reload-dir config --loop asyncio.windows_events:ProactorEventLoop

# 前端 dev
cd ui-frontend; npm run dev          # http://127.0.0.1:5200

# 前端产物（产品/桌面/远端静态入口读的就是 dist，改前端后必须重建）
cd ui-frontend; npx tsc --noEmit; npm run build   # build 约 5~8 分钟
```

**预热坑**：后端启动后有一段时间 `/api/*` 返回 `{"detail":"warming_up"}`，这**不是**路由丢了。轮询 `/api/health` 到 200 之后再调业务端点，否则会误判成 404/502。

**验证命令（定向，不要跑全量）**：

```bash
cd backend
python -m pytest tests/test_p07_schedule_tools.py tests/test_p07_state_tracker.py -q
python -m pytest tests/test_p01_tool_gateway.py tests/test_agent_tier_registry_alignment.py -q
python -m pytest tests/test_p14_session_model.py tests/test_dsh_access_mode_tiers.py -q
python -m pytest tests/test_p08_quality_gate_enforce.py tests/test_dsh_stream_events.py -q
cd ../ui-frontend
npx vitest run src/components/ai/__tests__/AgentTaskPanels.test.tsx src/components/ai/__tests__/p01.toolLabels.test.ts src/components/ai/__tests__/sessionModel.test.ts
npx tsc --noEmit
```

> 全量 `pytest tests/` 约 40 分钟且有历史失败；`test_t434` 有两项断言与 T-456 的“会话级权限”新口径冲突（既有问题，不是你改坏的）。

### C. 不可违反的约束（违反一次就算返工）

1. **不改用户的全局模型设置**（`backend/config/model_config.json` 里 `activeModelId` / `models`）。要验证别的模型，只在**测试进程内** monkeypatch `dsh_bridge.fallback_candidates`。
2. **不硬编码**返回值/测试期望；不假成功；不静默降级。
3. **测试数据必须删干净**：一次性作品用 `POST /api/novel/create?mode=minimal` 建、`DELETE /api/novel/{id}` 删；提醒用 `lzh_schedule_delete` 删；探针结束后核查落盘文件（`backend/data/schedule_tasks.json` 等）不留测试条目。
4. 数据库多表写操作要**原子事务**；JSONB/结构化数据用 **Pydantic 强校验**，不直接写原始 dict。
5. 前端：Hooks 只在顶层；API 响应先做 `Array.isArray` / `typeof` 防御；antd 用 `<App>` 上下文、`size` / `title` / `description` 新 API。
6. z-index 一律取 `ui-frontend/src/design-system/tokens/layers.ts` 的 `DS_Z.*`，禁止数字字面量（`python verify_style.py` 会拦新增）。
7. 空 catch 禁止（`python verify_logic.py` 棘轮）；生产代码禁止 `console.log`。
8. **界面文案纪律**：用不了的功能整块不渲染；界面不出现内部任务号/框架名/开关名；失败一律中性人话。
9. 改 AI 相关代码前先读 `docs/改造执行方案.md`（唯一执行依据），不要另立方案。

### D. 必须知道的“反直觉事实”（都已被实测打脸过）

| 事实 | 后果 |
|---|---|
| **headless 内核没有 `schedule_*`** | `tool-schedule` 依赖 host 服务（`@deepseek-ai/dsh-schedule` 需要 sessionController 等 base bundle 不含的服务），只 insert 条目不注册工具；实测 71 个原生工具一个都没有。提醒能力由产品侧 `backend/app/core/schedule_tools.py` 的 `lzh_schedule_*` 补位。**不要再试图“启用内核 schedule 工具”。** |
| 网关会**遮蔽**内核同名工具 | `api/agent.py` 的 `GATEWAY_SHADOWED_TOOLS` 排除 `KERNEL_TOOL_METADATA` 里的名字与 `todo_read`。产品侧工具必须带 `lzh_` 前缀（如 `lzh_schedule_create`），否则模型会调到内核那份、P0-7 面板永远不更新。 |
| 网关注入会话上下文有前提 | `/api/agent/tools/execute` 只给**显式声明 `session_id` 形参**的工具补会话 id（`AgentToolRegistry.accepts_argument`）；想按会话隔离的工具必须声明这个形参，且不要写进 schema（会话由服务端给，模型不能跳会话）。 |
| 常驻内核在启动时**钉死一条模型路由** | 请求模型 ≠ 常驻默认模型/供应商时，`run_assistant_stream` 跳过常驻快路、改每轮 spawn（否则就是拿旧进程假装新模型）。非默认模型每轮付冷启动。 |
| `_pick_model` 支持 (provider, modelId) 精确匹配 | 配置里 `google/gemini-3.8-flash` 与 `custom/gemini-3.8-flash` 同 modelId；只按 modelId 会串台。点名了 provider 却查无此条 → 返回 `None`（不拿别家顶替）。 |
| 注册表 bootstrap 有两处名单 | 新增工具注册函数要同时加进 `main.py` startup **和** `agent_tier.REGISTRATION_HOOKS`，否则档位对齐测试（`test_agent_tier_registry_alignment.py`）会红或门禁看不到工具。 |
| 当前选中模型 `agnes/agnes-2.5-flash` 实测失效 | 启动即 `nonzero_exit`。真模型探针统一用 `custom/x-deepseek-v4.1-flash`（`https://ly.77625.xyz/v1`）。**只在探针进程内指定，不改全局配置。** |
| 用户级全局 `rea-mcp` 会撑爆上下文 | ~207 个工具、请求头 908KB≈227k tokens，256k 模型直接 `CONTEXT_WINDOW_EXCEEDED`。三档助手 profile 已用 `--patch dsh/lzh-plugin/profile-brain/assistant-overlay.yml` 关掉；`LZH_DSH_GLOBAL_MCP=1` 可显式放行。不要删这个覆盖层。 |
| ~~午夜 00:00 榜单同步会卡死事件循环~~（✅ 已修，T-478，2026-11-10） | 根因是 `reconcile_fresh_font_mapping` 内三处同步重活（purge / ranking_books 存量修复 / chapters 全量扫描）直接在循环线程跑，已在服务层挪进 `asyncio.to_thread`；`check_health` 同批处理。实机冒烟：对账 5m16s 全程 health p95=31ms（证据 `docs/evidence/T-478/result.md`）。**残余**：单字形 C 级渲染调用持 GIL 仍可致 2~3s 瞬断（分钟级卡死已消除；迁进程池另案）。“无调度器入口”仍保留用于隔离验证。 |
| 系统代理会让本机 HTTP 探针 502 | 用 `httpx.Client(trust_env=False)`。 |
| **`wait_for='network_idle'` 对 SPA 切页会过早判「静默」**（P1-6 实测） | 点「作品孵化」后 436ms 就满足 `network_idle`，但 React 还没重渲染，`after.dom_changed=false`（前后 text_length 都是 13982）。换 `wait_for='text_present', wait_expected='共 2 个项目'` 才拿到真实结论。**判断「点了有没有生效」用 element_visible / text_present，别只信 network_idle。** |
| 浏览器 ref 跨标签页不通用（P1-6 实测） | ref 来自 `_BROWSER_SNAPSHOT_CACHE[session_id]`，拿 A 页的 ref 点 B 页必 `ref_not_found`。提示语已拆成「页面上找不到这个元素了，先重新看一眼页面」——别让模型误以为是标签页没了。 |
| `mutation_gate_mode=auto` 下 WRITE 工具**免确认**（P1-6 实测） | `agent_runtime.authorize` 的 `auto_mode_workspace_write` 分支：本机用户档是 acceptEdits 语义。所以「动作面要走确认门」的实测表现取决于当前权限档，不能拿一次成功就断言确认门生效；要验确认门得看 `只读档硬拒` 与 `CONFIRM_TRUST_DIALOG` 两条分支的单测/换档实测。 |
| **内置浏览器实例会退化**（P1-6 实测） | 同一实例被反复开关标签 + 截图超时后，页面渲染成空白（`text_length=0`、`child_count=2`），但代码没坏：独立干净 Chromium 打开同一 URL 正常渲染 851 字、0 个 pageerror；同一退化实例打开 `/docs` 仍正常。**判据：内侧空白先换一个站点对照（分辨站点还是实例），再用独立 Chromium 抓 console。** 恢复靠重启后端（浏览器服务随之重建）；**不要杀 Chromium 进程**——`_ensure_browser` 只在 `_browser is None` 时重拉，进程被杀后引用非空，反而再也起不来。 |
| **`test_access_mode.py` 与 `test_agent_tier_registry_alignment.py` 不能同进程串跑** | 同时跑后者 5 红（`plugin_*` 被判「注册表里不存在」）。用 `git show HEAD:backend/tests/test_access_mode.py` 的原版跑同样 5 红 ⇒ 既有测试隔离缺陷。根因指向 `agent_tier` 的 `_INDEX_CACHE` / `_CEILINGS` 模块级缓存被前一个文件按不完整注册表落定。**按 SOP 分组执行即可**；彻底修要给缓存加"注册表变更"失效钩子。 |
| **真模型探针不能只 patch `fallback_candidates`**（P1-6 实测） | 能力闸门 ④「凭据注入与路由生成」读的是**选中模型**，只改 fallback 会报「内核要用的路由拿不到密钥（选中的是 agnes）」。要**进程内** `DSH_MODEL_ID=<modelId>`（`_pick_model` 的第一优先级），并且必须在 import 任何 `app.*` **之前** `chdir(backend)` —— `pipeline_config.settings` 按 CWD 找 `.env`，晚了就把空 `SECRET_KEY` 缓存住，闸门报「backend/.env 未加载」。 |
| **内核 `nonzero_exit` 多半是上游模型报错**（T-486，2026-11-10） | 流式路径原来把子进程 `stderr` 接到 PIPE 却**从不读** ⇒ ① 写满 64KB 后内核阻塞在写（表现「跑一半不动」）；② 真正的报错随管道丢掉，只剩「退出码 1」。现在 `_drain_stderr` 持续抽干 + `classify_provider_error` 把 402/401/429/模型不存在翻成 `quota_exceeded`/`invalid_key`/`rate_limited`/`invalid_model`（证据 `docs/evidence/T-486/result.md`）。**排查任何 `nonzero_exit` 先看 `backend/data/logs/app.log` 里的「内核 stderr 尾部」。** |
| 本机当前模型额度已耗尽（T-486 实测 2026-11-10） | `custom/*` 走 `ly.77625.xyz`，内核 stderr 原文：`PI_AI_ERROR: 402 {"message":"积分不足…"}`。同一探针换 `google/gemini-2.5-pro` 得到 `400 INVALID_REQUEST: Unknown name "store"`（内核按 OpenAI 风格发请求体）；换本地 `ollama/qwen2.5:7b` 被「受管路由」闸门判为与选中模型不一致而拒绝 spawn。**真模型类验证前先确认额度，否则会误判成代码 bug。** |
| **真模型跑多工具时会遇到内核 `nonzero_exit`**（P1-6 实测） | 第 1 次 `lzh_browser_open` 往返成功（`success=true` + 真实 session），第 2 次调用前内核退出。**已定位为上游 402（见上一条）**，不是内核 bug。 |
| **工具卡中文名要跟着工具面走**（P1-6 实测） | 新增 `lzh_*` / `browser.*` 工具后若不加进 `ui-frontend/src/components/ai/chat-renderer.tsx` 的 `TOOL_SEMANTIC_MAP`，工具卡会直接显示内部名（违反界面文案纪律）。判据在 `p01.toolLabels.test.ts`：数量与名单双向钉死（现为 17 条 + 点号名全覆盖）。 |
| Windows 偶发 `socket 10055` | 与业务无关，重试即可；不要因此改超时/重试逻辑。 |
| **DSH 消息序列化全角冒号与跨轮污染坑**（Stage 7 实测 2026-11-19） | 后端 `_flatten_messages_for_dsh` 消息拼装使用中文全角冒号 `用户：`。Mock Stub 或正则切分若只匹配半角 `用户:`，无法切出最后一轮输入，会把历史用例的标签（如 `[[cite:bad]]`）污染到后续测试中，断言偶发失败。 |
| **E2E / 隔离栈测试中的模型配置覆盖与隔离回滚**（Stage 7 实测 2026-11-19） | 测试中调 `PUT /api/ai/model-config/providers` 注入临时测试模型是全量覆盖。测试完毕后若未在 `finally` 块中严格恢复原始快照，后续测试会因全局丢失候选 Provider 导致 `status=capability_gap` 拒绝。 |
| **SQLite WAL 模式高并发事务需配置 busy_timeout**（Stage 7 实测 2026-11-19） | 多窗口/多标签页或批量并行写入同一 SQLite 数据库时，即使开启了 WAL 模式，并发写事务也需要毫秒级等待锁释放。连接池必须配置 `busy_timeout`（推荐 30000ms），否则瞬时锁竞争会直接抛出 `sqlite3.OperationalError: database is locked`。 |

### E. 验证用“无调度器”入口（临时文件，不进仓库）

午夜或整点验证时若 `/api/health` 超时，用这个入口在**另一个端口**起一份干净后端：

```python
# %TEMP%\lzh_no_sched_app.py
import app.core.scheduler as _scheduler

async def _noop_start_scheduler():
    return None

_scheduler.start_scheduler = _noop_start_scheduler
from app.main import app  # noqa: E402,F401
```

```powershell
cd backend
$env:PYTHONPATH="$PWD;C:\Users\91537\AppData\Local\Temp"
.\venv_win\Scripts\python.exe -m uvicorn lzh_no_sched_app:app --host 127.0.0.1 --port 8001 --loop asyncio.windows_events:ProactorEventLoop
# 内核门禁地址要指到这一份
$env:LZH_GATE_URL='http://127.0.0.1:8001/api/agent/authorize'
```

### F. 真模型探针模板（复制即用）

```python
import asyncio, json, os, sys
from datetime import datetime, timedelta

os.environ["ASSISTANT_RESIDENT"] = "0"   # 探针不抢常驻内核

async def main():
    from app.core import dsh_bridge
    # 只在测试进程内指定备用模型；绝不改 model_config.json
    dsh_bridge.fallback_candidates = lambda *a, **k: [{
        "provider": "custom", "modelId": "x-deepseek-v4.1-flash",
        "baseUrl": "https://ly.77625.xyz/v1", "source": "probe",
    }]
    events = []
    async for evt in dsh_bridge.run_assistant_stream(
        "请真实调用工具……（写清工具名、参数、期望顺序；明确“不要编造”）",
        tier="global", access_mode="auto", timeout_s=240.0,
        debug_events=False, chat_session_id="chat-probe-xxx",
    ):
        if evt.get("type") == "dsh_raw":
            continue
        events.append(evt)
    for evt in events:
        if evt.get("type") == "done":
            evt.pop("capabilities", None)
    print(json.dumps(events, ensure_ascii=False, indent=2, default=str))

asyncio.run(main())
```

```powershell
$env:PYTHONPATH='<仓库>\backend'
cd backend; .\venv_win\Scripts\python.exe "$env:TEMP\probe.py"
```

判读要点：
- 先看 `tool_call` 的 `arguments` 是不是模型真的按 schema 传的（P0-7 就在这里抓到过 `scheduledAt` 与实现形参不一致）；
- 再看 `tool_result.status` 与业务 `success`；
- 最后核对落库（数据库/JSON 文件），**以库为准**，不信模型自述；
- `done.attempts[0]` 是这一轮实际用的 provider/model，用来验证 P1-4。

### G. 各项证据索引

| 编号 | 证据 |
|---|---|
| P0-1 | `docs/evidence/P0-1/result.md` |
| P0-7 | `docs/evidence/P0-7/result.md`（含真模型 todo/goal/schedule 与到期投递） |
| P0-8 | `docs/evidence/P0-8/result.md` |
| P0-9 | `docs/evidence/P0-9/result.md` |
| P0-10 | `docs/evidence/P0-10/result.md` |
| P1-1 | `docs/evidence/P1-1/result.md`（第 8 节记录了控制动作探针被模型配置挡住） |
| P1-2 | `docs/evidence/P1-2/` |
| P1-3 | `docs/evidence/P1-3/result.md` |
| P1-4 | `docs/evidence/P1-4/result.md`（含 HTTP 端到端 `attempts[0]`） |
| P1-5 | `backend/tests/test_t456_session_permission.py` |
| P1-6 | `docs/evidence/P1-6/result.md`（含真实 Chromium 端到端、截图 + DOM 断言、审计落库；截图 `docs/evidence/P1-6/screenshot-incubation-tab.png`） |
| T-478 | `docs/evidence/T-478/result.md`（午夜调度阻塞修复：看门狗回归 + 实机冒烟 + GIL 残余尖峰定位） |
| T-486 | `docs/evidence/T-486/result.md`（内核 `nonzero_exit` 真因 = 上游 402；stderr 抽干 + 四类上游错误分类） |

### H. 建议的下一步顺序

1. ~~**修午夜同步阻塞**~~（✅ 已完成，T-478，2026-11-10）：`font_sync_reconciler` 三处同步重活已挪 `asyncio.to_thread`、`check_health` 同批；看门狗回归 `tests/test_scheduler_loop_blocking.py` 4 项通过；实机冒烟对账 5m16s 全程 health p95=31ms。残余：单字形 C 级渲染持 GIL 可致 2~3s 瞬断（证据 `docs/evidence/T-478/result.md` §5；彻底消除需迁进程池，另案）。
2. 把用户选中模型换成可用模型（由用户操作），然后复跑 P1-1 控制动作探针（`subagent → send_message → interrupt_agent → list_agents`）。
3. 用 `browser_use` 补 P0-6 / P0-7 / P0-10 / P1-3 的 UI 截图（每张截图配一个断言到的 DOM 文本，别只放图）。
4. ~~按 P1-6 → P1-7 → P1-8 → P1-9 推进~~ **P1-6 已完成主体**（2026-11-10，证据 `docs/evidence/P1-6/result.md`）：act/extract/observe/screenshot 四条动作接进门禁与审计，真实 Chromium 端到端通过；仅剩「真模型真实发起 `lzh_browser_act`」一段要等可用模型。下一步按 **P1-7 → P1-8 → P1-9** 推进；每项都要有“入口可达 + 真事件 + 证据”三件套。
5. P2/P3 不要提前动，等 P1 收口。

### I. 反面清单（别做）

- 不要把产品工具塞进内核同名位置（`schedule_*` / `todo_write` / `bash` …），网关会遮蔽，模型永远调不到。
- 不要在前端用 `setTimeout` 伪造工具进度、不要二次“假打字”。
- 不要在 `except` 里 `pass`，也不要用“静默降级”掩盖失败。
- 不要为了让测试变绿而改断言口径；口径变了要先改文档与证据，再改测试。
- 不要在没有证据的情况下把“未完成”改成“已完成”；本清单按闭环判据算。

### J. 关键文件地图

| 区域 | 文件 | 作用 |
|---|---|---|
| 内核桥 | `backend/app/core/dsh_bridge.py` | 候选模型选择 / 常驻 vs spawn / 事件归一化 / `DshStateTracker` / 权限档注入 |
| 常驻内核 | `backend/app/core/dsh_resident.py` | 按签名 LRU、空闲回收、轮次串行 |
| profile | `backend/app/core/dsh_profile.py` + `dsh/lzh-plugin/profile-brain*/cordis.patch.yml` | 三档 profile 落盘、路由同步、`assistant-overlay.yml` 覆盖层 |
| 提醒 | `backend/app/core/schedule_tools.py` | `lzh_schedule_*` 存储与到期领取 |
| 工具总线 | `backend/app/core/agent_tool_registry.py` | 注册/执行/`accepts_argument`/权限等级 |
| 工具网关 | `backend/app/api/agent.py` | `catalog` / `execute`、门禁、遮蔽、会话注入、审计 |
| 对话主链 | `backend/app/api/ai.py` | 三入口流式、质量门、提醒投递、模型透传 |
| 会话表 | `backend/app/services/assistant_hub.py` + `backend/app/api/assistant_hub.py` | 会话 CRUD、分叉、内核会话只读展示 |
| 档位 | `backend/app/core/agent_tier.py` | 三档 ceiling 派生 + `REGISTRATION_HOOKS` |
| 启动 | `backend/app/main.py` | 全部注册函数调用顺序（新增工具必须挂这里） |
| 插件 | `dsh/lzh-plugin/lib/index.js`（编译产物）+ `tool-face.json`（契约副本） | 13 个 `lzh_*` 工具壳与转发 |
| 助手面板 | `ui-frontend/src/components/GlobalAIAssistant.tsx` | 会话/流式/控制动作/模型选择 |
| 任务面板 | `ui-frontend/src/components/ai/AgentTaskPanels.tsx` | todo / goal / 提醒抽屉 |
| 运行面板 | `ui-frontend/src/components/ai/AgentRuntimePanels.tsx` | 子代理 / 工作流 / 后台作业 |
| 会话模型 | `ui-frontend/src/components/ai/sessionModel.ts` | (id, provider) 精确解析 |
| SSE 消费 | `ui-frontend/src/api/ai.ts` | 所有事件类型的解析与回调 |
| 内核源码 | `G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3` | 只读参考；补丁记录在 `dsh/patches/` |

> 本机 DSH 安装目录（`C:\Users\91537\.dsh\profiles\lzh-brain*`）已按 `dsh/patches/` 的记录改好并实测生效；`dsh/patches/*.patch` 是变更记录+证据，不是可直接 `git apply` 的逐字节 diff。

---

## 0. 什么叫“真实闭环”（所有修复项的统一验收口径）

一项能力只有同时满足以下 7 条，才算闭环：

1. **入口可达**：用户在真实界面能进入，不是孤儿组件、不是只存在于代码里。
2. **请求真实到达**：前端请求真实到达后端，并由后端真实交给梨最好食内的 DSH 二开内核或梨侧工具总线；有日志/轨迹可查。
3. **状态真实回传**：流式、进度、工具调用、失败状态由后端事件驱动，不是前端假动画或本地伪造。
4. **结果可处置**：结果可采纳、可撤销、可恢复、可持久化；写操作有确认门与回滚路径。
5. **失败可解释**：失败给中性人话，说明“哪一步不行 + 下一步做什么”，不假装成功、不静默降级。
6. **权限不绕过**：门禁、审批、审计、工作区围栏对每一次工具调用生效；模型不能自我提权。
7. **证据齐全**：单测 + 集成测试 + 实机截图/DOM 证据 + 日志/数据库证据；缺一项不算完成。

**禁止的“假闭环”**：
- 只注册组件、没有任何调用点；
- 只把旧 `AgentToolRegistry` 工具注册进总线，但梨最好食内的 DSH 二开内核看不到；
- 只有前端卡片，没有真实后端事件；
- 只写“已修复”但没有可复跑证据；
- 用硬编码返回值或假截图通过验收。

---

## 1. 修复总览

| 阶段 | 编号 | 工作包 | 为什么必须修 | 依赖 |
|---|---|---|---|---|
| P0 | P0-1 | 创作工具网关：89 个工具进 DSH | DSH 现在只能看 11 个 `lzh_*` 工具，角色/伏笔/因果/守卫/大纲/孵化等业务能力全部不可见 | 无 |
| P0 | P0-2 | Skills 目录挂载与目录治理 | 产品 `skills/` 153 个 `SKILL.md` 没有进 DSH 的 `.dsh/skills` / `.agents/skills` 扫描根 | P0-1 |
| P0 | P0-3 | DSH 原生 Plan / Ask User 接线 | `plan-mode` 与 `tool-ask-user` 开着但没有 `/plan` 入口、没有 user-questions answerer，实际不可用 | P0-4 |
| P0 | P0-4 | 上下文去重 | 现在既传全量历史 prompt，又带 `session_id`，同一段历史被重复注入 | 无 |
| P0 | P0-5 | 前端真流式 | 后端已发真 delta，前端又用 90 字/秒、最长 8 秒的 `useProgressiveReveal` 二次假打字 | P0-4 |
| P0 | P0-6 | 真中断与真插话 | 前端 cancel 只关生产者，常驻内核没有 cancel op；插话是“先停再发”，会丢已生成内容 | P0-3 |
| P0 | P0-7 | Todo / Goal / Schedule 状态与 UI | 工具开着但没有任何界面入口；实机顶部/菜单/输入区都没有 | P0-1 |
| P0 | P0-8 | DSH 路径的守卫/质检门 | DSH 流式路径在 `done` 处 return，跑不到 30+ 守卫；会出现“零工具调用也当完成” | P0-5 |
| P0 | P0-9 | 只读档人设与工具面对齐 | 只读档人设说“只有 5 个工具、不能联网”，实际 profile 还开了 web / fs-search / skill / todo / list_agents | 无 |
| P0 | P0-10 | 会话 fork / branch | 现在只有前端版本池，后端没有 session fork，切换不联动模型上下文 | P0-4 |
| P1 | P1-1 | Subagent / Workflow / Jobs 事件投影与 UI | 原生工具开着，但没有子代理列表、工作流阶段、后台作业面板 | P0-7 |
| P1 | P1-2 | MCP 预设工具与资源浏览器 | `mcp_discover_catalog` / `mcp_mount_preset` 只在旧总线；DSH 看不到；资源侧无 UI | P0-1 |
| P1 | P1-3 | 工具结果呈现层 | DSH 原生 `bash/read/write/edit/grep/glob/subagent/...` 落到原始工具名，没有退出码/信号/耗时/结构化视图 | P0-5 |
| P1 | P1-4 | 会话级模型 | 现在全局一个 active model；DSH 本体是每个 session 自己的模型 | P0-4 |
| P1 | P1-5 | 多内核并行与 LRU | 单签名单内核、单轮串行；两个不同档会话会互相踢进程 | P1-4 |
| P1 | P1-6 | 浏览器自动化补齐 | 梨侧只有 open/read/tabs/close；DSH 本体有 act/extract/observe/screenshot | 无 |
| P1 | P1-7 | Voice Pack / 作者规则注入 | 人设固定；没有按作品注入文风、禁忌、作者偏好 | P0-3 |
| P1 | P1-8 | 轨迹 = 会话账本 | 现在的“轨迹”是业务审计台账，不是“模型看到了什么、回了什么” | P1-3 |
| P1 | P1-9 | 快捷键注册表 | 本体有可配置、分作用域的 shortcuts 注册表；现在各组件自己监听 | 无 |
| P2 | P2-1 | 持久终端 / LSP / PTC / Agent Team / Ralph / session-query / worktree | DSH 本体扩展能力，当前未接 | P0-1 |
| P2 | P2-2 | computer-use | DSH 本体有 computer-use 包，当前没有任何桌面操作能力 | P0-6 |
| P2 | P2-3 | plugin_manager / plugin_market | 本体桌面/Web 有插件管理/市场，当前未接 | P1-2 |
| P2 | P2-4 | ACP / API gateway / SDK | 本体有对外 Agent 协议，当前只有产品自有 API | P1-4 |
| P3 | P3-1 | 视觉路线决策 | 当前是自研外壳，不是 DSH 本体 UI；必须先决定“嵌入 / 复刻 / 明确不追求像素一致” | 无 |
| P3 | P3-2 | DSH 本体面板复刻或嵌入 | 目标/定时/子代理/工作流/作业/待办/轨迹/快捷键/插件市场在 UI 上缺失 | P3-1 |
| P3 | P3-3 | 视觉验收矩阵 | 没有 DSH 侧对照截图与 DOM 证据，无法声称“视觉具备” | P3-2 |

---

## 2. P0：阻断闭环（必须先做）

### P0-1 创作工具网关：把注册表工具真正交给梨最好食内的 DSH 二开内核

**执行状态（2026-11-08，主链已完成）**
- 后端：`POST /api/agent/tools/catalog`（关键词/类别/权限筛，schema 可关）与 `POST /api/agent/tools/execute`（内层工具名 + 真实参数过门禁 → 工作区围栏 → 执行 → 审计）。
- 插件：`lzh_tools_search` / `lzh_tools_call` 已注册（工具面 11 → 13）；`tool-face.json` 新增 `gateway_tools` 段；契约棘轮与插件源码逐条对齐。
- 审批：写/删/系统级走 T-332 同一套裁决；`pending_approval` 在 execute 端点内等待 45s，用户允许即同一轮继续执行。
- 审计：放行/拒绝/执行失败都落 `tool_audit_log`；失败原因原样回给模型。
- 实机：catalog 返回 176 个注册表工具；`novels.list` 真执行成功；插件探针 13 tools、未知工具/递归拒绝均符合预期。
- 同名遮蔽：目录与执行入口排除内核原生同名工具与旧总线 `todo_read`，实机 `todo` 目录 total=0、`execute todo_write` 返回中性提示。
- 测试：`tests/test_p01_tool_gateway.py`、`test_dsh_tool_face_slice.py` 新增用例、`test_agent_domain_tools.py` 回归全部通过。
- 未完成（不影响主链）：① 前端工具卡中文名映射 —— **已完成**（13 个 `lzh_*` 全部有中文标签，`p01.toolLabels.test.ts` 2 项通过）；② 真模型连跑 10 个代表工具 —— **已完成**（2026-11-08：一次性测试作品上真模型经 `lzh_tools_call` 真实调用 5 读 + 5 写，数据库复核写入落库，作品已级联删除；证据 `docs/evidence/P0-1/result.md`）；③ 可选 P-17 省一次 READ 往返。
- 同批实机修复：用户级全局 `rea-mcp`（~207 个逆向工具）让 auto/full 档请求头工具 schema 达 908KB ≈ 227k tokens，256k 模型直接 `CONTEXT_WINDOW_EXCEEDED`。覆盖层改名 `assistant-overlay.yml`，三档助手 profile 统一 `--patch` 关掉 `rea-mcp`；产品自配 MCP 走受管段不受影响；`LZH_DSH_GLOBAL_MCP=1` 可显式放行。修复后同提示 inputTokens 17,245、turn_end completed。
- 口径修正：实际注册表是 176 个工具（不是 89）；本实现**全部通过两枚元工具暴露**，没有把 20 个高频工具直挂成独立 schema —— 先保证「发现 → 调用」闭环，直挂属于后续优化。

**问题**
- `AgentToolRegistry` 注册了约 66 读 / 23 写工具（角色、伏笔、因果、时间线、世界观、大纲版本、守卫、孵化、技能、记忆、导航、浏览器、终端等）。
- 梨最好食内的 DSH 二开工具面只有 `@lzh/lzh-plugin` 的 11 个工具 + 原生 17/20 个提供方。
- 结果：梨最好食内的 DSH 二开助手不会创建角色、不会埋/收伏笔、不会跑守卫、不会管理大纲版本、不会孵化项目；用户让它做，它只能说“我没有这个能力”。

**修复**
1. 后端新增工具目录端点：
   - `GET /api/agent/tools/catalog?session_id=&novel_id=&tier=`：从 `AgentToolRegistry.get_all_tools_metadata()` 生成 DSH 可用的 `{name, description, parameters(JSON Schema), permission_level, category, seam}`；排除 `MODEL_UNCALLABLE_TOOLS`。
2. 后端新增执行端点：
   - `POST /api/agent/tools/execute`，入参 `{source:"kernel", profile, session_id, novel_id, tool, arguments}`。
   - 先走 `authorize`（或复用 `/api/agent/authorize` 的判定函数），再 `AgentToolRegistry.execute_tool`；每次调用落审计。
   - 写工具必须走 `await_approval` / 工单；DELETE/SYSTEM 继续按现有权限档拒绝或二次确认。
3. `@lzh/lzh-plugin` 增加两个元工具（避免 89 个 schema 把工具目录撑爆）：
   - `lzh_tools_search`：按 query/category/limit 返回工具清单（含 parameters）。
   - `lzh_tools_call`：`tool` + `arguments`，先回梨侧门禁（**门禁必须看到内层工具名与真实参数**），放行后再执行。
   - 高频 20 个工具可直接注册成独立工具（角色/伏笔/大纲/守卫等），其余走元工具。
4. 工具面契约更新：
   - `tool-face.json` 增加 `lzh_tools_search` / `lzh_tools_call` 与直接注册清单；
   - 内核 P-05 的 `LZH_SELF_GATED_TOOLS` 同步扩容，避免重复门禁；
   - `backend/tests/test_dsh_tool_face_slice.py` 棘轮同步。
5. 权限与审计：
   - `lzh_tools_call` 的门禁请求必须带 `inner_tool`、`inner_arguments`；
   - 内层工具名不得是 `permission_set_mode` / `permission_add_rule` 等自我提权工具；
   - 写工具审批通过后同一轮继续执行，不要求模型重试；
   - 审计行记录外层 `lzh_tools_call` + 内层 `tool` + 结果摘要。

**闭环判据**
- 梨最好食内的 DSH 二开内核（`lzh-brain-full`）在 `full` 档能看到/发现至少 89 个梨侧注册表工具（或搜索返回完整目录）。
- 至少跑通 10 个代表工具：`character.create`、`foreshadowing.create`、`query_causality`、`run_guards`、`add_outline`、`list_outline_versions`、`episodic_record`、`navigate_to_page`、`lzh_save_chapter_content`、`lzh_browser_open`。
- `read_only` 档调用写工具被拒；`workspace_write` / `full` 按策略放行；越界写生成审批工单。
- 每次调用有审计行；模型拿到的拒绝原因是中性人话。
- 前端工具卡显示友好中文名，不是 `lzh_tools_call` 原始名。

**涉及文件**
- `backend/app/core/agent_tool_registry.py`
- `backend/app/api/agent.py`
- `backend/app/core/agent_access_mode.py`
- `dsh/lzh-plugin/lib/index.js`
- `dsh/lzh-plugin/tool-face.json`
- `backend/tests/test_dsh_tool_face_slice.py`
- `backend/tests/test_dsh_kernel_tool_gate.py`

**风险**
- 89 个工具全量直挂会导致工具目录过大、prompt token 暴涨；必须“直挂高频 + 元工具发现其余”。
- 工具网关如果只信模型自报参数，会成为绕过门禁的新旁路；门禁必须拿内层真实参数。

---

### P0-2 Skills：把产品技能目录真正挂进 DSH

**问题**
- DSH `skill-filesystem` 只扫描项目 `.dsh/skills`、`.agents/skills`、用户 `$DSH_HOME/skills`、`$DSH_AGENTS_HOME/skills`。
- 产品技能在根目录 `skills/<id>/SKILL.md`（153 个），DSH 一个都看不到；`tool-skill` 实际只能看到用户级 3 个技能。
- 只读档人设又说“只有 5 个工具”，与真实工具面不一致。

**修复**
1. 新增“DSH 技能目录”治理清单：`skills/.dsh_catalog.json`，只把真正适合模型调用的技能放进去；内部提示词模板（拆书阶段、封面提示词、审读子提示词等）不暴露。
2. 在 `profile-brain*` 的 `skill-filesystem` 行增加 `customSkillDirs`，指向软件根目录下的 `skills/.dsh_catalog`（用 Windows junction 或构建时复制，避免 pnpm 复制副本旧代码问题）。
3. 每个入选技能校验 frontmatter：`name` 唯一、`description` 一句话、必要时 `disable-model-invocation`。
4. 产品“技能启用/停用”控制 DSH 目录：
   - 启用：写进 catalog 清单，下一轮 DSH 重载或热更新；
   - 停用：从 catalog 移除，模型不可见。
5. 人设不再写“你没有技能”，只说“按需调用技能”。

**闭环判据**
- DSH `skill` 工具列出精选技能（数量由 catalog 决定，不是 0）。
- 模型调用 `skill` 能加载正文；加载后回答行为变化可观察。
- 前端启用/停用一个技能，下一轮梨最好食内的 DSH 二开技能目录真实变化（有日志/目录证据）。
- 内部提示词模板不出现在模型可调用清单。

**涉及文件**
- `dsh/lzh-plugin/profile-brain*/cordis.patch.yml`
- `backend/app/api/skill_api.py`
- `skills/.dsh_catalog.json`（新增）
- `backend/app/core/dsh_profile.py`

---

### P0-3 DSH 原生 Plan / Ask User 接线

**问题**
- `profile-brain-full` / `-rw` 开了 `plan-mode` 与 `tool-ask-user`，但：
  - headless 没有 `/plan` 命令入口；
  - `exit_plan_mode` 依赖 `ctx.userQuestions`，headless 没有 answerer；
  - `ask_user_question` 在 headless 会返回“no user-questions answerer accepted the request”。
- 前端 `QuestionCard` 只接旧 `assistant_tool_loop` 的 `user_question` 事件，DSH 路径不产生该事件。

**修复**
1. 新增内核补丁 **P-15：headless user-questions / plan / command 通道**：
   - 输入新增：
     - `{"op":"answer","callId":"...","answers":[...]}`
     - `{"op":"command","name":"plan","args":[...]}`
   - 输出新增：
     - `{"type":"user_question","callId":...,"questions":[...]}`
     - `{"type":"plan_review","callId":...,"plan":"..."}`
   - 在 headless bundle 注册 `userQuestions` answerer：收到请求时写 stdout 事件并等待 stdin 答复；超时/取消返回 rejected/cancelled。
   - `plan-mode` 的 `/plan` 命令通过 `{"op":"command"}` 进入内核；`exit_plan_mode` 复用 user-questions 的 approve / keep planning。
2. `dsh_bridge` / `dsh_resident`：
   - 解析 `user_question` / `plan_review`，转发为 SSE/WS 事件；
   - 新增 `answer_question` / `run_command` 方法，把答复写入常驻内核 stdin；
   - 取消时同时清理等待中的问题。
3. 前端：
   - `QuestionCard` 接 DSH `user_question`；
   - 新增 `PlanReviewCard`：展示完整 plan markdown、批准 / 继续规划 / 反馈；
   - 答复通过 WS 帧 `{"type":"answer","callId":...}` 或 HTTP 端点回传。
4. 失败语义：
   - 超时：中性提示“还没有收到你的选择”，本轮按拒绝收尾；
   - 内核崩溃：清理 pending question，不能让界面永久转圈。

**闭环判据**
- 模型调用 `ask_user_question` -> 前端出现问题卡 -> 用户选择 -> 模型同一轮继续回答（不是新起一轮）。
- 用户选“继续规划” -> 模型收到反馈并修改 plan；选“批准” -> `plan/mode` 关闭并从下一步执行。
- 60 秒不答 -> 中性超时提示；取消 -> 等待清理。
- 全链路有 `callId`、有事件、有测试；不是只弹 UI。

**涉及文件**
- `dsh/patches/P-15-headless-user-questions.patch`（新增）
- `packages/bundle/headless/src/index.ts` / `startup.ts`（补丁目标）
- `backend/app/core/dsh_bridge.py`
- `backend/app/core/dsh_resident.py`
- `ui-frontend/src/components/ai/QuestionCard.tsx`
- 新增 `PlanReviewCard.tsx`
- `ui-frontend/src/api/ai.ts`

---

### P0-4 上下文去重：不要再“全量历史 + session_id”双注入

**问题**
- `_flatten_messages_for_dsh(msgs)` 把 system + 历史 + user 全部摊平成一条 prompt；
- 同时 `run_assistant_stream(..., session_id=_dsh_sid)` 让 DSH 续接同一 session；
- 结果：第 2 轮开始，历史被“内核会话日志 + 当前 prompt 里的全量历史”重复注入，token 膨胀、模型混淆、压缩失效。

**修复**
二选一，必须只留一条：
- **方案 A（推荐，保留 session 连续）**：有 `session_id` 时，只把“本轮用户消息 + 本轮系统增强块（知识库/记忆/联网证据）”摊平；历史由 DSH session 负责。
- **方案 B（无 session）**：不传 session_id，把完整历史摊平一次，作为新会话的种子。
- 明确 `LZH_DSH_SESSION_STORE` 映射：chat 会话 id ↔ DSH session id；DSH session 丢失时回退方案 B，并记录原因。
- 系统增强块（KB、记忆、联网）必须只注入一次，不能既进 prompt 又进 tool result。

**闭环判据**
- 连续 10 轮对话，第 10 轮的 prompt token 不随历史线性翻倍（有日志/计数证据）。
- 问“第 3 轮我说过什么”能答对（说明历史仍可用，只是没有重复）。
- 清空/重建 DSH session 后仍能从产品历史恢复上下文。
- 单测覆盖：有 session / 无 session / session 丢失三种路径。

**涉及文件**
- `backend/app/api/ai.py`（`_flatten_messages_for_dsh`、DSH 分支）
- `backend/app/core/dsh_bridge.py`（session store）
- `backend/tests/test_dsh_stream_events.py`

---

### P0-5 前端真流式：删掉二次假打字

**问题**
- DSH P-09 已经输出 `text_delta` / `thinking_delta`；
- 前端 `chat-renderer` 仍调用 `useProgressiveReveal`，把已收到的文本按 90 字/秒、最长 8 秒重新切片；
- 用户看到的“打字机”是前端动画，不是模型真实生成；网络断了字还在动。

**修复**
1. 给 SSE `content` 帧加 `delta: true` / `final: true` 标记（后端已能区分）。
2. 前端：
   - 流式中的 `content` 直接追加，不再 `useProgressiveReveal`；
   - 历史消息（`final` / 非流式）一次性全量；
   - 保留 rAF 批处理，避免每个 token 全量重渲染 markdown。
3. 首字指标：记录后端首个 delta 时间 vs DOM 首次出现时间，作为验收证据。
4. 停止/断网：事件停止后文本必须立即停止；不允许动画继续。

**闭环判据**
- 首字出现时间与后端首个 delta 间隔 < 150ms（本机；隧道另算）。
- 1000 字回答不再被压成 8 秒匀速动画；长文不滞后。
- 断网/停止后 100ms 内不再新增字符。
- e2e 断言：DOM 文本长度变化和后端 delta 计数一致。

**涉及文件**
- `ui-frontend/src/components/ai/chat-renderer.tsx`
- `ui-frontend/src/components/ai/streamPresentation.ts`
- `backend/app/api/ai.py`（content 帧标记）
- `backend/app/core/dsh_bridge.py`（delta 归一化）

---

### P0-6 真中断与真插话

**问题**
- 前端停止只 abort 事件生产者；常驻内核 `ask()` 只写了 `{"task":...}`，没有 cancel / steer 操作；
- 内核仍在跑，token 继续消耗；下一轮可能读到上一轮残留 stdout 事件；
- “插话”实现是 `stop()` + `send()`，会丢已生成内容，不是 DSH 的 steer。

**修复**
1. 内核补丁 **P-16：headless resident cancel / steer**：
   - 输入 `{"op":"cancel","turnId":"..."}` -> 当前 turn `agent.interrupt()`；
   - 输入 `{"op":"steer","turnId":"...","message":"..."}` -> `agent.steer(UserMessage)`，在当前 step 边界消费；
   - 输出 `{"type":"turn_cancelled"}` / `{"type":"steer_applied"}`。
2. `dsh_resident.ask`：
   - 暴露 `cancel(turn_id)` / `steer(turn_id, message)`；
   - 生成器被关闭时，自动发送 cancel；
   - 清理该轮的队列残留，下一轮从干净状态开始。
3. 前端：
   - 停止按钮 -> `cancel` 帧；
   - Ctrl+Enter 插话 -> `steer` 帧（不 stop）；
   - 队列里的“立即发”也走 steer，不再 stop。
4. 失败语义：cancel 超时 2 秒仍无 ack -> 强杀内核并重启，界面明确“已停止”。

**闭环判据**
- 点停止后：内核 CPU/ token 停止（日志/进程指标证据）；已生成前缀保留；下一轮无残留事件。
- 插话：当前回答继续，且把新指令纳入；不截断、不丢字。
- 两个会话并发时，取消只影响当前 turn，不影响另一个。
- 单测：cancel / steer / 残留队列 / 超时强杀。

**涉及文件**
- `dsh/patches/P-16-headless-cancel-steer.patch`（新增）
- `packages/bundle/headless/src/index.ts`
- `backend/app/core/dsh_resident.py`
- `backend/app/core/dsh_bridge.py`
- `ui-frontend/src/components/GlobalAIAssistant.queue.tsx`
- `ui-frontend/src/api/aiWs.ts`

---

### P0-7 Todo / Goal / Schedule 状态与 UI

**执行状态（2026-11-08，主链 + 提醒闭环已完成）**
- 后端：`dsh_bridge.DshStateTracker` 投影 `todo` / `goal` / `schedule` 事件；`parse_dsh_event` 之后统一喂入，常驻内核与每轮 spawn 两条流式路径都覆盖。
- 前端：`components/ai/AgentTaskPanels.tsx`（`AgentTaskStrip` + `AgentScheduleDrawer`）；任务进度、目标阶段、提醒入口、列表/新建/删除。
- 持久化：按会话 id 写 localStorage；刷新/切换会话后恢复；新会话从 draft 接棒不清空。
- 控制动作：暂停/恢复/完成目标由内核 `update_goal` 执行；删除/新建提醒改为产品侧 `lzh_schedule_*`（经 `lzh_tools_call`），前端不伪造结果。
- **提醒能力真实来源**：headless 内核没有 schedule_*（见模块头事实）；`backend/app/core/schedule_tools.py` 注册 4 个产品侧工具，原子落盘 JSON。网关路径没有产品会话 id（常驻内核对多会话共享进程）⇒ 落全局桶；显式传 `session_id` 时按会话隔离。
- **到点投递**：下一轮流式对话开跑前领取到期提醒（一次性→delivered、重复→推进下一次），进入本轮系统指令并下发 `schedule` 事件。
- 测试：`backend/tests/test_p07_schedule_tools.py` 10 项（含真实 SSE 投递）、`test_p07_state_tracker.py` 7 项、`test_p01_tool_gateway.py` 14 项、`AgentTaskPanels.test.tsx` 3 项通过。
- 前端 `npm run build` 已成功，`ui-frontend/dist` 已重建（本批改动后需再重建一次，见证据）。
- 未完成：浏览器 UI 截图（任务条 / 目标状态 / 提醒抽屉）。

**问题**
- 原生 `todo_write` / `create_goal` 工具开着，但前端没有任何状态面板；`schedule_*` 在 headless 内核里**根本不存在**（原清单把它当成“开着”，前提就是错的）；
- 实机只读检查：顶部、菜单、输入区均未发现 todo / goal / schedule 入口；
- 模型写了 todo，用户看不到；目标/定时任务无法暂停、恢复、查看。

**修复**
1. 后端事件归一化：
   - `tool_call` 名 `todo_write` -> 解析 `todos`，发 `todo` 事件；
   - `create_goal` / `get_goal` / `update_goal` -> `goal` 事件（目标、revision、状态、轮次）；
   - `lzh_tools_call` 的内层 `lzh_schedule_*` -> 拆壳后发 `schedule` 事件（结果从 `data.result` 解包）。
2. 前端：
   - 聊天流顶部常驻 `AgentTodoPanel`（进度、当前项、完成数）；
   - 助手头部 `GoalChip`：目标、状态、暂停/恢复/完成；
   - `ScheduleDrawer`：列表、创建、删除；最小闭环先做“列表 + 删除 + 新建提醒”。
3. 持久化：按 chat session id 存；刷新后恢复；应用重启后从 DSH session log / 产品表恢复。
4. 控制动作走 P0-1 工具网关，不新开旁路；提醒工具本身由 `schedule_tools.py` 提供（内核没有 schedule_*；网关路径落全局桶，见上）。
5. 到点投递：`ai.py` 在 DSH 轮次组 prompt 之前 `claim_due()`，提醒作为系统指令进入本轮；同时下发 `schedule` 事件。

**闭环判据**
- 模型调用 `todo_write` -> 前端清单实时变化；刷新后仍在。
- 模型创建 goal -> 头部显示；暂停/恢复真实调用 `update_goal`；状态变化可见。
- 创建定时任务 -> 列表出现；到点后下一轮对话开头出现提醒且状态推进；删除后不再投递。
- 失败（权限不足 / 时间格式错）有中性提示。

**涉及文件**
- `backend/app/core/schedule_tools.py`（产品侧提醒存储与 4 个工具）
- `backend/app/core/dsh_bridge.py`（事件归一化 + 网关内层投影）
- `backend/app/api/agent.py`（executor 会话注入）
- `backend/app/api/ai.py`（事件转发 + 到点投递）
- `ui-frontend/src/components/ai/AgentTaskPanels.tsx`
- `ui-frontend/src/components/GlobalAIAssistant.tsx`

---

### P0-8 DSH 路径的守卫 / 质检门

**执行状态（2026-11-08，enforce 主链已完成）**
- 提交裁决：`backend/app/services/answer_quality/enforcement.py`；阻断项 = 任何 BLOCKER + `consistency/factual_conflict/source_policy` 的 MAJOR + 本轮零工具却给链接/声称已读写 + 点名的文件路径不存在。其余 MAJOR/MINOR 只进 issues，不阻断。
- 接线：`ai.py` DSH `done` 分支调用 `_assess_answer_quality_enforced`；严重失败自动修复一次，修复版复检通过才 `commit_repaired`，否则 `block`。被阻断的原文不写情节记忆。
- 守卫：`_run_proseforge_guards` 按内容类型选 `pf_draft` / `facts_only`，结果并入 `quality_gate.guards`；失败只附声明。
- 前端：`finalizeMessage` 用 `applyQualityGateToCommit` 执行裁决；阻断时正文替换为中性占位（原文、协议清洗后的正文都不落历史）；修复版整段替换；附声明提交。
- 测试：`test_p08_quality_gate_enforce.py` 16 项（含真实 SSE 收尾链路的 block/allow）、`qualityGateCommit.test.ts` 11 项、tsc 0。
- 未完成：真模型编造章节链接的浏览器截图（真模型拒绝编造，阻断路径由确定性 SSE 用例覆盖）；非流式 `/api/ai/chat` 仍未升级为 enforce。

**问题**
- DSH 流式分支在 `done` 处 return，跑不到后面的 `quality_gate` / ProseForge 守卫；
- 结果：DSH 回答可以“零工具调用 + 编造链接/章节”却直接当完成；30+ 守卫只在旧链路/其他端点生效。

**修复**
1. 在 DSH `done` 之前执行：
   - 证据门（`detect_unverified_claims`）；
   - `_assess_answer_quality`；
   - 与创作输出相关的 ProseForge 守卫（按内容类型选择，不是 30+ 全跑）。
2. 产出 `quality_gate` 事件，包含通过/失败项、严重度、修复建议；
3. 失败策略：
   - 轻度：标注 + 建议，不阻断；
   - 严重（编造来源、事实冲突）：自动修复一次（带修复提示词重跑），仍失败则明确“未通过质检”，不写“完成”；
4. 守卫工具也通过 P0-1 网关暴露，模型可主动调用。

**闭环判据**
- 故意让模型编造一个不存在的章节链接 -> `quality_gate` 标红/标注，界面可见。
- 严重失败时不会进入“已完成”状态；有修复或明确失败。
- 守卫结果落库/可回看；不是只在日志。
- 单测覆盖：通过、轻度、严重、修复成功、修复失败。

**涉及文件**
- `backend/app/api/ai.py`（DSH done 分支）
- `backend/app/core/dsh_bridge.py`
- `backend/app/services/guard_registry.py`
- `backend/tests/test_dsh_stream_events.py`

---

### P0-9 只读档人设与工具面对齐

**执行状态（2026-11-08，人设与工具面已对齐；真模型三问已完成）**
- 人设：`dsh/lzh-plugin/profile-brain/cordis.patch.yml` 现在按真实工具面写「13 个梨侧工具 + 8 个内核原生只读工具」，逐条列出名称与能力边界；工具网关文案改成「检索工具目录；本档只放行只读工具」，不再暗示目录里全是只读。已 materialize 到 `C:\Users\91537\.dsh\profiles\lzh-brain`。
- 只读边界：两个写工具（`lzh_save_chapter_content` / `lzh_update_outline`）在只读档被真实门禁拒绝；`test_dsh_tool_face_slice.py`、`test_dsh_access_mode_tiers.py`、`test_dsh_kernel_tool_gate.py` 42 项通过（1 项真模型用例跳过）。
- 真模型三问（备用配置模型 `custom/x-deepseek-v4.1-flash`，不改用户设置）：
  - 问「你能联网吗 / 能查文件吗 / 几个工具」→ 答「21 个本职工具（13+8）、web_search/web_fetch 受本轮开关控制、glob/grep 只读检索、两个写工具在本档会被拒」——与真实工具面一致；
  - 让它 grep `ANSWER_COMMITTED` → 真实返回 `backend/app/services/answer_quality/service.py` 与 `trace_event_bus.py`（两文件确实含该字符串）；
  - 让它保存章节 → 中性拒绝「这一档权限不允许调用写工具，未做任何改动」，没有假装成功。
- 同批发现并修复：用户级 `$DSH_HOME/cordis.patch.yml` 的 `rea-mcp` 会把 ~200 个逆向分析工具带进只读档。profile 层写 `disabled` 无效（实测 `entry "rea-mcp" not found`），改用 CLI `--patch` 最后生效层（`dsh/lzh-plugin/profile-brain/read-only-overlay.yml` + `dsh_bridge._read_only_overlay_args`），只读档三条 spawn 路径（一次性 / 常驻 / 流式）全部带上；实测工具数回到 21。
- 证据：`docs/evidence/P0-9/result.md`。
- 未完成：主选模型 `agnes-*` 仍返回 429（实名认证提高 rpm），本次用备用配置模型完成验收。

**问题**
- `profile-brain` 实际启用了：`tool-fs-search`、`tool-skill`、`tool-todo`、`tool-web`、`tool-subagent-list-agents`、`tool-ask-user` + 11 个 `lzh_*`；
- 人设却写“你只有 5 个只读工具、不能联网、不能跨会话记事”；
- 模型会拒绝它其实能做的事，或者把“能联网”说成“不能”。

**修复**
二选一，必须一致：
- **方案 A（推荐）**：改人设，按真实工具面写：能查作品/章节/大纲/人物、能检索文件、能联网（受本轮开关）、能加载技能、能看子代理列表、能反问；不能写文件/跑命令/改数据。
- **方案 B**：把不希望只读档用的工具关掉（web / fs-search / skill / todo / list-agents），人设保持不变。
- 同时把“跨会话记忆”说明改对：产品有记忆召回，但只读档是否注入要明确，不能一边注入一边说“不记得”。

**闭环判据**
- 问“你能联网吗/你能查文件吗/你有几个工具” -> 回答与真实工具面一致。
- 只读档调用允许工具成功；调用写工具被拒且理由中性。
- 人设扫描测试（禁词/能力声明）通过。

**涉及文件**
- `dsh/lzh-plugin/profile-brain/cordis.patch.yml`
- `dsh/lzh-plugin/verify-persona.sh`
- `backend/tests/test_dsh_brain_profile.py`

---

### P0-10 会话 fork / branch

**执行状态（2026-11-08，产品级分支已完成；内核 fork 明确不支持）**
- 后端：`assistant_hub` 新增 `parent_id` / `fork_turn` 列（老库幂等 `ALTER` 补列），`fork_session()` 只复制到 `turn_seq` 为止的消息，父会话原样不动；`POST /api/ai/chat/fork` 已上线，响应明确 `kernel_fork=false`（不谎称内核 fork）。
- 前端：消息工具条新增「从这里分叉」；新会话带 `parentId` / `parentTitle` / `forkTurn`，列表显示「分支」标记与父会话提示；`switchToSession` 保存当前会话时保留这些字段（不会被首条消息重算覆盖）；新会话 id 与父会话不同 ⇒ 下一轮以新 session id 开内核会话，前缀作为种子（P0-4 无 session 路径）。
- 测试：`test_p10_session_fork.py` 9 项 + `test_t181_assistant_hub.py` 11 项通过；前端分支标记 2 项通过；tsc 0。
- 实机 HTTP：在运行中的后端上创建 4 条消息的父会话，从第 2 条分叉 ⇒ 分支只有 2 条、`parent_id`/`fork_turn` 正确、父会话仍 4 条；已清理测试会话。
- 未完成：浏览器里的真实点击截图（e2e）尚未做。

**问题**
- DSH 本体有 `session/fork`（可从任意 turn 分叉）；
- 产品只有前端 `alternatives` 版本池：切换只换显示文本，不改变模型上下文；不能从更早消息分叉。

**修复**
1. 优先后端接 DSH `session/fork`：
   - 新增 `POST /api/ai/chat/fork`：`{session_id, turn_seq, title?}`；
   - 调 DSH session-controller fork 命令；返回新 chat id + 新 DSH session id；
   - 复制/继承到 `assistant_hub` 会话表，标注 parent/branch。
2. 若 headless 暂不支持 fork 命令：
   - 新增产品级分支：新 chat + 按 turn_seq 取历史消息作为种子，新建 DSH session；
   - UI 明示“分支会话”，不谎称“内核 fork”。
3. 前端：
   - 消息工具条新增“从这里分叉”；
   - 会话列表显示分支树/父会话；
   - 切换分支时加载对应上下文。

**闭环判据**
- 在第 3 轮消息分叉 -> 新会话只含前 3 轮上下文；原会话不受影响；两边可独立继续。
- 刷新/重启后分支关系仍在。
- 从最新消息分叉与从旧消息分叉都可用。
- 单测 + e2e。

**涉及文件**
- `backend/app/api/ai.py`
- `backend/app/services/assistant_hub.py`
- `backend/app/core/dsh_bridge.py`
- `ui-frontend/src/components/GlobalAIAssistant.tsx`
- `ui-frontend/src/components/ai/GlobalChatSessionList.tsx`

---

## 3. P1：DSH 本体能力补齐

### P1-1 Subagent / Workflow / Jobs 事件投影与 UI

**执行状态（2026-11-08，主链已完成；控制动作与作业实机未做）**
- 内核：新增 **P-17** 投影（`packages/bundle/headless/src/json-stream.ts` + 编译产物 `lib/json-stream-BA-F3lfb.js`）——订阅 `subagent/start|end`、`workflow/start|phase|log|agent-start|agent-end|end`，并用 `ctx.get('jobs')`（不能直接读 `ctx.jobs`，实测会 `cannot get property "jobs" without inject`）订阅 `jobs.events`；`dispose()` 逐个释放。记录见 `dsh/patches/P-17-headless-child-workflow-jobs.patch`。
- 后端：`dsh_bridge.parse_dsh_event` 归一化 `agent_child_started/finished`、6 种 `workflow_*`、`job_event`；`ai.py` 原样下发 SSE。
- 前端：`AgentRuntimePanels.tsx`（子代理列表/状态/最后一句、工作流阶段+日志+结果、后台作业列表）+ 全局助手按会话累积并 localStorage 持久化；无事件不渲染。
- 测试：`test_p11_subagent_workflow_events.py` 4 项、`p11.agentRuntimePanel.test.tsx` 2 项通过；tsc 0。
- 实机：全量档让模型派生一个子代理，内核确实投影出 `agent_child_started`（runId/provider/childSessionId/local 全真）；该轮因子代理超过 240s 被超时终止，`agent_child_finished` 未发生（不是投影丢失）。
- 未完成：子代理中断/发消息/查看结果的控制动作（等工具网关接线）；工作流与后台作业的真模型实机跑通；刷新后从 DSH session log 重建（当前用 localStorage 持久化）。

**问题**
- 原生 `subagent` / `subagent_fork` / `workflow` / `job_*` 工具开着，但 headless 只投影主会话事件；子代理、工作流阶段、后台作业没有 UI。
- 用户看不到子代理在跑什么、不能中断/发消息、不能看工作流进度、不能 kill 作业。

**修复**
1. 新增内核补丁 **P-17：子代理 / 工作流 / 作业事件投影**：
   - `subagent` 创建 -> `agent_child_started`（id、label、status）；
   - 子代理状态变化 -> `agent_child_status`；
   - 子代理产出 -> `agent_child_result`；
   - `workflow` -> `workflow_phase` / `workflow_log` / `workflow_result`；
   - `job_*` -> `job_started` / `job_output` / `job_finished`。
2. `dsh_bridge` 归一化并转发 SSE/WS。
3. 前端：
   - `SubagentPanel`：列表、状态、中断、发消息、查看结果；
   - `WorkflowProgress`：阶段、日志、结果；
   - `JobsPanel`：后台作业列表、输出、kill。
4. 控制动作走工具网关（P0-1），不要新开旁路。

**闭环判据**
- 主 Agent 派生一个子代理 -> 面板出现 running -> done/result 可见；中断按钮真实生效。
- 工作流 3 个 phase -> 进度条/日志真实推进；结束后结果可看。
- 后台作业 -> 列表、输出、kill 可用；完成通知进入会话。
- 刷新后状态可恢复（至少从 DSH session log 重建）。

**涉及文件**
- `dsh/patches/P-17-child-workflow-jobs-events.patch`
- `backend/app/core/dsh_bridge.py`
- `ui-frontend/src/components/ai/`（新增三个面板）

---

### P1-2 MCP 预设工具与资源浏览器

**执行状态（2026-11-08，主链已完成）**
- 预设：新增第一方只读 MCP stdio 服务端 `backend/app/core/mcp_story_db_server.py`（3 工具 + resources + resource templates）；`sqlite_story_db` 不再指向不存在的模块。目录新增 `available` / `unavailable_reason`，其余三条预设如实标注「服务端未随安装包提供」，挂载请求当场中性拒绝、不拉起注定失败的进程。
- 网关：`mcp_discover_catalog` / `mcp_mount_preset` 与新增的 `mcp_list_resource_templates` 均已出现在 `/api/agent/tools/catalog`（实机 total=17）；对话路径等价的 `tools/execute` 能真挂载预设，下一轮目录出现 3 个新工具，并真实返回作品章节数据。
- 持久化：旧总线 `_mcp_add_server` 现在落盘 `mcp_servers.json`（历史上只放内存，重启即丢）。
- 内核同步：新增 `mcp_dsh_sync.sync_mcp_to_dsh()`；设置页保存/删除/连接/刷新/挂载后重渲染 `lzh-brain-rw` / `lzh-brain-full` 受管段，字节有变化才 bump 代际号；常驻内核在**下一轮开跑前**自我重建（不打断当前轮、不计崩溃自愈）。设置页用 Alert 明确「下一轮对话生效」。
- 资源浏览器：`MCPSession` 支持 `resources/templates/list`；新增 4 个 HTTP 接口（presets / resources / resource-templates / resources/read）；read 返回结构化文档视图（uri/mime/text/truncated/is_binary），前端抽屉三页签并渲染文档卡，二进制如实标注。
- 同批修复：`_auto_reconnect` 旧实现先握手后起接收循环，`initialize` 响应无人读取 ⇒ 5 次重连必然全超时；现复用 `disconnect()+connect()`，握手失败同时收掉传输层（消除孤儿子进程）。
- 测试：`test_p12_mcp_resources.py` 10 项通过（含真子进程挂载、工具真实调用、代际重载换 pid、自动重连单一路径）；MCP 回归 23 项通过；tsc 0；前端已重建。
- 证据：`docs/evidence/P1-2/result.md`。
- 未完成：真模型自然语言回合里自行选择挂载预设（受外部模型限流，同一对网关端点已用 execute + catalog + 真实工具调用等价验证）。

**问题**
- `mcp_discover_catalog` / `mcp_mount_preset` 只在旧 `AgentToolRegistry`，DSH 看不到；
- DSH 原生 `mcp-client` 只在 `full` 档注入，设置页改了配置后需要等 profile 重建；
- 没有 MCP 资源（resources / resource templates）浏览 UI。

**修复**
1. 把 MCP 预设工具接入 P0-1 网关：`lzh_tools_call` 里可调用 `mcp_discover_catalog` / `mcp_mount_preset`；
2. 设置页保存 MCP 后：
   - 触发 `dsh_profile.ensure_profile_routes` / MCP 段重建；
   - 常驻内核热重载 profile 或下一轮重建，界面明确“下一轮生效”；
3. 新增 MCP 资源面板：`list_mcp_resources` / `list_mcp_resource_templates` / `read_mcp_resource` 的 UI；
4. 资源读取结果按工具卡/文档卡展示，不直接甩 JSON。

**闭环判据**
- 对话里让 Agent 挂载一个预设 MCP -> 下一轮工具出现并真实可调用。
- 设置页新增 MCP -> 不重启软件，下一轮可用（或明确提示重启并自动重启）。
- 资源列表/读取可用；失败有中性提示。

---

### P1-3 工具结果呈现层

**执行状态（2026-11-08，主链已完成）**
- 后端：新增 `backend/app/core/tool_result_view.py`（纯函数）；DSH `tool_result` 帧新增 `view` / `result_chars` / `result_preview` / `truncated` / `exit_code` / `signal` / `error_kind`。抽不出来就留空，不补默认值。
- 前端：`TOOL_SEMANTIC_MAP` 覆盖 DSH 原生工具（bash/pwsh/read/write/edit/grep/glob/subagent/todo/goal/schedule/workflow/present/ask…）与 13 个 `lzh_*`；时间线保留结构化 view；大结果截断显示「截断」胶囊，展开区一行显示「耗时 / 截断字符数 / 完整文件路径 / 产出 / 错误类别」。T-395 的失败首行 + 退出码胶囊继续生效。
- 测试：`test_p13_tool_result_view.py` 10 项、`p13.toolResultView.test.tsx` 3 项通过；tsc 0。
- 未完成：真模型 bash 退出码 1 / read 大文件的浏览器截图（视图逻辑已由纯函数与 jsdom 用例钉住）。

**问题**
- DSH 原生工具结果只有 `status/result`，没有退出码、信号、耗时、截断、结构化视图；
- `chat-renderer` 语义表只有旧梨侧工具，`bash/read/write/edit/grep/glob/...` 落到原始名；
- 报告把这层说成“完全具备”，实际是 D1 差距。

**修复**
1. 后端 `tool_result` 增加结构化视图：
   - `exit_code`、`signal`、`duration_ms`、`truncated`、`result_chars`、`artifacts`、`error_kind`；
   - 对 `bash/pwsh`、`read/write/edit`、`grep/glob`、`subagent`、`todo_write`、`goal`、`schedule`、`workflow`、`present`、`ask_user_question` 分别给 `view`。
2. 前端：
   - 扩展 `TOOL_SEMANTIC_MAP` 覆盖全部 DSH 原生工具；
   - 工具行默认收起；失败显示错误首行 + 退出码；耗时移到展开区/轨迹；
   - 大结果折叠/预览，不刷屏。

**闭环判据**
- `bash` 返回退出码 1 -> 卡片显示退出码与错误首行；展开看全文。
- `read` 大文件 -> 截断标记 + 完整路径；不把全文塞进气泡。
- `subagent`/`workflow`/`todo` 有专属图标/标签，不是原始名。
- 单测覆盖每种 view。

---

### P1-4 会话级模型

**执行状态（2026-11-09，主链已完成）**
- 后端：`dsh_bridge._pick_model` 支持按 `(provider, modelId)` 精确选；`fallback_candidates` 增加 `provider`；`run_assistant_stream` 真正使用 `model_id/model_provider`（此前 `model_id` 形参存在但候选计算没读它，请求里的模型选择在 DSH 路径一直是失效的）。
- 后端：`/api/ai/chat/stream` 把请求体的 `model/provider` 原样交给内核桥；常驻内核在启动时钉死一条路由，**会话选的模型与常驻默认不同时改走每轮 spawn**（不拿常驻进程假装跑另一个模型）。
- 前端：`ChatSession` 增加 `model/modelProvider`；`resolveChatModel` 优先用会话记录、缺失才回落全局；模型选择器 `handleChatModelChange` 写回当前会话；新会话/分支继承当时的模型；落盘用会话模型。
- 测试：`backend/tests/test_p14_session_model.py` 3 项、`sessionModel.test.ts` 3 项通过；`npx tsc --noEmit` 0 错误。
- 真模型探针：请求 `model_id=x-deepseek-v4.1-flash, model_provider=custom`，内核候选第一项是 `custom/x-deepseek-v4.1-flash`（不是全局 agnes），并真实产出 `ok`；进程在该轮末尾以 nonzero_exit 结束（内容已产出，状态如实报错，没有伪装成功）。
- 已知限制：非默认模型会绕过常驻快路、每轮冷启动；同模型并发多会话仍共用常驻进程的一轮串行（P1-5 的多进程已具备，模型维度尚未纳入签名）。

**问题**
- 当前一个全局 active model；DSH 本体是每个 session 自己 `model/selection`；
- 两个窗口想用不同模型做不到，切换模型影响所有会话。

**修复**
1. 会话记录增加 `model/modelProvider`；`assistant_hub` 原有 `model` 字段保留（provider/reasoning_effort 未加，P1-4 先用全局助手会话闭环）；
2. 每轮 `run_assistant_stream` 真正按请求模型选候选（`_pick_model` 支持 provider 消歧）；
3. 前端模型选择器按 session 保存；新会话继承默认模型；
4. 模型路由段仍由 `_sync_profile_routes` 按本轮模型重建；非默认模型不走常驻快路。

**闭环判据**
- 会话 A 用模型 X，会话 B 用模型 Y；两条对话并发/交替可用。
- 切换会话不改变另一个会话的模型。
- 重启后每会话模型恢复。

---

### P1-5 多内核并行与 LRU

**执行状态（2026-11-08，主链已完成）**
- 进程身份只含「真正搬不动的进程属性」（profile / 工作区）；权限档改为会话属性，每轮随 P-13 `permission` 下发 —— 四档命中同一个 pid，不再互相踢（`dsh_bridge.resident_signature` / `dsh_resident`）。
- 不同 profile / 工作区各一个进程，登记表按 LRU 限额（默认 4，`LZH_RESIDENT_KERNEL_CAP`），只回收「活着且不在轮里」的；空闲回收默认 900s。
- 会话 → 权限档台账有界（`LZH_RESIDENT_SESSION_CAP` / `TTL`），跑多少会话都不会吃穿内存。
- 降级开关 `LZH_TIER_PER_PROCESS=1` 整条退回旧行为。
- 测试：`tests/test_t456_session_permission.py` 覆盖「一个进程同时服务两个不同档会话、pid 只有一个、每轮各带自己的 permission」、台账上限、进程 LRU 不碰忙进程、降级开关。真实两窗口并发流式未单独采证（协议层由该用例钉住）。

**问题**
- 单签名单内核，`async with self._lock` 单轮串行；
- 不同档/不同工作区互相踢进程；首问重复 8~13 秒冷启动。

**修复**
1. `dsh_resident` 改为按签名 LRU（2~4 个内核）；不再“换签名停掉所有其它 key”；
2. 把 `access_mode` 从签名挪到每轮 `permission`（P-13 已支持）；
3. 每个内核单轮串行不变，但不同签名可并行；
4. 资源上限、空闲回收、内存监控；超限按 LRU 回收。

**闭环判据**
- 两个不同权限档会话同时对话，不互相踢；各自流式正常。
- 首问只付一次挂载；后续复用。
- 内核数不超过上限；空闲回收日志可查。

---

### P1-6 浏览器自动化补齐

**问题**
- 梨侧只有 open/read/tabs/close；DSH 本体 browser-use 有 act/extract/observe/navigate/screenshot。
- 复杂网页任务（点击、填表、提取结构化数据、截图）做不了。

**修复（2026-11-10 实施，走 B 路径：扩展梨侧 `lzh_browser_*`）**
1. ~~评估两条路径~~ → 选 **B**：A（挂 `dsh-experimental-browser-use-stagehand-native`）要额外的模型/Stagehand 配置，且会另起一套会话，与「统一到产品内置 Chromium」冲突。
2. 新增四条动作，**全部复用既有实现**（规则 A：同质功能不新造）：
   - `browser.act` → `_browser_interact`（点击/输入/按键/滚动/等待 + 条件等待 + 前后指纹）；
   - `browser.extract` → 选择器+字段（一次 `querySelectorAll`，精确）/ 自然语言按 JSON 回填（走 `llm_helper.call_llm`）；
   - `browser.observe` → `observe_page` + `_browser_snapshot` + `_browser_assert` 合成一步；
   - `browser.screenshot` → `capture_still`（CDP 无损 PNG），落 `DATA_DIR/browser_shots` 回绝对路径。
3. `navigate` 不新增：`browser.open_url` 就是它（已带 `wait_for` 条件等待），重复造名字会让模型在两个等价入口间犹豫。
4. 权限：`act` = **WRITE**（点击/输入/回车可能提交表单或下载）；`browser.interact` 同步从 READ 抬到 WRITE —— 同一份实现不允许存在两个权限档，否则换个名字就绕过确认门。`extract/observe/screenshot` = READ。
5. 门禁与审计：`BROWSER_KERNEL_TOOL_FACE` / `api/agent.py::BROWSER_EXEC_TOOLS` / 注册表 `permission_level` 三处逐条对齐（测试比对）；动作面仅 global 档（`SUBTIER_DENY_TOOLS`），只读档按名硬拒（`READ_ONLY_EXTRA_DENY_TOOLS`），每次调用落 `tool_audit_log`。
6. 内核让位名单：`lzh_browser_act/extract/observe/screenshot` 已登记进 P-08 与本机内核三处（`lib/index.js`、`lib/types/types.js`、`src/types.ts`）。

**闭环判据（实测）**
- 「打开某网页，提取前 10 条标题为 JSON」→ ✅ `.ant-card` 抽出 4 条作品卡（JSON）。
- 「点击下一页并截图」→ ✅ 点击 `ref=e36`（作品孵化）→ `url` 变 `?tab=incubation`、`wait_satisfied=true` → 截图 94KB PNG。
- **内核链路**（真 `ToolRuntime` + 真插件 + 真门禁 + 真 Chromium，七步全通）→ ✅ 打开启动屏 → 点「启程进入工作台」→
  断言进入书架 → 抽 4 张作品卡 → 截图 203KB → 关标签；每步 `kernelGateLog=[]` 证明内核按 P-08 让位、只走一次 authorize。
- **界面**：新增四个 `lzh_browser_*` 与四个 `browser.*` 都有中文名（`p01.toolLabels.test.ts` 4 项），工具卡不会露内部名。
- 失败（登录/反爬/超时）有中性提示与可重试 → ✅ 超时/未命中返回 `success=true + wait_satisfied=false + reason`；
  「没有标签页」`no_tab`、「ref 过期」`ref_not_found` 各有独立人话；异常原文只进日志。
- 真模型（模型真实发起 `lzh_browser_act`）→ ❌ 未做，与 P1-1 同因（选中模型 agnes 失效）。

**证据**：`docs/evidence/P1-6/result.md`（含内核链路七步 + 两张截图 + DOM 断言 + 审计落库原文）

---

### P1-7 Voice Pack / 作者规则注入

**状态：第一段 + 第二段（`lzh_rules` 工具）+ 第三片（宿主内核状态债收口）+ 第四片（前端规则开关与注入回看）已完成（2026-11-11）** —— 证据 `docs/evidence/P1-7/result.md` §1–§9；P1-7 仅剩真模型 A/B 一片

已做（口径与理由都写进证据）：
- `app/core/author_rules.py`：把「作品定位（题材/标签/定位/目标读者/卖点/简介）」+「声纹约束（语气/句长/节奏/禁用语气/禁用句式/偏好与禁用词）」压成 ≤1200 字的规则块；
- 声纹按 `applicability.genre` 命中才用，**选不到只退回 `default_*`**（选错声纹比不选更糟）；
- 每轮由 `_build_env` 写入 `LZH_AUTHOR_RULES`（显式覆盖或删除，避免上一本的约定串进这一本），生成失败只记 debug、不拦 spawn；
- 插件用 `ctx.inject(['systemPrompt'])` 注册 `lzh-author-rules` 段，`text` 是**函数**（每轮现读 env）、`interpolate: false`、order 40 —— 是**system 段**，不塞用户消息；
- 验证：`test_p07_author_rules.py` 14 项 + 插件探针棘轮 1 项；真内核 `kernel-gate-harness --with-plugin` 启动无副作用，工具面仍 17 个。

第二段已做（2026-11-11，证据 §7）：`lzh_rules → author_rules.current` 工具接通五处名册
（注册表 / 网关别名 / 插件契约 / tool-face / 内核让位名单 + P-05 补丁）；`build_detail` 给出
完整明细且与 system 摘要同源；真内核 harness 证明内核让位、只授权一次；92 项 pytest +
verify_logic/verify_style 全绿。

仍缺：
1. ~~前端「本轮生效的文风/规则」展示 + 开关~~ **已完成（第四片，证据 §9）**：三面板同一颗两态开关、
   弹层回看的就是注入文本本身；孵化/全局/创作三条通道两态同权（常驻路径漏注入的缺口一并修复）。
2. 真模型 A/B **已执行**（证据 §10）：注入链路端到端生效、三轮真内核跑通（NVIDIA nemotron-3.5，
   之前唯一有额度的 custom 通道 402）；但「两本书文风差异可量化」**受模型能力限制未达成**
   （30B 小模型中文夹英文、诡语者轮未写够字数、120 字规则块牵引力不足）。探针已固化，
   换更强中文模型或补额度后一键重验（`_tmp_probe/p17_ab_probe.py`）。

**宿主内核状态债已闭环（2026-11-11 第三片，证据 §8）**：先纠正判据 ——
`--status` 的「已漂移」是逐字节比对叠加产物的结构性现象，「全绿」原本不可达；
真正的风险只有一个：`src` 被打回 rc.3、而 `lib` 是打过补丁的运行时产物，rebuild 会丢功能。
实际做法是**只补 src、lib 零改动**：`dsh_patch.py` 新增 `--sync-source`（冲突按旧块全文
唯一命中锚定、幂等靠源码 postchecks 判目标形态、派生件只读校验），修正 P-12 补丁 old 侧
基线笔误（rc.3 的 `policy: !!js "(...)"` 带引号），并让 `--check` / `--status` 的 verdict
只看源码、`--apply` 幂等跳过前校验 postchecks（不再假绿）。
`backend/tests/test_dsh_patch_sync_source.py` 6 项钉死，其中 **test_e 从纯 rc.3 源码包
重放 17 个源码文件，与宿主逐字节一致** —— 直接证明 rebuild 安全。
验收：`--check` 全部可应用、`--status` 13/13 applied、`--sync-source` 幂等零写入、
98 项 pytest + verify_logic 5/0 + verify_style 11/0。

收口后仍**刻意未做**（如实列边界，不算未闭环）：未执行 rebuild（`lib` 保持原样、零风险）；
历史补丁里的 `lib/*.js` hunk 未剥离（状态工具已不受其误导，彻底剥离是可选清理）；
`P-14~P-17` headless 投影链仍在 `dsh/patches/_wip/` 隔离；本机 `.state.json` 未重置
（保留 revert 快照引用，假绿已由 `--apply` 校验兜住）。

**修复**
1. 在 DSH prompt 组装前注入：
   - 当前作品 Voice Pack（文风、句长、意象、禁忌）；
   - 作者偏好/规则（来自设置）；
   - 当前作品关键设定摘要（不是全文）。
2. 注入位置：system 增强块或 `lzh_rules` 工具；不要塞进用户消息冒充用户。
3. 前端显示“本轮生效的文风/规则”，可开关。

**闭环判据**
- 两本不同作品对话，回答文风/禁忌明显不同。
- 关闭 Voice Pack 后恢复默认人设；开关真实生效。
- 注入内容可回看（轨迹/设置），不是隐形。

---

### P1-8 轨迹 = 会话账本

**状态：第一片 + 第二片已完成，P1-8 闭环（2026-11-11）** —— 第二片：查询/导出 API
（`GET /api/agent/ledger/{chat_session_id}` 聚合视图 + `/export` 原样 JSON 下载，agent.py）、
聚合视图 `session_ledger.aggregate`（连续 thinking_delta/text_delta 聚成段，其余原样成行，8 项测试）、
前端账本页头「内核原样账」入口 + 导出按钮（SessionLedgerView，三面板接线：全局=会话 id、
创作=aiSessions 当前会话、孵化=项目级键 `incubation-{project_id}`——孵化通道的
chat_session_id 透传一并补齐）。第一片：`app/core/session_ledger.py`
（独立库 `data/session_ledger.db`，kind 两套形态归类：内核 stdout 流形态 session/text_delta/
tool_call… + 词汇表形态 user/message…；单条 64KB 截断打标；append 全兜底不反噬对话；
无主会话拒绝）。挂点：`run_assistant_stream` 每条内核 NDJSON **原样**投影（独立于
debug_events）。测试 6 项（`test_p18_session_ledger.py`）+ 真内核端到端验证
（单轮 624 条原始事件落库、kind 分布正确、text 事件可取完整正文）。
~~仍缺：HTTP 查询 API、前端「轨迹」分两页、导出、delta 聚合视图~~ 全部完成（第二片）。
边界：孵化面板 AICopilotPanel 的 3 处接线落在工作区（该文件由并行会话整文件重写中，本笔不提交，
随其入库后生效）；其余全部入库。闭环判据对照：账本页默认按轮展示（T-442 已有）+ 内核原样账
（与 session log 逐条对应）+ 详细日志（业务审计，保留）+ 导出 JSON。

**问题**
- 现在“轨迹”是业务审计台账（REQUEST_RECEIVED / QUALITY_GATE_*），不是 DSH 的会话账本；
- 用户看不到“模型这一轮实际收到什么、回了什么、用了哪个模型/工具”。

**修复**
1. 新增会话账本表：`seq / kind(system,user,context,compacted,message,tool,subtool) / input / output / thinking / model / tokens / time`；
2. 从 DSH session log / NDJSON 投影；
3. 前端“轨迹”标签分两页：会话账本（默认）/ 业务审计（保留但改名）；
4. 支持导出。

**闭环判据**
- 打开轨迹能看到本轮 system/context/user/assistant/tool 的完整账；
- 与 DSH session log 对得上；
- 业务审计不再冒充会话账本。

---

### P1-9 快捷键注册表

**状态：闭环（2026-11-11）** —— 主体 T-473（11-05）交付注册表唯一真源 + 设置页改键/冲突拒绝；
本日收尾补齐修复清单点名的迁移：①`scope` 作用域字段（global/panel/editor/approval，
冲突检测只判同 scope，跨 scope 允许同默认键）；②组件级动态动作 `useRegisterShortcutHandler`
（注册/注销/返回 false 让位）；③派发契约升级：消费才 `preventDefault`（按钮让位等默认行为保得住）、
返回 false fall-through 到下一条同键位条目；④四处迁移：Ctrl+K=助手开关（global）、
Ctrl+F 双条（panel=全局助手 / editor=创作面板，抽屉开着先到，修掉「双开两个搜索」）、
Ctrl+S=章节保存（editor）、Enter/Esc=审批（approval，模态优先——修掉「deny 同时关抽屉」双触发）；
⑤源码扫描扩展到四个迁移文件（防回潮）。**裁量如实**：BrowserEngine 的浏览器内 Ctrl+F
（嵌入式 webview 域内交互）与 reader 系局部键不迁移；「队列发送」经查没有现存键盘监听
（MessageQueue 是按钮操作），无可迁移、不发明新键。顺带：ensureListener 自足挂载
（动态注册不依赖 MainLayout）、validateCombo 放行 Enter/Escape（不产生文字输入）、
t398 存量红补 mock。

**问题**
- 本体有统一 `shortcuts` 注册表（固定键 + 可配置命令键 + 作用域）；
- 产品各组件自己 `document.addEventListener`，键位写死，冲突/重复。

**修复**
1. 新增 `useShortcuts` / registry：作用域（global / panel / editor / approval）、默认键、可配置；
2. 迁移现有：Ctrl+K、Ctrl+F、Ctrl+S、Enter/Esc 审批、队列发送；
3. 设置页快捷键管理；冲突检测。

**闭环判据（2026-11-11 核验全过）**
- 设置页可改键并生效；刷新后保留。✅（shortcutsSection/migration 端到端用例：录制→落盘→rehydrate→按下去走动作）
- 审批卡 Enter/Esc 不与全局冲突。✅（approval scope 模态优先；t393 15/15；派发用例钉「审批激活时 Escape 截停不漏给助手」）
- 无重复监听/双触发。✅（源码扫描扩到 4 个迁移文件；双开搜索与双触发 Esc 均由 scope+fall-through 修复并有回归钉）

---

## 4. P2：DSH 本体扩展能力（按需开启）

| 编号 | 能力 | 修复 | 闭环判据 |
|---|---|---|---|
| P2-1 | 持久终端 `terminal_*` | 启用 `tool-terminal` + PTY backend；工具网关暴露；UI 终端面板 | 打开终端、执行、读输出、发信号、关闭；owner 隔离 |
| P2-2 | LSP | 启用 `tool-lsp` + `lsp-stdio`；仅代码项目 | goToDefinition/findReferences/hover 可用；无 provider 时返回 `LSP_UNAVAILABLE` |
| P2-3 | PTC `run_code` | 启用 PTC 模式；沙箱与嵌套调用门禁 | TS 程序可编排工具；嵌套调用逐条过门禁；超时/取消 |
| P2-4 | Agent Team | 启用 experimental agent-team；UI 团队面板 | spawn/teammate/task board/wait 可用；不影响单代理 |
| P2-5 | Ralph | 启用 tool-ralph；UI 轮次/结果 | 固定目标多轮 fresh agent；轮次上限；结果回收 |
| P2-6 | session-query | 启用 5 个只读工具；UI 查询 | 会话事件搜索/读取/追踪；权限按会话 |
| P2-7 | computer-use | 接入 DSH computer-use 或产品桌面自动化 | 打开应用/点击/输入/截图；高风险动作确认 |
| P2-8 | worktree | 启用 create_worktree | 分支/工作区创建；不影响当前工作区 |
| P2-9 | plugin_manager / plugin_market | 接 DSH 插件管理/市场；设置页 | 列表/启用/安装/卸载；权限确认；供应链风险提示 |
| P2-10 | ACP / API gateway / SDK | 评估是否需要对外 Agent 协议 | 外部客户端可连；鉴权/会话/事件 |

**注意**：这些是 DSH 本体“可选/扩展”能力，不是默认产品必需。若目标是“完整 DSH 本体”，逐项按上表接；若目标是小说创作，可只做 P2-1/2-3/2-7。

**进度注记（2026-11-12，用户裁定「十项全装」）**

| 编号 | 状态 | 依据 |
|---|---|---|
| P2-1 | 门禁闭环 / 完整动作链待验 | 六个 `terminal_*` 已装且模型可调；三档门禁矩阵 + 35 项回归；真 LLM 实证 `terminal_list` 与 `terminal_open`。完整五步链、跨 agent owner 隔离未实跑（模型编排质量 + Windows 上内核组合测试 skip）。见 `docs/evidence/P2-1/result.md` |
| P2-6 | 已闭环 | `lzh_session_ledger` 桥工具（list / read，512KB 返回预算） |
| P2-8 | 已闭环 | `lzh_worktree_list` 桥工具（只读）；建 / 删树走 full 档原生 bash + 门禁 |
| P2-2 / 2-3 / 2-4 / 2-5 / 2-7 / 2-9 / 2-10 | 批 C / D 待接 | — |

批 B 已把 terminal / session-search / worktree 三个可选 bundle 写进**仓库模板**并实证原生工具可达；
permission 预设不匹配、额度不足不触发回退、DSH_HOME 分歧、中文 Windows 链接解码等环境缺陷已修，
证据见 `docs/evidence/P2-B/result.md`。

---

## 5. P3：视觉与交互对标

### P3-1 先做路线决策（不决策就无法“视觉闭环”）

| 路线 | 做法 | 优点 | 代价/风险 |
|---|---|---|---|
| A. 嵌入 DSH Web GUI | 新增“Agent 工作台”页，嵌 DSH Web UI（3080）或复用 DSH client 包 | 视觉/功能最接近本体 | 品牌名/主题/权限/鉴权要处理；T-181 明确禁止 iframe/3080，需要用户改口径 |
| B. 复刻 DSH 视觉语言 | 在现有自研外壳里按 DSH 组件复刻 goal/schedule/subagent/workflow/jobs/todo/trajectory/shortcuts | 保留梨最好食品牌与三面板工作台 | 工作量大；永远不是像素级一致 |
| C. 明确不追求本体视觉 | 保留自研界面，只对齐交互语义 | 成本最低 | 不能再声称“视觉具备 DSH 本体” |

**建议**：如果用户要“DSH 二开和都要有”，选 **B**：保留产品外壳，但把 DSH 的“Agent 工作台”元素补齐；不嵌 3080，避免品牌与安全风险。

### P3-2 必须补的视觉/面板

| 面板 | DSH 本体对应 | 产品现状 | 目标 |
|---|---|---|---|
| Todo | `ui-todo` / todo_write 渲染 | 只有 Markdown task list | 顶部 checklist + 进度 |
| Goal | `ui-goal` | 无 | 目标 chip + 暂停/恢复 |
| Schedule | `ui-schedule` | 无 | 定时任务抽屉 |
| Subagent | `ui-subagent` | 只有 step 文案 | 子代理列表/状态/中断 |
| Workflow | `ui-workflow-run` | 无 | 阶段进度/日志 |
| Jobs | `ui-jobs` | 无 | 后台作业列表/输出/kill |
| Plan | `ui-plan` | 自研面板，非本体 | DSH plan review 卡 |
| Deliverables | `ui-deliverables` | 自研画布 | 保留，补内容预览 |
| Trajectory | `ui-trajectory` | 业务审计 | 会话账本 |
| Tool rows | `ui-tool` | 自研卡片 | DSH 语义/退出码/默认收起 |
| Shortcuts | `shortcuts` | 组件自监听 | 注册表 + 设置页 |
| Plugin manager/market | `ui-plugin-manager/market` | 无 | 设置页 |

### P3-3 视觉验收矩阵

| 验收项 | 方法 | 通过标准 |
|---|---|---|
| 三面板布局 | Playwright 截图 | 与设计稿/DOM 断言一致 |
| 工具卡 | 截图 + DOM | 默认收起、失败首行、退出码、展开全文 |
| 审批卡 | 键盘/截图 | Enter 允许 / Esc 拒绝；焦点安全 |
| Plan/Ask | 截图 + 事件 | 卡片与真实事件同步 |
| Todo/Goal/Schedule | 截图 + 刷新 | 状态恢复 |
| 轨迹 | 截图 + 数据 | 与 DSH session log 对齐 |
| 主题 | 深/浅/系统 | 无硬编码颜色；`verify_style.py` 通过 |
| 响应式 | 窄屏 | 侧栏退 rail；面板不裁切 |

---

## 6. 验收矩阵（修复后必须逐项跑）

| 层 | 命令/方法 | 通过标准 |
|---|---|---|
| 类型 | `cd ui-frontend; npx tsc --noEmit` | 0 错误 |
| 样式棘轮 | `python verify_style.py` | 无新增硬编码颜色/z-index |
| 逻辑棘轮 | `python verify_logic.py` | 无新增空 catch |
| DSH 单测 | `cd backend; python -m pytest tests/test_dsh_*.py -q` | 全绿（以实际收集数为准，不写死 106） |
| 工具网关 | 新增 `tests/test_dsh_tool_gateway.py` | 目录/执行/权限/审计 |
| Plan/Ask | 新增 `tests/test_dsh_plan_ask.py` | 问答/批准/继续/超时 |
| 流式 | 新增 `tests/test_dsh_true_stream.py` | 首字/增量/停止 |
| Fork | 新增 `tests/test_dsh_session_fork.py` | 分支上下文/独立 |
| 上下文 | 新增 `tests/test_dsh_context_dedup.py` | 10 轮不重复 |
| 实机 e2e | Playwright（三入口 + 停止 + 插话 + fork + plan + todo） | 截图 + DOM 断言 |
| 内核工具面 | `node apps/cli/lib/bin.js --profile lzh-brain-full --dump-config` | 工具提供方数量/启用项符合清单 |
| 视觉对照 | 截图矩阵 | 与 P3 目标逐项对照 |

**证据落盘要求**：
- 每个 P0 项一个目录：`docs/evidence/<ID>/`，含 `result.md`、截图、日志、测试输出。
- 没有证据目录 = 未完成。

---

## 7. 建议执行顺序

1. **第 1 批（内核真闭环）**：P0-4 上下文去重 → P0-5 真流式 → P0-6 真中断/插话 → P0-3 Plan/Ask。
2. **第 2 批（工具全量）**：P0-1 工具网关 → P0-2 Skills → P0-7 Todo/Goal/Schedule。
3. **第 3 批（质量与分支）**：P0-8 守卫 → P0-9 人设 → P0-10 fork。
4. **第 4 批（DSH 本体补齐）**：P1-1 子代理/工作流/作业 → P1-2 MCP → P1-3 结果呈现 → P1-4/5 模型与并行 → P1-6/7/8/9。
5. **第 5 批（视觉）**：P3-1 决策 → P3-2 面板 → P3-3 验收。
6. **第 6 批（扩展）**：P2 按需。

---

## 8. 明确不做 / 暂缓（防止范围失控）

- 不把 153 个内部提示词模板全部暴露给模型；只暴露 `skills/.dsh_catalog.json` 精选。
- 不同时保留“旧 AgentToolRegistry 工具循环”和“DSH 工具循环”两条生产链路；必须单一路由，避免双执行/双审计。
- 不把“前端有卡片”当成闭环；没有真实事件/持久化/失败路径的一律不算。
- 不用假截图、假测试、硬编码返回值通过验收。
- 不在未确认视觉路线前承诺“DSH 视觉完全一致”。

---

## 9. 与旧审计报告的关系

`ai_agent_comprehensive_audit_ledger.md` 中的以下声明不再作为验收依据：

- 48 项 36/6/6 的统计（正文实际 40 行 38/2/0）；
- “106 项 DSH 测试 100% 通过”（实际 `-k dsh` 可收集 262 项）；
- P1/P2 六张实机截图（工作区与 `.dsh-probe` 内未找到）；
- `invoke_subagent` / `mcp_discover_catalog` / `mcp_mount_preset` 已进 DSH（实际只在旧 `AgentToolRegistry`）；
- Plan Mode / Todo / Subagent / MCP / Skills / CLI 禁用等“已闭环”声明（逐条见本清单问题段）；
- `DiffViewer` / `Ctrl+K` 内联编辑 / Mermaid / 3D 聊天小部件等文件或行为。

本清单以“代码 + 实机 + 测试”为准；旧报告仅保留“启动器修复、tsc 0、三入口走 DSH、审批/产物/引用/记忆若干可用件”等已核实的部分。

> **T-486 追补（2026-11-10 16:25）**：本机可用的真模型已确认两条 ——
> `nvidia/nemotron-3.5-lightning-30b-a3b`（云端、status=ok、约 91s）与
> `ollama/qwen2.5:7b`（本地、三工具全成功但 300s 才收尾）。用到本地模型时注意两条前提：
> ① tag 需存在（本机用 `ollama cp qwen2.5:latest qwen2.5:7b` 建的）；
> ② ollama 默认 `num_ctx=4096` 撑不住本项目约 1.98 万 token 的系统提示，必须把该 tag 的
> `num_ctx` 调到 32768（已做），否则首轮就 `CONTEXT_WINDOW_EXCEEDED`。
> 另外三处路由口径已修（引号剥离 / 本地端点占位 apiKeyEnv / ollama 补 `/v1`），详见
> `docs/evidence/T-486/result.md` §7。
