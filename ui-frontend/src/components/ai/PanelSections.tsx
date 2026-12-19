/**
 * @deprecated 死文件（2026-12-19 功能漏排查 C-04 标注）：零生产引用，
 * 仅专属测试还在 import。AI 面板已统一为 GlobalAIAssistant 一个面板
 * 按上下文切换（见 components/ai/panelCapabilities.ts），不要再往
 * 本文件接新能力。本批先标注不删：整删需连带专属测试一起处理，
 * 与并行修复批同改易冲突，留待统一死代码清理批整删。
 */
/**
 * PanelSections —— AI 面板里「可折叠的一条」与「会换行的芯片行」两件共享件。
 *
 * 起因（T-209）：面板头部竖着堆了 5 层（说明行 / 模型行 / 蓝图卡 / 芯片行 …），
 * 对话正文被挤到面板下方。这里提供两个通用件，让「次要信息默认收起」和「芯片不横向滚动」
 * 有统一实现，而不是每个面板各写一遍。
 *
 * 两条硬约束：
 * 1. **刷新后状态保持**：折叠态存 localStorage，初值在 useState 里同步读出来 ——
 *    首帧就是最终态，不会先展开再收起（那是最刺眼的一种跳动）。
 * 2. **首帧确定**：芯片行最多两行，超出的收进「更多」。行数在 useLayoutEffect 里量，
 *    React 会在浏览器绘制前把结果刷上去，所以用户看不到「先溢出再收进」的抖动。
 */
import React from 'react';
import { Popover } from 'antd';

function readBool(key: string, fallback: boolean): boolean {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return fallback;
    return raw === 'true';
  } catch {
    return fallback;
  }
}

function writeBool(key: string, value: boolean): void {
  try {
    localStorage.setItem(key, String(value));
  } catch {
    // 隐私模式 / 存储被禁用时只保留本次会话内的状态，不影响使用
  }
}

/** 折叠态 + 持久化：返回 [是否折叠, 置为折叠, 切换] */
export function usePersistedCollapsed(
  storageKey: string,
  defaultCollapsed = true,
): [boolean, (next: boolean) => void, () => void] {
  const [collapsed, setCollapsed] = React.useState<boolean>(() =>
    readBool(storageKey, defaultCollapsed),
  );
  const apply = React.useCallback(
    (next: boolean) => {
      setCollapsed(next);
      writeBool(storageKey, next);
    },
    [storageKey],
  );
  const toggle = React.useCallback(() => apply(!collapsed), [apply, collapsed]);
  return [collapsed, apply, toggle];
}

const chevron = (collapsed: boolean) => (
  <svg
    width="10"
    height="10"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2.5"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
    style={{ transform: collapsed ? 'rotate(0deg)' : 'rotate(90deg)', flexShrink: 0 }}
  >
    <polyline points="9 6 15 12 9 18" />
  </svg>
);

export interface CollapsibleTextProps {
  /** 一行说明（折叠时截断成一行，展开时完整换行显示） */
  text: string;
  storageKey: string;
  defaultCollapsed?: boolean;
  testId?: string;
}

/**
 * 一行小字，默认折叠成一个省略号行 —— 点一下看全文，再点收起。
 * 折叠态高度固定 17px 左右，展开不会顶掉下面的内容位置（它自己撑开，正文区 flex 收）。
 */
export const CollapsibleText: React.FC<CollapsibleTextProps> = ({
  text,
  storageKey,
  defaultCollapsed = true,
  testId = 'panel-collapsible-text',
}) => {
  const [collapsed, , toggle] = usePersistedCollapsed(storageKey, defaultCollapsed);
  return (
    <button
      type="button"
      data-testid={testId}
      data-collapsed={collapsed ? 'true' : 'false'}
      aria-expanded={!collapsed}
      onClick={toggle}
      title={collapsed ? text : '收起这行说明'}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 4,
        width: '100%',
        minWidth: 0,
        padding: 0,
        border: 'none',
        background: 'transparent',
        color: 'var(--ds-text-tertiary)',
        fontSize: 11.5,
        lineHeight: '17px',
        cursor: 'pointer',
        textAlign: 'left',
      }}
    >
      {chevron(collapsed)}
      <span
        data-testid={testId + '-content'}
        style={
          collapsed
            ? { overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'ellipsis', minWidth: 0 }
            : { whiteSpace: 'normal', minWidth: 0 }
        }
      >
        {text}
      </span>
    </button>
  );
};

export interface CollapsibleBlockProps {
  /** 折叠时露出的那一行摘要（要能一眼看出这块是什么 + 关键数字） */
  summary: React.ReactNode;
  storageKey: string;
  defaultCollapsed?: boolean;
  children: React.ReactNode;
  /** 摘要右侧常驻的按钮（例如主要动作），不传则不渲染 */
  action?: React.ReactNode;
  testId?: string;
}

/**
 * 可折叠的一块：折叠时只留一行摘要，展开时渲染 children。
 * 摘要行自己就是开关（点文字 = 展开/收起），不用再找一个三角箭头。
 */
export const CollapsibleBlock: React.FC<CollapsibleBlockProps> = ({
  summary,
  storageKey,
  defaultCollapsed = true,
  children,
  action,
  testId = 'panel-collapsible-block',
}) => {
  const [collapsed, , toggle] = usePersistedCollapsed(storageKey, defaultCollapsed);
  return (
    <div data-testid={testId} data-collapsed={collapsed ? 'true' : 'false'}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
        <button
          type="button"
          data-testid={testId + '-summary'}
          aria-expanded={!collapsed}
          onClick={toggle}
          title={collapsed ? '展开看细节' : '收起'}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 4,
            minWidth: 0,
            padding: 0,
            border: 'none',
            background: 'transparent',
            color: 'var(--ds-text-secondary)',
            fontSize: 11.5,
            lineHeight: '20px',
            cursor: 'pointer',
          }}
        >
          {chevron(collapsed)}
          <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {summary}
          </span>
        </button>
        <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', flexShrink: 0 }}>
          {action}
        </span>
      </div>
      {!collapsed && <div style={{ marginTop: 8 }}>{children}</div>}
    </div>
  );
};

export interface OverflowChipsItem {
  key: string;
  node: React.ReactNode;
}

export interface OverflowChipsProps {
  items: readonly OverflowChipsItem[];
  /** 最多显示几行（默认 2） */
  maxRows?: number;
  /** 收起来的那部分在弹层里的标题 */
  moreLabel?: string;
  ariaLabel: string;
  testId?: string;
}

/**
 * 自动换行的芯片行：最多 maxRows 行，超出的收进「更多」。
 *
 * 量行数放在 useLayoutEffect（浏览器绘制前），量完立刻 setState，React 会在同一帧
 * 重渲染 —— 用户看到的第一帧就是收好的样子，没有「先横着溢出去再收回来」。
 * 量不出高度（jsdom / display:none）时一律显示全部，绝不吞掉按钮。
 */
export const OverflowChips: React.FC<OverflowChipsProps> = ({
  items,
  maxRows = 2,
  moreLabel = '更多',
  ariaLabel,
  testId = 'panel-overflow-chips',
}) => {
  const boxRef = React.useRef<HTMLDivElement | null>(null);
  const [visibleCount, setVisibleCount] = React.useState<number>(items.length);
  const [needMore, setNeedMore] = React.useState<boolean>(false);

  const measure = React.useCallback(() => {
    const box = boxRef.current;
    if (!box) return;
    const chips = Array.from(box.querySelectorAll<HTMLElement>('[data-chip]'));
    const more = box.querySelector<HTMLElement>('[data-more]');
    if (chips.length === 0) return;
    // 先把上一次的隐藏全部还原，再重新量（宽度变化时要能「变回更多」）
    chips.forEach((c) => {
      c.style.display = '';
    });
    if (more) more.style.visibility = 'hidden';
    if (box.getBoundingClientRect().height === 0) {
      setVisibleCount(chips.length);
      setNeedMore(false);
      return;
    }
    const tops = Array.from(new Set(chips.map((c) => c.offsetTop))).sort((a, b) => a - b);
    if (tops.length <= maxRows) {
      setVisibleCount(chips.length);
      setNeedMore(false);
      return;
    }
    const limitTop = tops[maxRows - 1];
    for (let n = chips.length - 1; n >= 0; n -= 1) {
      chips.slice(n).forEach((c) => {
        c.style.display = 'none';
      });
      if (more) {
        more.style.visibility = 'visible';
        if (more.offsetTop <= limitTop) {
          setVisibleCount(n);
          setNeedMore(true);
          return;
        }
        more.style.visibility = 'hidden';
      } else {
        setVisibleCount(n);
        setNeedMore(true);
        return;
      }
    }
    setVisibleCount(0);
    setNeedMore(true);
  }, [maxRows]);

  React.useLayoutEffect(() => {
    measure();
  }, [measure, items.length]);

  React.useEffect(() => {
    const box = boxRef.current;
    if (!box || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => measure());
    ro.observe(box);
    return () => ro.disconnect();
  }, [measure]);

  const visible = items.slice(0, Math.max(0, Math.min(visibleCount, items.length)));
  const hidden = items.slice(visible.length);
  const moreNode = (
    <Popover
      trigger="click"
      placement="bottomRight"
      content={
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, maxWidth: 260 }}>
          {hidden.map((it) => (
            <span key={it.key}>{it.node}</span>
          ))}
        </div>
      }
    >
      <button
        type="button"
        data-testid={testId + '-more'}
        style={{
          fontSize: 11.5,
          borderRadius: 999,
          padding: '0 8px',
          height: 24,
          border: '1px dashed var(--ds-border)',
          background: 'transparent',
          color: 'var(--ds-text-secondary)',
          cursor: 'pointer',
          flexShrink: 0,
        }}
      >
        {moreLabel}
      </button>
    </Popover>
  );

  return (
    <div
      ref={boxRef}
      role="toolbar"
      aria-label={ariaLabel}
      data-testid={testId}
      data-total={items.length}
      data-visible={visible.length}
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        gap: 4,
        flexShrink: 0,
        // 不横向滚动：超出的收进「更多」，不是让用户左右扒
        overflow: 'hidden',
        paddingBottom: 2,
      }}
    >
      {visible.map((it) => (
        <span key={it.key} data-chip={it.key} style={{ display: 'inline-flex', flexShrink: 0 }}>
          {it.node}
        </span>
      ))}
      <span
        data-more="1"
        style={{
          display: 'inline-flex',
          flexShrink: 0,
          visibility: needMore ? 'visible' : 'hidden',
        }}
      >
        {moreNode}
      </span>
    </div>
  );
};

export default OverflowChips;
