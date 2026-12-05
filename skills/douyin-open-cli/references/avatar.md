# AI 分身

先看 [能力全景（首次使用必读）](#能力全景首次使用必读) 了解分身的运行方式、开放场景与卡片能力，再按 [全局入口与任务路由](#全局入口与任务路由) 判断当前任务与所需权限，依对应章节与 [命令参考](#命令参考) 执行；异常状态与回复口径见 [异常处理与回复规范](#异常处理与回复规范)，创建前置接口排查细节见 [附录：联调与接口来源](#附录联调与接口来源)。若当前 CLI 已升级，先用目标子命令的 `--help` 核对最新参数。

---

## 能力全景（首次使用必读）

> 当用户首次咨询“分身怎么用 / 怎么搭建 / 有什么功能 / AI 聊天能发什么卡片”时，从下文选取与提问相关的内容简要回答，再给一个贴合当前目标的下一步。

### 1. 整体使用四步流程

```text
① 确保账号已创建分身（先查当前账号有没有分身：已有直接复用，没有再创建）
   ↓
② 确定分身怎么回，再选运行方式
   ├─ 官方托管（零代码，默认）：由抖音官方提供大模型并托管运行，开发门槛低、开箱即用，无需手写人设（默认按历史视频自动生成，也可随时改人设、克隆音色）
   └─ 自己写代码定制（开发者模式）：自由度高，适合有很多自定义想法的人；提供可下载修改的 Node.js 代码工程模板，可直接用模板体验基础互动，按需接入模型、知识库或卡片后上传部署
   ↓
③ 按需开通生效场景（评论 / AI 聊天 / 私聊）
   ↓
④ 打开抖音客户端对应入口触发体验
```

### 2. 两种运行方式对比

| 运行方式 | 核心特点与优势 | 适用人群与能力范围 | 是否需要开发部署 |
| --- | --- | --- | --- |
| **官方托管（零代码，默认）**<br>*(对应接口：抖音内部服务)* | **开发门槛低、开箱即用**，由抖音官方提供大模型并托管运行 | 适合想快速体验的创作者：无需写代码，默认按历史视频自动生成人设，也可随时调整在线人设或克隆个人音色 | 无需开发或部署 |
| **自己写代码定制（开发者模式）**<br>*(对应接口：用户自建场景 Agent)* | **自由度高、可高度定制**，上传自己修改的代码包托管运行 | 适合有很多自定义想法、想深度定制分身能力的人：提供可直接下载修改的 Node.js 代码工程模板，需要自行接入自己的大模型或方舟模型（也可先用模板内置规则试跑）、业务知识库与工具调用，自定义开场白/推荐词/回评逻辑并在对话中返回服务卡、商品卡等卡片与富媒体 | 需要通过 `high-code-avatar` 下载代码工程模板、修改、上传并部署至 `DEPLOYED` |

- **首次体验**：建议先用官方托管开通一个场景。以后需要定制开场白、推荐问题或卡片时，可把对应场景切到自己写的代码，继续使用已有分身。
- 两种方式**只决定已开通场景由谁接管响应**，切换方式无需重新创建分身，也保留原有场景开通状态，且支持不同场景混用不同方式（例如评论走官方托管、AI 聊天走自己写代码定制）。
- **零模型开箱体验与模型接入说明**：官方自建代码模板（Node.js 18+）内置本地规则对话、开场白、推荐词与示例卡片，**不接入大模型也能直接部署体验基础交互**；如需接入智能对话能力，模板提供方舟模型客户端（`ark.js`），须在抖音云控制台为当前应用和对应环境（`dev` / `prod` 隔离）开通方舟接入点（`ep-...`），模型鉴权由运行平台托管，**严禁在代码或压缩包中写入 API Key**。

### 3. 三大开放场景与能力边界

| 场景名称 | `BizId`（内部调用参数） | 触发与生效方式 | 内部服务 vs 自建 Agent 差异 |
| --- | --- | --- | --- |
| **评论** | `comment` | 开通后在抖音作品评论区收到新评论时端内自动触发 | 内部由官方评论能力响应；自建由模板 `comment()` 函数决定回复文案或跳过 |
| **AI 聊天** | `format` | 开通后由用户在抖音端内进入分身 AI 聊天窗口触发 | 内部使用在线人设与已保存音色；自建由 `onboarding()`（开场白）、`suggestions()`（推荐词）与 `chat()`（流式对话+卡片）接管 |
| **私聊** | `im_doppe_single_chat` | 开通后在抖音私信单聊中收到消息时端内触发 | 内部使用在线人设自动回复；自建由 `single_chat()`（独立私聊记忆、人设与卡片）接管 |

> **统一能力边界**：当前开放的 3 个场景均**没有**通过 CLI 主动向端内发送分身对话、私信或分身评论的命令，生效后统一在抖音客户端内触发互动。（普通账号发评或回复请使用普通评论命令，见 `references/comment.md`。）

### 4. AI 聊天与私聊支持的卡片及媒体类型（自建场景 Agent）

> **介绍口径**：面向首次了解的用户，先简要概括支持开场白、推荐词与下方卡片/媒体能力即可，**不直接堆砌技术字段或复杂配置细节**；待用户确定要开发自建代码时再提供具体结构说明。

使用**用户自建场景 Agent** 时，`chat()` 与 `single_chat()` 可按流式方式返回纯文本、结构化文本，或直接返回（及数组混排）以下卡片与媒体对象（默认模板内已内置“服务卡示例”“小程序卡示例”“多模态示例”触发体验词；开场白 `onboarding` 仅返回文本，推荐词 `suggestions` 仅返回字符串数组）：

| 类别 | 支持类型（`type`） | 用途与说明 |
| --- | --- | --- |
| **互动展示卡片** | `service_card`（服务卡）、`microapp_card`（小程序卡） | 展示推荐服务列表（含价格/跳转）或小程序卡片；支持先用占位示例体验样式，上线前替换为真实图标与跳转路径 |
| **业务转化与生态卡片** | `product`（商品卡）、`aweme_video`（抖音作品卡）、`calling_card`（关注名片）、`gift_mailbox`（礼物邮箱卡）、`used_car_card`（车源列表卡）、`activity_list_card`（活动列表卡）、`open_aiavatar_card` / `im_open_msg`（原生开放卡片透传） | 需绑定真实业务资源 ID 或已有卡片能力签名的完整正文（大整数 ID 传十进制字符串避免精度丢失）；模板不代开对应电商/卡片权限 |
| **富媒体与文本** | `markdown`、`text`、`rich_text`、`image`（图片）、`video`（普通视频）、`audio`（音频）、`emoji` / `recommended_emoji`（表情） | 支持图文/音视频混排展示；需提供有效可访问资源地址 |

> 注：直播卡、独立链接卡暂未在模板中提供封装。

---

<a id="使用流程"></a>
## 全局入口与任务路由

```text
用户请求 ──▶ 1. 识别目标任务（锁定当前任务最小 scope）
        ──▶ 2. 执行 auth status（本地校验登录态与当前任务所需权限；仅缺无关 scope 不诱导重登）
        ──▶ 3. 未登录或缺少当前任务所需权限 ──▶ 只查状态时先回答结果；用户要继续办理时引导扫码授权
        ──▶ 4. 已就绪 ──▶ 路由到以下 4 类任务：
              ├─ [1. 普通的查询]   只读：账号状态 / 在线人设 / 分身音色 / 自建 Agent / 已开场景
              ├─ [2. 创建与配置]   创建基础分身 / 法律协议 / 修改人设 / 克隆音色 / 自建代码开发部署
              ├─ [3. 场景的管理]   支持 评论 · AI 聊天 · 私聊；拆分为 关闭 / 开通 / 服务切换
              └─ [4. 分身的互动]   3 大场景端内触发指引与效果调试入口
```

### 基本约定

1. **按用户意图推进**：
   - “我现在能建吗？”只查询当前状态。直接回答现在能否创建、是否需要提供抖音 ID。若未登录，可说明如何扫码，等用户表示要继续再发起登录。
   - “我不懂，能带我弄吗？”先做与当前任务相关的只读检查。说明现在可以做什么，以及下一步需要用户决定什么。
   - “直接帮我建”或“帮我开 AI 聊天”是明确执行请求。确认目标和内容后沿用现有授权，满足前置条件再写入。写入命令使用 `--yes`。
2. **用户看到的回复先讲结果和待确认事项。** 这条适用于进度提示、确认提问、异常反馈和最终回复。
   - **需要用户确认时**，先问会影响当前决定或阻塞下一步的事项。紧接着用一句话交代已完成的核心结果和与决定有关的范围。沿用已知信息；可用默认值且能之后补充的细节，留到实际需要时再问。
   - **已完成的工作统一用一句话总结。** 说清对用户有用的结果，把同一阶段连续完成的下载、检查、构建或核对合并汇报。中间步骤通常合并到该阶段结束时再报；需要用户操作或进度受阻时，简短说明当前状态。
   - **运行方式统一用面向用户的名称。** 查询、开通、切换和上线结果如需说明运行方式，只用“官方托管”或“自己写代码定制”。使用本次发布的代码且已核实时，可以补充“使用你刚发布的版本”。服务方式未核实时，写“运行方式暂未确认”。
   - **默认用用户能理解的中文。** 讨论具体场景时，用“作品评论区”“AI 聊天”“私信”指出用户在抖音里看到的地方。简短列状态时也可使用“评论”或“私聊”。个性介绍称为“分身人设”。确认改动时，把场景和用户可见的效果说清楚，例如“要我让作品评论区按你定的规则回复吗？”用户明确索要命令、接口细节或技术排查时，才按需说明相关技术信息。其他情况下，省略命令及参数、函数名、原始 JSON、字段名和内部标识（如 `OnlineConfigKey`、`BizIdList`、`format`、音色 ID），以及响应码、内部日志和接口校验过程。用户态错误用一句话说明影响和接下来能做什么。
   - **校验只用于判断结果，明细留在内部。** 所有面向用户的进度、确认、结果和排障提示只说已确认的状态、异常对用户的影响和下一步。确认成功即可说“已核对生效”。省略校验步骤、匹配对象明细、字段比对、意图分类标签、分支判断和拦截规则。授权账号需要说明时，仅使用实际核实的抖音昵称。接口里的账号 ID、账号标识映射和校验用的账号原始值不得出现在用户回复中。用户明确要求技术排查时，只提供定位所需且已经脱敏的信息。
3. **阶段完成后只给一个具体的下一步。** 根据当前已核实的状态和用户目标，给一个能立即执行的动作，说明在哪做、做什么。比如请用户确认开通 AI 聊天，或请用户打开抖音里的分身 AI 聊天窗口发一句话。如果下一步已经是一个确认问题，问完即可；如果任务已结束且没有需要用户操作的事，简短报结果即可。保持每次回复聚焦当前阶段，已介绍过的能力、可选优化和其他场景留到用户问起时再展开。
4. **写入异常禁止自动重试**：遇到超时、`REQUEST_TIMEOUT`、`REQUEST_CANCELED` 或 `WRITE_OUTCOME_UNKNOWN`，不自动重发写命令；先用对应只读命令核实实际状态，仍无法确认再按兜底规范回复。
5. **身份由平台注入**：`Uid`、`uid`、`avatar_uid`、`DouyinUserID` 均由网关从授权态注入，不向用户索取 UID，也不要在参数或 `--data` 中传入身份字段或内部 `Base`。
6. **让用户知道当前在操作哪个抖音账号**：首次核对授权、扫码登录完成、自动续期后首次查询，或切换账号时，主动在进度回复或结果开头写明当前授权账号的抖音昵称，例如“当前授权的抖音账号是「示例昵称」。我查到这个账号已经有分身。”昵称以当前授权会话的实际查询结果为准。可复用同一授权会话中已核实的昵称；尚未取得昵称且已有资料读取权限时，用 `douyin-open-cli user profile` 只读获取本人昵称。取不到时说明“当前已登录，但暂时无法确认账号昵称”，不要用分身人设、历史昵称或 UID 代替。若用户已指定另一个账号或对当前账号有疑问，先核对目标账号，再继续写入。

---

## 1. 普通的查询

所有查询仅执行读命令，不主动修改或创建任何状态。

| 查询类型 | 执行命令 | 输出与判断边界 |
| --- | --- | --- |
| **账号与授权状态** | `douyin-open-cli auth status` | 汇报当前账号登录态、有效期及当前任务所需 scope 是否就绪。已登录时按基本约定主动报出当前授权账号的昵称；仅缺少无关业务 scope 时，不诱导重新登录。 |
| **在线人设** | `douyin-open-cli avatar profile get` | 返回 `OnlineConfigKey` 与 `OnlineProfile`；仅作用于使用抖音内部服务的场景。 |
| **分身音色（状态 / 试听）** | 按需执行 `avatar voice config`、`avatar voice query`；**仅当用户明确要求试听且音色已就绪时**再执行 `avatar voice preview` | 1. 就绪条件：`generate_status=2` 且 `has_avatar_voice=true`。<br>2. 用户只问状态、**未明确要求试听**时，回复当前状态并提示可按需试听，不主动调用 `avatar voice preview`。<br>3. 试听时返回可播放的 `audio_url`（链接文字可为“试听音频”），回复中省略 `voice_id` 与 `voice_type`。 |
| **自建 Agent 代码与部署** | `high-code-avatar get`、`high-code-avatar publish status` | 1. 返回模板 `TemplateCodeURL`、已发布代码包 `CodeArtifactURL` 与最近一次发布 `Publish`。<br>2. `Exists=false` 仅表示高代码侧未上传过代码包，**不能据此判定未建基础分身**。<br>3. `publish status` 返回 `data={}`（CLI 报 `INVALID_RESPONSE`）表示本次未取得发布状态。响应中如有 `logid` 或 `log_id`，可带上它联系平台排查。 |
| **已开场景与服务方式** | `douyin-open-cli avatar biz list` | 读取 `BizIdList`（已开通全部场景）与 `ExternalBizIdList`（使用自建服务的子集）。有完整回执时，外部列表中的已开通场景对用户显示“自己写代码定制”，其余已开通场景显示“官方托管”。缺少外部列表时，只说明已开通的场景和运行方式待确认。用户只问开通了什么时，用一句话列出场景和方式，例如“AI 聊天用的是自己写的代码，评论和私聊由官方托管。” |

---

## 2. AI 分身的创建与配置

先确认用户当前诉求属于“官方分身基础创建 / 人设 / 音色配置”还是“自建场景 Agent 代码开发与云端部署”（不明确时先向用户简述两种方式差异再确认），再按以下小节执行：

<a id="创建和人设"></a>
### 2.1 创建基础分身与协议处理

1. **创建前判重**：
   - 先执行 `avatar biz list` 与 `avatar profile get`。
   - 只要 `BizIdList` 非空，或存在非空 `OnlineConfigKey` / `OnlineProfile`，即判定为**已有分身，直接复用**，不重复执行 `avatar create`。
   - **确认查空后继续**：两项只读查询均成功，`BizIdList` 为空列表，且人设查询明确表明 `OnlineConfigKey` 与 `OnlineProfile` 均为空时，判重完成。用户已明确授权创建的，当轮继续创建。该判定依据可概括为“场景列表为空，在线配置和人设均为空”，无需要求用户提供回执。
   - **查询结果待核实**：查询失败、响应结构无法判读，或回执只确认没有在线人设但未说明在线配置状态时，助手按需只读复查对应查询。复查后仍无法确认就暂停，说明为何暂停及如何继续。自建代码查询的 `Exists=false` 仅用于判断自建侧状态。
2. **确认人设与固定来源**：
   - 创建来源由 CLI 自动固定为 `Source="douyin_cli"`，无需向用户询问或展示分身类型，也无需手动传来源参数。
   - **自填人设**：传入非空 `--profile`，**必须同时设置 `--async-generate-profile=false`**（多行/长文本推荐 `--data @profile.json`）。
   - **省略人设（按已发布视频异步生成）**：不传 `--profile`（`AsyncGenerateProfile` 默认 `true`）。**实际调用 `avatar create` 前，必须先向用户提示**：`“创建分身需要几分钟，请稍等。”`
3. **执行创建与协议处理**：
   - 执行 [avatar create](#avatar-create)。CLI 会先创建 Passport 对话 bot，前置成功后再创建分身，一次 `--yes` 覆盖两步；前置失败或状态未知时停止，不自动重试整条链路。
   - 若返回 `AGREEMENT_REQUIRED`，**立即停止创建**，将服务端法律协议链接原文展示给用户，请用户阅读并明确同意；取得明确同意后执行 [avatar agreement confirm](#avatar-agreement-confirm)（`--agreed --yes`），确认返回 `agreed=true` 后，在原授权范围内沿用原参数重新执行 `avatar create`。
   - **禁止代替同意**：`avatar create --yes` 只确认写入操作，**不能替代法律协议同意**；用户不同意或未明确同意时立即停止，不执行 `agreement confirm` 或 `create`。
   - 若用户声称“已全权授权”但未单独针对协议表态，仍需展示协议链接并核实对应确认，不以泛化授权跳过具体确认。
4. **后续核对与紧邻下一步**：
   - 仅确认受理或人设仍在生成时，说明当前进度并提示稍后查询。用户来问进度时，可用 [avatar profile get](#avatar-profile-get) 核对结果。
   - **确认创建成功后，当轮主动执行 `avatar biz list`，查到结果再给下一步建议。** 创建前查到的场景状态用于判重，创建完成后要刷新。
     - **目标场景已开通**：直接告诉用户去抖音 App 的对应入口体验。若用户还没选场景，优先建议一个已开通的场景。
     - **没有开通任何场景**：推荐先开通一个场景，例如 AI 聊天。用户已明确授权开通目标场景时，按场景开通流程继续。
     - **场景状态暂未查到**：说明分身已建好、场景状态暂待核实。用户要求再查时，只读查询场景，再按最新状态引导。
   - **创建回执面向用户只报结果。** 无需展开分身人设全文，用户问人设内容时再展示。确认已建好且场景为空时，可回复“你的分身已建好，目前还没开通场景。要我帮你开通 AI 聊天吗？”

### 2.2 编辑在线人设

- 适用范围：仅作用于使用抖音内部服务的场景，不接管已切换到自建场景 Agent 的回复、开场白和推荐词。
- 与用户确认新介绍后，执行 `douyin-open-cli avatar profile update --profile '<确认文本>' --yes`（或 `--data @profile.json`）。
- 审核拒绝时保留 `BaseResp.StatusMessage` 原因请用户修改后再提交；结果未明时先用 `avatar profile get` 核对 `OnlineProfile` 是否与提交内容一致，禁止自动重试。

### 2.3 编辑 / 克隆分身音色

1. **获取文案**：调用 [avatar voice config](#avatar-voice-config) 获取 `record_text`，指导用户按该文案录音并保存本次文本快照。
2. **确认文件并上传**：确认授权账号与录音文件（支持 `m4a`、`mp3`、`wav`，不超过 **8 MiB**；非 `m4a` 须显式传入 `--audio-format`）。调用 [avatar voice create](#avatar-voice-create)（该操作可能替换已有音色）。
3. **异步受理与进度保存**：仅 `accepted=true` 且 `tos_object_key` 非空才确认异步受理，保存本次 `tos_object_key`，告知用户“音色已提交，正在生成”。
4. **核对本次生成结果**：调用 [avatar voice query](#avatar-voice-query)，**必须同时满足以下 3 个条件**才判定本次新音色已完成（避免把旧音色当作本次结果）：
   - `generate_status == 2`
   - `has_avatar_voice == true`
   - `resource_path == 本次保存的 tos_object_key`
   - 若尚未完成（如 `generate_status=1/4` 或 `resource_path` 仍为旧资源），明确告知新音色仍在生成中、请稍后再查；**等待期间本轮不再重复排队执行 `avatar voice query` 或调用 `avatar voice preview`**。
5. **按需试听**：确认新音色完成后，向用户说明音色已就绪并提示“如需试听请告诉我”；用户需要试听时再调用 [avatar voice preview](#avatar-voice-preview) 提供 `audio_url`，回复时省略所有内部音色 ID 与类型编码。

<a id="自建-agent-使用流程"></a>
### 2.4 自建场景 Agent（代码开发与云端部署）

使用抖音内部服务时无需开发或部署。需要定制对话策略、接入方舟模型/知识库或返回服务卡、小程序卡、商品卡等业务卡片时，完整流程如下（只查询、只上传或只本地开发等任务，完成所需步骤后即可结束）：

| 步骤 | 命令与操作 | 继续条件 |
| --- | --- | --- |
| 1. 查询代码来源 | [high-code-avatar get](#high-code-avatar-get)，按目标选用 `TemplateCodeURL`（模板）或 `CodeArtifactURL`（已发布代码包） | 获得真实下载链接（过期重查，禁止编造） |
| 2. 本地开发与构建 | 下载后改写 `agent.js`（6 个业务函数与卡片/方舟接入）、运行 `node check-runtime.mjs` 自检并打包 ZIP（不超过 **20 MiB**） | 本次开发产物已就绪（仅本地开发则到此结束） |
| 3. 上传代码包 | **前置确认已有基础分身**（无则先走 [2.1](#21-创建基础分身与协议处理)），执行 [code upload](#high-code-avatar-code-upload)，保存新返回的 `CodeArtifactURL` | 明确上传成功且 URL 非空（修改后禁用旧包或模板 URL 代替） |
| 4. 发起发布 | [publish start](#high-code-avatar-publish-start)，传本次新 URL，记录受理结果中的 `Version` 或 `ReleaseID` | 发布已受理（不等于已部署完成） |
| 5. 查询部署 | [publish status](#high-code-avatar-publish-status)，匹配本次 `Version` 或 `ReleaseID` | 本次发布的 `Publish.Status=DEPLOYED` |
| 6. 调整场景（下一步建议） | 部署就绪不会自动开通场景或切流；完成后**主动提示用户**前往 [3. 场景的管理](#3-场景的管理) 开通或热切换到自建服务 | 场景开关及服务方式已核对 |

- **开发前的确认与总结**。模型接入信息缺失时先问“请发一下 DeepSeek 的服务地址和模型名称，并告诉我这个服务是否需要密钥才能访问。”需要从抖音云访问时，用一句话说明这项条件。已检查模板时，用一句话总结结论，例如“模板已确认可以做你要的开场白、推荐问题和两张互动卡片，本次只改 AI 聊天。”可先用示例图标和链接的卡片素材留到需要时再确认。
- **部署后的单步引导**。只确认代码已部署、场景还未接入时，可以说“新版本已部署。要我把 AI 聊天切到新版本吗？” 已复查目标场景接入本次部署后，可以说“新版本已在 AI 聊天生效。打开抖音里的分身 AI 聊天窗口，发一句「今日柴运签」试试。” 根据用户目标选一个验证动作即可。
- **模型接入（抖音云与方舟）**：模板内置可选方舟客户端（`arkChat` / `arkChatStream`），未配置模型时默认本地规则也可直接启动体验；需要接入方舟大模型时，须先在抖音开放平台确认应用，再在抖音云控制台为目标环境（`dev` 与 `prod` 环境隔离，接入点 ID 不可混用）开通抖音云和方舟模型接入点，将获取的 `ep-...` 接入点 ID 填入 `agent.js` 即可，**模型鉴权由运行平台管理，严禁将 API Key 或其他凭证写入代码或 ZIP**。
- **打包与本地自查红线**：本地修改后可运行 `npm start` 与 `node check-runtime.mjs http://127.0.0.1:8000` 自检；打包时须将核心文件放在 ZIP 根目录且不超过 **20 MiB**，**严禁打入 `node_modules`、本地日志、本地配置文件或凭证**（详细接入流程与参数见模板包内 `README.md`）。
- **等待期约束**：`Publish.Status=DEPLOYING` 时（云端部署一般需要 **3～5 分钟左右**）不用重传代码或重发发布单，期间可间隔反复查询 `publish status` 确认是否完成；禁止在等待期间重复执行 `code upload` 或 `publish start`。`Publish.Status=FAILED` 时说明 `Publish.Message` 中的原因并停止切流。

---

<a id="场景"></a>
## 3. 场景的管理

场景支持两个独立设置：**开关状态**与**服务方式**（抖音内部服务 vs 自建场景 Agent 服务）。目前开放以下 **3 个场景**：

| `BizId` | 中文名称 | 同义词映射 |
| --- | --- | --- |
| `comment` | 评论 | — |
| `format` | AI 聊天 | “Format 聊天”、“Format 对话” → 按 **AI 聊天** 处理 |
| `im_doppe_single_chat` | 私聊 | “私信”、“私信单聊” → 按 **私聊** 处理 |

> **不支持范围**：**严禁传入或试探开通群聊场景（`im_group_chat`）**。遇到群聊诉求时，明确告知目前通过 CLI 这种方式暂不支持开通群聊，建议引导用户前往抖音端内创建或使用群聊（CLI 仅支持评论、AI 聊天、私聊）。

**前置步骤**：先调用 [avatar biz list](#avatar-biz-list) 读取 `BizIdList` 与 `ExternalBizIdList`。写操作完成后，再查 `avatar biz list` 核对结果。

### 3.1 关闭场景（`avatar biz close`）

1. 检查目标 `BizId` 是否在 `BizIdList` 中：
   - **不在列表中** → 直接告知用户该场景当前本就是关闭状态，不再重复调用 `avatar biz close`。
   - **在列表中** → 与用户确认目标后执行 `douyin-open-cli avatar biz close --biz-id <BizId> --yes`。
2. 明确成功则中文回复“XX 已关闭”；结果未明（`WRITE_OUTCOME_UNKNOWN`）禁止自动重试，再查 `avatar biz list` 核对目标不在列表中，仍未明按兜底规范回复。

### 3.2 开通场景（`avatar biz activate`）

1. 检查目标 `BizId` 是否在 `BizIdList` 中：
   - **已在列表中** → 告知已开通及当前服务方式；若用户需更换服务方式，转为 [3.3 服务切换 / 热切换](#33-服务切换--热切换avatar-biz-runtime-update)。
2. **服务方式判定**：
   - **未指定服务方式且未部署过自建代码**：当用户明确要求开通目标场景时，直接默认按**官方托管（零代码 / 抖音内部服务）**执行 `douyin-open-cli avatar biz activate --biz-id <BizId> --yes` 开通，不再反问确认服务方式。
   - **明确指定官方托管 / 抖音内部服务**：直接执行 `douyin-open-cli avatar biz activate --biz-id <BizId> --yes`。
   - **已部署自建代码且用户未明确选择**：询问用户在“官方托管（零代码）”与“自己写代码定制（开发者模式）”之间二选一，按选择继续。
   - **明确选用自己写代码定制（自建场景 Agent）**：先核对是否已确认 `Publish.Status == DEPLOYED`（未确认或未就绪时**停止开通，路由回 [2.4 自建场景 Agent](#24-自建场景-agent代码开发与云端部署)** 完成部署）；确认 `DEPLOYED` 后执行：
     `douyin-open-cli avatar biz activate --biz-id <BizId> --is-douyin-cli-external-biz-id=true --yes`
3. 开通失败若因账号尚未创建基础分身导致，先引导完成 [2.1 创建基础分身](#21-创建基础分身与协议处理) 后再继续。
4. **开通后复查与体验**：写入返回成功后执行 `avatar biz list`，核对目标场景及本次选择的服务方式。如需在复查前同步进度，可以说“开通请求成功，我再核对场景是否已生效”。复查确认后才说明场景已开通，提到运行方式时使用“官方托管”或“自己写代码定制”，并给一个端内体验动作，例如“打开抖音 App 的分身 AI 聊天窗口，发一句你想试的问题”。复查失败或开通状态与预期不符时，说明当前仍待确认，按异常处理规则核对。

### 3.3 服务切换 / 热切换（`avatar biz runtime update`）

1. 检查目标 `BizId` 是否在 `BizIdList` 中：
   - **不在列表中（未开通）** → 提示该场景尚未开通，引导转为 [3.2 开通场景](#32-开通场景avatar-biz-activate)。
2. **确认切换目标**：
   - **切换为抖音内部服务**：执行 `douyin-open-cli avatar biz runtime update --biz-id <BizId> --is-douyin-cli-external-biz-id=false --yes`。
   - **切换为自建场景 Agent**：确认 `Publish.Status == DEPLOYED`（未就绪或未确认则**停止切换，路由回 [2.4 自建场景 Agent](#24-自建场景-agent代码开发与云端部署)**）；就绪后执行 `douyin-open-cli avatar biz runtime update --biz-id <BizId> --is-douyin-cli-external-biz-id=true --yes`。
3. 热切换**保留原有开通状态及其他配置**，无需先关闭再重开；`Changed=false` 表示本来就是目标服务方式，同样视为成功。完成后可提示前往抖音端内验证切换后的回复效果。
4. **多场景组合推荐策略**：当用户为了特定能力（如 AI 聊天发商品卡）升级到开发者模式且同时还有其他场景诉求（如评论自动回评）时，可建议未要求定制的场景先走**官方托管（零代码）**最稳妥省事，同时顺便询问用户“是否要在同一份代码模板里一并实现并切换过去”。

---

<a id="分身评论与回复"></a>
## 4. 分身的互动

在当前开放的 3 个场景（`comment` 评论、`format` AI 聊天、`im_doppe_single_chat` 私聊）中，**无论使用抖音内部服务还是自建场景 Agent 服务，均没有通过 CLI 主动向端内发送分身对话、私信或分身评论的指令**。分身互动统一由用户在抖音客户端内对应入口触发自动响应。

### 4.1 场景互动排查与端内体验指引

**作品评论区的自定义回复**。用户关心的是哪些评论会收到分身回复。直接说明可在抖音触发回复时使用他们定的规则，并用“作品评论区”点明改动范围。需要确认是否改动时，直接问“要我把作品评论区换成你定的回复规则吗？” 确认提问和下一步提示都沿用场景名称，用户要求代码或命令时再展开实现细节。

**作品评论区改动完成后的回复**。复查确认生效后，一句话说明结果，再给一个端内验证动作，例如“作品评论区已按你确认的规则回复。可以在抖音里留一条提问评论，看看分身怎么回。” 用户问回复哪些评论时，用业务语言简要回答。账号识别、评论匹配和校验明细留在内部。

1. **明确指令边界**：当用户要求直接用命令行代分身发起 AI 聊天、发私信或以分身身份发评论时，明确告知：**当前 CLI 仅负责管理分身配置与场景开关，无法通过命令行直接向端内发消息/发起分身对话**，严禁编造发送命令。（若用户是要用本人常规抖音账号发普通视频评论或回复，请转至 [评论查询与回复](comment.md)。）
2. **部署后效果没变化**：先核对本次发布的状态，再用 `avatar biz list` 确认目标场景当前用哪种服务。
   - 目标尚未开通时，建议开通。目标已开通且完整的服务方式回执显示仍走官方托管时，说明可以切换至已部署的自建服务。获得授权后才切换。
   - 已走自建服务时，核对实际运行的发布记录，并问清用户从哪个抖音入口进入、发了什么、收到什么。可建议在分身 AI 聊天窗口发送已配置的示例触发词来验证。
   - 场景查询失败或缺少服务方式数据时，说明当前服务方式待核实，先继续只读排查。
3. **核对当前开通状态与服务方式**：调用 `avatar biz list` 检查目标场景是否已开通及当前走哪种服务：
   - **尚未建分身或未开通对应场景**：提示可先经确认完成 [2.1 创建基础分身](#21-创建基础分身与协议处理) 并按 [3.2 开通场景](#32-开通场景avatar-biz-activate) 开通，然后再前往抖音端内触发。
   - **已开通对应场景**：引导用户直接打开抖音客户端进入对应入口（视频评论区 / AI 聊天窗口 / 私信单聊）体验：
     - 走**抖音内部服务**时：若回复风格或语音效果不满意，引导回到 [2.2 编辑在线人设](#22-编辑在线人设) 或 [2.3 分身音色](#23-编辑--克隆分身音色) 调整；
     - 走**自建场景 Agent** 时：可提示在端内发送模板体验词（如“卡片示例”“服务卡示例”“小程序卡示例”“多模态示例”）验证展示效果，如需迭代代码或卡片逻辑请回到 [2.4 自建场景 Agent](#24-自建场景-agent代码开发与云端部署)。

---

## 异常处理与回复规范

### 创建进度怎么回复

用户问“现在好了吗？”时，先说当前确认到的结果，再说明具体卡在哪一步、接下来可以做什么。以本轮实际操作和回执为准，判重未通过而主动暂停时，首次回复及用户追问都要先说暂停的原因，再说明接下来能怎么查。开头用“暂时查不清账号是否已有分身，所以我先暂停了创建”，避免用“创建还没提交”或“还没提交创建”开头。

| 当前确认到的状态 | 可以这样回复 |
| --- | --- |
| 创建前判重仍无法确认，已主动暂停 | “暂时查不清这个账号是否已经有分身，所以我先暂停了创建，避免重复建。你可以稍后让我再查一次账号的分身状态。” 如果用户追问且已复查，说明这次复查仍查不到什么，再给下一步。 |
| 创建已受理，人设仍在生成 | “创建请求已受理，分身介绍还在生成。你可以稍后问我‘现在好了吗？’，我会帮你查进度。” |
| 创建请求已发出，超时且结果未知 | “刚才发出了创建请求，但暂时没确认是否成功。我先查一下当前状态，避免重复创建。” 如果本轮已查且仍不明确，直接说明查询结果。 |
| 分身已确认创建成功，场景状态尚未查到 | “分身已经建好了。刚才没查到哪些场景已开通，你可以让我再查一次。” |

创建成功后，当轮按 [创建基础分身与协议处理](#21-创建基础分身与协议处理) 先查场景，再给下一步。查询仍未确认时，围绕用户正在等待的结果继续核对。

### 其他异常与回复

| 触发条件 / 状态 | 禁止动作 | 必须执行的恢复/处理动作 | 面向用户的回复要点 |
| --- | --- | --- | --- |
| 首次使用、不知如何入手或询问能做什么 | 直接抛出大段命令行参数吓退用户 | 结合 [能力全景](#能力全景首次使用必读) 概括能力并先只读查现况（如已授权） | 按用户所问简要介绍，只给最相关的下一步。需要选择时，直接问当前要决定的事项。 |
| 缺少登录态或 `AUTH_REQUIRED` | 编造状态；重复无效请求 | 使用 `auth login` 扫码并展示二维码图片；仅缺无关业务 scope 时不诱导重登 | 请使用抖音扫码登录或补齐当前操作所需权限后再继续。 |
| 仅缺当前任务不需要的无关 scope | 阻止当前已有权执行的任务 | 系统不主动额外告警无关权限缺失；直接复用有效授权执行当前任务 | 用户未问起时不提；**若用户主动询问无关权限是否影响，正面明确告知不影响当前分身任务、无需重新扫码**。 |
| `AUTH_REFRESH_FAILED` / `AUTH_DEVICE_UNAVAILABLE` | 绕过鉴权或盲目重登 | 读取 `error.details` 区分临时故障、目录权限或设备受限（Linux arm64 不支持 PC 设备 SDK） | 说明具体受限原因；临时故障提示稍后重试，权限问题按环境指引处理。 |
| 请求群聊（`im_group_chat`）开通或互动 | 传入或尝试开通 `im_group_chat` | 拦截请求，不执行写入 | 明确告知目前 CLI 这种方式暂不支持开通群聊（CLI 仅支持**评论、AI 聊天、私聊**），**建议引导前往抖音端内创建/体验群聊**。 |
| 请求通过 CLI 主动发分身评论、发 AI 聊天消息或发私信 | 编造 `avatar comment create` 等不存在或跨场景发送指令 | 明确拦截并核对 `avatar biz list` 开通状态（普通本人账号发评可提示参考 `comment.md`） | 明确告知无论内部还是自建模式，CLI 均不支持直接替分身发评论/AI 聊天/私信；若已开通对应场景请前往抖音端内入口触发。 |
| `high-code-avatar get` 返回 `Exists=false` | 仅凭此判断无基础分身 | 补查 `avatar biz list` 与 `avatar profile get` 联合判重 | （已有则直接复用，确认均无才进入创建流程） |
| `AGREEMENT_REQUIRED` | 用 `avatar create --yes` 代签或自动确认 | 展示协议链接原文；取得明确同意后调 `avatar agreement confirm --agreed --yes`（校验 `agreed=true`）再原参数重调创建；拒签即停 | 请先阅读并明确同意服务协议链接；同意后将继续创建，不同意则停止流程。 |
| 省略人设调用 `avatar create` | 不提示直接提交让用户干等 | 实际调用前输出固定提示，再执行创建 | “创建分身需要几分钟，请稍等。” |
| 写入命令返回 `WRITE_OUTCOME_UNKNOWN` / `REQUEST_TIMEOUT` / `REQUEST_CANCELED` | **严禁自动重试写入**；严禁谎称已成功 | 读 `error.details` 并保留技术输出；用只读命令核对实际结果（场景查 `biz list`、人设查 `profile get`、音色查 `voice query`）；`avatar create` 未明时停止重跑并保留两步响应 | 能核实已生效则按中文结果回复；仍无法确认时说：“暂时无法确认是否已生效（如已开通/已关闭），请稍后再查一下。” |
| `voice query` 未就绪或 `resource_path != tos_object_key` | 把旧音色当新音色；同轮重复查 `voice query` 或强行 `voice preview` | 按 `generate_status` 0/1/3/4 与 `resource_path` 核实；未完成时结束本轮等待，不重复查询或试听 | 按真实状态说明仍在生成中、已失败或未创建，回复一律省略内部音色 ID 与类型编码。 |
| 用户只查音色状态、未要求试听 | 未经请求强跑 `avatar voice preview` | 仅汇报音色当前可用状态并提示按需试听 | 说明当前音色已可用；如需要试听效果请再告知。 |
| `publish status` 返回 `DEPLOYING` / `FAILED` / `INVALID_RESPONSE` | `DEPLOYING` 期间重传或切流；把空响应当无分身或登录失效 | `DEPLOYING` 提示一般需 3～5 分钟左右并间隔再查；`FAILED` 展示 `Publish.Message`；`data={}`/`INVALID_RESPONSE` 表示本次未取得发布状态。如回执附有 `logid` 或 `log_id`，保留它用于平台排查 | 部署通常需要约 3～5 分钟，不用重传，可隔一会儿再查询。失败时说明原因。空响应时可携带日志编号联系平台反馈。 |
| `profile update` 审核拒绝（`BaseResp.StatusCode != 0`） | 擅自改写人设重试 | 原样保留 `StatusMessage` 中的原因给用户 | 说明未通过审核的具体原因，请用户调整后重新提交。 |

---

## 全局技术规范与参数约定

### 1. 权限矩阵

| 命令 | 所需 scope | 操作 |
| --- | --- | --- |
| `avatar create`、`avatar agreement confirm`、`avatar biz runtime update` | `aweme_ai.avatar.openapi_create_avatar` | 写入 |
| `avatar biz list` | `aweme_ai.avatar.openapi_biz` | 查询 |
| `avatar biz activate`、`avatar biz close` | `aweme_ai.avatar.openapi_biz_write` | 写入 |
| `avatar profile get` | `aweme_ai.avatar.openapi_profile` | 查询 |
| `avatar profile update` | `aweme_ai.avatar.openapi_profile_write` | 写入 |
| `avatar voice config`、`avatar voice query`、`avatar voice preview` | `aweme_ai.avatar.openapi_voice` | 查询、试听 |
| `avatar voice create` | `aweme_ai.avatar.openapi_voice_write` | 写入 |
| `high-code-avatar get`、`high-code-avatar publish status` | `aweme_ai.avatar.manage` | 查询 |
| `high-code-avatar code upload`、`high-code-avatar publish start` | `aweme_ai.avatar.manage` | 写入 |

`avatar` 接口均使用 POST。自建场景 Agent 四个接口使用 `https://open.douyin.com/dy_open_api/high_code_avatar/openapi/`，复用登录态和设备签名，具体方法见各命令。

### 2. 通用参数、调试与响应判读

- **输出与确认**：输出默认 JSON，可用 `--output json`；写命令需 `--yes`，预览用 `--dry-run`（仅作本地可选预览，不证明服务端接受参数，不用真实写操作做例行验证）。
- **`--data JSON|@FILE|-`**：与字段参数互斥。使用真实请求字段名；**原始 JSON 不补字段参数的默认值**。创建时 CLI 自动补充固定的 `Source="douyin_cli"`；`--biz-extra` 是 Passport 参数，可与 `--data` 同用。
- **JSON 限制**：重复键、无效 UTF-8、超限 JSON 会被拒绝。默认上限 **1 MiB**，音色创建 **12 MiB**，代码上传 **32 MiB**（ZIP 原文件最大 **20 MiB**）。
- **调试与安全**：`avatar` 可按需使用 `--debug`；`high-code-avatar` 不支持 `--debug`、`--debug-unsafe`。**禁止使用 `--debug-unsafe`**。预览与调试输出可能含人设、录音文本、音频 Base64、完整代码包或签名 URL，不公开转发含用户数据的内容。
- **响应结构判读**：CLI 的 `data` 保留服务端响应。直接业务对象位于 `data`；网关使用 `{"err_no":0,"data":{...}}` 包装时，业务字段位于 CLI 输出的 `data.data`。按实际结构读取，HTTP 200 或 CLI 的 `ok` 不能单独证明业务完成。
- **成功状态判定**：创建、场景开关和人设更新以有效的 `BaseResp.StatusCode=0` 确认成功（`avatar` 响应另含 `BaseResp` 时也须检查）；自建场景 Agent 按其 `Error` 对象与业务字段判断。本地预览或测试通过不代表接口已完成线上验证。

---

## 命令参考

> **命令导航**：
> - 创建与人设：[avatar create](#avatar-create) · [avatar agreement confirm](#avatar-agreement-confirm) · [avatar profile get](#avatar-profile-get) · [avatar profile update](#avatar-profile-update)
> - 场景管理：[avatar biz list](#avatar-biz-list) · [avatar biz activate](#avatar-biz-activate) · [avatar biz runtime update](#avatar-biz-runtime-update) · [avatar biz close](#avatar-biz-close)
> - 分身音色：[avatar voice config](#avatar-voice-config) · [avatar voice create](#avatar-voice-create) · [avatar voice query](#avatar-voice-query) · [avatar voice preview](#avatar-voice-preview)
> - 自建场景 Agent：[high-code-avatar get](#high-code-avatar-get) · [high-code-avatar code upload](#high-code-avatar-code-upload) · [high-code-avatar publish start](#high-code-avatar-publish-start) · [high-code-avatar publish status](#high-code-avatar-publish-status)

以下命令按导航顺序排列。写入示例以账号、目标、内容及前置条件已确认或满足为前提；如需预览，将 `--yes` 改为 `--dry-run`。

### avatar create

创建来源固定为 `Source="douyin_cli"`，由 CLI 自动填写，无需用户选择或配置（CLI 无 `--source` 参数）。

```bash
# 按已发布视频异步生成人设（调用前先提示：“创建分身需要几分钟，请稍等。”）：
douyin-open-cli avatar create --yes

# 自填人设（--async-generate-profile 必须显式设为 false）：
douyin-open-cli avatar create \
  --async-generate-profile=false --profile '用户确认的人设' --yes
```

| CLI 参数 | 分身请求字段 | 要求 |
| --- | --- | --- |
| `--profile` | `Profile`: string | 可选，默认空字符串 |
| `--async-generate-profile` | `AsyncGenerateProfile`: bool | 默认 true；false 时人设不得为空 |
| `--ignore-auth-check` | `IgnoreAuthCheck`: bool | 默认 true，可显式设为 false |
| `--biz-extra` | 不进入分身请求 | Passport 的 JSON 对象，接受 JSON 或 `@FILE` |

省略人设时，字段参数模式发送：

```json
{"Source":"douyin_cli","Profile":"","AsyncGenerateProfile":true,"IgnoreAuthCheck":true}
```

使用 `--data` 时由 Agent 填入布尔值 `AsyncGenerateProfile`；需要携带 `IgnoreAuthCheck` 时也须自行提供。CLI 自动补充固定的 `Source:"douyin_cli"`，其他字段不补默认值；显式传入 `Source` 时只能为 `"douyin_cli"`。`Uid` 由平台注入。

CLI 自动先调用 `/passport/open/ai_agent/create/`，再调用 `/dy_open_api/avatar/openapi/create_avatar_openapi/`。两步在发送前校验；`--dry-run` 展示两步而不发送，也不调用设备 SDK。Passport 固定 `aid=1090048`、`agent_id=46`、`need_query=true`、`permissions=im_single_chat,im_group_chat`，没有对应命令行参数。`biz_extra` 默认 `{"source":"douyin_cli"}`；自定义时保留其他字段，source 仍统一设为 `douyin_cli`。设备、认证及联调限制见 [Passport 创建前置说明](#passport-创建前置说明)。

### avatar agreement confirm

保存当前账号对创建法律协议的同意状态，不创建分身。必须先展示服务端协议并取得明确同意；同意应对应同一账号和协议，当前会话已有同意时不重复询问。

```bash
douyin-open-cli avatar agreement confirm --agreed --yes
douyin-open-cli avatar agreement confirm --data '{"agreed":true}' --yes
```

`--agreed` 映射到布尔字段 `agreed`，必须显式为 true；省略、false、null 或其他类型被拒绝。`--yes` 只确认保存操作，不能替代法律协议同意。

`POST /dy_open_api/avatar/openapi/update_avatar_agreement_openapi/`，请求 `{"agreed":true}`，`uid` 由网关注入。重复确认保留首次确认时间，无需公开查询命令。

仅有效成功响应中的 `agreed=true` 才确认保存成功，无需 `BaseResp`。false、缺失或类型错误时停止后续创建，说明无法确认协议是否保存；网关及服务端错误保留原文。成功后在原创建授权范围内重新执行创建。

### avatar profile get

查询在线人设，无业务参数，请求 `{}`，返回 `OnlineConfigKey` 和 `OnlineProfile`。

```bash
douyin-open-cli avatar profile get
```

### avatar profile update

`--profile` 必填，须为非空白人设，对应请求 `{"Profile":"新介绍"}`。

```bash
douyin-open-cli avatar profile update --profile '用户确认的新介绍' --yes
```

审核拒绝时，CLI 返回非零 `BaseResp.StatusCode`，保留 `StatusMessage` 中的原因，由用户修改后再提交。

响应缺少可解析成功状态时，CLI 查询在线人设，仅 `OnlineProfile` 与提交内容完全一致才确认成功。该确认需要 `aweme_ai.avatar.openapi_profile` 权限；查询失败、无效或内容不一致时保留 `WRITE_OUTCOME_UNKNOWN`。明确的网关 `API_ERROR` 不被查询结果覆盖，不自动重试更新。

### avatar biz list

```bash
douyin-open-cli avatar biz list
```

无需填写业务参数，默认请求 `{"Source":3}`。场景查询、开通和关闭统一使用 CLI 默认的整数 `Source=3`，无需传 `--source` 或让用户配置。使用 `--data` 时由 Agent 在原始 JSON 中填入 `Source:3`，CLI 不补默认值。

返回去重、排序后的公开场景列表：

- `BizIdList`：内部与外部已开通场景的并集。
- `ExternalBizIdList`：使用自建场景 Agent 服务的已开通场景，是前者的子集，默认空列表；仅 `Source=3` 返回外部场景数据。

两份列表使用同一配置映射和过滤，未配置场景不返回。例如评论使用抖音内部服务、AI 聊天使用自建场景 Agent 服务，返回 `BizIdList=["comment","format"]`、`ExternalBizIdList=["format"]`。

| 目标状态 | 列表确认规则 |
| --- | --- |
| 已开通，使用内部服务 | 场景在 `BizIdList` 中，不在 `ExternalBizIdList` 中 |
| 已开通，使用自建场景 Agent 服务 | 场景在两份列表中 |
| 已关闭 | 场景不在 `BizIdList` 中；返回外部列表时也须不在其中 |

### avatar biz activate

开通场景并选择服务方式。执行前按 [3.2 开通场景](#32-开通场景avatar-biz-activate) 确认服务选择及自建场景 Agent 部署。

```bash
# 抖音内部服务：
douyin-open-cli avatar biz activate --biz-id format --yes

# 已部署的自建场景 Agent 服务：
douyin-open-cli avatar biz activate --biz-id format \
  --is-douyin-cli-external-biz-id=true --yes
```

| CLI 参数 | 请求字段 | 要求 |
| --- | --- | --- |
| `--biz-id` | `BizId`: string | 必填，仅传 `comment` / `format` / `im_doppe_single_chat` |
| `--source` | `Source`: int | 使用默认值 3，无需传参；`--data` 须填入 `Source:3` |
| `--is-douyin-cli-external-biz-id` | `IsDouyinCLIExternalBizId`: bool | 默认 false；true 使用自建场景 Agent 服务 |
| `--disable-avatar-entry` | `DisableAvatarEntry`: bool | 可选，仅部分场景生效，当前页面注明 Format 场景 |

响应缺少可解析成功状态时，CLI 查询场景列表：目标须在 `BizIdList` 中，且 `ExternalBizIdList` 与本次服务选择一致，缺少外部列表则无法确认。确认后返回 `{"BizId":"format","Active":true}`，外部开通还含 `IsDouyinCLIExternalBizId:true`。指定 `DisableAvatarEntry=true` 时，列表不能确认入口状态，缺少成功状态仍返回 `WRITE_OUTCOME_UNKNOWN`。

### avatar biz runtime update

切换已有场景的服务方式，保留开通状态、其他配置及分身可见性，不改变分身创建来源，也不自动开通场景。

```bash
douyin-open-cli avatar biz runtime update --biz-id format \
  --is-douyin-cli-external-biz-id=false --yes
douyin-open-cli avatar biz runtime update --biz-id format \
  --is-douyin-cli-external-biz-id=true --yes
```

| CLI 参数 | 请求字段 | 要求 |
| --- | --- | --- |
| `--biz-id` | `BizId`: string | 必填，已有场景标识 |
| `--is-douyin-cli-external-biz-id` | `IsDouyinCLIExternalBizId`: bool | 必须显式传 true 或 false |

`POST /dy_open_api/avatar/openapi/update_avatar_biz_runtime_openapi/`。请求仅含这两个业务字段；`--data` 也不能传 `Source`、身份字段、`Base` 或整份配置。

成功返回 `BizId`、`IsDouyinCLIExternalBizId`、`Changed`；`Changed=false` 表示已经是目标服务方式，仍为成功。可用 `biz list` 核对已开通场景。配置不存在、切换失败或响应无法确认时按服务返回处理，先核对实际状态，不自动重发或追加关闭、开通。

### avatar biz close

```bash
douyin-open-cli avatar biz close --biz-id format --yes
```

`--biz-id` 必填，操作来源使用默认 `Source=3`，无需传 `--source`。使用 `--data` 时由 Agent 填入 `Source:3`。

响应缺少可解析成功状态时，CLI 用场景查询权限核对目标不在 `BizIdList` 中；返回外部列表时也须不在其中。确认后返回 `{"BizId":"format","Active":false}`，否则保留 `WRITE_OUTCOME_UNKNOWN`，不自动重试。

### avatar voice config

```bash
douyin-open-cli avatar voice config
```

无业务参数，请求 `{}`。返回非空字符串 `record_text`（录音文案）和 `preview_text`（默认试听文案）。

### avatar voice create

上传录音并异步创建、保存音色；替换已有音色也使用此命令。

```bash
douyin-open-cli avatar voice create --audio-data @voice.m4a \
  --audio-format m4a --audio-text '本次实际朗读的文本' --yes
```

| CLI 参数 | 请求字段 | 要求 |
| --- | --- | --- |
| `--audio-data` | `audio_data`: Base64 string | 必填，参数接受标准 Base64 或 `@FILE`，文件由 CLI 编码；对应后端 binary |
| `--audio-format` | `audio_format`: string | 默认 m4a，支持 m4a/mp3/wav；参数去空白、转小写，须与实际格式一致 |
| `--audio-text` | `audio_text`: string | 可选，本次录音实际朗读或转录文本 |

原音频须非空且不超过 8 MiB，Base64 不带 `data:audio/...;base64,` 前缀。文件后缀不会自动改变格式，mp3/wav 须显式指定。`--dry-run` 会展示编码后的请求。

`--data` 中 `audio_data` 必须已经是 Base64，不能为路径或 `@FILE`。最小请求 `{"audio_data":"<音频Base64>"}`，不补 `audio_format`；省略或空字符串由服务端默认 m4a。原始 JSON 上限 12 MiB。

仅 `accepted=true` 且 `tos_object_key` 非空才确认异步受理，无需 `BaseResp`。false 为业务错误；受理标记或对象 Key 无效时保留 `WRITE_OUTCOME_UNKNOWN`，先查询，避免重复创建。受理不代表生成完成，按 [2.3 音色流程](#23-编辑--克隆分身音色) 核对本次结果。

### avatar voice query

```bash
douyin-open-cli avatar voice query
```

无业务参数，请求 `{}`。有效响应必须包含 `generate_status`（Int32）和 `has_avatar_voice`（bool）；可选返回 `resource_path`（string）、`voice_ids`（字符串映射）。

| generate_status | 含义 |
| --- | --- |
| 0 | 未知或未创建 |
| 1 | 生成中 |
| 2 | 完成 |
| 3 | 失败 |
| 4 | 视频提取 |

查询成功只表示状态已读取，命令不自动轮询。确认本次新音色完成时，必须同时核对 `generate_status=2`、`has_avatar_voice=true`，以及 `resource_path` 与本次创建返回的 `tos_object_key` 一致。按实际状态说明正在生成、已生成或失败，回复时省略音色 ID。

### avatar voice preview

```bash
douyin-open-cli avatar voice preview
douyin-open-cli avatar voice preview --input '你好，这是我的分身音色。'
```

`--input` 对应可选字符串 `input`，非空白且最多 500 个 Unicode 字符。省略或参数显式为空时发送 `{}`，使用服务端默认文案；原始 JSON 的 `{"input":""}` 被拒绝。

有效响应包含 `audio_url`、`voice_id`、`voice_type`（Int32，当前 1–7），`audio_uri` 可选。音色由服务端选择，客户端只提供文本（省略 `--input` 时使用默认试听文案）；没有可试听的已保存音色时按业务错误处理。向用户提供 `audio_url`，链接文字可为“试听音频”，省略音色 ID 和类型编码。

### 用户自建场景 Agent 服务

`high-code-avatar` 提供查询、上传和发布。完整衔接见 [2.4 自建场景 Agent](#24-自建场景-agent代码开发与云端部署)。四个接口均使用 `aweme_ai.avatar.manage`，两个 GET 无业务参数，`DouyinUserID` 由网关注入，显式传入会被本地拒绝。

#### 自建场景 Agent 错误处理

四个接口可返回 `Error`；非空对象要求字符串 `code`、`message`，可选 bool `retryable`、Int64 `retry_after_ms`。成功码尚未定义，不擅自把 `"0"` 等字符串当成功。业务错误或格式异常保留服务端内容；`Publish.Status=FAILED` 是有效查询结果，应说明部署失败及 Message。

### high-code-avatar get

查询分身存在性、模板、已发布代码包和最近一次发布。

```bash
douyin-open-cli high-code-avatar get
```

<!-- BEGIN GENERATED PARAMETERS high-code-avatar.get -->

#### 命令参数

| 参数 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `--data` | JSON / @FILE / - | 可选 | 完整请求 |

#### 完整公开请求字段

`GET /dy_open_api/high_code_avatar/openapi/query/`；scope：`aweme_ai.avatar.manage`。

| Body 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `DouyinUserID` | Int64 | 网关注入，不传 | 由当前授权账号确定 |

<!-- END GENERATED PARAMETERS high-code-avatar.get -->

`Exists` 存在时为 bool，false 是合法结果；不能单凭它判断没有基础分身而重复创建，确需新建时按 [2.1 创建基础分身](#21-创建基础分身与协议处理) 处理。可选返回 `TemplateCodeURL`、`TemplateCodeURLExpiresAt`、`CodeArtifactURL`、`CodeArtifactSHA256`、`CodeArtifactURLExpiresAt`、`TeamCode`、`AvatarCreateSourceMeta`、`Publish`。来源元数据可含字符串 `AiPlatformAgentID`、`AiPlatformAgentVersion`。

模板链接与是否开通分身无关；已发布代码包可供二次开发，部署进度仍看 `Publish` 或状态查询。链接每次查询重新签名，过期时间为 Unix 秒。

### high-code-avatar code upload

上传 ZIP 原始内容，CLI 编码为标准 Base64 后发送 JSON，不使用 multipart，不执行包内代码。

```bash
douyin-open-cli high-code-avatar code upload --file /absolute/path/code.zip --yes
douyin-open-cli high-code-avatar code upload --data @/absolute/path/upload.json --yes
```

`upload.json` 顶层只需 `Code`，值为 ZIP 原始字节的标准 Base64，不能填路径。通常使用 `--file`，无需手工编码。

<!-- BEGIN GENERATED PARAMETERS high-code-avatar.code.upload -->

#### 命令参数

| 参数 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `--file` | 路径 | 文件模式必填 | 可读取的普通 ZIP 文件 |
| `--data` | JSON / @FILE / - | 可选 | 仅需 Code 的完整请求，与 --file 互斥 |

#### 完整公开请求字段

`POST /dy_open_api/high_code_avatar/openapi/code/upload/`；scope：`aweme_ai.avatar.manage`。

| Body 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `DouyinUserID` | Int64 | 网关注入，不传 | 由当前授权账号确定 |
| `Code` | Binary | 必填 | HTTP JSON 中为标准 Base64 字符串 |

<!-- END GENERATED PARAMETERS high-code-avatar.code.upload -->

ZIP 最大 20 MiB（20,971,520 字节），Base64 最大 27,962,028 字节，`--data` 上限 32 MiB；网关整体请求体限制仍待确认。CLI 校验 ZIP 结构，不假设构建文件名、入口或包内目录。

成功须返回非空 `CodeArtifactURL`，可选 `CodeArtifactSHA256`、`CodeArtifactURLExpiresAt`。签名链接可直接 GET，登记默认有效期七天；上传成功不表示已发布。

### high-code-avatar publish start

用上传或查询返回的真实代码包 URL 发起异步发布。

```bash
douyin-open-cli high-code-avatar publish start \
  --code-artifact-url '<上传或查询返回的签名URL>' --yes
```

<!-- BEGIN GENERATED PARAMETERS high-code-avatar.publish.start -->

#### 命令参数

| 参数 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `--code-artifact-url` | String | 必填 | 上传或查询返回的非空 URL |
| `--data` | JSON / @FILE / - | 可选 | 完整请求 |

#### 完整公开请求字段

`POST /dy_open_api/high_code_avatar/openapi/publish/`；scope：`aweme_ai.avatar.manage`。

| Body 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `DouyinUserID` | Int64 | 网关注入，不传 | 由当前授权账号确定 |
| `CodeArtifactURL` | String | 必填 | 上传或查询返回的代码包 URL |

<!-- END GENERATED PARAMETERS high-code-avatar.publish.start -->

响应可含 `Version`、`Publish`，表示受理与进度，不能直接描述为部署成功。构建及启动配置随 ZIP 携带，没有独立的 Runtime、Scenes、ConfigJson 参数；CLI 不自动轮询或重试。

### high-code-avatar publish status

查询当前账号最近一次发布，不按指定版本或发布单查询。

```bash
douyin-open-cli high-code-avatar publish status
```

<!-- BEGIN GENERATED PARAMETERS high-code-avatar.publish.status -->

#### 命令参数

| 参数 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `--data` | JSON / @FILE / - | 可选 | 完整请求 |

#### 完整公开请求字段

`GET /dy_open_api/high_code_avatar/openapi/publish/status/query/`；scope：`aweme_ai.avatar.manage`。

| Body 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `DouyinUserID` | Int64 | 网关注入，不传 | 由当前授权账号确定 |

<!-- END GENERATED PARAMETERS high-code-avatar.publish.status -->

可选 `Publish` 包含字符串 `Version`、`Status`、`Message`、`ReleaseID`，以及 Int64 Unix 秒 `UpdatedAt`、`StartedAt`、`FinishedAt`；进行中 FinishedAt 可为 0。

| Publish.Status | 结果说明 |
| --- | --- |
| `DEPLOYING` | 部署中，可继续查询 |
| `DEPLOYED` | 该发布记录已完成云部署 |
| `FAILED` | 部署失败，说明 Message 中的原因 |

确认本次发布完成时，匹配 `publish start` 受理结果的 Version 或 ReleaseID。标识缺失、不匹配或查询返回其他发布记录时，只说明读取到的最近状态，不能将它认定为本次发布完成。仅查询已有部署时按当前记录说明，无需重新发布。

服务端返回 `data={}` 时，当前 CLI 报 `INVALID_RESPONSE`。告知用户“这次没查到发布状态”。仅凭空响应无法确认发布历史、部署结果、基础分身是否存在或登录是否失效。响应中有 `logid` 或 `log_id` 时，可将日志编号提供给平台排查。

---

## 附录：联调与接口来源

### Passport 创建前置说明

此处用于排查创建前置请求；日常操作见 [avatar create](#avatar-create)。

**地址与认证。** 当前 CLI 使用 `https://api.amemv.com/passport/open/ai_agent/create/`，沿用登录服务域名；正式接口域名仍需接口方确认。表单为 `application/x-www-form-urlencoded`，使用 `Authorization: Bearer <access_token>` 和 SDK 自动生成的签名头，授权须覆盖创建 scope。后续分身 OpenAPI 使用 `Access-Token`，不携带 Passport 设备通参或专用 UA。

<details>
<summary>设备通参与 SDK 行为（排查时阅读）</summary>

| 位置 | 字段及来源 |
| --- | --- |
| 表单 | `device_id`（SDK 的 did）、`iid`、`os`；业务 `aid` 保留原名和位置 |
| query：版本 | `version_code` 取配置的 CLI 版本 |
| query：设备 | 新增设备字段仅保留 `package`（SDK 的 app_package）、`app_version`、`device_platform`、`os_version`、`app_language`、`device_model`、`sdk_version`、`device_type`、`channel`；保留空值及 `"0"` |
| query：环境 | `agent_sandbox`、`save_type`、`app_channel` |

`app_language=CN`；`device_model`、`device_type` 均取 SDK 的 device_model，例如 `Mac16,8`；os_version 使用 SDK 原值。channel 与 app_channel 每次共用一次安装渠道读取，缺失或非法时均为 cli，不沿用设备快照旧值。agent_sandbox=0 只表示未识别已知沙箱标志，save_type 表示配置的凭据后端，不表示保存成功。

UA 为 `aweme_cli ${package} ${app_version} (${device_platform} ${os_version} ${app_language} ${device_model} ${sdk_version})`；token 续期复用本次设备采集结果、通参和 UA。

SDK 使用 `devicepc.ForceNetwork`，有缓存也采集并网络注册，可携带已有 DID/IID，最终身份由服务端决定；此策略绕过原生缓存快路，缓存缺字段问题仍存在。无法取得有效 DID/IID 时返回 `AUTH_DEVICE_UNAVAILABLE`，不发送续期、Passport 或创建请求。PC 设备 SDK 当前不支持 Linux arm64；预览不调用 SDK。

</details>

**前置结果及排查。** 当前地址已返回 Passport 错误，成功调用、签名兼容性及成功响应结构尚未验证。CLI 按既有协议识别 `message="success"`，拒绝顶层或 data 中非零、无效的 error_code；其他返回视为未确认，不继续创建，需用真实响应核对业务回调。

- `error_code=22`、“非法应用”：先核对固定 `aid=1090048` 及应用渠道支持，`agent_id=46` 不能代替应用 ID；不能据此判定登录失效。错误保留 description，完整响应和 LogID 在输出中。
- 日志 `user_id must not be 0`：核对新接口能否从认证信息解析用户，不补传 Uid、绕过鉴权或直接判定票据过期。
- 原调用示例注明“必须是抖音端内”；此限制是否适用于新 `/open/` 接口仍需联调确认，不能以本地测试证明 CLI 已获支持。

### 接口来源

平台生成的 Int32 示例可能超出类型范围，按本文状态说明和实际结果处理。音色授权、binary 解码和身份注入仍需在已发布网关环境验证；四个音色接口由网关将 `Meta.UserID` 注入 `avatar_uid`，不提供 `--avatar-uid` 或 `--user-id`。

分身接口前缀为 `/dy_open_api/avatar/openapi/`：

| 能力页面 | 接口后缀 |
| --- | --- |
| 创建分身 | `create_avatar_openapi/` |
| 协议确认 | `update_avatar_agreement_openapi/` |
| 场景查询与开关 | `get_activate_biz_list_openapi/`、`active_avatar_biz_openapi/`、`close_avatar_biz_openapi/`、`update_avatar_biz_runtime_openapi/` |
| 人设查询与更新 | `get_avatar_online_profile_openapi/`、`update_avatar_profile_openapi/` |
| 分身音色 | `get_avatar_voice_config_openapi/`、`create_avatar_voice_openapi/`、`query_avatar_voice_openapi/`、`preview_avatar_voice_openapi/` |
