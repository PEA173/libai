/**
 * ComposerAuthorRulesToggle —— 三处 AI 面板（全局 / 孵化 / 创作）**同一颗**「规则」开关（P1-7）。
 *
 * 与联网开关（ComposerWebSearchToggle）同一套纪律：
 * · 状态数照后端抄：ai.py 只有两态 —— 只有显式 False 才关
 *   （`request.get("author_rules") is not False`），所以控件是两态 开 / 关，
 *   后端没有的状态一个都不加，后端有的状态一个都不藏。
 * · 三处共用一个 localStorage 键（AUTHOR_RULES_STORAGE_KEY），模块级 store 广播：
 *   任何一处切换，另外两处立刻同值（不是各存一份再对不上）。
 * · 悬停弹层显示「本轮生效的文风/规则」：内容是 /agent/author-rules/current 返回的
 *   `block` —— 就是这一轮真正挂进内核 system 段的那份文本（与注入同源，由
 *   `author_rules.build_detail` 产出），不是界面另拼的一份；作品没绑定时如实说
 *   「未指定作品，本轮不注入规则」，绝不显示一份假的规则。
 *
 * 视觉：图标按钮家族里的一件（附件 / 联网 / 规则 同 28 直径），高度 / 圆角全部读
 * AI_COMPOSER_METRICS（T-402）；颜色走 var(--ds-*)，verify_style.py 会拦新增字面量。
 */
import React, { useEffect, useState, useSyncExternalStore } from 'react';
import { Popover } from 'antd';
import { AI_COMPOSER_METRICS } from './AiPanelAnatomy';
import client from '@/api/client';

/** 后端 author_rules 的两个真实取值（见文件头注释的 ai.py 口径） */
export type AuthorRulesMode = 'on' | 'off';

/** 三个面板**共用**的存储键：不再各存一份 */
export const AUTHOR_RULES_STORAGE_KEY = 'ai_panel_author_rules';

/** 共享件自己写的 DOM 标记（面板不许手写，漏接共享件就查不到） */
export const COMPOSER_RULES_TESTID = 'ai-composer-author-rules';

/** 请求体映射：「关」显式携带 author_rules=false；「开」不携带（后端默认开） */
export function authorRulesPayload(mode: AuthorRulesMode): boolean | undefined {
  if (mode === 'off') return false;
  return undefined;
}

export function authorRulesStateLabel(mode: AuthorRulesMode): string {
  return mode === 'on' ? '开' : '关';
}

export function authorRulesHint(mode: AuthorRulesMode, hasNovel = true, unavailableReason?: string): string {
  if (mode === 'on' && unavailableReason) {
    return `作者规则 · 开（本轮不注入）：${unavailableReason}`;
  }
  if (mode === 'on' && !hasNovel) {
    return '作者规则 · 开（未指定作品）：这一轮没有作品规则可注入，选定作品后才生效。';
  }
  if (mode === 'on') {
    return '作者规则 · 开：本轮注入当前作品的文风与禁忌约束，悬停可查看注入全文。';
  }
  return '作者规则 · 关：本轮不注入任何作品规则，模型按通用写法回答。';
}

function isMode(v: unknown): v is AuthorRulesMode {
  return v === 'on' || v === 'off';
}

/** 单例存储：三处读同一个键、同一份内存真值 */
let cachedMode: AuthorRulesMode | null = null;
const listeners = new Set<() => void>();

function storage(): Storage | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null;
    return window.localStorage;
  } catch {
    return null; // 隐私模式 / 禁用存储：只保留本次会话内的状态
  }
}

export function readAuthorRulesMode(): AuthorRulesMode {
  if (cachedMode) return cachedMode;
  const raw = storage()?.getItem(AUTHOR_RULES_STORAGE_KEY);
  cachedMode = isMode(raw) ? raw : 'on';
  return cachedMode;
}

export function writeAuthorRulesMode(mode: AuthorRulesMode): void {
  cachedMode = mode;
  try {
    storage()?.setItem(AUTHOR_RULES_STORAGE_KEY, mode);
  } catch {
    // 存储不可用时仅保留本次会话内的开关状态（与联网开关一致的降级口径）
  }
  listeners.forEach((fn) => fn());
}

/** 测试用：把单例打回冷启动（真实用户刷新页面走的也是这条路） */
export function __resetAuthorRulesModeForTest(): void {
  cachedMode = null;
  listeners.forEach((fn) => fn());
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/**
 * 面板侧读取器：三个面板 + 底行控件各自调用也用**同一份**真值，
 * 切换立刻同步（useSyncExternalStore 订阅的是同一个模块级 store）。
 */
export function useAuthorRulesMode(): [AuthorRulesMode, (mode: AuthorRulesMode) => void] {
  const mode = useSyncExternalStore(subscribe, readAuthorRulesMode, readAuthorRulesMode);
  return [mode, writeAuthorRulesMode];
}

interface AuthorRulesDetail {
  found?: boolean;
  title?: string;
  custom_rules?: string;
  customRules?: string;
  block?: string;
  message?: string;
  sources?: string[];
}

function unwrapAuthorRulesPayload(res: unknown): AuthorRulesDetail {
  const raw = res as Record<string, unknown> | null | undefined;
  const payload =
    raw && typeof raw === 'object' && 'data' in raw && raw.data && typeof raw.data === 'object'
      ? (raw.data as AuthorRulesDetail)
      : (raw as AuthorRulesDetail | null);
  return payload && typeof payload === 'object' ? payload : { found: false };
}

/** 悬停弹层：显示本轮真正注入的规则块，并支持按作品独立编辑「专属铁律」 */
const AuthorRulesPeek: React.FC<{
  novelId?: number | string;
  enabled: boolean;
  unavailableReason?: string;
}> = ({ novelId, enabled, unavailableReason }) => {
  const [detail, setDetail] = useState<AuthorRulesDetail | null>(null);
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveNotice, setSaveNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled || unavailableReason) return;
    let alive = true;
    setFailed(false);
    setLoaded(false);
    setSaveNotice(null);
    const params = novelId !== undefined && novelId !== '' ? { novel_id: novelId } : undefined;
    client
      .get('/agent/author-rules/current', { params })
      .then((res: unknown) => {
        const payload = unwrapAuthorRulesPayload(res);
        if (alive) {
          setDetail(payload);
          setDraft(payload.customRules ?? payload.custom_rules ?? '');
        }
      })
      .catch(() => {
        if (alive) setFailed(true);
      })
      .finally(() => {
        if (alive) setLoaded(true);
      });
    return () => {
      alive = false;
    };
  }, [enabled, novelId, unavailableReason]);

  const savedCustomText = detail?.customRules ?? detail?.custom_rules ?? '';
  const isDirty = draft.trim() !== savedCustomText.trim();

  const handleSaveCustomRules = async () => {
    if (!novelId || saving) return;
    setSaving(true);
    setSaveNotice(null);
    try {
      const res = await client.put('/agent/author-rules/custom', {
        novel_id: novelId,
        rules_text: draft,
      });
      const payload = unwrapAuthorRulesPayload(res);
      setDetail(payload);
      setDraft(payload.customRules ?? payload.custom_rules ?? '');
      setSaveNotice('已保存，下轮对话立即生效');
    } catch {
      setSaveNotice('保存失败，请稍后再试');
    } finally {
      setSaving(false);
    }
  };

  if (!enabled) {
    return (
      <div style={{ maxWidth: 360, fontSize: 'var(--ds-text-caption)', color: 'var(--ds-text-secondary)' }}>
        本轮不注入作者规则。打开开关后，这里会显示并可编辑当前作品的专属铁律。
      </div>
    );
  }
  if (unavailableReason) {
    return (
      <div
        data-testid="author-rules-unavailable"
        style={{ maxWidth: 360, fontSize: 'var(--ds-text-caption)', color: 'var(--ds-text-secondary)' }}
      >
        {unavailableReason}
      </div>
    );
  }
  if (failed) {
    return (
      <div style={{ maxWidth: 360, fontSize: 'var(--ds-text-caption)', color: 'var(--ds-text-secondary)' }}>
        规则读取失败，请稍后再试。
      </div>
    );
  }
  if (!loaded || !detail) {
    return (
      <div style={{ maxWidth: 360, fontSize: 'var(--ds-text-caption)', color: 'var(--ds-text-secondary)' }}>
        正在读取本轮规则…
      </div>
    );
  }
  if (!detail.found) {
    return (
      <div style={{ maxWidth: 360, fontSize: 'var(--ds-text-caption)', color: 'var(--ds-text-secondary)' }}>
        {detail.message || '未指定作品，本轮不注入规则'}
      </div>
    );
  }
  return (
    <div style={{ width: 380, maxWidth: '80vw' }} onClick={(e) => e.stopPropagation()}>
      <div style={{ fontSize: 'var(--ds-text-caption)', color: 'var(--ds-text-tertiary)', marginBottom: 6 }}>
        {detail.title ? `《${detail.title}》` : '当前作品'}专属铁律（按书独立保存，最高优先级注入）
      </div>
      <textarea
        value={draft}
        onChange={(e) => {
          setDraft(e.target.value);
          if (saveNotice) setSaveNotice(null);
        }}
        placeholder={'每行一条，例如：\n- 主角绝不收后宫，单女主\n- 全书禁止出现现代网络热词\n- 严禁给反派强行降智'}
        rows={4}
        maxLength={800}
        style={{
          width: '100%',
          resize: 'vertical',
          padding: '6px 8px',
          borderRadius: 6,
          border: '1px solid var(--ds-border)',
          background: 'var(--ds-surface)',
          color: 'var(--ds-text-primary)',
          fontSize: 12,
          lineHeight: 1.5,
          outline: 'none',
        }}
      />
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          marginTop: 6,
          marginBottom: 8,
        }}
      >
        <span style={{ fontSize: 11, color: saveNotice?.includes('失败') ? 'var(--ds-danger)' : 'var(--ds-text-tertiary)' }}>
          {saveNotice || `${draft.length} / 800 字`}
        </span>
        <button
          type="button"
          disabled={saving || !isDirty}
          onClick={() => {
            void handleSaveCustomRules();
          }}
          style={{
            padding: '3px 10px',
            borderRadius: 6,
            border: 'none',
            background: isDirty ? 'var(--ds-accent)' : 'var(--ds-surface-hover)',
            color: isDirty ? 'var(--ds-text-inverse)' : 'var(--ds-text-tertiary)',
            fontSize: 12,
            fontWeight: 500,
            cursor: saving || !isDirty ? 'default' : 'pointer',
          }}
        >
          {saving ? '保存中…' : '保存铁律'}
        </button>
      </div>

      {detail.block && (
        <div style={{ borderTop: '1px solid var(--ds-border)', paddingTop: 6 }}>
          <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 4 }}>
            本轮实际注入全文（{detail.block.length} 字）
            {(detail.sources?.length ?? 0) > 0 ? ` · 来源：${detail.sources?.join('、')}` : ''}
          </div>
          <div
            style={{
              maxHeight: 160,
              overflowY: 'auto',
              whiteSpace: 'pre-wrap',
              fontSize: 11,
              color: 'var(--ds-text-secondary)',
              lineHeight: 1.55,
            }}
          >
            {detail.block}
          </div>
        </div>
      )}
    </div>
  );
};

/** 同一支笔图标（三处共用这一份 path，不许各画一个） */
export const AUTHOR_RULES_ICON_PATHS = (
  <>
    <path d="M12 20h9" />
    <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
  </>
);

const rulesIcon = (
  <svg
    data-icon="author-rules"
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
    {AUTHOR_RULES_ICON_PATHS}
  </svg>
);

/**
 * 输入卡底行的「规则」开关（受控）：📎 → 联网 → **规则** → 模型 · 强度 → 发送。
 * 面板只传状态与回调，样式/图标/文案/无障碍名全部在这里，所以三处长得一模一样。
 */
export const ComposerAuthorRulesToggle: React.FC<{
  mode: AuthorRulesMode;
  onChange: (mode: AuthorRulesMode) => void;
  disabled?: boolean;
  /** 当前作品 id：传入才能在弹层里显示这本书的规则；不传则如实显示「未指定作品」 */
  novelId?: number | string;
  /** A7：上下文不注入作品铁律的原因（孵化/通用/已解绑）；给了就不拉任何一本书的规则 */
  unavailableReason?: string;
  testId?: string;
}> = ({ mode, onChange, disabled = false, novelId, unavailableReason, testId = COMPOSER_RULES_TESTID }) => {
  const on = mode === 'on';
  const hasNovel = !unavailableReason && novelId !== undefined && novelId !== '' && novelId !== null;
  const label = on && unavailableReason ? '规则 · 不注入' : on && !hasNovel ? '规则 · 无作品' : '规则 · ' + authorRulesStateLabel(mode);
  const hint = authorRulesHint(mode, hasNovel, unavailableReason);
  return (
    <Popover
      content={<AuthorRulesPeek novelId={hasNovel ? novelId : undefined} enabled={on} unavailableReason={unavailableReason} />}
      placement="topLeft"
      mouseEnterDelay={0.25}
      overlayStyle={{ maxWidth: 'calc(100vw - 24px)' }}
    >
      <button
        type="button"
        data-testid={testId}
        data-ai-capability="author-rules"
        data-author-rules-mode={mode}
        data-tooltip={hint}
        aria-label={hint}
        aria-pressed={on}
        disabled={disabled}
        onClick={() => onChange(on ? 'off' : 'on')}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: AI_COMPOSER_METRICS.itemGap,
          height: AI_COMPOSER_METRICS.controlSize,
          maxWidth: 132,
          padding: '0 var(--ds-space-2)',
          border: 0,
          borderRadius: AI_COMPOSER_METRICS.radius,
          background: on && hasNovel ? 'var(--ds-accent-soft)' : 'transparent',
          color: on && hasNovel ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)',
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
        {rulesIcon}
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{label}</span>
        <span aria-hidden="true" style={{ fontSize: 9, opacity: 0.7 }}>▾</span>
      </button>
    </Popover>
  );
};

export default ComposerAuthorRulesToggle;
