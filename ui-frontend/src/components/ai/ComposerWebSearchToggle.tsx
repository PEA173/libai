/**
 * ComposerWebSearchToggle —— 三处 AI 面板（全局 / 孵化 / 创作）**同一颗**「联网」开关（T-364）。
 *
 * 用户原话：「孵化和创作，没有联网功能吗？」——三个面板都有，但位置各不相同：
 * 全局面板挂在顶部工具区、孵化挂在工具区、创作挂在输入卡底行。用户拍板：统一放**输入卡底行**。
 *
 * 状态数不是设计出来的，是照后端抄的：backend/app/api/ai.py:1889
 *   web_flag = request.get("web_search")   # None=自动 / True=强制 / False=关闭
 * 分支见 ai.py:2199-2214、3978-3993（None → 交给模型自判；True → 强制先检索；False → 剔除联网工具），
 * 所以控件是三态 自判 / 常开 / 关闭 —— 后端没有的状态一个都不加，后端有的状态一个都不藏。
 *
 * 持久化：三处**共用一个 localStorage 键**（WEB_SEARCH_STORAGE_KEY），由本文件的模块级 store
 * 广播，任何一处切换，另外两处立刻同值（不是各存一份再对不上）。
 *
 * 视觉：图标按钮家族里的一件（附件 / 联网 同 28 直径，模型+强度 / 发送 在右侧），
 * 高度 / 图标边长 / 圆角全部读 AI_COMPOSER_METRICS 那一组（T-402），本文件不写第二份像素；
 * 颜色走 var(--ds-*)，verify_style.py 会拦新增字面量。
 */
import React, { useSyncExternalStore } from 'react';
import { Tooltip } from 'antd';
import {
  COMPOSER_WEB,
  COMPOSER_WEB_HINT_AUTO,
  COMPOSER_WEB_HINT_CYCLE,
  COMPOSER_WEB_HINT_FORCE,
  COMPOSER_WEB_HINT_OFF,
  COMPOSER_WEB_STATE_AUTO,
  COMPOSER_WEB_STATE_FORCE,
  COMPOSER_WEB_STATE_OFF,
} from '@/design-system/copy/plainCopy';
import { AI_COMPOSER_METRICS } from './AiPanelAnatomy';

/** 后端 web_search 的三个真实取值（见文件头注释的 file:line） */
export type WebSearchMode = 'auto' | 'on' | 'off';

/** 三个面板**共用**的存储键：不再各存一份 */
export const WEB_SEARCH_STORAGE_KEY = 'ai_panel_web_search';

/** 共享件自己写的 DOM 标记（面板不许手写，漏接共享件就查不到） */
export const COMPOSER_WEB_TESTID = 'ai-composer-web-search';

/** 请求体映射：auto 表示「不表态」，让后端按模型自判；on/off 是显式强制/关闭 */
export function webSearchPayload(mode: WebSearchMode): boolean | undefined {
  if (mode === 'on') return true;
  if (mode === 'off') return false;
  return undefined;
}

/** 点一下的下一态：自判 → 常开 → 关闭 → 自判 */
export function nextWebSearchMode(mode: WebSearchMode): WebSearchMode {
  if (mode === 'auto') return 'on';
  if (mode === 'on') return 'off';
  return 'auto';
}

export function webSearchStateLabel(mode: WebSearchMode): string {
  if (mode === 'on') return COMPOSER_WEB_STATE_FORCE;
  if (mode === 'off') return COMPOSER_WEB_STATE_OFF;
  return COMPOSER_WEB_STATE_AUTO;
}

export function webSearchHint(mode: WebSearchMode): string {
  const state = webSearchStateLabel(mode);
  const detail =
    mode === 'on' ? COMPOSER_WEB_HINT_FORCE : mode === 'off' ? COMPOSER_WEB_HINT_OFF : COMPOSER_WEB_HINT_AUTO;
  return COMPOSER_WEB + ' · ' + state + '：' + detail + '。' + COMPOSER_WEB_HINT_CYCLE;
}

function isMode(v: unknown): v is WebSearchMode {
  return v === 'auto' || v === 'on' || v === 'off';
}

/** 单例存储：三处读同一个键、同一份内存真值 */
let cachedMode: WebSearchMode | null = null;
const listeners = new Set<() => void>();

function storage(): Storage | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null;
    return window.localStorage;
  } catch {
    return null; // 隐私模式 / 禁用存储：只保留本次会话内的状态
  }
}

export function readWebSearchMode(): WebSearchMode {
  if (cachedMode) return cachedMode;
  const raw = storage()?.getItem(WEB_SEARCH_STORAGE_KEY);
  cachedMode = isMode(raw) ? raw : 'auto';
  return cachedMode;
}

export function writeWebSearchMode(mode: WebSearchMode): void {
  cachedMode = mode;
  try {
    storage()?.setItem(WEB_SEARCH_STORAGE_KEY, mode);
  } catch {
    // 存储不可用时仅保留本次会话内的开关状态（与全局设置一致的降级口径）
  }
  listeners.forEach((fn) => fn());
}

/** 测试用：把单例打回冷启动（真实用户刷新页面走的也是这条路） */
export function __resetWebSearchModeForTest(): void {
  cachedMode = null;
  listeners.forEach((fn) => fn());
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/**
 * 面板侧读取器：三个面板 + 底行控件各自调用也用**同一份**真值，
 * 切换立刻同步（useSyncExternalStore 订阅的是同一个模块级 store，不是三份 useState）。
 */
export function useWebSearchMode(): [WebSearchMode, (mode: WebSearchMode) => void] {
  const mode = useSyncExternalStore(subscribe, readWebSearchMode, readWebSearchMode);
  return [mode, writeWebSearchMode];
}

/** 同一个地球图标（三处共用这一份 path，不许各画一个） */
export const WEB_SEARCH_ICON_PATHS = (
  <>
    <circle cx="12" cy="12" r="10" />
    <line x1="2" y1="12" x2="22" y2="12" />
    <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" />
  </>
);

const webSearchIcon = (
  <svg
    data-icon="web-search"
    width={AI_COMPOSER_METRICS.iconSize}
    height={AI_COMPOSER_METRICS.iconSize}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    {WEB_SEARCH_ICON_PATHS}
  </svg>
);

/**
 * 输入卡底行的「联网」开关（受控）：📎 → **联网** → 模型 · 强度 → 发送。
 * 面板只传状态与回调，样式/图标/文案/无障碍名全部在这里，所以三处长得一模一样。
 */
export const ComposerWebSearchToggle: React.FC<{
  mode: WebSearchMode;
  onChange: (mode: WebSearchMode) => void;
  disabled?: boolean;
  testId?: string;
}> = ({ mode, onChange, disabled = false, testId = COMPOSER_WEB_TESTID }) => {
  const on = mode !== 'off';
  const label = COMPOSER_WEB + ' · ' + webSearchStateLabel(mode);
  const hint = webSearchHint(mode);
  return (
    <Tooltip title={hint} placement="topLeft" overlayStyle={{ maxWidth: 300 }}>
      <button
        type="button"
        data-testid={testId}
        data-ai-capability="web-search"
        data-web-search-mode={mode}
        data-tooltip={hint}
        aria-label={label}
        aria-pressed={on}
        disabled={disabled}
        onClick={() => onChange(nextWebSearchMode(mode))}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: AI_COMPOSER_METRICS.itemGap,
          height: AI_COMPOSER_METRICS.controlSize,
          maxWidth: 148,
          padding: '0 var(--ds-space-2)',
          border: 0,
          borderRadius: AI_COMPOSER_METRICS.radius,
          background: on ? 'var(--ds-accent-soft)' : 'transparent',
          color: on ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)',
          fontSize: 'var(--ds-text-caption)',
          lineHeight: 1,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          cursor: disabled ? 'not-allowed' : 'pointer',
          opacity: disabled ? 0.45 : 1,
          flexShrink: 0,
        }}
      >
        {webSearchIcon}
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{label}</span>
        {/* C-19：▾ 暗示点按切换档位，下一档写进 aria-label 预告 */}
        <span aria-hidden="true" style={{ fontSize: 9, opacity: 0.7 }}>▾</span>
      </button>
    </Tooltip>
  );
};

export default ComposerWebSearchToggle;
