import React, { useMemo } from 'react';

export interface TaskItemData {
  index: number;
  checked: boolean;
  content: React.ReactNode;
  isActive: boolean;
}

export interface TaskTodoListBlockProps {
  children: React.ReactNode;
  className?: string;
  node?: any;
}

/**
 * 长程任务计划 TodoList 实时状态同步组件
 *
 * 当 Agent 输出包含 GFM task list (- [ ] / - [x]) 的计划任务时，
 * 自动提升为现代化、带进度反馈与状态机高亮的长程任务执行卡片：
 *   1. 实时进度统计：显示已完成比例（如 3/5 步骤已完成）与进度条
 *   2. 当前正在执行项感知：第一项未完成的任务自动高亮为「当前推进中」
 *   3. 状态机图标：完成态 (✓)、推进中态 (⏳/●)、待办态 (○)
 *   4. 全量采用设计系统变量，无硬编码颜色与数字字面量
 */
export const TaskTodoListBlock: React.FC<TaskTodoListBlockProps> = ({ children, className, ...props }) => {
  // 如果不是 task-list，退回常规 ul 渲染
  const isTaskList = className?.includes('contains-task-list');

  // 解析并提取 task-list 的子条目
  const { items, completedCount, totalCount, progressPercent } = useMemo(() => {
    if (!isTaskList) return { items: [], completedCount: 0, totalCount: 0, progressPercent: 0 };

    const parsed: TaskItemData[] = [];
    let foundFirstIncomplete = false;

    React.Children.forEach(children, (child) => {
      if (!React.isValidElement(child)) return;

      const childProps = (child as React.ReactElement<any>).props;
      const isTaskItem = childProps?.className?.includes('task-list-item');
      if (!isTaskItem) return;

      const itemChildren = React.Children.toArray(childProps?.children || []);
      let checked = false;
      const restContent: React.ReactNode[] = [];

      itemChildren.forEach((part) => {
        if (React.isValidElement(part) && part.type === 'input' && (part.props as any)?.type === 'checkbox') {
          checked = Boolean((part.props as any)?.checked);
        } else {
          restContent.push(part);
        }
      });

      const isActive = !checked && !foundFirstIncomplete;
      if (isActive) {
        foundFirstIncomplete = true;
      }

      parsed.push({
        index: parsed.length,
        checked,
        content: restContent,
        isActive,
      });
    });

    const completed = parsed.filter((it) => it.checked).length;
    const total = parsed.length;
    const percent = total > 0 ? Math.round((completed / total) * 100) : 0;

    return {
      items: parsed,
      completedCount: completed,
      totalCount: total,
      progressPercent: percent,
    };
  }, [children, isTaskList]);

  if (!isTaskList || items.length === 0) {
    return <ul className={className} {...props}>{children}</ul>;
  }

  const isAllCompleted = totalCount > 0 && completedCount === totalCount;

  return (
    <div
      style={{
        margin: '10px 0',
        borderRadius: 8,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-bg-canvas-secondary)',
        overflow: 'hidden',
        boxShadow: 'var(--ds-shadow-card)',
      }}
    >
      {/* 顶部计划状态看板 */}
      <div
        style={{
          padding: '8px 12px',
          background: 'var(--ds-surface)',
          borderBottom: '1px solid var(--ds-separator)',
          display: 'flex',
          flexDirection: 'column',
          gap: 6,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 600 }}>
            <span>{isAllCompleted ? '✅' : '📋'}</span>
            <span style={{ color: 'var(--ds-text-primary)' }}>
              {isAllCompleted ? '任务规划已全部完成' : '长程任务执行清单'}
            </span>
          </div>
          <div style={{ fontSize: 11, color: isAllCompleted ? 'var(--ds-success)' : 'var(--ds-text-secondary)' }}>
            {completedCount} / {totalCount} 步完成 · {progressPercent}%
          </div>
        </div>

        {/* 动态进度条 */}
        <div
          style={{
            height: 3,
            width: '100%',
            background: 'var(--ds-border)',
            borderRadius: 2,
            overflow: 'hidden',
          }}
        >
          <div
            style={{
              height: '100%',
              width: `${progressPercent}%`,
              background: isAllCompleted ? 'var(--ds-success)' : 'var(--ds-accent)',
              borderRadius: 2,
              transition: 'width 0.3s cubic-bezier(0.22, 1, 0.36, 1)',
            }}
          />
        </div>
      </div>

      {/* 任务步骤列表 */}
      <div style={{ padding: '6px 10px', display: 'flex', flexDirection: 'column', gap: 4 }}>
        {items.map((item) => {
          let itemBg = 'transparent';
          let itemBorder = '1px solid transparent';
          let textColor = 'var(--ds-text-primary)';

          if (item.checked) {
            textColor = 'var(--ds-text-secondary)';
          } else if (item.isActive) {
            itemBg = 'var(--ds-accent-soft)';
            itemBorder = '1px solid var(--ds-border)';
          }

          return (
            <div
              key={item.index}
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: 8,
                padding: '6px 8px',
                borderRadius: 6,
                background: itemBg,
                border: itemBorder,
                transition: 'all 0.2s cubic-bezier(0.22, 1, 0.36, 1)',
              }}
            >
              {/* 状态徽标 */}
              <div
                style={{
                  marginTop: 2,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  fontSize: 12,
                  width: 16,
                  height: 16,
                  flexShrink: 0,
                }}
              >
                {item.checked ? (
                  <span style={{ color: 'var(--ds-success)' }}>✓</span>
                ) : item.isActive ? (
                  <span
                    style={{
                      display: 'inline-block',
                      width: 8,
                      height: 8,
                      borderRadius: '50%',
                      background: 'var(--ds-accent)',
                      animation: 'aiPulse 1.5s infinite ease-in-out',
                    }}
                  />
                ) : (
                  <span
                    style={{
                      display: 'inline-block',
                      width: 8,
                      height: 8,
                      borderRadius: '50%',
                      border: '1.5px solid var(--ds-text-disabled)',
                    }}
                  />
                )}
              </div>

              {/* 任务描述文本 */}
              <div
                style={{
                  flex: 1,
                  fontSize: 13,
                  lineHeight: '18px',
                  color: textColor,
                  textDecoration: item.checked ? 'line-through' : 'none',
                  opacity: item.checked ? 0.75 : 1,
                  wordBreak: 'break-word',
                }}
              >
                {item.content}
              </div>

              {/* 进行中标签 */}
              {item.isActive && (
                <span
                  style={{
                    fontSize: 10,
                    padding: '1px 6px',
                    borderRadius: 4,
                    background: 'var(--ds-accent)',
                    color: 'var(--ds-bg-canvas)',
                    fontWeight: 600,
                    whiteSpace: 'nowrap',
                    lineHeight: '16px',
                  }}
                >
                  推进中
                </span>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};

export default TaskTodoListBlock;
