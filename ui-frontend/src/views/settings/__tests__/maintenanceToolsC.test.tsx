// @vitest-environment jsdom
/** 40簇线C：维护工具卡（索引/数据库/渠道）+ RAG 开关单一入口与诚实结果。 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntApp } from 'antd';

const getMock = vi.fn();
const postMock = vi.fn();
const putMock = vi.fn();
vi.mock('@/api/client', () => ({
  default: {
    get: (...a: unknown[]) => getMock(...a),
    post: (...a: unknown[]) => postMock(...a),
    put: (...a: unknown[]) => putMock(...a),
  },
}));

import { MaintenanceToolsCard } from '../MaintenanceToolsCard';
import { RagSwitchSettings } from '../AssistantModeSettings';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}

describe('维护工具卡', () => {
  beforeEach(() => { getMock.mockReset(); postMock.mockReset(); putMock.mockReset(); });

  it('重建索引成功明示条数', async () => {
    postMock.mockResolvedValue({ code: 0, data: { success: true, indexed_count: 42 } });
    render(<AntApp><MaintenanceToolsCard /></AntApp>);
    fireEvent.click(screen.getByText('重建索引'));
    await waitFor(() => expect(screen.getAllByText(/共索引 42 条/).length).toBeGreaterThan(0));
    expect(postMock).toHaveBeenCalledWith('/search/reindex', {});
  });

  it('重建索引失败不假成功', async () => {
    postMock.mockResolvedValue({ code: 0, data: { success: false, message: '索引损坏' } });
    render(<AntApp><MaintenanceToolsCard /></AntApp>);
    fireEvent.click(screen.getByText('重建索引'));
    await waitFor(() => expect(screen.getAllByText(/重建未完成：索引损坏/).length).toBeGreaterThan(0));
  });

  it('数据库维护先预演、确认框明示清什么且不删正文', async () => {
    postMock.mockResolvedValue({
      code: 0,
      data: {
        success: true, dry_run: true,
        rotate_stats: { total_deleted: 3, deleted_rows: { cloud_usage_logs: 3 } },
      },
    });
    render(<AntApp><MaintenanceToolsCard /></AntApp>);
    fireEvent.click(screen.getByText('预演并清理'));
    await waitFor(() => expect(screen.getAllByText(/确认清理旧日志/).length).toBeGreaterThan(0));
    expect(screen.getAllByText(/共 3 条/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/不会删除正文/).length).toBeGreaterThan(0);
    expect(postMock).toHaveBeenCalledWith('/health/db/maintenance',
      expect.objectContaining({ dry_run: true }));
  });

  it('渠道已是最新如实说，不冒充已更新', async () => {
    postMock.mockResolvedValue({ success: true, status: 'up_to_date', new_commits: 0 });
    render(<AntApp><MaintenanceToolsCard /></AntApp>);
    fireEvent.click(screen.getByText('更新渠道组件'));
    await waitFor(() => expect(screen.getAllByText(/已是最新/).length).toBeGreaterThan(0));
  });
});

describe('RAG 资料库开关', () => {
  beforeEach(() => { getMock.mockReset(); postMock.mockReset(); putMock.mockReset(); });

  it('默认关状态明示，打开后保存到后端', async () => {
    getMock.mockResolvedValue({ enabled: false });
    putMock.mockResolvedValue({ success: true, enabled: true });
    render(<AntApp><RagSwitchSettings /></AntApp>);
    await waitFor(() => expect(screen.getByText('已关闭')).toBeInTheDocument());
    expect(screen.getByText(/续写前查拆书资料库/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('续写前查拆书资料库开关'));
    await waitFor(() => expect(screen.getByText('已开启')).toBeInTheDocument());
    expect(putMock).toHaveBeenCalledWith('/reader/settings/rag', { enabled: true });
  });
});
