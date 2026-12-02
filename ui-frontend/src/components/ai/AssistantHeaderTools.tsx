/**
 * AssistantHeaderTools —— AI 面板头部工具集的**唯一真源**。
 *
 * 背景：三处 AI 面板（全局 / 孵化 / 创作）原本各自手写一排图标按钮，同一功能在不同
 * 面板里图标不同、位置不同、有的面板干脆没有（创作面板就没有搜索/导出），于是出现了
 * 「一排 8 个图标，看不懂是干什么的」。
 *
 * 现在只有这一份目录：图标、顺序、tooltip 文案都写在这里，面板只报「我要哪几个工具」
 * 和「点了做什么」。面板里不再允许出现图标数组。
 *
 * 文案纪律（用户明确要求）：tooltip 一律人话 —— 不许出现「记忆胶囊」「规划模式」
 * 「画布」这类没解释的术语，也不许出现任务号/开关名/英文缩写。看不懂的图标不放进来。
 * 提示写「点了会发生什么」而不是「它叫什么」（T-213）：
 *   反例：记忆 / 规划 / 扩展能力　　正例：查看过去的对话 / 先让它做计划再动手
 *
 * 两种升级手段（T-213，替代「一眼看不出用途就直接删」的一刀切）：
 *   1. label —— 高频且后果不清的动作给一块文字，不悬停也看得懂；
 *   2. destructive —— 会丢东西的动作在组件层做二次确认，面板不可能忘。
 *
 * 三处面板（全局 / 封面停靠 / 孵化）从 T-329 起全部接线完毕（3/3）：
 * 全局面板原本自己手写「任务规划 / 成果画布 / 新对话 / 清空对话」四颗图标，
 * 其中后两颗点下去是同一个动作（归档当前对话再另起一条）却画成铅笔和垃圾桶，
 * 于是同时出现「图标与功能不符」和「同一件事两个名字」。现在它也只报 id。
 */
import React from 'react';
import { App, Modal, Tooltip } from 'antd';
import type { ModalFuncProps } from 'antd';
import { destructiveModalProps } from '@/design-system/confirmDestructive';
import {
  AI_MEMORY_ENTRY_HINT,
  MEMORY_CAPSULE_CLOSE,
  HEADER_TOOL_COPY_ALL,
  HEADER_TOOL_STATS,
  HEADER_TOOL_REFRESH,
} from '@/design-system/copy/plainCopy';
import { MemoryCapsuleIcon } from './MemoryCapsule';
import { useAiPanelWidth } from './AssistantShell';

/** 头部工具 id：新增工具只能加在这里，位置由 ORDER 决定 */
export type AssistantHeaderToolId =
  | 'council'
  | 'plan'
  | 'artifacts'
  | 'memory'
  | 'search'
  | 'export'
  /** T-458：整段会话复制（用户读作「剪贴板」的那颗） */
  | 'copyAll'
  /** T-458：本会话用量（轮次 / tokens / 首字延迟） */
  | 'stats'
  /** T-458：重新读取当前会话（不清空对话） */
  | 'refresh'
  | 'newChat'
  | 'sessions'
  | 'clear';

/** 会丢东西的动作：点之前必须二次确认，并说清丢了什么（T-213 危险动作统一走这里） */
export interface AssistantToolDestructiveSpec {
  /** 确认框标题：一个问句，说清要做什么 */
  title: string;
  /** 核对身份：确认操作的是这一条 */
  identity: string;
  /** 代价：会清掉什么 */
  consequence: string;
  /** 红字：能不能撤回 */
  warning: string;
  okText: string;
}

export interface AssistantHeaderToolSpec {
  id: AssistantHeaderToolId;
  /** 悬停提示（人话，说不清用途的图标不许进目录） */
  tooltip: string;
  /** 已经开启时的提示：说「再点一下会发生什么」，不是把名字重复一遍 */
  tooltipActive?: string;
  /** 图标旁常驻的文字标签：高频且后果不清的动作必须有（T-213） */
  label?: string;
  /** 会丢东西的动作：二次确认的文案（不给就等于一次点击生效，不允许） */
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

/**
 * 渲染顺序的唯一真源：同一功能在三处面板里位置一致。
 * （面板只能决定「要哪些」，不能决定「放哪」——否则又会长出三套顺序。）
 */
export const ASSISTANT_HEADER_TOOL_ORDER: readonly AssistantHeaderToolId[] = [
  'council',
  'plan',
  'artifacts',
  'memory',
  'search',
  'export',
  'copyAll',
  'stats',
  'refresh',
  'newChat',
  'sessions',
  'clear',
];

export const ASSISTANT_HEADER_TOOLS: Record<AssistantHeaderToolId, AssistantHeaderToolSpec> = {
  council: {
    id: 'council',
    tooltip: '打开创作评审团：让人物开会替你推演剧情',
    icon: svg(
      <>
        <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
        <circle cx="9" cy="7" r="4" />
        <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
        <path d="M16 3.13a4 4 0 0 1 0 7.75" />
      </>,
    ),
  },
  plan: {
    id: 'plan',
    // 原来写「让它先写出步骤，再一步步动手」——长句读着像说明书；T-213 按用户口径压成一句。
    tooltip: '先让它做计划再动手',
    tooltipActive: '不再先列计划，直接动手',
    // T-458：原来这颗画的是「带勾的剪贴板」，用户在一排图标里把它读成「剪贴板/复制」（截图原话），
    // 于是点下去以为没反应。改成「带序号的条目」——一眼是计划，不是复制。
    icon: svg(
      <>
        <line x1="8" y1="6" x2="20" y2="6" />
        <line x1="8" y1="12" x2="20" y2="12" />
        <line x1="8" y1="18" x2="20" y2="18" />
        <circle cx="4" cy="6" r="1" />
        <circle cx="4" cy="12" r="1" />
        <circle cx="4" cy="18" r="1" />
      </>,
    ),
  },
  copyAll: {
    id: 'copyAll',
    // 用户看这一颗就是「剪贴板」（截图里那句「📋 剪贴板」）：那它就该是真的剪贴板动作。
    tooltip: HEADER_TOOL_COPY_ALL,
    icon: svg(
      <>
        <path d="M9 3h6a1 1 0 0 1 1 1v2H8V4a1 1 0 0 1 1-1z" />
        <path d="M8 5H6a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2v-3" />
        <rect x="13" y="9" width="8" height="10" rx="1.5" />
      </>,
    ),
  },
  stats: {
    id: 'stats',
    // 用户读作「📊 统计」：那就给真实的用量数字（没有数据就不显示数字）。
    tooltip: HEADER_TOOL_STATS,
    tooltipActive: '收起用量',
    icon: svg(
      <>
        <polyline points="3 17 7 11 11 14 15 7 21 10" />
        <line x1="3" y1="21" x2="21" y2="21" />
      </>,
    ),
  },
  refresh: {
    id: 'refresh',
    // 用户读作「↻ 刷新」：重新读一遍这段对话（不清空）。
    tooltip: HEADER_TOOL_REFRESH,
    icon: svg(
      <>
        <polyline points="23 4 23 10 17 10" />
        <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
      </>,
    ),
  },
  artifacts: {
    id: 'artifacts',
    // T-213：原来用的是「图片」那颗图标（方框 + 小圆 + 山峰折线），15px 下被用户读成
    // 电池 / 相机。换成长条图（两根柱 + 基线）—— 它摊开的本来就是图表 / 大纲这类成果。
    tooltip: '看它生成的图表、大纲等成果',
    tooltipActive: '收起成果面板',
    icon: svg(
      <>
        <line x1="4" y1="20" x2="20" y2="20" />
        <rect x="6" y="11" width="4" height="9" rx="1" />
        <rect x="14" y="5" width="4" height="15" rx="1" />
      </>,
    ),
  },
  memory: {
    id: 'memory',
    // T-348：原来这本「翻开的书」在本软件里已经表示作品/文档，15px 下一眼看不出是记忆。
    // 图标换成「书签 + 星」，并且图标本体只有一份（MemoryCapsuleIcon）——
    // 头部目录和触发器不会各画一个。
    // T-213（提示要写「点了会发生什么」）修正了 T-348 里「提示就是面板名」那半句：
    // 「记忆胶囊」是名词，悬停时说不清点开能看到什么，改用共享件那句人话；
    // 「点开后标题一致」由面板标题本身保证（弹层标题仍是 MEMORY_CAPSULE），不再由悬停文案兼任。
    tooltip: AI_MEMORY_ENTRY_HINT,
    tooltipActive: MEMORY_CAPSULE_CLOSE,
    // 图标来自 MemoryCapsuleIcon（同一套 24 网格 / 描边 2 / currentColor）
    icon: <MemoryCapsuleIcon />,
  },
  search: {
    id: 'search',
    // 原来写「在这段对话里搜索关键字」——「这段对话」和浏览器搜索栏撞语义。
    tooltip: '搜索这段对话里的字',
    tooltipActive: '收起搜索框',
    icon: svg(
      <>
        <circle cx="11" cy="11" r="8" />
        <line x1="21" y1="21" x2="16.65" y2="16.65" />
      </>,
    ),
  },
  export: {
    id: 'export',
    tooltip: '把这段对话存成文件',
    icon: svg(
      <>
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
        <polyline points="7 10 12 15 17 10" />
        <line x1="12" y1="15" x2="12" y2="3" />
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
  clear: {
    id: 'clear',
    // 原来用的是「清空」那颗图标，15px 下像个电池 —— 用户截图里认不出来。换成垃圾桶。
    tooltip: '清空当前这条对话的消息（其它对话留着）',
    destructive: {
      title: '清空这条对话的消息？',
      identity: '这条对话里的消息会全部消失',
      consequence: '其它对话不受影响，仍可在「查看过去的对话」里找到',
      warning: '消息清空后不能撤回。',
      okText: '清空消息',
    },
    icon: svg(
      <>
        <polyline points="3 6 5 6 21 6" />
        <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" />
        <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
        <line x1="10" y1="11" x2="10" y2="17" />
        <line x1="14" y1="11" x2="14" y2="17" />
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
            data-ai-capability={spec.id === 'memory' ? 'memory' : undefined}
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
