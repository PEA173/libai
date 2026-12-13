# 技能治理四级改动验收报告（2026-12-13 03:39 ~ 04:13）

> 用户已授权「继续，四级改动接着做」。本轮按 `docs/技能治理实施方案-20261213.md`（03:29 修订版）执行 P0→P4，全部改动**落盘并验证**；**未打包上传**，线上仍是 v1.0.64。
> 环境：隔离后端 `127.0.0.1:8123`（`LIZUI_SKILLS_DIR` 指向仓库 `skills/`）、前端 `127.0.0.1:5300`（`VITE_API_TARGET=8123`）、有头 Chrome + Playwright。

## 一、四批改动与结果

| 批次 | 文件 | 结果 |
|---|---|---|
| P0 别名桩 | `skills/humanizer_system/SKILL.md`、`skills/plot_system/SKILL.md`（正文 4829/687 → 276/252 字节，frontmatter 加 `alias_of`）；`backend/app/core/prompt_registry.py`（`_split_frontmatter` / `_alias_target` / `_read_skill_body` 单点解析 + `_skill_body_signature` 目标 mtime）；`backend/app/core/skill_curator.py::effective_skill_body`、`backend/app/api/skill_api.py::get_skill_detail`（接入同一解析器，详情多返回 `alias_of`）；新增 `backend/tests/test_skill_aliases.py` | 新用例 **5 passed**；运行时 `get_prompt` 两组别名与主正文逐字相等（1946 / 154 字）；安装目录只同步这 2 个文件 |
| P1 审稿契约 | 新增 `scripts/skills/review_angles.json`、`scripts/skills/gen_review_prompts.py`、`backend/tests/test_review_prompt_contract.py`；6 份 `skills/review_*/SKILL.md` 由脚本重写（唯一 diff：新增审读判据）；`backend/app/services/unified_review_service.py` system_prompt 追加同一判据 | `--check` 二次退出 0、新用例 **5 passed**；`review_chief_editor` / `review_de_ai` 独立契约未被纳入；6 份同步安装目录 |
| P2 显示名与空壳 | 12 个创作技能 frontmatter 补 `display_name`；9 个空壳按 Skill 六要素重写（事实源为飞书课程 + 代码调用点契约）；`backend/tests/test_skill_display_names.py` 增逐项断言；**追加修复** `skill_api.py::list_all_skills` 数据源 3 的 `text` 未定义（见第三节） | 复扫 PASS（9 份六要素齐全 / ≥160 字 / 占位符集合不变 / `_check_body_contracts` 全过）；定向测试通过；21 份同步安装目录 |
| P3 页面分层 | `ui-frontend/src/views/ai-tools/SkillManagerPro.tsx`（删默认折叠区 → 惰性 Drawer，展示真实调用场景，体积分列）；`ui-frontend/src/api/skill.ts`（`SkillStorageInfo.stats` 补两字段）；`backend/app/api/skill_api.py::_dir_stats`（`product_bytes` / `system_bytes`）；新增 `src/views/ai-tools/__tests__/SkillManagerPro.systemDrawer.test.tsx` | `npx tsc --noEmit` 退出 0；新前端用例 **4 passed**；棘轮 style/logic 通过；有头实机 7 项检查全过 |

改动前已把 29 份 `SKILL.md` 备份到 `backup/skills/`，安装目录原件备份到 `backup/installed/`；未动 `.overrides` / `.archived` / `_learned` / DB / 用户数据。

## 二、实机验收（有头 Chrome，逐张看图）

| 检查 | 结果 | 证据 |
|---|---|---|
| 默认视图只渲染创作技能（43 项），无系统折叠块 | PASS | `evidence/p3-default.png`（已逐张查看） |
| 体积分列「创作技能占用 105.6 KB · 系统提示词 187.4 KB」 | PASS | 同上；API `/api/skills/storage` 返回 `product_bytes=108176` / `system_bytes=191876` |
| 技能名称显示 frontmatter 中文名，无 description 截断 | PASS | 同上（`漫剧改编编剧` / `多维度文本评审` / `角色人设审视` 等） |
| 点击「系统提示词」打开抽屉，显示 112 项且开关禁用 | PASS | `evidence/p3-drawer.png`（已逐张查看），标题「系统提示词（112）」 |
| 抽屉内有「何时用 / 开始前读 / 完成后记 / 不可改」具体文案，无施工说明字样 | PASS | DOM 断言（≥5 项四要素）；`evidence/p3-e2e-result.json` 的 `drawerHasUsage` / `drawerNo施工词` |
| 关闭后抽屉 DOM 卸载 | PASS | `evidence/p3-closed.png`（已逐张查看） |
| 控制台 / 网络无业务错误 | PASS | `evidence/p3-e2e-result.json`：`networkFailures=[]`；console 仅 antd 弃用警告与 WebSocket 连接提示 |

脚本：`scripts/p3_e2e.cjs`（可重跑）。

## 三、执行中发现并修复的既有缺陷

`list_all_skills`（`backend/app/api/skill_api.py`）数据源 3 里 `_extract_json_contract_fields(_split_skill_body(text))` 引用了**未定义的 `text`**，整个 `try` 块每次都抛 `NameError`，导致 153 个内置技能只能由 `skill_curator` 数据源提供行——该数据源不读 `display_name`，于是页面名称全部回退成 description 首句 16 字。这使 P2「补 12 个 display_name」在页面上看不到效果。修复：先 `text = skill_md.read_text(...)` 再解析。修复后 API 返回 `ai_optimize_editor → 文本优化编辑`、`benchmark_analysis → 市场对标作品分析引擎` 等正确名称，实机截图确认。

## 四、既有失败（与本次改动无关，未修）

| 测试 | 失败 | 判据 |
|---|---|---|
| `test_prompt_skill_drift.py` | 6 个 FAR（agent_plan_service_system / cover_concept_art_director / cover_prompt_designer / default_negative / drama_structure_analyzer / ranking_board_insight）+ 2 个孤儿（douyin-open-cli / review_de_ai） | 改动前后失败清单逐条一致；对 154 个无 alias 的 SKILL.md，新旧 `_read_skill_body` 行为差异 0 |
| `test_t337_skill_override_archive.py` | 8 个 403 | 测试自建 `builtin_alpha` 不在 `_PRODUCT_SKILL_IDS`，被 system 只读保护拦截；未改白名单 |
| `test_skill_storage_api.py` | 4 个 403 / IndexError | 测试自建 `demo_skill` 同上 |
| `verify_ui_copy.py` | 6 FAIL | 均在未改动的文件（CrossPlatformIPModal / CommandPalette / GlobalAIAssistant.types / ModelPickerModal / Ranking / AgentSecuritySettings），存量债，本轮零新增 |
| `verify_logic.py` | 2 WARN | 后端 8000 未启动、`deconstruct_results` 表不存在，环境性警告 |

## 五、已撤销的误判与作废证据

- 首次实机脚本用静态文案「创作技能占用」当加载完成条件，截到 0 项空态（`evidence/_invalidated/p3-default.png` 等 4 件）。已改为等真实技能行落地后重拍，旧证据保留不删。
- 第二轮断言用全文 `includes` 判断名称，把用途说明里的「按指定维度（可读性…）」误判为半截名。原始结果保留在 `evidence/p3-e2e-result-unverified-assertions.json`，断言改为**精确匹配名称元素**后重跑通过。
- `p3-drawer-usage.png` 滚动后未捕获到带四要素的条目，已作废保留到 `evidence/_invalidated/`；四要素存在性以 DOM 断言为证，不冒充截图证据。

## 六、未闭环与边界

- **未打包上传**：线上 v1.0.64 不含本轮改动；安装包内 `resources/skills` 只在下次发版由 `extraResources` 更新。
- 本轮只同步了改动的 29 个技能文件到已安装目录 `D:/libai/libai-desktop/resources/skills`；**代码改动**（后端 3 处 + 前端 2 处）只在仓库与隔离栈生效，已安装程序需下次发版。
- 隔离服务（8123 / 5300）验收后已按交接要求停止；临时 `docs/技能治理验收-20261213/backup/` 保留供回滚。
