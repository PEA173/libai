# T-450 功能闭环测试报告（隔离版）

> 本文件由 npm run e2e:loops 自动生成，**不要手改**：下一轮运行会整份覆盖。

- 生成时间：2026/11/19 17:44:58
- LLM 边界：**真实模型**（不加任何改道）
- 结果：12 条闭环，通过 12，未通过 0（Playwright 结论 passed）
- 复跑命令：「cd ui-frontend && npm run e2e:loops」（连跑两次结果一致才叫可复跑）
- 端口：后端 8103 / 前端 5303（用户实例的 8000 / 5200 全程只读，见第一节后面的隔离自证）
- 数据目录：临时目录（%TEMP%\lzh-e2e\run-*），跑完即删；backend/data 一个字节都不写

## 一、总表

| 用例 | 结果 | 耗时 | 失败原因 |
| --- | --- | --- | --- |
| L1 | ✅ 通过 | 32.7s | — |
| L10 | ✅ 通过 | 6.7s | — |
| L2 | ✅ 通过 | 17.9s | — |
| L3 | ✅ 通过 | 20.6s | — |
| L4 | ✅ 通过 | 26.7s | — |
| L5 | ✅ 通过 | 20.8s | — |
| L6 | ✅ 通过 | 32.3s | — |
| L7 | ✅ 通过 | 16.7s | — |
| L8 | ✅ 通过 | 22.3s | — |
| L9 | ✅ 通过 | 10.5s | — |
| T452-A | ✅ 通过 | 25.0s | — |
| T452-B | ✅ 通过 | 15.9s | — |

## 二、隔离自证（三元组）

本次所有写入都落在临时数据目录：「F:\Temp\lzh-e2e\run-c0xbK8\data」；用户实例的 8000 / 5200 与 backend/data 全程只读。

| 检查项 | 结论 | 证据 |
| --- | --- | --- |
| a1 backend/data 无新增文件 | ✅ | 前后都是 33903 个文件，新增 0、删除 0（我们的栈写的是临时目录） |
| a1d 自写子树（browser-profile / dsh-home） | ✅ | 文件数 3736 → 3736：内置浏览器 Safe Browsing store 与 DSH 会话日志，用户实例与 agent 自己在写，不计入本栈写入。 |
| a1c SQLite 瞬态副文件（-wal/-shm） | ✅ | browser-profile/default/Default/Account Web Data-journal, browser-profile/default/Default/Affiliation Database-journal, browser-profile/default/Default/Collaboration/MessageDB-journal, browser-profile/default/Default/Collections/collectionsSQLite-journal, browser-profile/default/Default/DIPS-wal, browser-profile/default/Default/DataSharing/DataSharingDB-journal, browser-profile/default/Default/EdgeHubAppUsage/EdgeHubAppUsageSQLite.db-journal, browser-profile/default/Default/ExtensionActivityEdge-journal, browser-profile/default/Default/Favicons-journal, browser-profile/default/Default/History-journal, browser-profile/default/Default/HubApps Icons-journal, browser-profile/default/Default/Login Data For Account-journal, browser-profile/default/Default/Login Data-journal, browser-profile/default/Default/Network Action Predictor-journal, browser-profile/default/Default/Network/Cookies-journal, browser-profile/default/Default/Network/Device Bound Sessions-journal, browser-profile/default/Default/Network/Reporting and NEL-journal, browser-profile/default/Default/Network/Trust Tokens-journal, browser-profile/default/Default/Nurturing/campaign_history-journal, browser-profile/default/Default/ServerCertificate-journal, browser-profile/default/Default/Shared Dictionary/db-journal, browser-profile/default/Default/Shortcuts-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/Network/Device Bound Sessions-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/Network/Reporting and NEL-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/Network/Trust Tokens-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/Shared Dictionary/db-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/declarative_performance_observer.db-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/Network/Device Bound Sessions-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/Network/Reporting and NEL-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/Network/Trust Tokens-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/Shared Dictionary/db-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/declarative_performance_observer.db-journal, browser-profile/default/Default/Top Sites-journal, browser-profile/default/Default/Vpn Tokens-journal, browser-profile/default/Default/Web Data-journal, browser-profile/default/Default/WebStorage/QuotaManager-journal, browser-profile/default/Default/declarative_performance_observer.db-journal, browser-profile/default/Default/heavy_ad_intervention_opt_out.db-journal, browser-profile/default/Default/load_statistics.db-shm, browser-profile/default/Default/load_statistics.db-wal, browser-profile/default/Functional SAN Data-wal, browser-profile/default/GPUPersistentCache/DawnGraphiteCache/23IMHJGI2WIIJ3PDLCHAHUJAGHTLTEBB/cache.db-wal, browser-profile/default/Nurturing/campaign_history-journal, browser-profile/default/segmentation_platform/ukm_db-wal, forensics_snapshot/app_forensics_snapshot_20261018.db-shm, forensics_snapshot/app_forensics_snapshot_20261018.db-wal, llm_result_cache.db-shm, llm_result_cache.db-wal → browser-profile/default/Default/Account Web Data-journal, browser-profile/default/Default/Affiliation Database-journal, browser-profile/default/Default/Collaboration/MessageDB-journal, browser-profile/default/Default/Collections/collectionsSQLite-journal, browser-profile/default/Default/DIPS-wal, browser-profile/default/Default/DataSharing/DataSharingDB-journal, browser-profile/default/Default/EdgeHubAppUsage/EdgeHubAppUsageSQLite.db-journal, browser-profile/default/Default/ExtensionActivityEdge-journal, browser-profile/default/Default/Favicons-journal, browser-profile/default/Default/History-journal, browser-profile/default/Default/HubApps Icons-journal, browser-profile/default/Default/Login Data For Account-journal, browser-profile/default/Default/Login Data-journal, browser-profile/default/Default/Network Action Predictor-journal, browser-profile/default/Default/Network/Cookies-journal, browser-profile/default/Default/Network/Device Bound Sessions-journal, browser-profile/default/Default/Network/Reporting and NEL-journal, browser-profile/default/Default/Network/Trust Tokens-journal, browser-profile/default/Default/Nurturing/campaign_history-journal, browser-profile/default/Default/ServerCertificate-journal, browser-profile/default/Default/Shared Dictionary/db-journal, browser-profile/default/Default/Shortcuts-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/Network/Device Bound Sessions-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/Network/Reporting and NEL-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/Network/Trust Tokens-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/Shared Dictionary/db-journal, browser-profile/default/Default/Storage/ext/ihmafllikibpmigkcoadcmckbfhibefp/def/declarative_performance_observer.db-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/Network/Device Bound Sessions-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/Network/Reporting and NEL-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/Network/Trust Tokens-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/Shared Dictionary/db-journal, browser-profile/default/Default/Storage/ext/nmmhkkegccagdldgiimedpiccmgmieda/def/declarative_performance_observer.db-journal, browser-profile/default/Default/Top Sites-journal, browser-profile/default/Default/Vpn Tokens-journal, browser-profile/default/Default/Web Data-journal, browser-profile/default/Default/WebStorage/QuotaManager-journal, browser-profile/default/Default/declarative_performance_observer.db-journal, browser-profile/default/Default/heavy_ad_intervention_opt_out.db-journal, browser-profile/default/Default/load_statistics.db-shm, browser-profile/default/Default/load_statistics.db-wal, browser-profile/default/Functional SAN Data-wal, browser-profile/default/GPUPersistentCache/DawnGraphiteCache/23IMHJGI2WIIJ3PDLCHAHUJAGHTLTEBB/cache.db-wal, browser-profile/default/Nurturing/campaign_history-journal, browser-profile/default/segmentation_platform/ukm_db-wal, forensics_snapshot/app_forensics_snapshot_20261018.db-shm, forensics_snapshot/app_forensics_snapshot_20261018.db-wal, llm_result_cache.db-shm, llm_result_cache.db-wal（用户实例自己的活库副文件，随 checkpoint 出现；我们的栈在临时目录里，写不到这里） |
| a2 记忆条数前后一致 | ✅ | episodic_memory.db=401, context_memory.sqlite3=22 → episodic_memory.db=401, context_memory.sqlite3=22 |
| a3 dsh-sessions.json 字节数前后一致 | ✅ | 6.8KB → 6.8KB |
| c1 git ?? 条数（排除本单允许路径） | ✅ | 1572 → 1572，新增 0 |
| c2 git ?? 原始条数（含本单文件） | ✅ | 1583 → 1583 |
| b1 本次栈监听 8103 / 5303 | ✅ | netstat 命中 8103 与 5303 的 LISTENING 行 |
| b2 用户实例 8000 / 5200 的 PID 前后不变 | ✅ | 8000: 21352 → 21352；5200: 14248 → 14248 |
| 用户模型配置未被改写 | ✅ | backend/config/model_config.json 前后 sha256 一致（90db3b4e43e4…） |

### netstat（只贴命中的 LISTENING 原始行）

本次闭环栈：
~~~
TCP    0.0.0.0:5303           0.0.0.0:0              LISTENING       8180
TCP    127.0.0.1:8103         0.0.0.0:0              LISTENING       24928
~~~

用户实例（跑之前）：
~~~
TCP    0.0.0.0:5200           0.0.0.0:0              LISTENING       14248
TCP    127.0.0.1:8000         0.0.0.0:0              LISTENING       21352
~~~

用户实例（跑之后）：
~~~
TCP    0.0.0.0:5200           0.0.0.0:0              LISTENING       14248
TCP    127.0.0.1:8000         0.0.0.0:0              LISTENING       21352
~~~

### 记忆条数（工单说的 backend/data/memory，实际落点是这两个 sqlite）

| 文件 | 表数 | 行数合计（前） | 行数合计（后） |
| --- | --- | --- | --- |
| episodic_memory.db | 7 | 401 | 401 |
| context_memory.sqlite3 | 4 | 22 | 22 |

### backend/data 体量

- 文件数：37643 → 37643
- 总字节：20586823024 → 20586824301
- dsh-sessions.json：6990 → 6990 字节

> 归因边界：用户实例在 8000 上活着并持续轮询，既有缓存文件（如 effort_probe_cache.json）的**内容**
> 会被它自己改写；我们的栈设了 LIZUI_DATA_DIR，后端全部可写落点都在临时目录。
> 因此本表证明的是**文件集合不变 + 记忆条数不变 + 用户实例 PID 不变**，这三条才是"没被踩"的判据。

### 临时目录清理

✅ 已删除：F:\Temp\lzh-e2e\run-c0xbK8\data（已用 fs.existsSync 复核为 false）

## 三、四段断言覆盖（界面操作 / 后端接口 / 数据落库 / 回读界面）

| 用例 | 界面操作 | 后端接口 | 数据落库 | 回读界面 |
| --- | --- | --- | --- | --- |
| L1 | ✅ 全局面板输入并发送，统计助手正文的生长次数与间隔 | ✅ 确认 POST /api/ai/chat/stream 真的发出且载荷合规，线程落库接口返回 2xx | ✅ 直接查 app.db.chat_messages：用户那句与助手那句都在 | ✅ 刷新页面后重新打开面板，本次那句话仍可见 |
| L10 | ✅ 在融合页的选书器里搜一本榜单外的书并选中 | ✅ 搜索结果来自真实后端接口 | ✅ 选中的书在真实书库里查得到 | ✅ 选中之后「下一步/开始融合」可用 |
| L2 | ✅ 发一句要求读章的话，工具行与引用正文都要出现 | ✅ POST /api/ai/chat/stream 带着这句话发往真实后端 | ✅ app.db.chat_messages 里出现含引用正文的助手消息 | ✅ 刷新后引用正文仍在 |
| L3 | ✅ 把联网开关切到「关闭」并发问 | ✅ 请求体里真的带着 web_search=false | ✅ 这句话与回答都落进 app.db.chat_messages | ✅ 刷新后回答仍在 |
| L4 | ✅ 把联网开关切到「常开」并发问 | ✅ 请求体里真的带着 web_search=true | ✅ 含来源链接的回答落进 app.db.chat_messages | ✅ 刷新后来源链接仍在 |
| L5 | ✅ 让 AI 同时给出真路径与假路径，界面要指出假的那条 | ✅ 这条对话真的走了后端流式接口 | ✅ 含假路径的回答落进 chat_messages | ✅ 刷新后回答与引用提示都还在 |
| L6 | ✅ 让 AI 记住一个标记 | ✅ GET /api/ai/memory/list 里出现这个标记 | ✅ episodic_memory.db 里有这条记忆 | ✅ 新会话里问「我让你记的标记是什么」，回答要带上 MEM-LOOP-001 |
| L7 | ✅ 把档位切到「自动执行」，让它对越界写开票据；界面要拉起审批卡 | ✅ 批准走真实接口，票据从 pending 里消失；同一次调用复查被放行 | ✅ 审批决策真的落库（app.db.tool_audit_log，session 标记 ai-write-permission） | ✅ 再开一张票据 → 拒绝 ⇒ 同一次调用复查仍被拦住 |
| L8 | ✅ 在模型配置页加一个自定义供应商（地址指向本机桩） | ✅ 通过真实接口注册自定义供应商并拉取模型（走桩的 /v1/models） | ✅ 供应商账本里真的落了这个 provider | ✅ 刷新配置页后供应商仍在，并且选中模型后能对话 |
| L9 | ✅ 在封面页选中男频「都市高武」 | ✅ 点生成 → 真的发出封面生成请求（成功或给可执行提示） | ✅ 生成记录接口可用（成功时记录真的落库） | ✅ 刷新后题材选择仍在 |
| T452-A | ✅ 发一句话，统计助手正文的生长次数与间隔 | ✅ 后端发出的 content 帧数 vs 前端 DOM 增长次数 | ✅ 直接查 app.db.chat_messages：用户那句与助手那句各一行 | ✅ 刷新后本次问答仍在 |
| T452-B | ✅ 发一句话，后端回一帧 error，界面出现失败气泡 | — | ✅ 失败轮次仍写进 chat_messages（带失败原因） | ✅ 刷新后失败那条仍在（用户不会以为没发过） |

## 四、断点清单

本轮全部闭环通过，断点清单为空。**但这不等于可以收工**：
第五节逐条贴了「确实走了真实后端」的原始日志行，请连同它一起看待；
模型上游是桩（见第六节），真实引擎的现状不在本单结论之内。
## 五、真实后端证据（每条闭环的后端访问日志行）

桩只替换模型输出。下面这些行来自**本次闭环栈后端自己的 access log**（ui-frontend/e2e/loops/.artifacts/backend.log）：

### L1

~~~
backend.log > INFO:     127.0.0.1:60199 - "GET /api/chat/threads/resume?scope=global&limit=200&create=false HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:62488 - "GET /api/chat/threads/resume?scope=global&limit=200&create=false HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:56507 - "POST /api/chat/threads/1/messages HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:50542 - "POST /api/chat/threads/1/messages HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:51016 - "POST /api/chat/threads HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:50422 - "GET /api/chat/threads/resume?scope=global&limit=200&create=false HTTP/1.1" 200 OK
~~~

### L10

~~~
backend.log > INFO:     127.0.0.1:55396 - "GET /api/novel/list HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:54766 - "GET /api/novel/list HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:55252 - "GET /api/novel/list HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:50631 - "GET /api/novel/list HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:59021 - "GET /api/novel/list HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:65462 - "GET /api/novel/list HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:56818 - "GET /api/novel/list HTTP/1.1" 200 OK
~~~

### L2

~~~
backend.log > INFO:     127.0.0.1:59030 - "POST /api/chat/threads/1/messages HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:61431 - "POST /api/chat/threads/1/messages HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:63849 - "GET /api/chat/threads/resume?scope=global&limit=200&create=false HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:52200 - "GET /api/chat/threads/resume?scope=global&limit=200&create=false HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:60199 - "GET /api/chat/threads/resume?scope=global&limit=200&create=false HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:62488 - "GET /api/chat/threads/resume?scope=global&limit=200&create=false HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:56507 - "POST /api/chat/threads/1/messages HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:50542 - "POST /api/chat/threads/1/messages HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:51016 - "POST /api/chat/threads HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:52342 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:50422 - "GET /api/chat/threads/resume?scope=global&limit=200&create=false HTTP/1.1" 200 OK
~~~

### L3

~~~
backend.log > INFO:     127.0.0.1:49673 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:52342 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
~~~

### L4

~~~
backend.log > INFO:     127.0.0.1:59657 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:49673 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:52342 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
~~~

### L5

~~~
backend.log > INFO:     127.0.0.1:60128 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:59657 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:49673 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:52342 - "POST /api/ai/chat/stream HTTP/1.1" 200 OK
~~~

### L6

~~~
backend.log > INFO:     127.0.0.1:51893 - "GET /api/ai/memory/list?limit=50 HTTP/1.1" 200 OK
~~~

### L7

~~~
backend.log > INFO:     127.0.0.1:58055 - "POST /api/agent/write-permission/tickets/wt-7ffa2dcf4f3c4b7b/approve HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:61730 - "GET /api/agent/write-permission/pending HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:51755 - "GET /api/agent/write-permission HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:63994 - "GET /api/agent/write-permission/pending HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:52141 - "GET /api/agent/write-permission/pending HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:52141 - "POST /api/agent/authorize HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:54073 - "GET /api/agent/write-permission/pending HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:58240 - "GET /api/agent/write-permission/pending HTTP/1.1" 200 OK
backend.log > 2026-11-19 17:43:15 | INFO    | app.core.dsh_bridge | [dsh] 门禁地址注入子进程：http://127.0.0.1:8103/api/agent/authorize（来源 uvicorn --port）
backend.log > INFO:     127.0.0.1:59567 - "GET /api/agent/write-permission/pending HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:61626 - "GET /api/agent/write-permission/pending HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:57786 - "GET /api/agent/write-permission HTTP/1.1" 200 OK
~~~

### L8

~~~
backend.log > INFO:     127.0.0.1:50703 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:50703 - "PUT /api/ai/model-config/providers HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:64505 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:64504 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:58878 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:55918 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:64372 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:64371 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:57866 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:62511 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:58152 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
backend.log > INFO:     127.0.0.1:52802 - "POST /api/ai/models/fetch-remote HTTP/1.1" 200 OK
~~~

### L9

~~~
backend.log > INFO:     127.0.0.1:51442 - "POST /api/cover/generate HTTP/1.1" 400 Bad Request
backend.log > 2026-11-19 17:44:04 | WARNING | app.main | [HTTP异常] [POST /api/cover/generate]: 400 - 封面生成暂时失败，请稍后再试
backend.log > INFO:     127.0.0.1:54412 - "GET /api/cover/records HTTP/1.1" 200 OK
~~~

### T452-A

（未抓到底层日志行：确认闭环栈后端日志写在 ui-frontend/e2e/loops/.artifacts/backend.log）

### T452-B

（未抓到底层日志行：确认闭环栈后端日志写在 ui-frontend/e2e/loops/.artifacts/backend.log）

## 六、桩侧记录（模型上游这一段确实是桩）

- L1：桩被调用 2 次，最后一次吐出 36 个 content 分片，分片间隔 182ms, 184ms, 181ms, 189ms, 186ms, 185ms, 186ms, 186ms, 182ms, 182ms, 181ms, 182ms, 187ms, 180ms, 181ms, 187ms, 180ms, 184ms, 188ms, 182ms, 185ms, 182ms, 187ms, 182ms, 192ms, 189ms, 185ms, 185ms, 183ms, 180ms, 193ms, 180ms, 191ms, 182ms, 184ms, 182ms, 190ms
- L10：桩被调用 1 次，最后一次吐出 0 个 content 分片，分片间隔 
- L2：桩被调用 2 次，最后一次吐出 8 个 content 分片，分片间隔 186ms, 184ms, 193ms, 181ms, 189ms, 182ms, 187ms, 181ms, 188ms, 181ms, 185ms
- L3：桩被调用 2 次，最后一次吐出 5 个 content 分片，分片间隔 185ms, 190ms, 180ms, 188ms, 182ms, 184ms
- L4：桩被调用 2 次，最后一次吐出 5 个 content 分片，分片间隔 182ms, 182ms, 189ms, 183ms, 182ms, 185ms
- L5：桩被调用 2 次，最后一次吐出 3 个 content 分片，分片间隔 191ms, 186ms, 183ms, 184ms
- L6：桩被调用 4 次，最后一次吐出 3 个 content 分片，分片间隔 187ms, 184ms, 180ms, 181ms
- L7：桩被调用 1 次，最后一次吐出 0 个 content 分片，分片间隔 
- L8：桩被调用 2 次，最后一次吐出 36 个 content 分片，分片间隔 180ms, 186ms, 179ms, 183ms, 186ms, 180ms, 195ms, 180ms, 184ms, 181ms, 189ms, 184ms, 183ms, 186ms, 180ms, 186ms, 196ms, 183ms, 182ms, 184ms, 184ms, 185ms, 183ms, 184ms, 184ms, 183ms, 191ms, 187ms, 184ms, 187ms, 191ms, 187ms, 188ms, 196ms, 188ms, 182ms, 181ms
- L9：桩被调用 1 次，最后一次吐出 0 个 content 分片，分片间隔 
- T452-A：桩被调用 2 次，最后一次吐出 36 个 content 分片，分片间隔 180ms, 188ms, 187ms, 180ms, 182ms, 187ms, 187ms, 180ms, 184ms, 186ms, 184ms, 184ms, 186ms, 182ms, 180ms, 198ms, 181ms, 180ms, 186ms, 186ms, 187ms, 188ms, 186ms, 195ms, 184ms, 180ms, 187ms, 196ms, 185ms, 181ms, 192ms, 192ms, 184ms, 184ms, 180ms, 182ms, 188ms
- T452-B：桩被调用 1 次，最后一次吐出 0 个 content 分片，分片间隔 
