# @lzh/lzh-plugin

梨最好食 的插件。三半：

| 半边 | 文件 | 作用 |
|---|---|---|
| 服务端 | `lib/index.js` | 把领域工具注册进工具表；**每个工具 execute 前先 `POST /api/agent/authorize` 过梨最好食门禁**，拒绝即零副作用 |
| 客户端（座位宿主） | `src/*.js` → `lib/client.js` | 占 `sidebar` 座位（priority -1）、重新声明并渲染 8 个子座位；保留原来的 `shell.overlay` 门禁角标 |
| 客户端（我们自己的界面） | `src/island/island19.jsx` → 内联进 `lib/client.js` | React 19 岛屿：我们自己的组件跑在独立 root 上（宿主页面是 React 18） |

## 为什么是「座位级壳反转」

- 抢 `root` 会顶掉 AppFrame，连带把第三方 UI 插件的座位一起孤立（T-095 实测）⇒ 只动 `sidebar`。
- 光用 `priority:-1` 顶掉侧栏会**把第三方插件的界面一起弄消失且不报错**：`sidebar` 的 8 个子座位
  是原侧栏插件声明的，它被遮蔽后声明跟着塌，第三方的 `sidebar.panellist` 注册被静默丢弃。
- 所以必须三件一起做（缺一不可）：
  1. profile 里 `disabled: ui-sidebar`（子座位只能有一个声明者：`ui-slots/src/index.ts:1245-1250`；
     不卸载就重复声明 ⇒ 整页白屏）；
  2. 我们的 `sidebar` 注册里**重新声明那 8 个子座位**（`src/client.js:18-27`）；
  3. 我们自己**按契约把 8 个子座位渲染出来**（`src/sidebar.js`），并保留 `<nav>` 结构。

## 三个契约常量（踩了就静默失灵）

| 契约 | 位置 | 说明 |
|---|---|---|
| `<nav>` 必须在列容器里 | `src/sidebar.js:193` | 第三方插件用 `closest("nav")` + `nav.after()` 把侧栏区块插进来；没有 `<nav>` 它就静默消失 |
| `size` 是载荷：16 宽栏 / 18 窄轨 | `src/sidebar.js:135,159` | 第三方插件用 `size < 18` 判断"现在是不是宽栏"，传错就整块不渲染 |
| 列表座位要 `{ only: id }` | `src/sidebar.js:159` | 否则所有面板图标叠进同一格 |

## 构建

```bash
node dsh/lzh-plugin/build.mjs      # 或 cd dsh/lzh-plugin && npm run build
```

产物只有 `lib/client.js` 一个文件：

- 宿主半边用 esbuild 打成 CJS，再套上内核要求的闭包工厂外壳
  （`window.__ModuleLoader__.load({ id, factory: (require) => ... })`，外部依赖只能走注入的 `require`）；
- React 19 岛屿（含它自己那份运行时）打成 IIFE 文本**内联**进去 —— 内核只把插件的 `./client`
  产物读成 combo 脚本下发，运行时取不到同目录的其它静态文件。

两条必踩的坑：

1. **pnpm 对 `file:` 依赖是复制不是链接**：装进 profile 的是副本，改完源码不重建就是旧代码。
   验证脚本用 junction（`mklink /J`）并把已有的联接/副本先删后建。
2. **内核按启动时的 rev 供给客户端产物**：改完必须重启内核进程，热改无效。

## 一键验证

```bash
sh dsh/lzh-plugin/verify-ui.sh
```

它做：清端口（3080/5201）→ 构建 → 落 profile（`lzh-ui`，模板在 `profile/`，用 junction）
→ 起内核 → Playwright 抓 5 张截图 + 跑断言 → 收进程。退出码 0/1。

断言共 10 条：A1–A5（5 条验收）、A6（glyph size 16/18）、S0（座位自检）、S1（控制台卫生）、
S2/S3（遮罩轮询关闭 + 收尾仍为 0 层）。**关遮罩是幂等轮询、每次点击前都清一次**（模态会晚到，
只关一次会偶发卡住）；断言允许重试但不放宽谓词。`LZH_UI_PROFILE` 可换 profile（验"首次启动"用）。
最近一次：首启 + 连跑三遍均 10/10、退出码 0。

截图与 DOM 证据写到 `G:\梨最好食\.dsh-probe\t102\`（可用 `T102_OUT` 覆盖）。

可用环境变量：`DSH_SRC` / `DSH_HOME` / `T102_OUT` / `NODE`。

## 助手路径（lzh-brain）

`profile-brain/` 是**助手聊天路径**那个 profile 的仓库模板（唯一真源），脚本把它连同受管
路由段一起落到 `$DSH_HOME/profiles/lzh-brain`。与 `profile/`（界面验证用）、
`profile-kernel/`（内核工具面验证用）的区别：

| | lzh-ui（`profile/`） | lzh-tools（`profile-kernel/`） | lzh-brain（`profile-brain/`） |
|---|---|---|---|
| 用途 | 侧栏/岛屿界面验证 | 内核工具面联调 | **用户聊天**（`dsh_bridge.DEFAULT_PROFILE`） |
| 工具面 | 只开 UI 座位 | 我们的 5 个只读工具 | 我们的 5 个只读工具 |
| 路由段 | 无 | 受管（dsh_profile 生成） | 受管（dsh_profile 生成） |

挂载方式：`package.json` 的 `dsh.profile.bundles` 放 `@lzh/lzh-plugin`（插件自带一层
`cordis.patch.yml` 做 insert），因此 profile 的 `cordis.patch.yml` **不再**写
`- id: lzh-plugin`；插件目录是 `node_modules/@lzh/lzh-plugin` 的 junction，脚本幂等创建。

```bash
sh dsh/lzh-plugin/verify-brain.sh      # 退出码 0/1，证据写到 G:\梨最好食\.dsh-probe\t117\
```

它做：落 profile（模板 → 受管路由段，验幂等）→ `--dump-config`（插件在册 + 17 个原生
提供方逐条 `disabled=True`）→ 起后端（`ASSISTANT_ENGINE=dsh`，端口 8010，不抢用户 8000）
→ 四项能力闸门 → **真内核子进程**跑放行/被拒两类用例（审计行 + 零数据访问）
→ 门禁探针（写工具不放行）→ 收尾把 `ASSISTANT_ENGINE` 恢复成不设置并跑一条 legacy 冒烟。

已知边界（不是闸门漏洞，是"还没做"）：

- HTTP 路径的内核子进程**不带** `LZH_SESSION_ID`（`dsh_bridge._build_env` 只传 `LZH_PROFILE`），
  所以那条路的审计行 `session_id` 为空，只能按自增 id 定位；
- 低档（孵化/创作）缺 `LZH_NOVEL_ID` 会话事实 ⇒ 一律被判"无可验证项目归属"而拒绝（宁拒不误读）；
- 写面还没进内核：没有确认回调，`tool-face.json` 的 `write_tools` 必须保持空。

## 人设闸门（T-128）

内核的默认人设是 `You are a coding agent powered by the {{model}} model.`，再在前面加一句
自报家门的身份句；而本项目里内核的工具面只有 5 个只读领域工具（shell / pwsh / fs / web 全关）。
**人设与实际能力不符**会让模型按"编码智能体"的方式说话、许诺改代码与跑命令，并把底层框架名
从模型嘴里漏出去（界面扫描拦不住——它不在界面上，在回答里）。

覆盖方式（只改我们自己的 profile，不动 `packages/**`）：`profile-brain/cordis.patch.yml` 与
`profile-kernel/cordis.patch.yml` 里的 `③ 人设` 段——

| 键 | 值 | 作用 |
|---|---|---|
| `system-prompt.includeHarnessIdentity` | `false` | 去掉内核那句固定身份（`harness:identity`，只有这一行） |
| `system-prompt.personaPrefix` | 梨最好食的写作助手 | 换掉"编码智能体"人设，写明它**没有**哪些能力 |
| `system-prompt.includeRuntimeContext` | `false` | 不再喂 `file policy: workspace-write` / `approval: ask` 这类"你有一台开发机"的事实 |
| `agent-instructions.maxBytes` | `0` | 不再按子进程 cwd 把内核仓库的 AGENTS.md 当指令注进去 |

被替换掉的原始条款只有两行（身份句 + personaPrefix），**没有**第三方安全条款被删——替换前的
system prompt 原文就是这两行（`verify-persona.sh` ④ 的桩记录留了证据）。

### 基线策略（人设闸门 = 硬闸门，不是建议）

`dsh/lzh-plugin/persona-baseline.json` 是唯一真源：禁词表、人设标记、工具面清单、已知残留。
判定器 `tools/persona-assert.py` 只读它，不写死词表。

```bash
sh dsh/lzh-plugin/verify-persona.sh              # 全套：dump-config + 桩 + 反向验证 + 真模型两问
sh dsh/lzh-plugin/verify-persona.sh --no-real    # 无网络/无 key：只跑确定性层
sh dsh/lzh-plugin/verify-persona.sh --revert-check  # 反向验证：把默认人设放回去，判红才算过
sh dsh/lzh-plugin/verify-persona.sh --real-task  # 追加"帮我看看我这本书的大纲"（需后端在 LZH_GATE_URL）
```

退出码 0/1，证据写到 `G:\梨最好食\.dsh-probe\t128\`（`T128_OUT` 可覆盖）。它是**棘轮**：

- 系统提示词里出现禁词、人设标记缺失、工具面不再是那 5 个只读工具、AGENTS.md 又被注入
  ⇒ 任一命中即红；
- 反向验证每次真跑（`--patch` 覆盖回默认人设）⇒ 闸门必须红，否则脚本自己判失败——
  一个永远绿的闸门等于没有闸门。

与人设配套的事实断言由 `verify-brain.sh`（工具面 + 门禁 + 审计）与 `verify-tools.sh` 各自守着；
品牌侧（界面）由 `verify-brand.sh` 守着。**三者互不替代**：品牌闸门扫界面文案，人设闸门扫模型输入与回答。

## profile（T-165 / D-23：生产只留 brain + tools）

**生产 profile 只有两条线**，产品改动只许落这两个：

| 用途 | profile | 仓库模板 | 谁在用它 |
|---|---|---|---|
| 助手大脑（默认入口） | `lzh-brain` / `lzh-brain-rw` / `lzh-brain-full` | `profile-brain/` / `profile-brain-rw/` / `profile-brain-full/` | `dsh_bridge.run_assistant_task`（按权限档选那一份） |
| 工具面 | `lzh-tools` | `profile-kernel/` | `dsh_bridge.run_dsh_task` 的工具面切片 |

三档 = 同一套闸门在不同权限档下的三种允许集（对照表见 `docs/改造执行方案.md` §13.9.1）：

| 档位 | profile | 允许什么 |
|---|---|---|
| `read_only` | `lzh-brain` | 只读观察 + 只读联网；写面必须空 |
| `workspace_write` | `lzh-brain-rw` | 工作区内可写（文件/终端/作业/子 agent/工作流/目标/计划模式）；终端需配工作区；MCP 仍拒 |
| `full` | `lzh-brain-full` | 原版能力全开（17 个原生提供方 + 写面 + MCP） |

### 验证/测试用 profile —— 勿放产品改动

下面这些**不是**生产面，改它们不会改变产品行为，产品需求也不许落在这里：

| profile / 目录 | 用途 |
|---|---|
| `lzh-ui` / `lzh-ui-fresh` / `lzh-ui-spike` / `t119-stock`（模板 `profile/`） | DSH Web GUI 插件切片验证（侧栏接管、品牌/商业下线取证） |
| `lzh-app` | 早期"助手/生产"占位 profile（**已作废**：生产是 brain + tools） |
| `lzh-blank` / `lzh-spike` / `lzh-spike-cli` | 空白/探针基线：复现「内核起得来但零工具」这类退化 |
| `lzh-brain-probe` / `lzh-plugin-verify` / `lzh-headless` / `dual` / `headless` | 取证副本与对照 profile，只用于跑验证脚本 |

> 依据：T-157 审计发现 8 条品牌/商业下线全落在没人用的 `lzh-ui` 上，而生产 `lzh-app` 一条没有；
> DSH Web GUI 也不在产品启动链路里（`ui-frontend` 无 iframe / 3080 引用）。
> 那 8 条在生产面的处置逐条写在 §13.9.1（商业删 / 品牌改文案 / 功能恢复或由产品侧原生实现）。

### 验证用 profile 模板（`profile/`，落到 `$DSH_HOME/profiles/lzh-ui`）

```yaml
- id: ui-sidebar
  disabled: true          # 必须：否则 8 个子座位重复声明 = 白屏
- insert:
    - id: lzh-plugin
      name: '@lzh/lzh-plugin'
```

**不要**把它打到 `lzh-app` 上（那是助手/生产用的 profile）。

## 环境变量（服务端半边）

| 变量 | 默认 | 作用 |
|---|---|---|
| `LZH_GATE_URL` | 无（**必须由宿主注入**） | 门禁地址。T-130 起由 `dsh_bridge` 在 spawn 时按后端实际监听地址注入（`LZH_BACKEND_URL` / `LZH_BACKEND_PORT` / `uvicorn --port` / `API_PORT`）；缺了不猜端口，工具调用直接 fail-closed 并把地址与失败原因写进 stderr |
| `LZH_PROFILE` | `lzh-assistant` | profile 名，决定档位（后端映射，不接受请求体传 tier） |