// @vitest-environment jsdom
/**
 * T-273 · 中危 3 之一：工作台控制台「任务监控」的事件列表解包。
 *
 * 后端 backend/app/api/settings.py:792 返回 {"code":0,"success":true,"data":records}，
 * 拦截器已解一层 ⇒ resp.data 就是 records 数组。旧写法
 * `resp?.data?.data ?? resp?.data ?? (Array.isArray(resp) ? resp : [])` 把三种形态混写，
 * 本次统一到 api/unwrap.ts 的口径，三种形态（信封 / 裸对象 / 裸数组）行为逐个锁定。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.fn();

// 路径相对本测试文件解析：src/stores/__tests__/../../api/client = src/api/client
vi.mock('../../api/client', () => ({
  default: {
    get: (...a: unknown[]) => get(...a),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
}));

import { useWorkbenchConsoleStore } from '../useWorkbenchConsoleStore';

const ROWS = [
  { id: 1, tool_name: 'write_file', success: true, duration_ms: 12, created_at: '2026-10-27 10:00:00' },
  { id: 2, tool_name: 'run_command', success: false, duration_ms: 30, created_at: '2026-10-27 10:01:00' },
];

beforeEach(() => {
  get.mockReset();
  localStorage.clear();
  useWorkbenchConsoleStore.setState({ taskEvents: [], loadingTaskEvents: false });
});

describe('fetchTaskEvents 解包层级', () => {
  it('d1. 后端真实形态：信封 {code,success,data:[…]} ⇒ 进 taskEvents', async () => {
    get.mockResolvedValue({ code: 0, success: true, data: ROWS });
    await useWorkbenchConsoleStore.getState().fetchTaskEvents();
    expect(get.mock.calls[0][0]).toBe('/settings/audit-logs?limit=50');
    expect(useWorkbenchConsoleStore.getState().taskEvents).toHaveLength(2);
    expect(useWorkbenchConsoleStore.getState().taskEvents[1].tool_name).toBe('run_command');
    expect(useWorkbenchConsoleStore.getState().loadingTaskEvents).toBe(false);
  });

  it('d2. 裸对象（信封缺 code 的 {data:[…]}）⇒ 同样取出数组', async () => {
    get.mockResolvedValue({ data: ROWS });
    await useWorkbenchConsoleStore.getState().fetchTaskEvents();
    expect(useWorkbenchConsoleStore.getState().taskEvents).toHaveLength(2);
  });

  it('d3. 裸数组（没过拦截器之外的直给）⇒ 原样收下', async () => {
    get.mockResolvedValue(ROWS);
    await useWorkbenchConsoleStore.getState().fetchTaskEvents();
    expect(useWorkbenchConsoleStore.getState().taskEvents).toHaveLength(2);
  });

  it('d4. data:null ⇒ 保留原值、不塞假数据、loading 复位', async () => {
    useWorkbenchConsoleStore.setState({ taskEvents: [ROWS[0] as any] });
    get.mockResolvedValue({ code: 0, success: true, data: null });
    await useWorkbenchConsoleStore.getState().fetchTaskEvents();
    expect(useWorkbenchConsoleStore.getState().taskEvents).toHaveLength(1);
    expect(useWorkbenchConsoleStore.getState().loadingTaskEvents).toBe(false);
  });
});
