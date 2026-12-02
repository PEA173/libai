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
