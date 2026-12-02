# vvd-dark-theme 证据：基于 vvd-word（vvd.world）重构梨最好食暗色主题

日期：2026-11-21　环境：本地工作区前端 `ui-frontend`

## 1. 问题

梨最好食原有暗色主题存在四处结构性缺陷：
1. **冷蓝黑底与暖褐灰文字冲突**：`colors.css` 与 `static.css` 使用偏蓝灰底色（`#0b0c0f` / `#171920` / `#20242e`），但 `static.css` 的 `[data-theme='dark']` 未覆写 `neutral-100/400/500/600`，导致后加载的 `alias.css` 将 `--ds-text-primary/secondary/tertiary/disabled` 覆写为浅色宣纸暖褐灰。
2. **层级坍塌**：`alias.css` 暗色下 `--ds-bg-canvas-secondary` 与 `--ds-bg-surface` 同为 `neutral-800`，`--ds-bg-canvas-tertiary` 与 `--ds-bg-surface-elevated` 同为 `neutral-700`，侧栏与卡片缺乏景深区分。
3. **全局基础样式冲突**：`globals.css` 中 `.dark body` 使用 `bg-dark-950`（纯黑 `#000000`），且暗色模式下 `::selection` 沿用浅色大白块背景。
4. **阴影过重**：暗色阴影扩散半径高达 `80px`、透明度 `0.85`，缺乏 VVD 标志性的紧致贴地阴影与 `4.5%` 极克制上沿物理微光。

## 2. 改动

| 文件 | 改动 |
|---|---|
| `ui-frontend/src/design-system/tokens/static.css` & `static.ts` | 新增 `neutral-850`（`#111113`），暗色块完整覆写 VVD 纯净 Zinc 中性阶、透明边缘阶、暮靛聚焦环与护眼语义色，CSS ↔ TS 同键同值 |
| `ui-frontend/src/design-system/tokens/alias.css` & `alias.ts` | 暗色语义映射拉开 L0→L4 五层景深，`--ds-border-strong` 改为透明微光边，补齐 `--ds-text-on-brand` 暗色反色 |
| `ui-frontend/src/design-system/tokens/colors.css` | 暗色块全量对齐 VVD Zinc 体系（画布/表面/稿纸面/文字/边框/4.5% 微光高光/凹槽输入框/胶囊按钮/玻璃/启动深色场） |
| `ui-frontend/src/design-system/tokens/shadows.css` | 暗色阴影切换为 VVD 紧致物理参数（`--shadow-control`/`--shadow-panel-drops`/`--shadow-raised-drops`/`--vvd-edit-shadow-dialog`） |
| `ui-frontend/src/design-system/tokens/index.ts` | 同步 `dsJsTokensDark` 供 Ant Design 5 `ConfigProvider` 使用 |
| `ui-frontend/src/styles/globals.css` | 修复 `.dark body` 背景取 `var(--bg-primary)`，补齐 `.dark a`、`.dark ::selection` 与 `*:focus-visible` 令牌映射 |
| `ui-frontend/src/styles/theme.css` | 暗色下 antd 输入框/选择器切为凹槽底托、默认按钮切为 VVD 实体胶囊态、激活 Tab 使用 `--ds-text-primary` |
| `ui-frontend/src/design-system/components.css` | 暗色侧边栏/顶栏采用 VVD `glass-chrome` 磨砂（`blur(20px) saturate(1.8)`），导航激活项与 Segmented 选中态补齐上沿微光 |

## 3. 验证

```text
python verify_style.py
通过 11 · 警告 0 · 失败 0
结论：视觉令牌体检通过（硬编码颜色 0，z-index 0，static 暗色 34 项 / alias 暗色 18 项 CSS 与 TS 同值同键）

python verify_logic.py --offline
通过 8 · 警告 1 · 失败 0
结论：业务逻辑体检通过

cd ui-frontend; npx tsc --noEmit
Command exited with code 0

cd ui-frontend; npx vitest run src/stores/__tests__/themeFirstPaint.test.ts src/stores/__tests__/themeMode.test.ts src/components/console/__tests__/terminalThemeDiscipline.test.ts
Test Files  3 passed (3)
Tests       28 passed (28)
[T-389][gate] unhandled error 0 条

cd ui-frontend; npm run build
✓ 7220 modules transformed.
✓ built in 1m 15s
[t445-precompress] 76 个文本产物已生成 .gz/.br（原始 9.8 MB）
```

## 4. 未完成

- 本次为纯前端视觉令牌与样式重构，未启动桌面端截屏实拍对比；用户可在应用中切换「暗色主题」或刷新前端页面直接查验实际渲染效果。

## 5. 清理

- 所有分析 `vvd-desktop.exe` / `vvd.world` 的临时脚本与抓取 CSS 仅存放在会话 scratch 目录，未污染项目仓库目录。
