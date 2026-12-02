/**
 * IncubationProgress - 孵化进度导航（spec 四 / T-220）
 *
 * 8 步流程条 + 「第 N / 8 步」。
 * - 每步具备 未开始/进行中/已录入内容/你已确认完成 四态（后两者是"勾"的两种，必须能分开）；
 * - 当前阶段高亮（紫色边框 + 图标填充）；
 * - 点击任意阶段可跳转（不锁死前面内容，也不强制顺序）。
 *
 * T-220 用户原话：「打开孵化 AI 页面时，步骤条被遮挡，我想的是给步骤条增加左右滑动」
 * ⇒ 单行横向滚动（不换行、不压缩）+ 当前步首帧滚到可见 + 两端渐隐与细箭头提示可滑
 *   + 键盘 ←/→ 移动 + 触屏可滑。行高锁死 30px，避免再把下面的内容挤掉。
 *   以前只有 overflowX:auto 却没有"能滑"的任何提示，用户以为后面的步骤不存在。
 *
 * 唯一真源：项数 / 顺序 / 状态 / 勾的种类全部来自 utils/stageFlow.ts，
 * 右侧蓝图胶囊读的是同一份（assertStageFlowParity 锁住）。
 */
import React, { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { Tooltip } from 'antd';
import { CheckOutlined, LeftOutlined, RightOutlined } from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import { projectStageFlow } from '@/utils/stageFlow';
import type { StageCheckStatus } from '@/utils/stageFlow';
import {
  STAGE_CHECK_RULE,
  STAGE_CHECK_CONFIRMED_LABEL,
  STAGE_CHECK_CONTENT_LABEL,
} from '@/design-system/copy/plainCopy';

interface IncubationProgressProps {
  project: IncubationProject;
  isDark: boolean;
  currentStage: IncubationStageKey;
  onSelect: (stage: IncubationStageKey) => void;
}

/** 步骤条行高（锁死：T-220 要求"组件高度不得增加，避免再遮挡内容"） */
export const STAGE_BAR_HEIGHT = 30;
/** 让目标步骤离边缘留一点空气，别贴着渐隐遮罩 */
const EDGE_MARGIN = 8;
/** 点一次细箭头滑多少 */
const ARROW_STEP = 160;

/** 两种勾用两种颜色：「你确认完成」= 成功绿；「已录入内容」= 信息蓝（自动推断，不是用户的确认）。
 *  一律取设计令牌，不写字面量色值（暗色主题自动跟随）。 */
const CHECK_COLOR: Record<StageCheckStatus, string> = {
  confirmed: 'var(--ds-status-success-fg)',
  content_only: 'var(--ds-status-info-fg)',
  in_progress: 'var(--ds-status-warning-fg)',
  not_started: 'var(--ds-text-disabled)',
};

/**
 * 让 [itemLeft, itemRight] 整块落进 [scrollLeft, scrollLeft + containerWidth] 所需的 scrollLeft。
 * 抽成纯函数是为了能被单测直接断言这份"首帧定位"的算术（jsdom 没有真布局）。
 */
export function computeStageScrollLeft(p: {
  itemLeft: number;
  itemRight: number;
  scrollLeft: number;
  containerWidth: number;
  margin?: number;
}): number {
  const margin = p.margin ?? EDGE_MARGIN;
  const left = p.itemLeft - margin;
  const right = p.itemRight + margin;
  let target = p.scrollLeft;
  if (left < p.scrollLeft) target = left;
  else if (right > p.scrollLeft + p.containerWidth) target = right - p.containerWidth;
  return Math.max(0, Math.round(target));
}

export const IncubationProgress: React.FC<IncubationProgressProps> = ({
  project,
  currentStage,
  onSelect,
}) => {
  // 唯一真源：项数 / 顺序 / 状态 / 勾的种类全部来自 projectStageFlow
  const flow = projectStageFlow(project);
  const currentIdx = flow.findIndex((s) => s.key === currentStage);
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const stepRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  /** 我们自己维护的横向偏移：jsdom 没有布局，读 DOM 永远 0，读写分离才测得出"有没有滚" */
  const scrollRef = useRef(0);
  const [edges, setEdges] = useState({ left: false, right: false });

  const measureEdges = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) return;
    const max = el.scrollWidth - el.clientWidth;
    const at = scrollRef.current;
    setEdges({ left: at > 1, right: max - at > 1 });
  }, []);

  /** 把某一步滑进可视区（同时刷新左右两端提示） */
  const scrollStepIntoView = useCallback((key: string) => {
    const scroller = scrollerRef.current;
    const item = stepRefs.current[key];
    if (!scroller || !item) return;
    const cRect = scroller.getBoundingClientRect();
    const iRect = item.getBoundingClientRect();
    const base = scrollRef.current;
    const itemLeft = iRect.left - cRect.left + base;
    const itemRight = (typeof iRect.right === 'number' ? iRect.right : iRect.left + iRect.width) - cRect.left + base;
    const target = computeStageScrollLeft({
      itemLeft,
      itemRight,
      scrollLeft: base,
      containerWidth: cRect.width,
    });
    if (target !== base) {
      scrollRef.current = target;
      scroller.scrollLeft = target;
    }
    // 落一份可断言的读数：首帧就写好，测试据此验"当前步在可视区内"
    scroller.dataset.scrollLeft = String(target);
    scroller.dataset.scrollWidth = String(scroller.scrollWidth);
    scroller.dataset.clientWidth = String(cRect.width);
    measureEdges();
  }, [measureEdges]);

  // 首帧定位：useLayoutEffect 在浏览器绘制之前跑完 ⇒ 不会出现"先显示在第 1 步，再滑过去"
  useLayoutEffect(() => {
    if (currentIdx >= 0) scrollStepIntoView(flow[currentIdx].key);
    else measureEdges();
    // flow 每次都新数组，按当前步 key 触发即可
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentStage, currentIdx, scrollStepIntoView]);

  const onScroll = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) return;
    scrollRef.current = el.scrollLeft || Number(el.dataset.scrollLeft || 0);
    measureEdges();
  }, [measureEdges]);

  /** 键盘 ←/→：移动焦点到上一步/下一步，并把它滑进可视区（Home/End 直达两端） */
  const onKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      const keyOf = (el: Element | null) => (el as HTMLElement | null)?.dataset?.stageKey || '';
      const focused = keyOf(document.activeElement);
      const from = focused ? flow.findIndex((s) => s.key === focused) : currentIdx;
      let to = -1;
      if (e.key === 'ArrowRight') to = Math.min(flow.length - 1, (from < 0 ? currentIdx : from) + 1);
      else if (e.key === 'ArrowLeft') to = Math.max(0, (from < 0 ? currentIdx : from) - 1);
      else if (e.key === 'Home') to = 0;
      else if (e.key === 'End') to = flow.length - 1;
      else return;
      e.preventDefault();
      const target = flow[to];
      if (!target) return;
      stepRefs.current[target.key]?.focus();
      scrollStepIntoView(target.key);
    },
    [flow, currentIdx, scrollStepIntoView]
  );

  const nudge = useCallback((dir: -1 | 1) => {
    const el = scrollerRef.current;
    if (!el) return;
    const target = Math.max(0, scrollRef.current + dir * ARROW_STEP);
    scrollRef.current = target;
    el.scrollLeft = target;
    el.dataset.scrollLeft = String(target);
    setEdges({ left: target > 1, right: el.scrollWidth - el.clientWidth - target > 1 });
  }, []);

  /** 两端细箭头（"还能滑"的显式提示；能用才渲染，滑到头就消失） */
  const nudgeArrow = (side: 'left' | 'right') => (
    <button
      type="button"
      data-scroll-arrow={side}
      aria-label={side === 'left' ? '向左查看更多步骤' : '向右查看更多步骤'}
      onClick={() => nudge(side === 'left' ? -1 : 1)}
      style={{
        flexShrink: 0,
        width: 18,
        height: STAGE_BAR_HEIGHT - 8,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 0,
        border: 'none',
        background: 'transparent',
        color: 'var(--ds-text-secondary)',
        cursor: 'pointer',
        fontSize: 10,
      }}
    >
      {side === 'left' ? <LeftOutlined /> : <RightOutlined />}
    </button>
  );

  const fade = (side: 'left' | 'right') => (
    <div
      aria-hidden
      data-scroll-fade={side}
      style={{
        position: 'absolute',
        top: 0,
        bottom: 0,
        [side]: 0,
        width: 22,
        pointerEvents: 'none',
        background:
          side === 'left'
            ? 'linear-gradient(to right, var(--ds-bg-canvas-secondary) 10%, transparent)'
            : 'linear-gradient(to left, var(--ds-bg-canvas-secondary) 10%, transparent)',
      }}
    />
  );

  return (
    <div
      data-testid="stage-flow"
      style={{
        display: 'flex',
        flexDirection: 'column',
        background: 'var(--ds-bg-canvas-secondary)',
        borderBottom: '1px solid var(--ds-border-subtle)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', height: STAGE_BAR_HEIGHT, minHeight: STAGE_BAR_HEIGHT }}>
        {/* 流程位置指示：钉在左侧不随步骤滚走（否则当前步一滑走就看不到"第几步"） */}
        <span
          data-testid="stage-position"
          style={{
            flexShrink: 0,
            padding: '0 10px 0 12px',
            marginRight: 4,
            borderRight: '1px solid var(--ds-border-subtle)',
            fontSize: 11.5,
            fontWeight: 600,
            color: 'var(--ds-interactive-text)',
            whiteSpace: 'nowrap',
          }}
        >
          第 {Math.max(1, currentIdx + 1)} / {flow.length} 步
        </span>

        {edges.left && nudgeArrow('left')}

        <div style={{ position: 'relative', flex: 1, minWidth: 0, height: STAGE_BAR_HEIGHT }}>
          {edges.left && fade('left')}
          <div
            ref={scrollerRef}
            data-testid="stage-flow-scroller"
            className="ds-mobile-scroll-x"
            role="toolbar"
            aria-label="孵化步骤条（可横向滑动）"
            tabIndex={-1}
            onScroll={onScroll}
            onKeyDown={onKeyDown}
            style={{
              display: 'flex',
              flexWrap: 'nowrap',
              alignItems: 'center',
              gap: 6,
              height: STAGE_BAR_HEIGHT,
              overflowX: 'auto',
              overflowY: 'hidden',
              whiteSpace: 'nowrap',
              scrollbarWidth: 'none',
              WebkitOverflowScrolling: 'touch',
              overscrollBehaviorX: 'contain',
            }}
          >
            {flow.map((stage, idx) => {
              const state = stage.state;
              const isCurrent = stage.isCurrent || stage.key === currentStage;
              const check = stage.checkStatus;
              const hint =
                check === 'confirmed'
                  ? `${STAGE_CHECK_CONFIRMED_LABEL}`
                  : check === 'content_only'
                    ? `${STAGE_CHECK_CONTENT_LABEL}`
                    : state === 'in_progress'
                      ? '进行中'
                      : '未开始';
              return (
                <React.Fragment key={stage.key}>
                  {idx > 0 && (
                    <div
                      style={{
                        flex: '0 0 14px',
                        height: 1,
                        background:
                          isCurrent || state === 'completed'
                            ? 'var(--ds-status-success-fg)'
                            : 'var(--ds-border-strong)',
                      }}
                    />
                  )}
                  <Tooltip title={`${stage.label} · ${hint}`}>
                    <button
                      ref={(el) => {
                        stepRefs.current[stage.key] = el;
                      }}
                      type="button"
                      onClick={() => onSelect(stage.key)}
                      aria-label={`阶段 ${stage.label}`}
                      aria-description={hint}
                      data-flow="stage"
                      data-stage-key={stage.key}
                      data-stage-state={state}
                      data-stage-check={check}
                      style={{
                        flex: '0 0 auto',
                        display: 'flex',
                        alignItems: 'center',
                        gap: 6,
                        padding: '3px 9px',
                        borderRadius: 8,
                        border: isCurrent
                          ? '1.5px solid var(--ds-interactive-bg)'
                          : '1px solid var(--ds-border-default)',
                        background: isCurrent ? 'var(--ds-interactive-bg-soft)' : 'var(--ds-bg-surface)',
                        cursor: 'pointer',
                        color: 'var(--ds-text-primary)',
                        fontSize: 12.5,
                        whiteSpace: 'nowrap',
                        boxShadow: isCurrent ? 'var(--ds-shadow-card)' : 'none',
                      }}
                    >
                      <span
                        data-check-icon={check === 'confirmed' ? 'confirmed' : check === 'content_only' ? 'content_only' : 'stage'}
                        style={{
                          display: 'inline-flex',
                          width: 16,
                          height: 16,
                          alignItems: 'center',
                          justifyContent: 'center',
                          borderRadius: 8,
                          color: CHECK_COLOR[check],
                          // 两种勾的形状也不同：确认完成 = 实心绿底白勾；已录入内容 = 蓝环空心
                          background: check === 'confirmed' ? 'var(--ds-status-success-fg)' : 'transparent',
                          border: check === 'content_only' ? '1.5px solid var(--ds-status-info-fg)' : 'none',
                        }}
                      >
                        {check === 'confirmed' ? (
                          <CheckOutlined style={{ fontSize: 10, color: 'var(--ds-text-on-brand)' }} />
                        ) : check === 'content_only' ? (
                          <span style={{ width: 5, height: 5, borderRadius: 3, background: 'var(--ds-status-info-fg)' }} />
                        ) : (
                          stage.icon
                        )}
                      </span>
                      {stage.label}
                    </button>
                  </Tooltip>
                </React.Fragment>
              );
            })}
          </div>
          {edges.right && fade('right')}
        </div>

        {edges.right && nudgeArrow('right')}
      </div>

      {/* 口径说明常驻可见：勾说的是"录入了内容"，不是"质量过关"。
          用户问的就是这一句，所以不能只藏在悬停里。 */}
      <div
        data-testid="stage-check-rule"
        title={STAGE_CHECK_RULE}
        style={{
          fontSize: 10.5,
          lineHeight: '13px',
          height: 13,
          padding: '0 12px 2px',
          color: 'var(--ds-text-secondary)',
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
        }}
      >
        {STAGE_CHECK_RULE}
      </div>
    </div>
  );
};

export default IncubationProgress;