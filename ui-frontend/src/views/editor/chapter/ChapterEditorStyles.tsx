import React from 'react';
import type { ThemeColors } from '../editorTypes';

interface ChapterEditorStylesProps {
  theme: ThemeColors;
}

export const ChapterEditorStyles: React.FC<ChapterEditorStylesProps> = React.memo((_props: ChapterEditorStylesProps) => {
  return (
    <style>{`
      .tiptap {
        outline: none;
        min-height: 500px;
        padding: 16px 0;
        /* B3 字号接正文：真源 readingPrefs.fontSize，ChapterEditor 写到纸面
           的 --ds-editor-font-size；写作正文/阅读预览/阅读器三处同源 */
        font-size: var(--ds-editor-font-size, 18px);
        line-height: 1.9;
        color: inherit;
        /* 正文可读性守卫（与 components.css .ProseMirror 同口径）：
           安全字体栈兜底 + 字重 400（防可变字体默认 ExtraLight 细描边）+ 描边 0 */
        font-family: var(--ds-editor-font-family, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif);
        font-weight: 400;
        -webkit-text-stroke: 0;
      }
      .tiptap strong, .tiptap b { font-weight: 700; }
      .tiptap ::selection { background: var(--ds-accent-soft); }
      .tiptap p {
        text-indent: 2em;
        margin: 0 0 12px;
      }
      /* 双流派融合②：AI 刚改动过的段落——accent 底色 + 左侧竖条，
         一直亮到作者点「知道了」或回滚（不自动消失，免得改完就忘了改在哪） */
      .ai-change-mark {
        background: var(--ds-accent-soft);
        box-shadow: inset 3px 0 0 0 var(--ds-accent);
        border-radius: 2px;
      }
      .tiptap p.is-editor-empty:first-child::before {
        content: attr(data-placeholder);
        float: left;
        color: currentColor;
        opacity: 0.45;
        pointer-events: none;
        height: 0;
        font-style: italic;
      }
      .tiptap h1, .tiptap h2, .tiptap h3 {
        text-indent: 0;
        margin: 16px 0 8px;
      }
      .tiptap ul, .tiptap ol {
        padding-left: 2em;
        margin: 8px 0;
      }
      .tiptap li {
        text-indent: 0;
      }
      .tiptap mark {
        background-color: var(--ds-warning-bg, var(--ds-accent-soft));
        border-radius: 2px;
        padding: 0 2px;
      }
      /* P0-6 正文纸面：限宽居中 + 与画布拉开对比 + 细边框。
         画布（滚动区）走 --ds-canvas-secondary，纸面走 --ds-surface，
         深浅色都靠 token 自动反转，不写死颜色。宽度由行宽档位内联 maxWidth 控制。 */
      .ds-editor-paper {
        margin: 0 auto;
        background: var(--ds-surface);
        color: var(--ds-text-primary);
        border: 1px solid var(--ds-border);
        border-radius: 10px;
        box-shadow: var(--ds-shadow-card);
        padding: 28px 40px 48px;
        box-sizing: border-box;
        width: 100%;
      }
      /* B3 纸面背景四档：跟随主题不带属性（走上面 token）；明亮/护眼/深色
         与 readingPrefs.themeMode 同源，颜色口径同 readingThemeColors。
         标题/正文/placeholder 全部 inherit/currentColor，深色纸面+浅色
         全局组合下也不会出现深字压深底。 */
      .ds-editor-paper[data-paper-theme='light'] {
        background: var(--ds-neutral-0); color: var(--ds-neutral-900);
        border-color: var(--ds-border-default);
      }
      .ds-editor-paper[data-paper-theme='eye'] {
        background: var(--ds-status-warning-bg); color: var(--ds-neutral-900);
        border-color: var(--ds-border-default);
      }
      .ds-editor-paper[data-paper-theme='dark'] {
        background: var(--ds-neutral-900); color: var(--ds-neutral-50);
        border-color: var(--ds-border-inverse);
      }
      /* 标题一行式（番茄作家后台同款）：第 X 章 + 章名输入 + 字数/30，
         靠左与正文左边缘对齐；章号点开仍是移动章节弹窗 */
      .ds-chapter-title-row {
        display: flex; align-items: center; gap: 10px; margin-bottom: 18px;
      }
      .ds-chapter-eyebrow {
        flex: none; font-size: 20px; font-weight: 600; line-height: 1.4;
        opacity: 0.75; background: none; border: none; padding: 4px 2px;
        cursor: pointer; color: inherit; font-family: inherit; border-radius: 6px;
        white-space: nowrap;
      }
      .ds-chapter-eyebrow:hover { background: var(--ds-accent-soft); opacity: 1; }
      .ds-chapter-title-input.ant-input {
        text-align: left; font-size: 20px; font-weight: 600; line-height: 1.4;
        color: inherit; background: transparent !important; border: none !important; border-radius: 6px;
        border-bottom: 1px solid transparent !important; padding: 4px 8px; box-shadow: none;
        font-family: var(--ds-editor-font-family, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif);
        -webkit-text-stroke: 0;
      }
      .ds-chapter-title-input.ant-input:hover { background: var(--ds-accent-soft); }
      .ds-chapter-title-input.ant-input:focus {
        background: transparent !important; border-bottom-color: var(--ds-accent) !important; box-shadow: none;
      }
      .ds-chapter-title-input.ant-input::placeholder { color: currentColor; opacity: 0.35; font-weight: 400; }
      .ds-chapter-title-count {
        flex: none; font-size: 12px; opacity: 0.45; white-space: nowrap;
        font-variant-numeric: tabular-nums;
      }
      .ds-editor-scroll {
        background: var(--ds-canvas-secondary);
      }
      /* 专注胶囊被遮根因：components.css 用了未定义的 --ds-z-topmost，
         z-index 失效后被后渲染的正文 flex 层盖住。数值与 DS_Z.topmost 同口径。 */
      .ds-zen-chrome {
        z-index: 2100;
      }
      /* 窄屏纸面内边距收小，正文列不被 padding 吃掉 */
      @media (max-width: 900px) {
        .ds-editor-paper { padding: 20px 18px 40px; border-radius: 8px; }
      }
      /* AI 悬浮面板避让（编辑器页内）：面板底边抬到壳底栏之上，不再压状态栏；
         窄屏再钳面板最大宽，与 ChapterEditor 的正文 marginRight 公式同口径
         （<=1400px 面板按 480px 让位）。只在编辑器挂载期间由
         documentElement.ds-editor-route 限定，离开编辑器即恢复全局形态。
         用户拖过面板（inline top 已设）时 bottom 被 top+height 顶掉，不受影响。 */
      .ds-editor-route .ai-panel-floating {
        bottom: 44px !important;
      }
      @media (max-width: 1400px) {
        .ds-editor-route .ai-panel-floating {
          max-width: 480px !important;
          /* AssistantShell 内联 minWidth=面板宽，不清掉 max-width 钳不住（实测 1280 仍 540） */
          min-width: 0 !important;
        }
      }
    `}</style>
  );
});

ChapterEditorStyles.displayName = 'ChapterEditorStyles';
