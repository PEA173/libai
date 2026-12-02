/**
 * 插件自己的样式表（源文件）：注入一次，类名以 `lzh-` 前缀，颜色一律走内核的主题变量。
 *
 * 为什么不用写死的颜色：内核深浅色是 `body[data-ds-dark-theme]` 上的 CSS 变量
 * （ui-layout/src/client/theme-presenter.ts:16,75），跟随变量才能「主题切换后不变形」。
 * 每个变量都带兜底值，变量缺失时不会变成透明/不可读。
 */

const STYLE_ATTR = "data-lzh-plugin-css";

const CSS = `
.lzh-sidebar {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  box-sizing: border-box;
  padding: 6px 4px;
  background: var(--dsw-specific-sidebar-fill, transparent);
  color: var(--dsw-alias-label-primary, #2b3240);
  font-family: "Microsoft YaHei", system-ui, sans-serif;
  font-size: 13px;
}
.lzh-brand {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 8px 10px;
  font-size: 15px;
  font-weight: 700;
  min-height: 24px;
}
.lzh-brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: var(--dsw-radius-sm, 6px);
  background: var(--dsw-alias-brand-primary, #2f6f4f);
  color: var(--dsw-alias-label-primary-foreground, #fff);
  font-size: 12px;
  font-weight: 700;
}
.lzh-nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 0 4px 8px;
}
.lzh-panel {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 6px 8px;
  border: 0;
  border-radius: var(--dsw-radius-sm, 8px);
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.lzh-panel:hover {
  background: var(--dsw-alias-interactive-bg-hover, rgba(0, 0, 0, 0.06));
}
.lzh-panel[data-active="true"] {
  background: var(--dsw-alias-interactive-bg-active, rgba(0, 0, 0, 0.09));
  color: var(--dsw-alias-brand-primary, #2f6f4f);
}
.lzh-glyph {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
}
.lzh-panel-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.lzh-more-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 2px 0 6px;
  padding: 4px;
  border: 1px solid var(--dsw-alias-border-l1, rgba(0, 0, 0, 0.12));
  border-radius: var(--dsw-radius-sm, 8px);
}
.lzh-more-item {
  padding: 4px 6px;
  border: 0;
  border-radius: var(--dsw-radius-sm, 6px);
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.lzh-more-item:hover {
  background: var(--dsw-alias-interactive-bg-hover, rgba(0, 0, 0, 0.06));
}
.lzh-workspaces {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
}
.lzh-foot {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 4px 2px;
  border-top: 1px solid var(--dsw-alias-border-l1, rgba(0, 0, 0, 0.1));
}
.lzh-island-host {
  margin: 4px;
}
.lzh-works {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  overflow: auto;
  box-sizing: border-box;
  padding: 24px 28px 32px;
  background: var(--dsw-alias-bg-layer-1, transparent);
  color: var(--dsw-alias-label-primary, #2b3240);
  font-family: "Microsoft YaHei", system-ui, sans-serif;
}
.lzh-works-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--dsw-alias-border-l1, rgba(0, 0, 0, 0.1));
}
.lzh-works-heading {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.lzh-works-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  line-height: 1.3;
}
.lzh-works-sub {
  margin: 0;
  color: var(--dsw-alias-label-secondary, rgba(0, 0, 0, 0.55));
  font-size: 12px;
}
.lzh-works-refresh {
  flex: 0 0 auto;
  padding: 5px 12px;
  border: 1px solid var(--dsw-alias-border-l2, rgba(0, 0, 0, 0.16));
  border-radius: var(--dsw-radius-sm, 8px);
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.lzh-works-refresh:hover {
  background: var(--dsw-alias-interactive-bg-hover, rgba(0, 0, 0, 0.06));
}
.lzh-works-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}
.lzh-work {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 10px;
  border-radius: var(--dsw-radius-sm, 8px);
}
.lzh-work:hover {
  background: var(--dsw-alias-interactive-bg-hover, rgba(0, 0, 0, 0.06));
}
.lzh-work-name {
  font-size: 14px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.lzh-work-meta {
  color: var(--dsw-alias-label-secondary, rgba(0, 0, 0, 0.55));
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.lzh-works-hint {
  margin: 16px 0 0;
  color: var(--dsw-alias-label-secondary, rgba(0, 0, 0, 0.55));
  font-size: 13px;
}
.lzh-toggle {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  margin-left: auto;
  border: 0;
  border-radius: var(--dsw-radius-sm, 6px);
  background: transparent;
  color: var(--dsw-alias-label-secondary, inherit);
  font: inherit;
  cursor: pointer;
}
.lzh-toggle:hover {
  background: var(--dsw-alias-interactive-bg-hover, rgba(0, 0, 0, 0.06));
}
`;

/** 幂等注入样式：同一文档只插一次。 */
export function ensureStyles() {
  if (typeof document === "undefined") return;
  if (document.querySelector("style[" + STYLE_ATTR + "]") !== null) return;
  const tag = document.createElement("style");
  tag.setAttribute(STYLE_ATTR, "1");
  tag.textContent = CSS;
  document.head.appendChild(tag);
}
