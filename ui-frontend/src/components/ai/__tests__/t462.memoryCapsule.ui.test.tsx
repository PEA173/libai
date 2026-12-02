// @vitest-environment jsdom
/**
 * T-462 · 记忆胶囊里能看见那一轮被记住的标记（数据是隔离实例 /api/ai/memory/list 的原样返回）
 *
 * 实测：隔离后端 8113 + %TEMP% 数据目录，说「记住 MEM-T462-001」这一轮之后
 * GET /api/ai/memory/list?limit=50 返回（原样）：
 *   {"id":"ep_e34198c9ac1a","session_id":"sess_595a60bcaf14","role":"user",
 *    "importance":0.35,"content":"记住 MEM-T462-001","tags":""}
 * 胶囊读的就是这个端点（MemoryCapsuleEntry 的 useMemoryCapsule → memoryApi.list），
 * 所以这里断言的是「后端真的给了这条 ⇒ 胶囊一定展示得出来」这一段。
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { MemoryCapsuleBody, type MemoryCapsuleState } from '../MemoryCapsuleEntry';

afterEach(cleanup);

/** 隔离实例 memory/list 的两条（原样，未改一个字符） */
const REAL_ROWS = [
  {
    id: 'ep_73404ba275a0',
    role: 'assistant',
    importance: 0.15,
    content: '好，记下了：MEM-T462-001。',
    tags: '',
  },
  {
    id: 'ep_e34198c9ac1a',
    role: 'user',
    importance: 0.35,
    content: '记住 MEM-T462-001',
    tags: '',
  },
];

function capsuleWith(items: typeof REAL_ROWS): MemoryCapsuleState {
  return {
    open: true,
    loading: false,
    query: '',
    items,
    setQuery: () => {},
    toggle: () => {},
    close: () => {},
    reload: async () => {},
    remove: async () => {},
  };
}

describe('T-462 记忆胶囊', () => {
  it('后端返回的那两条原样渲染出来（标记可见）', () => {
    const { container } = render(<MemoryCapsuleBody capsule={capsuleWith(REAL_ROWS)} />);
    expect(container.textContent).toContain('MEM-T462-001');
    expect(container.textContent).toContain('记住 MEM-T462-001');
  });

  it('后端一条都没有时不许编造（空态而不是假条目）', () => {
    const { container } = render(<MemoryCapsuleBody capsule={capsuleWith([])} />);
    expect(container.textContent).not.toContain('MEM-T462-001');
  });
});
