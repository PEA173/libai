# vvd-p1-p2-upgrades 证据：P1 题材化设定卡与离线 Wiki + P2 架空历法时间线与地理联动

日期：2026-11-21　环境：本地工作区（`backend` + `ui-frontend`）

## 1. 问题

1. **设定录入缺少题材字段骨架 & 缺少零依赖离线设定集导出**：作者沉淀角色/世界观时需手打字段结构；导出设定集依赖 reader 分析桥接，无法一键输出免联网双击即看的交互式设定集网页。
2. **时间线与地图与创作台割裂**：`world_timeline_events` 表与 `world_engine` 地图能力已落库，但编辑器内缺少直接可编辑的架空历法时间线入口与地理空间连续性概览。

## 2. 改动

| 文件 | 改动 |
|---|---|
| `backend/app/services/wiki_export_service.py` | 新建单文件离线交互式 HTML 设定集 Wiki 聚合与渲染服务（含 XSS 转义、搜索、深浅色切换） |
| `backend/app/api/novel.py` | 新增 `GET /{novel_id}/export-wiki`、`GET/POST/PUT/DELETE /{novel_id}/timeline-events`、`GET /{novel_id}/world-map-overview` |
| `backend/tests/test_wiki_export.py` | 新增 2 条隔离单测（全模块渲染、XSS 转义、HTTP 附件响应头） |
| `backend/tests/test_timeline_events.py` | 新增 1 条完整 CRUD + 作品隔离 + 空标题拒绝隔离单测 |
| `ui-frontend/src/api/novel.ts` | 新增时间线 CRUD 与世界观地图概览 API 封装 |
| `ui-frontend/src/views/editor/components/EntityQuickPeekModal.tsx` | 沉淀/编辑态新增题材化字段模板（玄幻修仙/都市异能/科幻星际/古言权谋/伏笔/因果） |
| `ui-frontend/src/views/editor/ExportModal.tsx` | 新增「离线设定集 Wiki（.html）」原生下载卡片（免 reader 桥接） |
| `ui-frontend/src/views/editor/components/WorldTimelineDrawer.tsx` | 新建「架空历法时间线与地理格局」创作侧抽屉（lazy 分包） |
| `ui-frontend/src/views/editor/components/EditorDrawerCluster.tsx` | 挂载 `WorldTimelineDrawer` |
| `ui-frontend/src/views/editor/EditorToolbar.tsx` & `ChapterEditor.tsx` | 编辑器工具栏与沉浸悬浮胶囊新增「历法」直达入口，支持跳转完整交互地图 |

## 3. 验证

```text
cd backend; .\venv_win\Scripts\python.exe -m pytest tests/test_entity_backlinks.py tests/test_wiki_export.py tests/test_timeline_events.py -q -p no:cacheprovider --basetemp=...
5 passed in 4.51s

python verify_style.py
通过 11 · 警告 0 · 失败 0

python verify_logic.py --offline
通过 8 · 警告 1 · 失败 0

cd ui-frontend; npm run build
✓ 7221 modules transformed.
✓ built in 48.89s
[t445-precompress] 77 个文本产物已生成 .gz/.br（原始 9.8 MB）
```

## 4. 未完成

- 全部 P0 / P1 / P2 主链均已完成并构建落盘；如需进一步扩展第 6 项「作品封面柔焦氛围背景场（World Backdrop）」，可按需开启。

## 5. 清理

- 所有后端测试均使用临时目录并自动销毁，未污染 `backend/data`。
