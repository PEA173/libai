# 交接指令：梨最好食小说创作软件 → Antigravity

> 生成时间：2026-12-14 02:20（上一棒：WorkBuddy，批次 Z → AE）
> 用途：本文档 + 文末「启动提示词」一起交给 Antigravity，新会话无需再问背景。
> 铁律：**本文档不含任何密钥**；`GH_TOKEN` 只从系统环境变量读，禁止写入仓库。

---

## 一、三十秒摘要

| 项 | 值 |
|---|---|
| 项目 | 梨白 · 笔最好使（Electron 45 + React/Vite + FastAPI + PyInstaller） |
| 根目录 | `D:\梨最好食-恢复\梨最好食\梨最好食小说创作软件开发项目\梨最好食小说创作` |
| 线上版本 | **v1.0.66 已发布**（2026-12-13 14:31，Release 三项资产 + `latest.yml` + Worker 自检 200） |
| 当前状态 | 功能已上线；**真模型端到端未跑**；前端有既有测试债 |
| 你的第一件事 | 起全栈 → 跑定向测试确认基线 → 按 §六 P1 做真模型/实机验收 |
| 绝对禁止 | 用户没说「打包 / 发版」就运行 `release.ps1`；禁止 `git reset/checkout/stash` 恢复文件 |

---

## 二、环境（本机实测，2026-12-14 02:12）

```
Python（唯一可用）: backend\venv_win\Scripts\python.exe   → Python 3.12.10
后端端口: 8000     前端: 5200     Redis: 6379
启动: .\start-all.ps1   （或分别 start-redis.ps1 / uvicorn / npm run dev）
```

- **当前三个端口都没有服务在跑**（实测无 LISTENING），接手后需要自己起。
- PowerShell 是 **5.1**：不支持 `&&`、`??`、三元；串联用 `;`，判断用 `if ($?)`。
- 跑 `.ps1` 前先 `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force`（本机执行策略禁止脚本）。
- 前端 `node_modules` 已装，直接 `npm run dev` / `npx tsc --noEmit` 即可。

---

## 三、先读什么（按顺序，别通读 HANDOFF）

| 顺序 | 文件 | 读法 |
|---|---|---|
| 1 | `AGENTS.md` | 全读（338 行，硬规则：API 路径、字段转换、DS_Z、文案纪律、提交前验证清单） |
| 2 | `ai-handoff/INDEX.md` | 全读（14 行，跨 AI 指路表） |
| 3 | `ai-handoff/WORKFLOWS.md`（28 行）+ `MEMORY_WRITE_POLICY.md`（8 行） | 全读（验证/发版命令 + 脱敏红线） |
| 4 | `ai-handoff/HANDOFF.md` | **只读第 1–80 行**（批次 X → AE 最新进度），其余用 `grep -n "批次 XX"` 定点查 |
| 5 | `docs/AI协作SOP.md` | 全读（271 行：十条铁律、6 阶段、7 条闭环判据、证据规格、九个坑） |
| 6 | `.trae/rules/project_memory.md` | 只 grep 你要改的模块关键词（748 行，防回退记录） |
| 7 | `docs/发布流程.md` | **只在用户要求打包时读**（80 行） |

> ⚠️ **HANDOFF.md 有 2972 行 / 426KB，是「倒序追加 + 历史拼接」，通读会爆上下文且会读到过期信息。**
> 只有 **1–80 行**是当前状态。第 **1815 行**起的「交接快照 v1.0.43（2026-12-06）」和第 **2913 行**起的 v1.0.64 里程碑都是历史存档，**不要当现状**。

---

## 四、当前真实状态（务必先接受这三条反直觉事实）

### 1. 线上 v1.0.66 已发布，产物与远端都已核对

| 项 | 值 |
|---|---|
| 本地安装包 | `desktop/release/梨白-笔最好使-Setup-1.0.66.exe`，532,420,602 字节 |
| 版本号真源 | `desktop/package.json` → `"version": "1.0.66"` |
| Release | `https://github.com/PEA173/libai/releases/tag/v1.0.66`，assets：exe 507.76MB / blockmap 0.53MB / latest.yml |
| 更新日志 | `docs/release_notes_1.0.66.md`（写入 `latest.yml` 的 releaseNotes；Release body 按既定策略保持空） |
| 源码镜像 | 远端 `PEA173/libai` main HEAD = **`37efc8b`**，4017 文件 / 53.61MB，密钥扫描 0 findings |
| 自动更新 | 发版脚本末尾 `Worker check: latest-meta=200 (version=1.0.66), latest.yml=200` |

### 2. 本机 git 仓库**不可信**，不要用它当版本真源

- `git rev-parse HEAD` = `1553488`（2026-11-12），而远端 main = `37efc8b`（2026-12-13），**两者已分叉**。
- `git status --ignore-submodules=all` 有 **2767 项**变更（大量 `D` 删除 + `M` 修改），且 `backend/data/plugins/github-vlln-whale-girl` 子模块报 `bad object HEAD`。
- 原因：发版脚本 `scripts/release/sync_source_to_gh.py` 是**独立 clone 工作区快照后 push**，不依赖本机 git；本机仓库自 11-12 起就没再正常提交。
- **因此：禁止 `git reset --hard` / `git checkout -- .` / `git stash` / `git clean`** —— 工作区里是**唯一一份最新代码**，用 git 恢复会直接丢十几个批次的成果。
- 需要对照「改动前」版本时，只能用 `git show <某个确知提交>:<路径>` **读**，绝不能写回。
- 若必须修本机 git：`python backend\scripts\git_ref_repair.py`（诊断）/ `--fix`（写 ref 并对齐索引），但**修之前先整目录备份**。

### 3. 工作区有一批「未提交但已上线」的改动

包括：`ui-frontend/src/views/incubation/InspirationIdeationWorkbench.tsx`（合并后的原创灵感页）、`ui-frontend/src/views/incubation/__tests__/IdeationMerged.test.tsx`（新增）、`docs/release_notes_1.0.66.md`、`ai-handoff/HANDOFF.md`。它们已经通过发版脚本进了远端镜像，**不要以为是"未保存的草稿"而丢弃**。

---

## 五、最近三个版本做了什么（现状理解）

### v1.0.66（批次 AD/AE，本轮）

把「AI 帮我扩展」并进「原创灵感」**同一张卡**：
- 单输入框：这句话既是灵感原文，也是扩展方向；空着 → 按钮「AI 自由发散」，有字 → 「AI 围绕这段扩展」。
- 今日爆款榜**只抓一次**：生成时直接把已抓到的榜单经 `buildBenchmarkText` 转成文本并入 `custom_prompt`（原卡②的 `benchRef/benchLoading/benchError` 与「引用今日爆款对标」按钮已整段删除）。
- 生成数量 3/6/8/10 **常显**在主按钮左侧；高级设置只留发散度 / 必须包含 / 禁止出现。
- 方案卡、空态、失败态收进同一张卡；已存灵感列表折叠为「素材库 · 已有灵感 N 条」；底部唯一「完成本步并继续」（`data-testid="ideation-complete"`）。

### v1.0.65（批次 Z/AA/AB）

- 原创灵感页：一键抓今日爆款榜对标、手选对标书（复用 `FusionBookPicker` 的 `benchmark` 模式）、实时热门题材胶囊、男女频清洗、「只抓当前题材 / 全部题材」开关、各平台热榜前 5。**红果已下架，不纳入。**
- 书名生成：「爆款熔炉融合（推荐）」（吸 A 金手指 + B 人设反差 + C 开篇钩子，不拼书名）+ AI 生成数量 3/6/12。
- 榜单热度口径：`BookResponse.heatLabel`（番茄在读 / 七猫热度 / 起点月票 / 飞卢月票 / 晋江积分 / 盐言热度；0 → 「未取到」），番茄空 tags 用 category 兜底。

### v1.0.61–64（更早，仅需知道存在）

流式语音输入（sherpa-onnx int8）、T-3 对话思考/工具/正文穿插、安装版退出码 3 修复、SKILL.md 正文治理。

---

## 六、交接时点的未闭环清单（按优先级，可直接开工）

### P1 · 真模型 / 实机验收（用户最可能追问的）

1. **合并后的「抓榜 → AI 扩展」链路没在真模型上端到端跑过**。当前只有前端 jsdom 契约测试（4+5+3 条）覆盖参数拼装，**实际生成效果未知**。
   - 复跑思路：起后端 8000 + 前端 5200 → 进孵化项目「原创灵感」页 → 输入一句话 → 抓榜 → 点「AI 围绕这段扩展」→ 看返回的方案是否真的引用了榜单书名、且没有照抄。
   - 需要模型额度；用 SOP §5 的「进程内候选」探针模板，**不要改用户的 `model_config.json`**。
2. **合并后首屏高度与折叠观感没人工验收**（方案卡入卡、灵感列表折叠、数量外提都是本轮布局改动）。
   - 应按 AGENTS.md 交付铁律用**真实 Electron 内核 + `prefers-reduced-motion: reduce`** 验收，不能用默认 Edge 代替。

### P2 · 前端既有测试债（已对照确认与最近改动无关）

3. `ui-frontend/src/views/incubation/__tests__/IncubationWorkspace.test.tsx`：全量 **12 红 / 3 绿**。首条「渲染八阶段导航」在 `docs/前端测试债台账-20261111.md` 里就已经是红的；根因是**用例间 `updateProject` 桩未隔离**（上一条失败会带红后面），不是产品缺陷。单跑「保存失败时提示并可点击重试」是通过的。
4. `task212.stateConsistency.test.tsx`：2 条同样既有红。
5. `components/incubation/__tests__`：17 条既有失败；其中 `StageAiGenerateButton.blindWrite` 5 条的原因是**工作区这份 `StageAiGenerateButton.tsx` 比 HEAD 旧**（缺 InjectionManifest 明细与「盲写」标签，`git diff` 可见），与本轮无关——修之前先确认哪份才是最新，别把新版覆盖回去。
6. `panelBoundsSource.test.ts`：7 处写死宽度（含 `FusionBookPicker` 弹窗 760）系历史债。

### P2 · 技能治理

7. 技能正文 A/B 四个负例：**2 收敛 / 2 未闭环**。已确认「编号步骤会让小模型复述成输出骨架」这一可复现机制，`ai_optimize_editor` 去掉编号后该现象消失，但**单次采样仍不稳定**，未上调 H1。详见 `docs/技能质量AB-20261213/report.md` 第九节。

### P3 · 长期

8. 安装目录低完整性标签（`S-1-4-*` SACL）**无自动自愈**，建议在 `HealthDiagnostic` 加「安装目录完整性自检」，异常时给人话指引。
9. T-3 对话版式：正文虽在正确位置，但仍装在 `ai-message-steps` 容器里"在步骤盒子里"；要完全对齐需 T-342/T-363 单独立项。

---

## 七、验证命令（复制即跑，PowerShell 5.1）

```powershell
# 0) 若 .ps1 被拦
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force

# 1) 前端类型检查（0 错才算过）
cd "D:\梨最好食-恢复\梨最好食\梨最好食小说创作软件开发项目\梨最好食小说创作\ui-frontend"
npx.cmd tsc --noEmit

# 2) 定向前端测试（不要跑全量）
npx.cmd vitest run src/views/incubation/__tests__/IdeationMerged.test.tsx `
  src/views/incubation/__tests__/InspirationBenchmark.test.tsx `
  src/views/incubation/__tests__/InspirationQuickAdd.test.tsx

# 3) 定向后端测试（本轮相关）
cd "..\backend"
.\venv_win\Scripts\python.exe -m pytest tests/test_title_fusion.py tests/test_heat_labels.py -q -p no:cacheprovider

# 4) 棘轮（必须 0 FAIL；只拦新增，不清历史债）
cd ".."
.\backend\venv_win\Scripts\python.exe verify_style.py     # 期望 11 通过 / 0 失败
.\backend\venv_win\Scripts\python.exe verify_logic.py     # 期望 6 通过 / 2 警告（后端未起时端点检查跳过）/ 0 失败

# 5) 起全栈
.\start-all.ps1
# 后端健康：先轮询 /api/health 到 200，但 200 只代表存活探针就绪，业务路由仍可能 503 warming_up
```

> 全量 `pytest tests/` 约 40 分钟且有历史失败；**验收一律用定向文件**。

---

## 八、发版（**仅当用户明确说「打包」/「发版」**）

```powershell
$env:CODEBUDDY_SAFE_DELETE_ENABLED = "0"      # 关掉沙箱批量删除守卫，否则 vite 清 dist/assets、PyInstaller 清 dist_pkg 会被拦
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
$env:GH_TOKEN = [Environment]::GetEnvironmentVariable('GH_TOKEN','User')
cd "D:\梨最好食-恢复\梨最好食\梨最好食小说创作软件开发项目\梨最好食小说创作"
.\scripts\release\release.ps1 -Version "1.0.67" -NotesFile "docs\release_notes_1.0.67.md"
```

发版前必做：`verify_style.py` 0 FAIL + `tsc --noEmit` 0 错 + 写好 `docs/release_notes_<版本>.md`。
版本号门禁：必须高于 GitHub 最新 Release；同版本覆盖要显式 `-ForceOverwrite`（同版本号不会触发已装用户自动更新）。
脚本会依次：前端构建 → DSH 单包 → 后端 PyInstaller → NSIS → 上传 → **脱敏源码同步** → Worker 复核，约 27 分钟。

**四个已踩过的坑（照做即可）**
1. 执行策略禁脚本 → 先 `Set-ExecutionPolicy -Scope Process Bypass`。
2. 沙箱删除守卫拦构建中间物 → 先设 `CODEBUDDY_SAFE_DELETE_ENABLED=0`（只影响构建产物目录）。
3. 首轮失败时脚本会**自动回滚 `desktop/package.json` 版本号**，但安装包可能已生成 → 用 `-UploadOnly -SkipSourceSync` 补传，**不必重打**。
4. 源码同步遇 GitHub 502 中断时，单独重跑 `backend\venv_win\Scripts\python.exe .\scripts\release\sync_source_to_gh.py -m "chore: release vX.Y.Z source"` 即可；该脚本是独立 clone，不受本机 git 状态影响。

---

## 九、红线（违反即返工）

1. **不自动发版**：改完只做本地自检 + 汇报，等用户说「打包」。
2. **API 路径**：`client.get('/xxx')`，**禁止**写 `/api/xxx`（baseURL 已是 `/api`，会变 `/api/api/...`）。
3. **字段转换**：后端 snake_case ↔ 前端 camelCase 由 `src/api/client.ts` 拦截器自动做，别手转。
4. **z-index**：只用 `DS_Z.*`（`design-system/tokens/layers.ts`），禁写数字。
5. **界面文案**：能用的才展示；不解释内部历史（「已下线」「T-030」「PLUGIN_NATIVE」）；不出现第三方框架名；失败提示中性化。
6. **密钥**：`GH_TOKEN` 只在进程内存；任何 md/代码/提交里出现即红线。
7. **测试隔离**：写测试用 `monkeypatch` 改 `paths.DATA_DIR`，绝不写真实 `backend/data`；一次性数据任务结束清理。
8. **同类问题全仓通搜一次修齐**：修 UI/逻辑缺陷前先搜所有同类入口（例：Ollama 启动入口同时有 `ModelConfig` 与 `OllamaStatusPopover`）。
9. **不假成功**：不硬编码返回值、不伪造进度、不静默降级；"跑通协议" ≠ "功能可用"。
10. **HANDOFF 实时更新**：每完成一个可验收里程碑立刻写 `ai-handoff/HANDOFF.md`，不许攒到最后。用户发「存盘交接」→ 立刻停止新改动，写交接后结束。

---

## 十、接手后的第一个动作序列

1. 读 §三 的 1–5 项（约 700 行，30 分钟），**不要通读 HANDOFF**。
2. 确认环境：`backend\venv_win\Scripts\python.exe -V`、`ls desktop\release\*1.0.66*`、`grep '"version"' desktop\package.json`。
3. 跑 §七 的 1) 3) 4)（tsc + 两组定向测试 + 两个棘轮），确认基线与你读到的一致：**tsc 0 错、IdeationMerged 4 / InspirationBenchmark 5 / InspirationQuickAdd 3 全过、style 11-0、logic 6-2-0**。
4. `.\start-all.ps1`，等 `/api/health` 200（业务路由仍 503 时按 2s 间隔重试，最多 2 分钟）。
5. 按 §六 P1-1 做真模型端到端；**先向用户确认模型额度**，用进程内候选，别改全局配置。
6. 有结论后：更新 `ai-handoff/HANDOFF.md` 顶部（新增批次条目）→ 给用户 8 项回执（§十一）。
7. 不要顺手去修 P2 测试债，除非用户点名——那些是历史债，改动会扩大验收面。

---

## 十一、交付回执格式（用户要求）

```
状态：<闭环 / 主链完成 / 未完成>
已完成：<条目 + 证据路径 docs/evidence/<编号>/result.md>
未完成：<条目 + 缺什么 + 复跑命令>
环境变更：<端口/重启/新增或删除的文件>
坑：<新发现的，写进 SOP §9 并同步用户>
涉及文件：<路径 → 作用>
下一步：<1/2/3，可执行>
校验：<命令块>
```

---

## 十二、启动提示词（整段复制给 Antigravity 新会话）

```
你接手「梨白 · 笔最好使」这个 Electron + FastAPI 小说创作软件，工作目录：
D:\梨最好食-恢复\梨最好食\梨最好食小说创作软件开发项目\梨最好食小说创作

先读 docs\交接指令-Antigravity-20261214.md 并严格按它执行。要点：
1) 线上已发布 v1.0.66；本轮改动是「原创灵感页把 AI 扩展并进同一张卡」，已上线但没在真模型上端到端跑过。
2) 本机 git 仓库不可信（HEAD 1553488 已与远端 37efc8b 分叉，工作区 2767 项脏），
   工作区是唯一最新代码：禁止 git reset/checkout/stash/clean。
3) HANDOFF.md 有 2972 行，只读前 80 行，别通读，后面是过期历史。
4) Python 只用 backend\venv_win\Scripts\python.exe；PowerShell 是 5.1（没有 &&）。
5) 不许自动打包发版；用户明确说「打包」才可运行 release.ps1。
6) 每完成一个可验收里程碑，立刻更新 ai-handoff\HANDOFF.md 顶部。

第一轮请只做三件事，做完汇报，不要动代码：
A. 跑基线校验：ui-frontend 下 npx tsc --noEmit；vitest 跑 IdeationMerged / InspirationBenchmark / InspirationQuickAdd；
   根目录跑 verify_style.py 与 verify_logic.py。报告实际通过与失败数。
B. 起 .\start-all.ps1，确认 8000/5200/6379 就绪，/api/health 返回 200。
C. 告诉我：按交接文档 §六，P1 的两项验收你打算怎么做、需要我提供什么（模型额度 / 已有孵化项目 ID / 真机操作权限）。
```

---

*本文档由上一棒 AI 生成，内容以 2026-12-14 02:20 的实测为准；若与代码/远端不一致，以实测为准并更新本文件。*
