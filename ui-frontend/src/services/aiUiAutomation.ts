/**
 * 通用动态「可视化 AI 自动操作」执行器（aiUiAutomation）
 *
 * 设计原则：
 * - 不写死任何固定流程：通过 scanInteractiveUI() 动态扫描当前页面的可见按钮、标签页、输入框、链接与语义锚点，
 *   让 AI 根据用户任务自主决定每一步该去哪页、点哪里、填什么；
 * - 全程可视化：每步操作前自动滚动定位、亮起目标聚光框、滑入带中文动作气泡的 AI 虚拟光标；
 * - 随时可中止：每步执行前检查 useAIOperatorStore.aborted，一旦用户点「停止并接管」立即停手。
 */
import { useAIOperatorStore } from '@/stores/useAIOperatorStore';

export interface ScannedUIElement {
  target: string;
  kind: 'button' | 'tab' | 'input' | 'link' | 'control';
  label: string;
  placeholder?: string;
  active?: boolean;
  disabled?: boolean;
}

export interface PageUISnapshot {
  route: string;
  title: string;
  elements: ScannedUIElement[];
}

const ROUTE_LABELS: Record<string, string> = {
  '/': '作品书架',
  '/incubate': '孵化项目',
  '/cover': '封面创作',
  '/ranking': 'AI 扫榜 / 排行榜',
  '/market': '市场雷达',
  '/inspirations': '灵感暂存箱',
  '/melt': '熔书库',
  '/fusion': '百书熔炉',
  '/learning': '学习引擎',
  '/meme3': '梗库',
  '/settings': '模型与设置',
  '/ai/models': '模型配置',
  '/ai/skills': '技能管理',
};

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function assertNotAborted(): void {
  if (useAIOperatorStore.getState().aborted) {
    throw new Error('用户已停止并接管操作');
  }
}

function isInsideExcludedContainer(el: Element): boolean {
  return Boolean(
    el.closest('[data-ai-operator-overlay]') ||
    el.closest('[data-ai-assistant-root]') ||
    el.closest('.global-ai-assistant-panel')
  );
}

function isElementVisible(el: Element): boolean {
  if (isInsideExcludedContainer(el)) return false;
  const htmlEl = el as HTMLElement;
  const style = window.getComputedStyle(htmlEl);
  if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) {
    return false;
  }
  const rect = htmlEl.getBoundingClientRect();
  return rect.width > 4 && rect.height > 4 && rect.bottom >= 0 && rect.top <= window.innerHeight + 600;
}

function extractElementLabel(el: Element): string {
  const htmlEl = el as HTMLElement;
  const raw =
    htmlEl.getAttribute('aria-label') ||
    htmlEl.getAttribute('title') ||
    (htmlEl as HTMLInputElement).placeholder ||
    htmlEl.innerText ||
    htmlEl.textContent ||
    '';
  return raw.replace(/\s+/g, ' ').trim().slice(0, 48);
}

export function describeRoute(path: string): string {
  if (ROUTE_LABELS[path]) return ROUTE_LABELS[path];
  if (path.startsWith('/incubate/')) return '孵化工作台';
  if (path.startsWith('/chapters/')) return '章节编辑器';
  if (path.startsWith('/fusion/')) return '百书熔炉工作台';
  if (path.startsWith('/books/')) return '作品详情';
  return path;
}

/**
 * 动态扫描当前页面的可见交互元素，供 AI 自主规划下一步操作。
 */
export function scanInteractiveUI(maxItems = 60): PageUISnapshot {
  const selector = [
    '[data-ai-target]',
    'button',
    'a[href]',
    '[role="tab"]',
    '[role="button"]',
    'input:not([type="hidden"])',
    'textarea',
    '.ant-segmented-item',
  ].join(', ');

  const nodes = Array.from(document.querySelectorAll(selector));
  const seen = new Set<string>();
  const elements: ScannedUIElement[] = [];

  for (const el of nodes) {
    if (elements.length >= maxItems) break;
    if (!isElementVisible(el)) continue;

    const aiTarget = el.getAttribute('data-ai-target')?.trim() || '';
    const label = extractElementLabel(el);
    const placeholder = (el as HTMLInputElement).placeholder?.trim() || undefined;
    const key = aiTarget || `${el.tagName}:${label || placeholder || ''}`;
    if (!aiTarget && !label && !placeholder) continue;
    if (seen.has(key)) continue;
    seen.add(key);

    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || '';
    const kind: ScannedUIElement['kind'] =
      tag === 'input' || tag === 'textarea'
        ? 'input'
        : role === 'tab' || el.classList.contains('ant-segmented-item')
          ? 'tab'
          : tag === 'a'
            ? 'link'
            : tag === 'button' || role === 'button'
              ? 'button'
              : 'control';

    const disabled = Boolean(
      (el as HTMLButtonElement).disabled ||
      el.getAttribute('aria-disabled') === 'true' ||
      el.classList.contains('ant-btn-disabled')
    );
    const active = Boolean(
      el.getAttribute('aria-selected') === 'true' ||
      el.classList.contains('ant-tabs-tab-active') ||
      el.classList.contains('ant-segmented-item-selected')
    );

    elements.push({
      target: aiTarget || label || placeholder || '',
      kind,
      label: label || placeholder || aiTarget,
      ...(placeholder ? { placeholder } : {}),
      ...(active ? { active: true } : {}),
      ...(disabled ? { disabled: true } : {}),
    });
  }

  return {
    route: window.location.pathname,
    title: describeRoute(window.location.pathname),
    elements,
  };
}

/**
 * 按语义锚点（data-ai-target）或可见文字/占位符智能定位目标元素。
 */
export function findUIElement(target: string): HTMLElement | null {
  const query = (target || '').trim();
  if (!query) return null;

  // 1. 精确匹配 data-ai-target
  try {
    const byAttr = document.querySelector(`[data-ai-target="${CSS.escape(query)}"]`);
    if (byAttr && isElementVisible(byAttr)) return byAttr as HTMLElement;
  } catch {
    // 忽略 CSS.escape 异常，回落遍历匹配
  }

  const candidates = Array.from(
    document.querySelectorAll(
      '[data-ai-target], button, a[href], [role="tab"], [role="button"], input:not([type="hidden"]), textarea, .ant-segmented-item, .ant-card'
    )
  ).filter((el) => isElementVisible(el)) as HTMLElement[];

  const lower = query.toLowerCase();

  // 2. 精确匹配可见文本 / aria-label / placeholder
  for (const el of candidates) {
    const label = extractElementLabel(el).toLowerCase();
    const ph = ((el as HTMLInputElement).placeholder || '').trim().toLowerCase();
    if (label === lower || ph === lower) return el;
  }

  // 3. 子串包含匹配（优先可点击/可输入控件）
  for (const el of candidates) {
    const label = extractElementLabel(el).toLowerCase();
    const ph = ((el as HTMLInputElement).placeholder || '').trim().toLowerCase();
    if ((label && label.includes(lower)) || (ph && ph.includes(lower))) {
      return el;
    }
  }

  return null;
}

/**
 * 将目标元素滚入视野，亮起聚光高亮框并滑入虚拟 AI 光标与动作气泡。
 */
export async function spotlightElement(el: HTMLElement, actionLabel: string): Promise<void> {
  assertNotAborted();
  el.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
  await sleep(140);
  assertNotAborted();
  const rect = el.getBoundingClientRect();
  useAIOperatorStore.getState().setAction(actionLabel, {
    left: rect.left,
    top: rect.top,
    width: rect.width,
    height: rect.height,
  });
  await sleep(360);
  assertNotAborted();
}

/**
 * 可视化导航到任意页面路由，并返回新页面的可见交互快照。
 */
export async function performVisualNavigate(
  path: string,
  actionLabel?: string
): Promise<{ success: boolean; route: string; snapshot: PageUISnapshot }> {
  assertNotAborted();
  const cleanPath = path.startsWith('/') ? path : `/${path}`;
  const label = actionLabel?.trim() || `正在前往「${describeRoute(cleanPath)}」`;

  // 若侧边栏有对应导航项，先高亮侧边栏入口让用户看到点击位置
  const navHint = findUIElement(describeRoute(cleanPath));
  if (navHint) {
    await spotlightElement(navHint, label);
  } else {
    useAIOperatorStore.getState().setAction(label, null);
    await sleep(220);
  }

  assertNotAborted();
  window.dispatchEvent(new CustomEvent('ai-operator:navigate', { detail: { path: cleanPath } }));
  await sleep(480);
  assertNotAborted();

  useAIOperatorStore.getState().clearSpotlight();
  const snapshot = scanInteractiveUI();
  return {
    success: true,
    route: window.location.pathname,
    snapshot,
  };
}

/**
 * 可视化点击页面上任意按钮、标签、卡片或菜单项。
 */
export async function performVisualClick(
  target: string,
  actionLabel?: string
): Promise<{ success: boolean; clicked?: string; error?: string; snapshot?: PageUISnapshot }> {
  assertNotAborted();
  const el = findUIElement(target);
  if (!el) {
    return {
      success: false,
      error: `当前页面未找到目标元素「${target}」，建议先调用 ui_inspect_page 查看可用元素`,
    };
  }
  const display = extractElementLabel(el) || target;
  const label = actionLabel?.trim() || `正在点击「${display}」`;
  await spotlightElement(el, label);
  el.click();
  await sleep(320);
  assertNotAborted();
  return {
    success: true,
    clicked: display,
    snapshot: scanInteractiveUI(40),
  };
}

/**
 * 可视化向任意输入框/文本域写入内容（兼容 React 受控组件）。
 */
export async function performVisualType(
  target: string,
  text: string,
  actionLabel?: string,
  pressEnter = false
): Promise<{ success: boolean; field?: string; length?: number; error?: string }> {
  assertNotAborted();
  let el = findUIElement(target);
  if (el && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') {
    const inner = el.querySelector('input, textarea') as HTMLElement | null;
    if (inner) el = inner;
  }
  if (!el || (el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA')) {
    return {
      success: false,
      error: `未找到可输入控件「${target}」`,
    };
  }
  const display = extractElementLabel(el) || target;
  const label = actionLabel?.trim() || `正在填写「${display}」`;
  await spotlightElement(el, label);

  el.focus();
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const nativeSetter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  if (nativeSetter) {
    nativeSetter.call(el, text);
  } else {
    (el as HTMLInputElement).value = text;
  }
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));

  if (pressEnter) {
    await sleep(120);
    el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
    el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', bubbles: true }));
  }

  await sleep(240);
  assertNotAborted();
  return {
    success: true,
    field: display,
    length: text.length,
  };
}
