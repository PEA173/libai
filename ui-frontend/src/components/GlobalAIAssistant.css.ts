// Extracted from GlobalAIAssistant.tsx — CSS-in-JS styles
import { DS_Z } from '@/design-system/tokens/layers';
import { AI_CHAT_LIST_WIDTH } from '../stores/useGlobalAIAssistantStore';

/**
 * Markdown/代码块/工具卡片的共享样式（P1 抽取）。
 * 全局面板在 /chapters、/incubate 路由下不挂载，创作/孵化面板要用共享渲染包
 * 就必须自己挂这份样式，否则 ai-md-* 全裸。
 */
export function getMarkdownCSS(isDark: boolean): string {
  const textSecondary = isDark ? 'var(--ds-text-secondary)' : 'var(--ds-text-secondary)';
  const textPrimary = isDark ? 'var(--ds-text-primary)' : 'var(--ds-text-primary)';
  const border = isDark ? 'var(--ds-border)' : 'var(--ds-border)';
  const accent = 'var(--ds-accent)';
  return `
    @keyframes aiSpin {
      to { transform: rotate(360deg); }
    }
    @keyframes aiPulse {
      0%, 100% { opacity: 0.85; }
      50% { opacity: 1; }
    }
    /* ===== Markdown 样式 ===== */
    /* ===== P1-5: Markdown 渲染 ===== */
    .ai-md-code {
      padding: 1px 5px;
      background: var(--ds-surface-hover);
      border-radius: 4px;
      font-size: 12px;
      font-family: 'Consolas', 'Monaco', monospace;
    }
    /* 代码块 */
    .ai-md-codeblock {
      margin: 0;
      border-radius: 10px;
      overflow: hidden;
      border: 1px solid var(--ds-border);
    }
    .ai-md-codeblock-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 4px 12px;
      background: var(--ds-surface-hover);
      border-bottom: 1px solid var(--ds-border);
    }
    .ai-md-codeblock-lang {
      font-size: 11px;
      color: ${textSecondary};
      font-family: 'Consolas', monospace;
    }
    .ai-md-codeblock-copy {
      font-size: 11px;
      color: ${textSecondary};
      background: none;
      border: none;
      cursor: pointer;
      padding: 2px 6px;
      border-radius: 4px;
      transition: all 0.15s;
      &:hover { background: var(--ds-surface-hover); color: ${textPrimary}; }
    }
    .ai-md-codeblock-pre {
      margin: 0;
      padding: 12px;
      overflow-x: auto;
      background: var(--ds-canvas-secondary);
      font-size: 12px;
      line-height: 1.5;
      font-family: 'Consolas', 'Monaco', monospace;
      & code { background: none; padding: 0; }
    }
    /* 表格（P0-2）：横向滚动容器 + 列宽下限 + 表头不逐字竖排 + 溢出阴影提示。
       宽表靠横滚看全，不再被面板宽度截断；展开浮层见 MarkdownTable。 */
    .ai-md-table-shell { position: relative; min-width: 0; }
    .ai-md-table-wrap {
      overflow-x: auto;
      margin: 0;
      max-width: 100%;
      border: 1px solid var(--ds-border);
      border-radius: var(--ds-radius-card);
      background:
        linear-gradient(to right, var(--ds-surface) 30%, transparent),
        linear-gradient(to left, var(--ds-surface) 30%, transparent) 100% 0,
        radial-gradient(farthest-side at 0 50%, var(--ds-border-hover), transparent),
        radial-gradient(farthest-side at 100% 50%, var(--ds-border-hover), transparent) 100% 0;
      background-repeat: no-repeat;
      background-size: 28px 100%, 28px 100%, 10px 100%, 10px 100%;
      background-attachment: local, local, scroll, scroll;
      scrollbar-width: thin;
    }
    .ai-md-table-wrap::-webkit-scrollbar { height: 6px; }
    .ai-md-table-wrap::-webkit-scrollbar-thumb { background: var(--ds-border-hover); border-radius: 3px; }
    .ai-md-table {
      border-collapse: collapse;
      width: max-content;
      min-width: 100%;
      font-size: 13px;
      & th, & td {
        border: 1px solid var(--ds-border);
        padding: 6px 10px;
        text-align: left;
        min-width: 112px;
        max-width: 320px;
        word-break: break-word;
        vertical-align: top;
      }
      & th {
        background: var(--ds-surface-hover);
        font-weight: 600;
        white-space: nowrap;
      }
    }
    .ai-md-table-expanded { width: max-content; }
    .ai-md-table-expand {
      position: absolute;
      top: 6px;
      right: 6px;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--ds-border);
      background: var(--ds-surface);
      color: var(--ds-text-secondary);
      font-size: 11px;
      line-height: 18px;
      cursor: pointer;
      opacity: 0;
      transition: opacity 0.15s ease;
    }
    .ai-md-table-shell:hover .ai-md-table-expand,
    .ai-md-table-expand:focus-visible { opacity: 1; }
    /* 引用 */
    .ai-md-blockquote {
      margin: 0;
      padding: 4px 12px;
      border-left: 3px solid ${accent};
      color: ${textSecondary};
      background: var(--ds-surface-raised);
      border-radius: 0 6px 6px 0;
    }
    /* 链接 */
    .ai-md-link { color: ${accent}; text-decoration: none; &:hover { text-decoration: underline; } }
    /* 媒体 */
    .ai-md-media { margin: 0; text-align: center; }
    .ai-md-img { max-width: 100%; border-radius: 8px; max-height: 400px; cursor: pointer; }
    .ai-md-video { max-width: 100%; border-radius: 8px; max-height: 400px; }
    /* 删除线 */
    .ai-md-del { color: ${textSecondary}; }
    /* Checkbox */
    .ai-md-checkbox { margin-right: 6px; accent-color: ${accent}; }
    /* react-markdown 默认元素样式（对齐 DSH：块级元素统一 14px 间距，而不是逐元素 margin） */
    .ai-md-root {
      display: flex;
      flex-direction: column;
      gap: 14px;
      font-size: 14px;
      line-height: 1.75;
      letter-spacing: 0.005em;
      color: ${textPrimary};
    }
    .ai-md-root > * { margin-top: 0; margin-bottom: 0; }
    .ai-md-root > p { white-space: normal; color: ${textPrimary}; }
    .ai-tool-calling-hint {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 12px;
      color: ${textSecondary};
      padding: 2px 0;
    }
    .ai-tool-calling-hint::before {
      content: '';
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--ds-accent);
      animation: aiPulse 1s infinite;
      flex-shrink: 0;
    }
    /* T-391：全局 reset 把 list-style 清成 none，列表只剩缩进、看不到项目符号/序号。
       这里按语义把标记显式装回来（含嵌套层），正文才真的「看得见是列表」。 */
    .ai-md-root ul, .ai-md-root ol { padding-left: 22px; }
    .ai-md-root > ul, .ai-md-root > ol { padding-left: 22px; }
    .ai-md-root ul { list-style: disc outside; }
    .ai-md-root ol { list-style: decimal outside; }
    .ai-md-root ul ul { list-style: circle outside; }
    .ai-md-root li { display: list-item; margin: 2px 0; }
    .ai-md-root li::marker { color: ${textSecondary}; }
    .ai-md-root > li { margin: 2px 0; }
    .ai-md-root > h1 { font-size: 18px; font-weight: 700; line-height: 1.4; color: ${textPrimary}; }
    .ai-md-root > h2 { font-size: 16px; font-weight: 650; line-height: 1.4; color: ${textPrimary}; }
    .ai-md-root > h3 { font-size: 14px; font-weight: 650; line-height: 1.45; color: ${textPrimary}; }
    .ai-md-root > h4 { font-size: 13.5px; font-weight: 600; line-height: 1.45; color: ${textPrimary}; }
    .ai-md-root > hr { border: none; border-top: 1px solid ${border}; }
    .ai-md-root > blockquote { margin: 0; }
    .ai-md-root > .ai-md-codeblock { margin: 0; }
    .ai-md-root > .ai-md-table-shell { margin: 0; min-width: 0; }
    /* ===== 共享执行步骤：图标 + 人话名称，原始工具名只进展开详情 ===== */
    .ai-step-tool-icon {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 18px;
      height: 18px;
      border-radius: 5px;
      border: 1px solid var(--ds-border);
      background: var(--ds-surface-hover);
      color: var(--ds-text-tertiary);
    }
    .ai-step-tool-raw-name { display: none; }
    .ai-process-summary-done {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      flex-shrink: 0;
      font-size: 11px;
      color: var(--ds-success);
    }
    .ai-message-assistant [data-testid="assistant-steps-toggle"]:hover {
      color: var(--ds-text-secondary);
    }
  `;
}

export function getCSS(isDark: boolean): string {
  const bg = isDark ? 'var(--ds-canvas)' : 'var(--ds-canvas)';
  const bgSecondary = isDark ? 'var(--ds-surface)' : 'var(--ds-surface)';
  const bgTertiary = isDark ? 'var(--ds-canvas-secondary)' : 'var(--ds-canvas-secondary)';
  const bgHover = isDark ? 'var(--ds-surface-hover)' : 'var(--ds-surface-hover)';
  const textPrimary = isDark ? 'var(--ds-text-primary)' : 'var(--ds-text-primary)';
  const textSecondary = isDark ? 'var(--ds-text-secondary)' : 'var(--ds-text-secondary)';
  const textTertiary = isDark ? 'var(--ds-text-tertiary)' : 'var(--ds-text-tertiary)';
  const border = isDark ? 'var(--ds-border)' : 'var(--ds-border)';
  const borderHover = isDark ? 'var(--ds-border-hover)' : 'var(--ds-border-hover)';
  const accent = 'var(--ds-accent)';
  const accentLight = 'var(--ds-accent-soft)';
  const accentBorder = 'var(--ds-focus-ring)';
  // 用户气泡：accent 12% 软底 + 主色字（深蓝实底太重）；深色用令牌软底保持可读
  const userBubble = isDark
    ? 'var(--ds-info-soft)'
    : 'color-mix(in srgb, var(--ds-accent) 12%, var(--ds-surface))';
  const userText = 'var(--ds-text-primary)';
  const shadow = 'var(--ds-shadow-floating)';
  const shadowSm = 'var(--ds-shadow-card)';

  return `
    /* ===== AI Orb V2: styles moved to AIOrb.module.css ===== */

    /* ===== AI Orb HUD 体征面板 ===== */
    .ai-fab-hud {
      position: fixed;
      right: 24px;
      bottom: 140px;
      z-index: ${DS_Z.drawer};
      width: 280px;
      padding: 14px 16px;
      border-radius: 14px;
      background: ${bg};
      border: 1px solid ${border};
      box-shadow: ${shadow};
      animation: aiHudSlideIn 0.2s ease-out;
    }
    @keyframes aiHudSlideIn {
      from { opacity: 0; transform: translateY(10px); }
      to { opacity: 1; transform: translateY(0); }
    }
    .ai-fab-hud-title {
      font-size: 13px;
      font-weight: 600;
      color: ${textPrimary};
      margin-bottom: 4px;
      padding-bottom: 6px;
      border-bottom: 1px solid ${border};
    }
    .ai-fab-hud-subtitle {
      font-size: 10px;
      color: ${textSecondary};
      margin-bottom: 10px;
      padding-bottom: 6px;
      border-bottom: 1px dashed ${border};
    }
    .ai-fab-hud-row {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-bottom: 8px;
      font-size: 11px;
    }
    .ai-fab-hud-label {
      width: 70px;
      flex-shrink: 0;
      color: ${textSecondary};
    }
    .ai-fab-hud-track {
      flex: 1;
      height: 6px;
      border-radius: 3px;
      background: var(--ds-surface-hover);
      overflow: hidden;
    }
    .ai-fab-hud-fill {
      height: 100%;
      border-radius: 3px;
      transition: width 0.5s ease;
    }
    .ai-fab-hud-val {
      width: 36px;
      text-align: right;
      flex-shrink: 0;
      color: ${textPrimary};
      font-weight: 600;
    }
    .ai-fab-hud-foot {
      font-size: 10px;
      color: var(--ds-text-tertiary);
      margin-top: 8px;
      padding-top: 8px;
      border-top: 1px solid ${border};
    }

    @keyframes aiSpin {
      to { transform: rotate(360deg); }
    }

    @keyframes aiPulse {
      0%, 100% { opacity: 0.85; }
      50% { opacity: 1; }
    }

    /* ===== 同屏面板（vvd 质感玻璃 + 缓动物理曲线） ===== */
    .ai-panel {
      position: fixed;
      top: 0;
      right: -800px;
      width: 800px;
      max-width: 96vw;
      height: 100vh;
      background: ${bg};
      contain: layout style;
      box-shadow: -1px 0 0 ${border}, var(--ds-shadow-modal);
      z-index: ${DS_Z.drawer};
      transition: right 0.32s cubic-bezier(0.22, 1, 0.36, 1), width 0.32s cubic-bezier(0.22, 1, 0.36, 1);
      display: flex;
      flex-direction: row;
    }
    .ai-panel-open { right: 0; }
    /* 面板宽度**不在这里写**：它由 computeEffectivePanelWidth 算出后走内联 style。
       原先这里留过一条 narrow 宽度规则（永远被内联值覆盖），却是一个看起来
       合法的第二个宽度来源——留着它，改宽度的人就会去改错地方。 */
    .ai-panel.ai-panel-dragging {
      transition: none;
      will-change: transform;
      /* 拖拽中降级大阴影（内联 boxShadow 需 !important 才压得住），松手恢复 */
      box-shadow: var(--ds-shadow-card) !important;
    }
    /* 拖拽中子树不做玻璃模糊/动画/hover 命中：面板在合成层上平移，
       这些每帧重绘是拖拽掉帧的主因之一；松手摘类即恢复。 */
    .ai-panel.ai-panel-dragging *,
    .ai-panel.ai-panel-dragging *::before,
    .ai-panel.ai-panel-dragging *::after {
      backdrop-filter: none !important;
      -webkit-backdrop-filter: none !important;
      animation-play-state: paused !important;
    }
    .ai-panel.ai-panel-dragging * {
      pointer-events: none !important;
    }
    .ai-panel-resizer {
      position: absolute;
      left: 0;
      top: 0;
      bottom: 0;
      width: 6px;
      cursor: ew-resize;
      z-index: ${DS_Z.control};
      background: transparent;
      transition: background 0.15s ease;
    }
    .ai-panel-resizer:hover,
    .ai-panel-resizer.ai-panel-resizer-dragging {
      background: var(--ds-brand-a10);
    }
    .ai-panel-resizer::after {
      content: '';
      position: absolute;
      left: 2px;
      top: 50%;
      transform: translateY(-50%);
      width: 2px;
      height: 32px;
      border-radius: 1px;
      background: var(--ds-surface-hover);
      opacity: 0;
      transition: opacity 0.15s ease;
    }
    .ai-panel-resizer:hover::after,
    .ai-panel-resizer.ai-panel-resizer-dragging::after {
      opacity: 1;
      background: var(--ds-brand-500);
    }

    /* ===== 侧边栏（对话列表）=====
       宽度来自 AI_CHAT_LIST_WIDTH：面板宽度公式按同一个数给这一列留位置，
       两边各写一份就会一个改一个没改（曾经 CSS 260 / 公式 -280）。 */
    .ai-panel-sidebar {
      width: ${AI_CHAT_LIST_WIDTH}px;
      height: 100%;
      border-right: 1px solid ${border};
      display: flex;
      flex-direction: column;
      flex-shrink: 0;
      position: relative;
      transition: width 0.28s cubic-bezier(0.22, 1, 0.36, 1);
      background: var(--ds-canvas);
    }
    .ai-panel-sidebar.ai-sidebar-collapsed {
      width: 0;
      border-right: none;
    }

    /* 侧边栏折叠按钮 — 贴合侧边栏右边缘 */
    .ai-sidebar-toggle-btn {
      position: absolute;
      top: 50%;
      right: -18px;
      transform: translateY(-50%);
      z-index: ${DS_Z.control};
      width: 18px;
      height: 48px;
      border: none;
      border-radius: 0 8px 8px 0;
      background: var(--ds-surface-hover);
      color: ${textTertiary};
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 0;
      transition: all 0.2s ease;
      opacity: 0.4;
    }
    .ai-sidebar-toggle-btn:hover {
      background: ${accent};
      color: var(--ds-text-inverse);
      opacity: 1;
      width: 20px;
      right: -20px;
      box-shadow: var(--ds-shadow-subtle);
    }

    /* ===== 主面板 ===== */
    .ai-panel-main {
      flex: 1;
      min-width: 0;
      display: flex;
      flex-direction: column;
      background: ${bg};
    }

    /* ===== 面板头部 ===== */
    .ai-panel-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 12px 16px;
      border-bottom: 1px solid ${border};
      flex-shrink: 0;
      min-height: 48px;
    }
    .ai-panel-title {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 14px;
      font-weight: 600;
      color: ${textPrimary};
      letter-spacing: -0.01em;
    }
    .ai-panel-actions { display: flex; gap: 2px; }

    /* 面板操作按钮 */
    .ai-panel-btn {
      width: 30px;
      height: 30px;
      border: none;
      background: transparent;
      color: ${textSecondary};
      border-radius: 8px;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      transition: all 0.15s ease;
    }
    .ai-panel-btn:hover {
      background: ${bgHover};
      color: ${textPrimary};
    }

    /* ===== 模式切换 + 模型选择区 ===== */
    .ai-brain-zone {
      display: flex;
      align-items: center;
      gap: 10px;
      margin: 0 16px 10px;
      padding: 6px 8px;
      background: ${bgSecondary};
      border: 1px solid ${border};
      border-radius: 10px;
    }
    .ai-brain-zone-label {
      display: flex;
      align-items: center;
      gap: 5px;
      font-size: 11px;
      color: ${textSecondary};
      font-weight: 500;
      white-space: nowrap;
    }

    /* 模式切换按钮组 */
    .ai-mode-switcher {
      display: flex;
      align-items: center;
      background: var(--ds-surface-hover);
      border-radius: 8px;
      padding: 2px;
      gap: 2px;
      flex-shrink: 0;
    }
    .ai-mode-btn {
      display: flex;
      align-items: center;
      gap: 4px;
      padding: 4px 10px;
      border: none;
      border-radius: 6px;
      background: transparent;
      color: ${textSecondary};
      font-size: 12px;
      font-weight: 500;
      cursor: pointer;
      transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
      white-space: nowrap;
      line-height: 1;
    }
    .ai-mode-btn:hover {
      color: ${textPrimary};
      background: var(--ds-surface-raised);
    }
    .ai-mode-btn.ai-mode-btn-active {
      background: ${accent};
      color: var(--ds-text-inverse);
      box-shadow: var(--ds-shadow-subtle);
    }

    /* 模型选择下拉框 */
    .ai-brain-zone-select {
      flex: 1;
      min-width: 0;
      padding: 5px 10px;
      border: 1px solid ${border};
      border-radius: 8px;
      background: ${bg};
      color: ${textPrimary};
      font-size: 12px;
      font-family: inherit;
      cursor: pointer;
      outline: none;
      transition: border-color 0.2s ease;
      appearance: none;
      background-image: url("data:image/svg+xml,%3Csvg width='10' height='6' viewBox='0 0 10 6' fill='none' xmlns='http://www.w3.org/2000/svg'%3E%3Cpath d='M1 1L5 5L9 1' stroke='%236b7280' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
      background-repeat: no-repeat;
      background-position: right 8px center;
      padding-right: 24px;
    }
    .ai-brain-zone-select:hover { border-color: ${borderHover}; }
    .ai-brain-zone-select:focus { border-color: ${accent}; box-shadow: 0 0 0 2px ${accentLight}; }

    /* ===== 认知状态栏 ===== */
    .ai-cognitive-bar {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 6px 16px;
      font-size: 11px;
      color: var(--ds-text-secondary);
      background: ${accentLight};
      border-bottom: 1px solid ${border};
      flex-shrink: 0;
      min-height: 28px;
    }
    .ai-cognitive-bar-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      flex-shrink: 0;
      animation: aiBreathe 3s ease-in-out infinite;
    }
    .ai-cognitive-bar-text {
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      font-size: 11px;
      line-height: 1.3;
      font-weight: 400;
      flex: 1;
      min-width: 0;
    }
    .ai-cognitive-bar-need {
      display: flex;
      align-items: center;
      gap: 4px;
      padding: 3px 10px;
      border-radius: 10px;
      background: var(--ds-error-soft);
      border: 1px solid var(--ds-error-soft);
      flex-shrink: 0;
      cursor: help;
    }

    /* ===== 消息列表 ===== */
    .ai-panel-messages {
      flex: 1;
      overflow-y: auto;
      padding: 10px var(--ai-panel-gutter, 12px);
      display: flex;
      flex-direction: column;
      gap: 12px;
      scrollbar-width: thin;
      scrollbar-color: var(--ds-border-hover) transparent;
    }
    .ai-panel-messages::-webkit-scrollbar { width: 6px; }
    .ai-panel-messages::-webkit-scrollbar-track { background: transparent; }
    .ai-panel-messages::-webkit-scrollbar-thumb {
      background: var(--ds-border-hover);
      border-radius: 3px;
    }
    .ai-panel-messages::-webkit-scrollbar-thumb:hover {
      background: ${borderHover};
    }

    /* ===== 消息搜索栏 ===== */
    .ai-search-bar {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 8px 16px;
      background: ${bg};
      border-bottom: 1px solid ${border};
      flex-shrink: 0;
      animation: slideDown 0.15s ease;
    }
    @keyframes slideDown {
      from { opacity: 0; transform: translateY(-8px); }
      to { opacity: 1; transform: translateY(0); }
    }
    .ai-search-input {
      flex: 1;
      border: 1px solid ${border};
      border-radius: 6px;
      padding: 4px 10px;
      font-size: 13px;
      background: ${bgSecondary};
      color: ${textPrimary};
      outline: none;
      transition: border-color 0.2s;
    }
    .ai-search-input:focus {
      border-color: ${accent};
    }
    .ai-search-count {
      font-size: 11px;
      color: ${textSecondary};
      white-space: nowrap;
      min-width: 40px;
      text-align: center;
    }
    .ai-search-nav-btn {
      width: 22px;
      height: 22px;
      border-radius: 4px;
      border: 1px solid ${border};
      background: ${bgSecondary};
      color: ${textSecondary};
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 12px;
      line-height: 1;
      transition: all 0.15s;
    }
    .ai-search-nav-btn:hover {
      border-color: ${accent};
      color: ${accent};
    }
    .ai-search-close-btn {
      width: 22px;
      height: 22px;
      border-radius: 4px;
      border: none;
      background: transparent;
      color: ${textSecondary};
      cursor: pointer;
      font-size: 13px;
      display: flex;
      align-items: center;
      justify-content: center;
      transition: color 0.15s;
    }
    .ai-search-close-btn:hover {
      color: var(--ds-error);
    }

    /* ===== Phase 3: 搜索高亮 ===== */
    .ai-msg-search-match {
      background: var(--ds-warning-soft);
      border-left: 2px solid var(--ds-warning);
    }
    .ai-msg-search-current {
      background: var(--ds-warning-soft);
      border-left: 3px solid var(--ds-warning);
      box-shadow: inset 0 0 0 1px var(--ds-warning-soft);
    }

    /* ===== Phase 3: 消息分组（连续同角色消息紧凑排列） ===== */
    .ai-message-grouped {
      margin-top: -8px;
      padding-left: 38px; /* 跳过头像区域 */
    }

    /* ===== Phase 3: 消息元数据 ===== */
    .ai-msg-metadata {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-top: 4px;
      font-size: 10px;
      color: ${textSecondary};
      opacity: 0.6;
      transition: opacity 0.2s;
    }
    .ai-message-with-actions:hover .ai-msg-metadata {
      opacity: 1;
    }
    .ai-msg-meta-token {
      padding: 1px 5px;
      border-radius: 3px;
      background: var(--ds-surface-hover);
    }
    .ai-msg-meta-token-real {
      color: inherit;
      background: var(--ds-surface-hover);
      font-weight: 400;
    }

    /* ===== 滚动到最新消息（T-348） =====
       外观留在这里（令牌配色）；位置与显隐由 <ScrollToLatestButton> 内联给
       —— position:absolute、对话区底部居中、z-index 走 DS_Z.panel。
       这里刻意不写 position/z-index：两处各写一份必然会打架。 */
    .ai-scroll-bottom-btn {
      width: 32px;
      height: 32px;
      border-radius: 50%;
      border: 1px solid ${border};
      background: var(--ds-surface-elevated);
      color: ${textSecondary};
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: ${shadowSm};
      backdrop-filter: blur(8px);
    }
    .ai-scroll-bottom-btn:hover {
      color: ${accent};
      border-color: ${accent};
      box-shadow: 0 2px 12px var(--ds-brand-a18);
    }
    .ai-scroll-bottom-btn[data-visible="false"] {
      cursor: default;
    }

    /* ===== Phase 2: 骨架屏加载 ===== */
    .ai-skeleton-list {
      display: flex;
      flex-direction: column;
      gap: 16px;
      padding: 8px 0;
    }
    .ai-skeleton-msg {
      display: flex;
      gap: 10px;
      align-items: flex-start;
    }
    .ai-skeleton-avatar {
      width: 28px;
      height: 28px;
      border-radius: 50%;
      background: var(--ds-surface-hover);
      animation: skeletonShimmer 1.5s ease-in-out infinite;
      flex-shrink: 0;
    }
    .ai-skeleton-line {
      height: 12px;
      border-radius: 6px;
      background: var(--ds-surface-hover);
      animation: skeletonShimmer 1.5s ease-in-out infinite;
      margin-bottom: 6px;
    }
    @keyframes skeletonShimmer {
      0% { opacity: 0.5; }
      50% { opacity: 1; }
      100% { opacity: 0.5; }
    }

    /* ===== 上下文使用量警告条 ===== */
    .ai-context-usage-bar {
      position: relative;
      height: 3px;
      background: ${bgTertiary};
      border-radius: 2px;
      margin: 0 0 6px;
      overflow: visible;
    }
    .ai-context-usage-fill {
      height: 100%;
      border-radius: 2px;
      transition: width 0.5s ease, background 0.3s ease;
    }
    .ai-context-usage-label {
      position: absolute;
      right: 0;
      top: 6px;
      font-size: 10px;
      font-weight: 600;
      white-space: nowrap;
      animation: thinkingFade 2s ease-in-out infinite;
    }

    /* ===== 空状态 ===== */
    .ai-panel-empty {
      display: flex;
      flex-direction: column;
      align-items: stretch;
      justify-content: flex-start;
      min-height: 100%;
      text-align: left;
      padding: 18px 2px 16px;
    }
    .ai-panel-empty-carry {
      padding: 10px 12px;
      border: 1px solid var(--ds-border);
      border-radius: var(--ds-radius-card);
      background: var(--ds-surface);
      font-size: 12.5px;
      line-height: 1.6;
      color: var(--ds-text-secondary);
      margin-bottom: 10px;
    }
    .ai-panel-empty-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 12px;
    }
    .ai-panel-empty-action {
      padding: 5px 12px;
      border-radius: 999px;
      border: 1px solid var(--ds-border);
      background: var(--ds-surface);
      color: var(--ds-text-primary);
      font-size: 12px;
      line-height: 20px;
      cursor: pointer;
    }
    .ai-panel-empty-action:hover {
      border-color: var(--ds-accent);
      color: var(--ds-accent);
      background: var(--ds-accent-soft);
    }
    /* 空态的头像行样式（.ai-panel-empty-avatar-row / -icon / -status-dot 与
       statusPulse 关键帧）随「AI 助手形象」一并删除（2026-10-02）：
       头像行不再渲染，模型状态由下面的 .ai-panel-empty-model-badge 表达。 */
    .ai-panel-empty-model-badge {
      display: inline-flex;
      align-items: center;
      padding: 4px 14px;
      border-radius: 20px;
      font-size: 12px;
      font-weight: 500;
      color: ${accent};
      background: ${accentLight};
      border: 1px solid ${accentBorder};
      margin-bottom: 12px;
      letter-spacing: 0.02em;
    }
    .ai-panel-empty-title {
      font-size: 17px;
      font-weight: 600;
      color: ${textPrimary};
      margin-bottom: 6px;
      letter-spacing: -0.01em;
    }
    .ai-panel-empty-desc {
      font-size: 13px;
      color: ${textSecondary};
      margin-bottom: 14px;
      max-width: 100%;
      line-height: 1.5;
    }
    .ai-panel-empty-tips {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
      width: 100%;
      max-width: 100%;
      margin-bottom: 12px;
    }
    .ai-panel-empty-tip {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 10px 12px;
      background: ${bgSecondary};
      border: 1px solid ${border};
      border-radius: 10px;
      font-size: 12px;
      color: ${textPrimary};
      cursor: pointer;
      transition: all 0.2s ease;
      text-align: left;
    }
    .ai-panel-empty-tip:hover {
      background: ${accentLight};
      border-color: ${accentBorder};
      transform: translateY(-1px);
      box-shadow: ${shadowSm};
    }
    .ai-panel-empty-shuffle {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      margin-top: 12px;
      padding: 5px 14px;
      font-size: 12px;
      color: ${accent};
      border: 1px solid ${accentLight};
      border-radius: 14px;
      cursor: pointer;
      transition: all 0.2s ease;
      user-select: none;
    }
    .ai-panel-empty-shuffle:hover {
      background: ${accentLight};
      border-color: ${accent};
      transform: scale(1.03);
    }
    .ai-panel-empty-shuffle:active {
      transform: scale(0.97);
    }
    .ai-panel-empty-shortcuts {
      font-size: 11px;
      color: ${textSecondary};
      display: flex;
      align-items: center;
      gap: 4px;
      flex-wrap: wrap;
      justify-content: center;
    }
    .ai-panel-empty-shortcuts kbd {
      padding: 1px 5px;
      background: ${bgSecondary};
      border: 1px solid ${border};
      border-radius: 4px;
      font-size: 10px;
      font-family: inherit;
    }

    /* ===== 消息：正文直排 + 轻气泡用户消息 ===== */
    .ai-message {
      display: flex;
      gap: 8px;
      max-width: 100%;
    }
    .ai-message-user {
      flex-direction: row-reverse;
    }
    .ai-message-avatar {
      width: 22px;
      height: 22px;
      border-radius: 50%;
      background: var(--ds-surface-hover);
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 14px;
      flex-shrink: 0;
      border: 1px solid var(--ds-border);
      margin-top: 1px;
      overflow: hidden;
    }
    /* 中性小标：供应商图标去饱和，不与正文抢色（绿色只留状态点） */
    .ai-message-avatar img,
    .ai-message-avatar svg,
    .ai-message-avatar > span {
      filter: grayscale(1);
      opacity: 0.8;
    }
    .ai-message-body {
      flex: 1;
      max-width: 100%;
      display: flex;
      flex-direction: column;
      gap: 8px;
      min-width: 0;
    }
    /* ===== Trae 风格：参考内容 / 技能轻入口 ===== */
    .ai-reference-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 4px;
      margin-bottom: 2px;
    }
    .ai-reference-chip {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      height: 24px;
      padding: 0 7px;
      border: 1px solid transparent;
      border-radius: 6px;
      background: transparent;
      color: var(--ds-text-tertiary);
      font-size: 12px;
      line-height: 1;
      cursor: pointer;
      transition: color 0.15s ease, background 0.15s ease, border-color 0.15s ease;
    }
    .ai-reference-chip:hover {
      color: var(--ds-text-secondary);
      background: var(--ds-surface-hover);
      border-color: var(--ds-border);
    }
    .ai-reference-count {
      min-width: 16px;
      padding: 1px 4px;
      border-radius: 5px;
      background: var(--ds-surface-hover);
      color: var(--ds-text-tertiary);
      font-size: 10px;
      text-align: center;
    }
    .ai-message-user .ai-message-body { flex: 0 1 auto; align-items: flex-end; max-width: 85%; }
    .ai-message-content {
      padding: 0;
      border-radius: 0;
      font-size: 14px;
      line-height: 1.7;
      word-break: break-word;
      letter-spacing: 0.005em;
    }
    /* 助手白卡（P1-2）：浅色白卡与蓝气泡对照；深色保持原直排不动 */
    .ai-message-assistant .ai-message-content {
      background: ${isDark ? 'transparent' : 'var(--ds-surface)'};
      border: ${isDark ? 'none' : '1px solid var(--ds-border)'};
      color: ${textPrimary};
      border-radius: ${isDark ? '0' : 'var(--ds-radius-card)'};
      padding: ${isDark ? '0' : '10px 12px'};
      min-width: 0;
    }
    /* 用户消息保留右侧轻气泡 */
    .ai-message-user .ai-message-content {
      background: ${userBubble};
      color: ${userText};
      border: none;
      border-radius: 14px;
      padding: 8px 12px;
      width: fit-content;
      max-width: 100%;
      font-size: 14px;
      line-height: 1.6;
    }
    .ai-message-system {
      justify-content: center;
      max-width: 100%;
    }
    .ai-message-system .ai-message-body {
      align-items: center;
      max-width: 100%;
    }
    .ai-message-system .ai-message-content {
      background: ${bgTertiary};
      color: ${textSecondary};
      font-size: 12px;
      border-radius: 8px;
      padding: 6px 14px;
      border: 1px dashed ${border};
      text-align: center;
    }
    .ai-message-system .ai-message-time { display: none; }
    .ai-message-assistant .ai-message-time { display: none; }
    .ai-message-time {
      font-size: 10px;
      color: ${textTertiary};
      padding: 0;
    }

    /* ===== 消息操作按钮（DSH：最新回复常显，历史回复悬停显示） ===== */
    .ai-message-footer {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px 8px;
      margin-top: 6px;
      padding: 0;
      margin-left: -4px;
    }
    /* 时间戳并入气泡角：用户消息时间贴气泡右下，与操作按钮同一行，不孤悬 */
    .ai-message-user .ai-message-footer {
      justify-content: flex-end;
      margin-left: 0;
      margin-top: 4px;
    }
    .ai-message-user .ai-message-time { color: var(--ds-text-tertiary); }
    .ai-message-actions {
      display: flex;
      align-items: center;
      gap: 2px;
      opacity: 0;
      transition: opacity 0.15s ease;
    }
    .ai-message-with-actions:hover .ai-message-actions,
    .ai-message-latest .ai-message-actions {
      opacity: 1;
    }
    .ai-msg-action-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 26px;
      height: 26px;
      border: none;
      border-radius: 6px;
      background: transparent;
      color: ${textTertiary};
      cursor: pointer;
      padding: 0;
      transition: all 0.12s ease;
    }
    .ai-msg-action-btn:hover {
      background: ${bgHover};
      color: ${accent};
    }
    .ai-msg-action-btn.ai-msg-action-danger:hover {
      background: var(--ds-error-soft);
      color: var(--ds-error);
    }

    /* 提问卡内嵌消息流（P0-1）：不再浮层遮挡正文，卡片在流里占位 */
    .ai-live-question-inline {
      /* 提问卡自带边框/圆角；外层只留间距，overflow:hidden 会裁掉卡顶 */
      margin-top: 4px;
      scroll-margin-top: 16px;
      flex-shrink: 0;
    }
    .ai-live-question-inline > * { margin-top: 0 !important; }
    .ai-pending-answer-bar {
      display: flex;
      align-items: center;
      gap: 8px;
      width: 100%;
      padding: 6px 12px;
      margin-bottom: 6px;
      border-radius: 999px;
      border: 1px solid var(--ds-warning);
      background: var(--ds-warning-soft);
      color: var(--ds-text-primary);
      font-size: 12px;
      line-height: 20px;
      cursor: pointer;
      text-align: left;
    }

    /* ===== 流式打字光标 ===== */
    .ai-cursor {
      display: inline-block;
      animation: cursorPulse 1.2s ease-in-out infinite;
      color: ${accent};
      font-weight: 700;
      margin-left: 1px;
    }
    @keyframes cursorPulse {
      0%, 100% { opacity: 1; transform: scaleY(1); }
      50% { opacity: 0.2; transform: scaleY(0.85); }
    }

    /* ===== 思考中指示器（呼吸灯：模型还没有正式输出时的等待态） ===== */
    .ai-thinking-dots {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 10px 14px;
    }
    /* 旧的三点弹跳保留类名以兼容其它面板，但不再使用 */
    .ai-thinking-dots .dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: ${accent};
      animation: thinkingBounce 1.4s ease-in-out infinite;
    }
    .ai-thinking-dots .dot:nth-child(2) { animation-delay: 0.16s; }
    .ai-thinking-dots .dot:nth-child(3) { animation-delay: 0.32s; }
    @keyframes thinkingBounce {
      0%, 80%, 100% { transform: translateY(0); opacity: 0.3; }
      40% { transform: translateY(-6px); opacity: 1; }
    }
    .ai-thinking-label {
      font-size: 12px;
      color: ${textSecondary};
      margin-left: 4px;
      animation: thinkingFade 2s ease-in-out infinite;
    }
    @keyframes thinkingFade {
      0%, 100% { opacity: 0.5; }
      50% { opacity: 1; }
    }

    /* ---- 呼吸灯：一个会「呼吸」的光点 + 文字微光扫过，用于模型尚未产出正文时 ---- */
    .ai-breath {
      display: inline-flex;
      align-items: center;
      gap: 9px;
      padding: 8px 2px;
      min-height: 22px;
    }
    .ai-breath-dot {
      position: relative;
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: ${accent};
      flex-shrink: 0;
      animation: aiBreathCore 1.8s ease-in-out infinite;
    }
    /* 外层扩散光环：让呼吸有体积感而不是单纯闪烁 */
    .ai-breath-dot::after {
      content: '';
      position: absolute;
      inset: -3px;
      border-radius: 50%;
      border: 1px solid ${accent};
      opacity: 0;
      animation: aiBreathHalo 1.8s ease-out infinite;
    }
    @keyframes aiBreathCore {
      0%, 100% { opacity: 0.45; transform: scale(0.85); }
      50% { opacity: 1; transform: scale(1.15); }
    }
    @keyframes aiBreathHalo {
      0% { opacity: 0.5; transform: scale(0.7); }
      80%, 100% { opacity: 0; transform: scale(1.7); }
    }
    .ai-breath-text {
      font-size: 13px;
      background: linear-gradient(
        90deg,
        ${textSecondary} 0%, ${textPrimary} 45%, ${textSecondary} 90%
      );
      background-size: 220% 100%;
      -webkit-background-clip: text;
      background-clip: text;
      color: transparent;
      animation: aiBreathText 2.1s linear infinite;
    }
    @keyframes aiBreathText {
      0% { background-position: 120% 0; }
      100% { background-position: -120% 0; }
    }
    /* 三轮次等更长的等待：文字右侧再补一个随进度增长的省略号由 JS 控制，这里只给间距 */
    .ai-breath-hint {
      font-size: 11px;
      color: ${textTertiary};
      margin-left: 2px;
    }
    @media (prefers-reduced-motion: reduce) {
      .ai-breath-dot,
      .ai-breath-dot::after,
      .ai-breath-text { animation: none; }
      .ai-breath-dot { opacity: 0.9; }
      .ai-breath-text { color: ${textSecondary}; }
    }

    /* ---- 逐条消息的 token 用量（恢复显示：真实用量优先，其次标注为估算） ---- */
    .ai-msg-meta {
      font-size: 10px;
      color: ${textTertiary};
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
      padding: 0 2px;
      opacity: 0.55;
      transition: opacity 0.2s;
    }
    .ai-message-with-actions:hover .ai-msg-meta {
      opacity: 1;
    }
    /* 实耗与估算同为中性小字：绿色只留状态点，不给 token 元信息上色 */
    .ai-msg-meta-real {
      color: ${textTertiary};
    }

    ${getMarkdownCSS(isDark)}

    /* ===== 风格子菜单 ===== */
    .ai-style-menu {
      position: absolute;
      bottom: 100%;
      left: 20px;
      right: 20px;
      background: ${bg};
      border: 1px solid ${border};
      border-radius: 12px;
      box-shadow: ${shadow};
      margin-bottom: 8px;
      overflow: hidden;
      z-index: ${DS_Z.inPanel};
      max-height: 300px;
      overflow-y: auto;
    }
    .ai-style-menu-title {
      padding: 8px 14px 4px;
      font-size: 11px;
      color: ${textSecondary};
      font-weight: 500;
    }
    .ai-style-menu-item {
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 8px 14px;
      cursor: pointer;
      transition: background 0.1s;
    }
    .ai-style-menu-item:hover { background: ${bgHover}; }
    .ai-style-menu-icon { font-size: 16px; flex-shrink: 0; }
    .ai-style-menu-text { display: flex; flex-direction: column; }
    .ai-style-menu-name { font-size: 13px; color: ${textPrimary}; font-weight: 500; }
    .ai-style-menu-desc { font-size: 11px; color: ${textSecondary}; }

    /* ===== 斜杠命令菜单 ===== */
    .ai-slash-menu {
      background: ${bg};
      border: 1px solid ${border};
      border-radius: 12px;
      box-shadow: ${shadow};
      overflow: hidden;
      max-height: 300px;
      overflow-y: auto;
    }
    .ai-slash-menu-title {
      padding: 8px 14px 4px;
      font-size: 11px;
      color: ${textSecondary};
      font-weight: 500;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .ai-slash-manage-btn {
      font-size: 11px;
      color: ${accent};
      cursor: pointer;
      font-weight: 400;
      transition: opacity 0.15s;
    }
    .ai-slash-manage-btn:hover { opacity: 0.7; }
    .ai-slash-menu-divider {
      height: 1px;
      margin: 4px 14px;
      background: ${border};
    }
    .ai-slash-menu-item {
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 8px 14px;
      cursor: pointer;
      transition: background 0.1s;
    }
    .ai-slash-menu-item:hover { background: ${bgHover}; }
    .ai-slash-menu-item.ai-slash-menu-item-active { background: var(--ds-accent-soft); }
    .ai-slash-menu-icon { font-size: 16px; flex-shrink: 0; }
    .ai-slash-menu-text { display: flex; flex-direction: column; }
    .ai-slash-menu-name { font-size: 13px; color: ${textPrimary}; font-weight: 500; }
    .ai-slash-menu-desc { font-size: 11px; color: ${textSecondary}; }
    .ai-slash-menu-empty {
      padding: 12px 14px;
      font-size: 12px;
      color: ${textSecondary};
      text-align: center;
    }

    /* ===== 就地编辑（T-357）：点铅笔，这条用户消息气泡内直接变输入框 =====
       宽度跟随气泡（不外溢、不撑破面板）：编辑态把气泡的 max-width 松到 92%，
       输入框自身 width/min-width/max-width + box-sizing 三重钉死，窄到 320px 也不横向溢出。 */
    .ai-message-user.ai-message-editing .ai-message-body {
      align-items: stretch;
      max-width: 92%;
      width: 92%;
      min-width: 0;
    }
    .ai-msg-edit {
      display: flex;
      flex-direction: column;
      gap: 8px;
      width: 100%;
      min-width: 0;
      max-width: 100%;
      box-sizing: border-box;
      padding: 8px 12px;
      border: 1px solid ${accentBorder};
      border-radius: 16px;
      background: ${bgSecondary};
    }
    .ai-msg-edit-input {
      display: block;
      width: 100%;
      min-width: 0;
      max-width: 100%;
      box-sizing: border-box;
      border: none;
      outline: none;
      background: transparent;
      color: ${textPrimary};
      font-family: inherit;
      font-size: 14px;
      line-height: 1.6;
      padding: 2px 0;
      max-height: 200px;
      overflow-y: auto;
      resize: vertical;
      word-break: break-word;
    }
    .ai-msg-edit-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      min-width: 0;
    }
    .ai-msg-edit-hint {
      margin-right: auto;
      font-size: 10px;
      line-height: 1.4;
      color: ${textTertiary};
    }
    .ai-msg-edit-btn {
      padding: 4px 12px;
      border: 1px solid ${border};
      border-radius: 8px;
      background: ${bg};
      color: ${textPrimary};
      font-size: 12px;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .ai-msg-edit-btn:hover {
      background: ${bgHover};
    }
    .ai-msg-edit-btn-primary {
      border: 1px solid ${accent};
      background: ${accent};
      color: var(--ds-text-on-brand);
      font-weight: 500;
    }
    .ai-msg-edit-btn-primary:hover {
      background: var(--ds-accent-hover);
    }

    /* ===== 输入区域 ===== */
    .ai-panel-input-area {
      padding: 8px 16px 14px;
      border-top: 1px solid ${border};
      flex-shrink: 0;
      position: relative;
      background: ${bg};
    }
    /* T-375：输入卡本体改成三处共用的 ComposerBar，这一层只剩「拖拽上传落点」，
       边框/圆角/影子不再有第二套（原来那套是 .ai-input-card 自拼的第三张卡）。 */
    .ai-input-dropzone {
      border-radius: 10px;
      transition: background 0.2s ease;
    }

    /* 附件标签网格 */
    .ai-attachments-grid {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
      max-height: 120px;
      overflow-y: auto;
      padding-bottom: 6px;
    }
    .ai-attachment-tag {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 4px;
      padding: 6px 8px;
      border-radius: 8px;
      font-size: 11px;
      background: ${bgTertiary};
      border: 1px solid ${border};
      color: ${textPrimary};
      max-width: 280px;
      transition: all 0.15s ease;
      cursor: default;
    }
    .ai-attachment-tag:hover {
      border-color: ${accentBorder};
      background: ${accentLight};
    }
    .ai-attachment-header {
      display: flex;
      align-items: center;
      gap: 4px;
      width: 100%;
    }
    .ai-attachment-name {
      max-width: 120px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-weight: 500;
      flex: 1;
    }
    .ai-attachment-size {
      font-size: 10px;
      color: ${textSecondary};
      flex-shrink: 0;
    }
    .ai-attachment-inline-btn {
      background: none;
      border: none;
      cursor: pointer;
      color: ${accent};
      font-size: 10px;
      padding: 0 4px;
      line-height: 1;
      flex-shrink: 0;
    }
    .ai-attachment-inline-btn:hover {
      text-decoration: underline;
    }
    .ai-attachment-close {
      background: none;
      border: none;
      cursor: pointer;
      color: ${textSecondary};
      font-size: 12px;
      padding: 0;
      line-height: 1;
      margin-left: 2px;
      flex-shrink: 0;
    }
    .ai-attachment-close:hover {
      color: var(--ds-error);
    }
    .ai-attachment-inline-text {
      width: 100%;
      max-height: 400px;
      overflow: auto;
      background: var(--ds-surface-hover);
      border-radius: 4px;
      padding: 6px;
      margin-top: 4px;
    }
    .ai-attachment-inline-text pre {
      margin: 0;
      font-size: 10px;
      line-height: 1.4;
      white-space: pre-wrap;
      word-break: break-word;
      color: ${textSecondary};
    }

    /* 文件上传按钮 */
    .ai-file-upload-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 28px;
      height: 28px;
      border-radius: 8px;
      border: none;
      background: transparent;
      color: ${textSecondary};
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .ai-file-upload-btn:hover:not(:disabled) {
      background: ${bgHover};
      color: ${accent};
    }
    .ai-file-upload-btn:disabled {
      opacity: 0.3;
      cursor: not-allowed;
    }

    /* V16: 拖拽上传区域（落点反馈挂在 ComposerBar 外面这一层） */
    .ai-input-dropzone.ai-drag-over {
      background: var(--ds-accent-soft);
      box-shadow: 0 0 0 2px ${accent};
    }

    /* 上下文锚定标签区 */
    .ai-context-anchors {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
      padding-bottom: 6px;
    }
    .ai-context-anchor-tag {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 3px 8px;
      border-radius: 6px;
      font-size: 11px;
      background: ${accentLight};
      border: 1px solid ${accentBorder};
      color: ${accent};
      font-weight: 500;
      max-width: 240px;
    }
    .ai-context-anchor-label {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .ai-context-anchor-close {
      background: none;
      border: none;
      cursor: pointer;
      color: ${textTertiary};
      font-size: 11px;
      padding: 0;
      line-height: 1;
      margin-left: 2px;
      transition: color 0.15s ease;
    }
    .ai-context-anchor-close:hover {
      color: var(--ds-error);
    }

    /* 上下文引用按钮 */
    .ai-context-anchor-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 26px;
      height: 26px;
      border-radius: 6px;
      border: none;
      background: transparent;
      color: ${textSecondary};
      cursor: pointer;
      transition: all 0.15s ease;
      padding: 0;
    }
    .ai-context-anchor-btn:hover {
      background: ${bgHover};
      color: ${accent};
    }

    /* 联网搜索切换按钮（自适应宽度的胶囊按钮，严禁固定 26px） */
    .ai-web-search-toggle {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      height: 24px;
      padding: 0 7px;
      border-radius: 4px;
      font-size: 11px;
      white-space: nowrap;
      flex-shrink: 0;
      border: 1px solid transparent;
      cursor: pointer;
      transition: all 0.15s ease;
      background: transparent;
      color: ${textSecondary};
      line-height: 20px;
    }
    .ai-web-search-toggle:hover {
      background: ${bgHover};
      color: ${textPrimary};
    }

    /* 上下文引用 Dropdown */
    .ai-context-anchor-dropdown {
      position: absolute;
      bottom: 100%;
      left: 0;
      margin-bottom: 6px;
      background: ${bg};
      border: 1px solid ${border};
      border-radius: 10px;
      box-shadow: ${shadow};
      z-index: ${DS_Z.inPanel};
      min-width: 200px;
      padding: 4px;
      animation: ai-slide-up 0.15s ease-out;
    }
    @keyframes ai-slide-up {
      from { opacity: 0; transform: translateY(4px); }
      to { opacity: 1; transform: translateY(0); }
    }
    .ai-context-anchor-dropdown-header {
      font-size: 10px;
      color: ${textSecondary};
      padding: 4px 8px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }
    .ai-context-anchor-dropdown-item {
      display: flex;
      align-items: center;
      gap: 8px;
      width: 100%;
      padding: 7px 8px;
      border: none;
      background: transparent;
      color: ${textPrimary};
      font-size: 12px;
      text-align: left;
      cursor: pointer;
      border-radius: 4px;
      transition: background 0.15s;
    }
    .ai-context-anchor-dropdown-item:hover {
      background: var(--ds-surface-hover);
    }

    /* 底部提示栏 */
    .ai-input-hint-bar {
      display: flex;
      align-items: center;
      justify-content: flex-end;
      padding: 4px 8px 0;
      font-size: 10px;
      color: ${textTertiary};
      line-height: 1.4;
      white-space: nowrap;
      overflow: hidden;
      user-select: none;
    }
    .ai-web-search-toggle {
      white-space: nowrap;
      word-break: keep-all;
      min-width: max-content;
      flex-shrink: 0;
    }
    .ai-input-hint {
      display: flex;
      align-items: center;
      gap: 3px;
      font-size: 11px;
      color: ${textTertiary};
      cursor: pointer;
      transition: color 0.15s ease;
      user-select: none;
      padding: 2px 6px;
      border-radius: 4px;
    }
    .ai-input-hint:hover { color: ${textSecondary}; background: ${bgHover}; }
    .ai-char-count {
      font-size: 11px;
      color: ${textTertiary};
      font-variant-numeric: tabular-nums;
      transition: all 0.2s ease;
      padding: 0 4px;
    }
    .ai-send-circle {
      width: 28px;
      height: 28px;
      border: none;
      border-radius: 50%;
      background: var(--ds-surface-hover);
      color: ${textTertiary};
      cursor: not-allowed;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
      opacity: 0.4;
    }
    .ai-send-circle-active {
      background: ${accent};
      color: var(--ds-text-inverse);
      cursor: pointer;
      opacity: 1;
      box-shadow: var(--ds-shadow-subtle);
    }
    .ai-send-circle-active:hover {
      background: var(--ds-accent-hover);
      transform: scale(1.05);
    }
    .ai-send-circle-stop {
      background: var(--ds-error);
      color: var(--ds-text-inverse);
      cursor: pointer;
      opacity: 1;
      box-shadow: var(--ds-shadow-subtle);
      animation: aiStopPulse 1.5s ease-in-out infinite;
    }
    .ai-send-circle-stop:hover {
      background: var(--ds-error);
    }

    /* ===== 划词菜单 ===== */
    .selection-popup {
      position: fixed;
      z-index: ${DS_Z.topmost};
      background: ${bg};
      border: 1px solid ${border};
      border-radius: 10px;
      box-shadow: ${shadow};
      padding: 4px;
      display: flex;
      align-items: center;
      gap: 2px;
      max-width: min(650px, calc(100vw - 32px));
      overflow-x: auto;
      scrollbar-width: none;
      backdrop-filter: blur(8px);
      transform: translate(-50%, -100%);
      animation: selectionPop 0.15s ease-out;
    }
    .selection-popup::-webkit-scrollbar {
      display: none;
    }
    .selection-popup.flip-down {
      transform: translate(-50%, 0);
      animation: selectionPopDown 0.15s ease-out;
    }
    .selection-popup-item {
      display: flex;
      align-items: center;
      gap: 4px;
      padding: 6px 12px;
      border: none;
      background: transparent;
      color: ${textPrimary};
      font-size: 12px;
      border-radius: 8px;
      cursor: pointer;
      transition: background 0.1s, color 0.1s;
      white-space: nowrap;
      user-select: none;
      flex-shrink: 0;
    }
    .selection-popup-item:hover { background: ${bgHover}; }
    .selection-popup-item.lock-action {
      color: var(--ds-warning);
      font-weight: 500;
    }
    .selection-popup-item.lock-action:hover {
      background: var(--ds-hover);
    }
    @keyframes selectionPop {
      0% { transform: translate(-50%, -100%) scale(0.9); opacity: 0; }
      100% { transform: translate(-50%, -100%) scale(1); opacity: 1; }
    }
    @keyframes selectionPopDown {
      0% { transform: translate(-50%, 0) scale(0.9); opacity: 0; }
      100% { transform: translate(-50%, 0) scale(1); opacity: 1; }
    }

    /* ===== 指令管理弹窗 ===== */
    .ai-modal-overlay {
      position: fixed;
      inset: 0;
      background: var(--ds-scrim);
      backdrop-filter: blur(4px);
      z-index: ${DS_Z.modal};
      display: flex;
      align-items: center;
      justify-content: center;
      animation: fadeIn 0.15s ease-out;
    }
    @keyframes fadeIn { 0% { opacity: 0; } 100% { opacity: 1; } }
    .ai-modal {
      background: ${bg};
      border: 1px solid ${border};
      border-radius: 16px;
      box-shadow: var(--ds-shadow-modal);
      width: 480px;
      max-height: 80vh;
      display: flex;
      flex-direction: column;
      animation: modalSlideUp 0.2s ease-out;
    }
    .ai-modal-edit { width: 520px; }
    @keyframes modalSlideUp {
      0% { transform: translateY(20px); opacity: 0; }
      100% { transform: translateY(0); opacity: 1; }
    }
    .ai-modal-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 16px 20px;
      border-bottom: 1px solid ${border};
      flex-shrink: 0;
    }
    .ai-modal-title {
      font-size: 15px;
      font-weight: 600;
      color: ${textPrimary};
    }
    .ai-modal-close {
      width: 28px;
      height: 28px;
      border: none;
      background: transparent;
      color: ${textSecondary};
      font-size: 16px;
      cursor: pointer;
      border-radius: 6px;
      display: flex;
      align-items: center;
      justify-content: center;
      transition: background 0.15s;
    }
    .ai-modal-close:hover { background: ${bgHover}; }
    .ai-modal-body {
      padding: 16px 20px;
      overflow-y: auto;
      flex: 1;
    }
    .ai-modal-desc {
      font-size: 12px;
      color: ${textSecondary};
      margin-bottom: 12px;
    }
    .ai-modal-add-btn {
      width: 100%;
      padding: 10px;
      margin-bottom: 12px;
      background: ${accentLight};
      color: ${accent};
      border: 1px dashed ${accent};
      border-radius: 8px;
      font-size: 13px;
      font-weight: 500;
      cursor: pointer;
      transition: background 0.15s;
    }
    .ai-modal-add-btn:hover { background: ${bgHover}; }
    .ai-modal-list {
      display: flex;
      flex-direction: column;
      gap: 6px;
      max-height: 320px;
      overflow-y: auto;
    }
    .ai-modal-list-item {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 10px 12px;
      background: ${bgSecondary};
      border: 1px solid ${border};
      border-radius: 8px;
      transition: border-color 0.15s;
    }
    .ai-modal-list-item:hover { border-color: ${accent}; }
    .ai-modal-list-item-info {
      display: flex;
      flex-direction: column;
      gap: 2px;
      flex: 1;
      min-width: 0;
      margin-right: 12px;
    }
    .ai-modal-list-item-info strong {
      font-size: 13px;
      color: ${textPrimary};
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .ai-modal-list-item-info span {
      font-size: 11px;
      color: ${textSecondary};
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .ai-modal-list-item-actions { display: flex; gap: 6px; flex-shrink: 0; }
    .ai-modal-action-btn {
      padding: 4px 10px;
      border: 1px solid ${border};
      border-radius: 6px;
      background: ${bg};
      color: ${textSecondary};
      font-size: 11px;
      cursor: pointer;
      white-space: nowrap;
      flex-shrink: 0;
      transition: all 0.15s;
    }
    .ai-modal-action-edit:hover { color: ${accent}; border-color: ${accent}; }
    .ai-modal-action-delete:hover { color: var(--ds-error); border-color: var(--ds-error); }
    .ai-modal-reset-btn {
      width: 100%;
      padding: 8px;
      margin-top: 12px;
      background: transparent;
      color: ${textSecondary};
      border: 1px dashed ${border};
      border-radius: 8px;
      font-size: 12px;
      cursor: pointer;
      transition: all 0.15s;
    }
    .ai-modal-reset-btn:hover { color: ${textPrimary}; border-color: ${textSecondary}; }
    .ai-modal-field {
      margin-bottom: 14px;
    }
    .ai-modal-field label {
      display: block;
      font-size: 12px;
      font-weight: 500;
      color: ${textPrimary};
      margin-bottom: 6px;
    }
    .ai-modal-input {
      width: 100%;
      padding: 8px 12px;
      border: 1px solid ${border};
      border-radius: 8px;
      background: ${bgSecondary};
      color: ${textPrimary};
      font-size: 13px;
      font-family: inherit;
      outline: none;
      transition: border-color 0.15s;
      box-sizing: border-box;
    }
    .ai-modal-input:focus { border-color: ${accent}; }
    .ai-modal-textarea {
      width: 100%;
      padding: 8px 12px;
      border: 1px solid ${border};
      border-radius: 8px;
      background: ${bgSecondary};
      color: ${textPrimary};
      font-size: 13px;
      font-family: inherit;
      outline: none;
      resize: vertical;
      min-height: 80px;
      transition: border-color 0.15s;
      box-sizing: border-box;
    }
    .ai-modal-textarea:focus { border-color: ${accent}; }
    .ai-modal-field-hint {
      display: block;
      font-size: 10px;
      color: ${textSecondary};
      margin-top: 4px;
      opacity: 0.7;
    }
    .ai-modal-footer {
      display: flex;
      justify-content: flex-end;
      gap: 8px;
      padding: 12px 20px;
      border-top: 1px solid ${border};
      flex-shrink: 0;
    }
    .ai-modal-cancel-btn {
      padding: 6px 16px;
      border: 1px solid ${border};
      border-radius: 8px;
      background: ${bg};
      color: ${textSecondary};
      font-size: 13px;
      cursor: pointer;
      transition: all 0.15s;
    }
    .ai-modal-cancel-btn:hover { color: ${textPrimary}; border-color: ${textSecondary}; }
    .ai-modal-save-btn {
      padding: 6px 16px;
      border: none;
      border-radius: 8px;
      background: ${accent};
      color: var(--ds-text-inverse);
      font-size: 13px;
      font-weight: 500;
      cursor: pointer;
      transition: background 0.15s;
    }
    .ai-modal-save-btn:hover { background: var(--ds-accent-hover); }
    .ai-modal-save-btn:disabled { opacity: 0.4; cursor: not-allowed; }
  `;
}
