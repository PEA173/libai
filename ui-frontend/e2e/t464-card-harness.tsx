import React from 'react';
import { createRoot } from 'react-dom/client';
import { ExecutionProcessBlock } from '../src/components/ai/chat-renderer';

function App() {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      {/* 场景 1：成功执行的多步骤任务 */}
      <div>
        <div style={{ fontSize: 13, fontWeight: 600, color: '#666', marginBottom: 8 }}>
          示例 1：正常完成的多步骤调用
        </div>
        <ExecutionProcessBlock
          isDark={false}
          isStreaming={false}
          toolCalls={[
            {
              id: 't-read',
              name: 'read_chapter_content',
              arguments: { chapter_id: 'ch-01' },
              status: 'success',
              result: '第 1 章正文内容已读取…',
              duration_ms: 120,
            },
            {
              id: 't-search',
              name: 'web_search',
              arguments: { query: '小说写作伏笔设计' },
              status: 'success',
              result: '检索到 8 条相关资料',
              duration_ms: 680,
            },
          ]}
        />
      </div>

      {/* 场景 2：存在失败步骤的任务（验证 D1-3：默认保持折叠，展示中性错误摘要与退出码） */}
      <div>
        <div style={{ fontSize: 13, fontWeight: 600, color: '#666', marginBottom: 8 }}>
          示例 2：遇到错误的任务（DSH 规范：默认保持折叠，不破坏正文阅读，用户点击才展开）
        </div>
        <ExecutionProcessBlock
          isDark={false}
          isStreaming={false}
          toolCalls={[
            {
              id: 't-term',
              name: 'terminal',
              arguments: { command: 'python script.py --check' },
              status: 'error',
              error: 'Command failed: exit code 1',
              result: 'FileNotFoundError: [Errno 2] No such file or directory: config.json\nTraceback (most recent call last):\n  File "script.py", line 12',
              duration_ms: 320,
            },
          ]}
        />
      </div>
    </div>
  );
}

const rootEl = document.getElementById('root');
if (rootEl) {
  createRoot(rootEl).render(<App />);
}
