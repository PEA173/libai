// @vitest-environment jsdom
/** 拆书包导出入口回归：旧 RankingSourceLink 下线后，入口接扫榜结果弹窗。
 * 锁：有拆书数据才显示按钮；点选格式真调导出且带多文件拆书包。 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';

const exportMock = vi.fn(async () => ({
  filepath: 'D:/exports/《样本书》拆书包', filename: '《样本书》拆书包',
  size_bytes: 2048, files: [{ filename: '00_索引与范围清单.md', size_bytes: 100 }],
}));
vi.mock('@/api/inspiration', () => ({
  exportDeconDetail: (...a: unknown[]) => exportMock(...(a as [])),
  openDeconExportDir: vi.fn(async () => ({ opened: true })),
}));

import { DeconExportButton } from '../DeconExportButton';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
}

const cov = {
  report: { genre_track: '末世求生', one_line_story: '主角求生', characters: [] },
  opening: { chapters: [{ chapter_no: 1, title: '觉醒', hook_type: '悬念', conflict: '生死', ending_hook: '选择' }] },
  outline_segments: [{ index: 1, chapters: [{ chapter_no: 1, title: '觉醒', summary: '开局' }] }],
};

describe('DeconExportButton', () => {
  beforeEach(() => exportMock.mockClear());

  it('无拆书数据不显示入口（不留死按钮）', () => {
    render(<App><DeconExportButton source={null} /></App>);
    expect(screen.queryByText('导出拆书包')).toBeNull();
  });

  it('有数据显示入口，选 Markdown 真调多文件导出', async () => {
    render(<App><DeconExportButton source={{ title: '样本书', cov, genes: null }} /></App>);
    fireEvent.click(screen.getByText('导出拆书包'));
    const item = await screen.findByText('导出拆书包（Markdown）');
    fireEvent.click(item);
    await waitFor(() => expect(exportMock).toHaveBeenCalled());
    const payload = (exportMock.mock.calls[0] as unknown[])[0] as any;
    expect(payload.filename).toContain('样本书');
    expect(payload.format).toBe('md');
    expect(Array.isArray(payload.files)).toBe(true);
    expect(payload.files[0].filename).toContain('00_索引与范围清单');
    expect(payload.files.length).toBeGreaterThan(1);
  });
});
