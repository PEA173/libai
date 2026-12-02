// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { TaskTodoListBlock } from '../TaskTodoListBlock';

describe('TaskTodoListBlock 长程任务清单组件', () => {
  it('普通无序列表应退化渲染为原生 ul', () => {
    const { container } = render(
      <TaskTodoListBlock className="normal-list">
        <li>普通条目 1</li>
        <li>普通条目 2</li>
      </TaskTodoListBlock>
    );
    expect(container.querySelector('ul.normal-list')).toBeTruthy();
    expect(screen.getByText('普通条目 1')).toBeTruthy();
  });

  it('任务列表应解析并渲染进度看板与状态徽标', () => {
    const md = `
- [x] 步骤一：创建小说大纲
- [ ] 步骤二：生成第一卷细纲
- [ ] 步骤三：质检与因果校准
`;

    render(
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          ul: ({ children, className, ...props }) => (
            <TaskTodoListBlock className={className} {...props}>
              {children}
            </TaskTodoListBlock>
          ),
        }}
      >
        {md}
      </ReactMarkdown>
    );

    // 应该渲染进度看板
    expect(screen.getByText('长程任务执行清单')).toBeTruthy();
    // 1 / 3 步骤已完成 (33%)
    expect(screen.getByText(/1 \/ 3 步完成 · 33%/)).toBeTruthy();
    // 包含当前推进中标签
    expect(screen.getByText('推进中')).toBeTruthy();
    // 包含步骤内容
    expect(screen.getByText(/步骤一：创建小说大纲/)).toBeTruthy();
    expect(screen.getByText(/步骤二：生成第一卷细纲/)).toBeTruthy();
    expect(screen.getByText(/步骤三：质检与因果校准/)).toBeTruthy();
  });

  it('全量完成时应展示全部完成状态', () => {
    const md = `
- [x] 任务 A
- [x] 任务 B
`;

    render(
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          ul: ({ children, className, ...props }) => (
            <TaskTodoListBlock className={className} {...props}>
              {children}
            </TaskTodoListBlock>
          ),
        }}
      >
        {md}
      </ReactMarkdown>
    );

    expect(screen.getByText('任务规划已全部完成')).toBeTruthy();
    expect(screen.getByText(/2 \/ 2 步完成 · 100%/)).toBeTruthy();
  });
});
