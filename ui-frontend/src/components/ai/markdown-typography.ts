/**
 * T-460 · Markdown 排版的「本体对齐层」。
 *
 * 为什么要有这一层：`ai-md-*` 的基线样式在 `components/GlobalAIAssistant.css.ts`
 * （getMarkdownCSS，多个面板共用，改它会影响全局 AI 助手外壳），而 T-460 的边界只允许动
 * `components/ai/**`。因此这里放一层**只改排版、不改颜色**的覆盖表：选择器多带一个
 * `.ai-md-root` 提高特指度（0,2,x > 0,1,x），不依赖 <style> 的插入顺序，也不动原文件。
 *
 * 标题/列表/表格等取值来自 DSH 本体（deepseek-harness v0.2.1-rc.3）的真实排版真源：
 *   · 字号/行高/字重：packages/client/ui-theme/src/styles/gradient-shadow-text.css:65-105
 *     （--dsw-font-markdown-h1..h4 / base，默认正文 14px 时 h1 21/30、h2 19/28、h3 18/26、h4 14/24、正文 14/24）
 *   · 列表缩进 18px、li 间隔 6px、引用左边框 2px+缩进 14px：
 *     packages/client/ui-primitives/src/markdown/MarkdownText.module.css:102-155
 *   · 正文段间距按 Trae 式阅读节奏收紧为 14px，不沿用本体的 16px；标题/列表/表格不变。
 *   · 表格 13px/22px、单元格 padding 10px 16px、只有行下边框：
 *     同上 :244-262 与 --dsw-font-markdown-table（gradient-shadow-text.css:121）
 *   · 行内代码 0.875em / padding 0 5px：同上 :163-174
 *   · 代码块 11px/19px：--dsw-font-markdown-code-block（gradient-shadow-text.css:170）
 *
 * 不进这一层的东西：颜色、圆角、背景、暗色分支 —— 那些仍是 design-system 的职责。
 */

const STYLE_ID = 'ai-md-typography-t460';

/** 对齐 DSH 本体的 markdown 排版覆盖表（纯尺寸，无颜色）。 */
export function getMarkdownTypographyCSS(): string {
  return `
    /* 正文基准：Trae 式长文阅读 —— 14px/24px，段落之间留清楚呼吸感 */
    .ai-md-root.ai-md-root { gap: 14px; line-height: 24px; letter-spacing: 0.01em; }
    .ai-md-root.ai-md-root > p { margin: 0; }
    .ai-md-root.ai-md-root > h1,
    .ai-md-root.ai-md-root > h2,
    .ai-md-root.ai-md-root > h3,
    .ai-md-root.ai-md-root > h4 { letter-spacing: -0.01em; }
    .ai-md-root.ai-md-root > h1:not(:first-child),
    .ai-md-root.ai-md-root > h2:not(:first-child),
    .ai-md-root.ai-md-root > h3:not(:first-child) { margin-top: 8px; }
    .ai-md-root.ai-md-root > h1 { font-size: 21px; line-height: 30px; font-weight: 700; }
    .ai-md-root.ai-md-root > h2 { font-size: 19px; line-height: 28px; font-weight: 700; }
    .ai-md-root.ai-md-root > h3 { font-size: 18px; line-height: 26px; font-weight: 700; }
    .ai-md-root.ai-md-root > h4 { font-size: 14px; line-height: 24px; font-weight: 600; }
    /* 列表：缩进 22px → 18px，项间距 2px → 6px（原来列表挤成一团，看不出是列表） */
    .ai-md-root.ai-md-root ul,
    .ai-md-root.ai-md-root ol { padding-left: 18px; }
    .ai-md-root.ai-md-root li { margin: 0; }
    .ai-md-root.ai-md-root li + li { margin-top: 6px; }
    .ai-md-root.ai-md-root li > ul,
    .ai-md-root.ai-md-root li > ol { margin-top: 4px; }
    /* 引用：左边框 3px → 2px，缩进 12px → 14px，去掉上下内边距（DSH 靠外边距） */
    .ai-md-root.ai-md-root .ai-md-blockquote { border-left-width: 2px; padding: 0 0 0 14px; }
    /* 行内代码：写死 12px → 0.875em（默认 14px 正文即 12.25px），行高 19px，内边距 0 5px */
    .ai-md-root.ai-md-root .ai-md-code { font-size: 0.875em; line-height: 19px; padding: 0 5px; }
    /* 代码块：12px/18px → 11px/19px */
    .ai-md-root.ai-md-root .ai-md-codeblock-pre { font-size: 11px; line-height: 19px; }
    /* 分隔线：1px → 0.5px 发丝线 */
    .ai-md-root.ai-md-root hr { border-top-width: 0.5px; }
    /* 表格：13px/22px、单元格 10px/16px、只留行下边框（原来是满格网格线） */
    .ai-md-root.ai-md-root .ai-md-table { font-size: 13px; line-height: 22px; }
    .ai-md-root.ai-md-root .ai-md-table th,
    .ai-md-root.ai-md-root .ai-md-table td {
      padding: 10px 16px;
      border-width: 0 0 0.5px 0;
      vertical-align: top;
    }
    .ai-md-root.ai-md-root .ai-md-table th { font-weight: 500; }
  `;
}

/**
 * 把覆盖表挂进文档一次（幂等）。在模块加载时调用：chat-renderer 一被引入就生效，
 * 避免首帧先按老排版渲染再跳一下。SSR / 非 DOM 环境直接跳过。
 */
export function ensureMarkdownTypography(): void {
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById(STYLE_ID)) return;
  const el = document.createElement('style');
  el.id = STYLE_ID;
  el.textContent = getMarkdownTypographyCSS();
  document.head.appendChild(el);
}

ensureMarkdownTypography();
