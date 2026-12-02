# vvd-p0-upgrades 证据：P0-1 实体反向出场索引 + P0-2 沉浸悬浮胶囊与全局界面密度

日期：2026-11-21　环境：本地工作区（`backend` + `ui-frontend`）

## 1. 问题

1. **实体速览缺跨章反向索引**：正文高亮悬停卡仅有静态短预览、无本章出场计数；点击打开的 `EntityQuickPeekModal` 只能查当前章，无法查看实体在全书哪些章节出场及语境并一键跨章跳转。
2. **沉浸模式工具条过简 & 缺少全局密度档**：编辑器沉浸模式（Zen Mode）悬浮条仅有退出按钮；全局缺少类似 VVD `--ui-scale` 的紧凑/标准/宽松三档密度切换。

## 2. 改动

| 文件 | 改动 |
|---|---|
| `backend/app/api/novel.py` | 新增 `GET /api/novel/{novel_id}/entity-backlinks` 端点与 `_extract_entity_snippets` 辅助函数 |
| `backend/tests/test_entity_backlinks.py` | 新增 2 条隔离单测（跨章统计/HTML 剥离/作品隔离/短词与未命中防御） |
| `ui-frontend/src/api/novel.ts` | 新增 `novelApi.getEntityBacklinks` 客户端方法 |
| `ui-frontend/src/views/editor/extensions/EntityHighlighter.ts` | 悬停预览卡升级 VVD 磨砂微光样式，实时统计本章出场次数并去数字 z-index fallback |
| `ui-frontend/src/views/editor/components/EntityQuickPeekModal.tsx` | 速览模式接入「全书出场索引」区块（高亮摘录 + 一键跨章跳转），清理英文括号标题 |
| `ui-frontend/src/views/editor/components/EditorDrawerCluster.tsx` | 透传 `handleJumpToChapter` 至 `EntityQuickPeekModal` |
| `ui-frontend/src/stores/useSettingsStore.ts` | 新增 `uiDensity` / `setUiDensity` / `UI_DENSITY_SCALE` 与持久化迁移 |
| `ui-frontend/src/stores/__tests__/uiDensity.test.ts` | 新增 2 条 Vitest 单测覆盖默认档位、合法切换与非法值防御 |
| `ui-frontend/src/App.tsx` | 同步 `data-ui-density` / `--ui-scale` 并联动 Ant Design `compactAlgorithm` 与宽松字号 |
| `ui-frontend/src/views/settings/Settings.tsx` | 通用设置新增「界面密度」三档 `Segmented` |
| `ui-frontend/src/design-system/components.css` | 新增 `.ds-zen-chrome` 半透明退隐胶囊样式与 `[data-ui-density]` 间距响应 |
| `ui-frontend/src/views/editor/ChapterEditor.tsx` | 沉浸模式悬浮条升级为含保存/排版/大纲/密度/退出的 VVD 风格胶囊工具栏 |

## 3. 验证

```text
cd backend; .\venv_win\Scripts\python.exe -m pytest tests/test_entity_backlinks.py -q -p no:cacheprovider --basetemp=...
2 passed in 2.09s

cd ui-frontend; npx vitest run src/stores/__tests__/uiDensity.test.ts src/stores/__tests__/themeMode.test.ts
Test Files  2 passed (2)
Tests       16 passed (16)
[T-389][gate] unhandled error 0 条

python verify_style.py
通过 11 · 警告 0 · 失败 0

python verify_logic.py --offline
通过 8 · 警告 1 · 失败 0

cd ui-frontend; npm run build
✓ 7220 modules transformed.
✓ built in 49.97s
[t445-precompress] 76 个文本产物已生成 .gz/.br（原始 9.8 MB）
```

## 4. 未完成

- 下一顺序项待继续：P1（题材化设定卡模板 + 导出单文件离线 HTML 设定集 Wiki）与 P2（交互地图创作联动 & 架空历法时间线）。

## 5. 清理

- 后端测试使用临时目录并在测试结束自动清理，未污染 `backend/data`。
