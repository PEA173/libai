/**
 * AssistantHeaderTools —— AI 面板头部工具集的**唯一真源**。
 *
 * 全修批3A 清理：目录原有 12 件，活面板实际只用 2 件（全局 newChat、
 * 孵化 sessions+newChat）；其余 10 件（council/plan/artifacts/memory/
 * search/export/copyAll/stats/refresh/clear）要么只出现在写死关闭的
 * ChapterAiPanel 里，要么已迁入各面板「⋯ 更多」菜单手写入口，目录里
 * 留着就是假目录 —— 已删。新增工具先有活面板真用，再进目录。
 *
 * 文案纪律：tooltip 一律人话，写「点了会发生什么」而不是「它叫什么」；
 * 会丢东西的动作在组件层做二次确认，面板不可能忘。
 */
import React from 'react';
import { App, Modal, Tooltip } from 'antd';
import type { ModalFuncProps } from 'antd';
import { destructiveModalProps } from '@/design-system/confirmDestructive';
import { useAiPanelWidth } from './AssistantShell';

/** 头部工具 id：新增工具只能加在这里，位置由 ORDER 决定 */
export type AssistantHeaderToolId =
  | 'sessions'
  | 'newChat';

/** 会丢东西的动作：点之前必须二次确认，并说清丢了什么 */
export interface AssistantToolDestructiveSpec {
  title: string;
  identity: string;
  consequence: string;
  warning: string;
  okText: string;
}

export interface AssistantHeaderToolSpec {
  id: AssistantHeaderToolId;
  tooltip: string;
  tooltipActive?: string;
  label?: string;
  destructive?: AssistantToolDestructiveSpec;
  icon: React.ReactNode;
}

const svg = (children: React.ReactNode) => (
  <svg
    width="15"
    height="15"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    {children}
  </svg>
);

/** 渲染顺序的唯一真源：同一功能在各面板里位置一致 */
export const ASSISTANT_HEADER_TOOL_ORDER: readonly AssistantHeaderToolId[] = [
  'sessions',
  'newChat',
];

export const ASSISTANT_HEADER_TOOLS: Record<AssistantHeaderToolId, AssistantHeaderToolSpec> = {
  sessions: {
    id: 'sessions',
    // 原来三种说法（切换以前的对话 / 查看历史对话 / 对话记录）各写各的，T-213 统一一句。
    tooltip: '查看过去的对话',
    icon: svg(
      <>
        <path d="M3 12a9 9 0 1 0 3-6.7" />
        <polyline points="3 4 3 10 9 10" />
        <polyline points="12 8 12 12 15 14" />
      </>,
    ),
  },
  newChat: {
    id: 'newChat',
    // 高频 + 后果不清 ⇒ 给文字标签（T-213 手段 1）。图标本身（+）在 15px 下和「清空」
    // 挨得太近，用户只能靠悬停区分两颗都在清对话的按钮。
    label: '新对话',
    tooltip: '开一条新对话（当前这条会先存进「过去的对话」）',
    destructive: {
      title: '开始一条新对话？',
      identity: '当前这条对话会结束，另起一条空的',
      consequence: '当前对话会先收进「查看过去的对话」，之后还能翻回来',
      warning: '输入框里还没发出去的草稿会一起清掉，不能撤回。',
      okText: '开始新对话',
    },
    icon: svg(
      <>
        <line x1="12" y1="5" x2="12" y2="19" />
        <line x1="5" y1="12" x2="19" y2="12" />
      </>,
    ),
  },
};

/** 目录里的一条工具（测试与文档共用） */
export function assistantHeaderToolList(): AssistantHeaderToolSpec[] {
  return ASSISTANT_HEADER_TOOL_ORDER.map((id) => ASSISTANT_HEADER_TOOLS[id]);
}

/** 会丢东西的工具清单（测试与 e2e 共用：这几种点下去必须先弹确认） */
export function destructiveHeaderTools(): AssistantHeaderToolSpec[] {
  return assistantHeaderToolList().filter((spec) => !!spec.destructive);
}

/** 工具语义 → antd 确认框参数（纯函数，便于在 jsdom 里断言「确认框到底说了什么」） */
export function headerToolConfirmProps(
  spec: AssistantHeaderToolSpec,
  onConfirm: () => void,
): ModalFuncProps | null {
  if (!spec.destructive) return null;
  return destructiveModalProps({
    title: spec.destructive.title,
    identity: [spec.destructive.identity],
    consequence: [spec.destructive.consequence],
    warning: spec.destructive.warning,
    okText: spec.destructive.okText,
    onConfirm,
  });
}

export interface AssistantHeaderToolState {
  /** 已经开启 / 面板已展开 */
  active?: boolean;
  disabled?: boolean;
  /** 换成别的元素（例如带条数的角标）时用；正常情况下不用 */
  label?: string;
}

export interface AssistantHeaderToolsProps {
  /** 本面板提供哪几个工具（顺序由目录决定，面板无权改） */
  tools: readonly AssistantHeaderToolId[];
  handlers?: Partial<Record<AssistantHeaderToolId, () => void>>;
  state?: Partial<Record<AssistantHeaderToolId, AssistantHeaderToolState>>;
  /**
   * 需要弹层包住按钮的工具（例如「查看过去的对话」是个 Popover）：
   * 只接收渲染好的按钮，图标与提示仍来自目录 —— 面板不能在这里换图标。
   */
  wrap?: Partial<Record<AssistantHeaderToolId, (button: React.ReactElement) => React.ReactNode>>;
  testId?: string;
}

const buttonStyle = (
  active: boolean,
  disabled: boolean,
  hasLabel: boolean,
  compact: boolean,
): React.CSSProperties => ({
  width: hasLabel ? 'auto' : compact ? 26 : 30,
  height: compact ? 26 : 30,
  padding: hasLabel ? (compact ? '0 6px' : '0 8px') : 0,
  gap: hasLabel ? (compact ? 3 : 4) : 0,
  border: 'none',
  background: active ? 'var(--ds-accent-soft)' : 'transparent',
  color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
  borderRadius: 'var(--ds-radius-control)',
  cursor: disabled ? 'not-allowed' : 'pointer',
  opacity: disabled ? 0.45 : 1,
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  flexShrink: 0,
  fontSize: 12,
  whiteSpace: 'nowrap',
});

export const AssistantHeaderTools: React.FC<AssistantHeaderToolsProps> = ({
  tools,
  handlers,
  state,
  wrap,
  testId = 'assistant-header-tools',
}) => {
  const { modal } = App.useApp();
  const panelWidth = useAiPanelWidth();
  const compact = panelWidth < 400;
  // 窄屏双行模式下（panelWidth < 580），外层 assistant-shell-header-tools-row 已是 flex 容器；
  // 使用 display: contents 让 extraHeaderTools 与本工具组的按钮在同一 flex 行内连续流式排布，
  // 避免后半段整块被踢到第三行留下难看的空白断层。
  const flattenIntoParentRow = panelWidth < 580;
  const enabled = new Set(tools);
  const specs = ASSISTANT_HEADER_TOOL_ORDER.filter((id) => enabled.has(id)).map(
    (id) => ASSISTANT_HEADER_TOOLS[id],
  );
  if (specs.length === 0) return null;

  /** 会丢东西的动作先过确认框：面板只提供 handler，忘不了这一步 */
  const runTool = (spec: AssistantHeaderToolSpec, handler?: () => void) => {
    if (!handler) return;
    const props = headerToolConfirmProps(spec, handler);
    if (!props) {
      handler();
      return;
    }
    // 优先走 <App> 上下文（吃主题与暗色）；测试/无 App 包裹的子树退回静态 confirm
    const confirm = modal?.confirm ?? Modal.confirm;
    confirm(props);
  };

  return (
    <div
      data-testid={testId}
      role="toolbar"
      aria-label="对话工具"
      style={
        flattenIntoParentRow
          ? { display: 'contents' }
          : {
              display: 'flex',
              alignItems: 'center',
              flexWrap: 'wrap',
              gap: 2,
              flexShrink: 1,
              minWidth: 0,
              overflow: 'visible',
            }
      }
    >
      {specs.map((spec) => {
        const st = state?.[spec.id] ?? {};
        const active = !!st.active;
        const disabled = !!st.disabled;
        const tip = active && spec.tooltipActive ? spec.tooltipActive : spec.tooltip;
        const button = (
          <button
            key={spec.id}
            type="button"
            data-tool={spec.id}
            data-tooltip={tip}
            data-destructive={spec.destructive ? 'true' : undefined}
            aria-label={st.label ?? tip}
            aria-pressed={st.active == null ? undefined : active}
            disabled={disabled}
            onClick={() => runTool(spec, handlers?.[spec.id])}
            style={buttonStyle(active, disabled, !!spec.label, compact)}
          >
            {spec.icon}
            {spec.label ? <span aria-hidden="true">{spec.label}</span> : null}
          </button>
        );
        const wrapped = wrap?.[spec.id] ? wrap[spec.id]!(button) : button;
        return (
          <Tooltip key={spec.id} title={tip} mouseEnterDelay={0.2}>
            <span
              style={{
                display: 'inline-flex',
                marginLeft: flattenIntoParentRow && spec.id === 'newChat' ? 'auto' : undefined,
              }}
            >
              {wrapped}
            </span>
          </Tooltip>
        );
      })}
    </div>
  );
};

export default AssistantHeaderTools;
