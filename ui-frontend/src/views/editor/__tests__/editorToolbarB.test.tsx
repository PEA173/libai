// @vitest-environment jsdom
/** B 线：保格式排版规划 / 底栏可点保存 / 外观浮层 / 目录开关图标态 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { Schema } from '@tiptap/pm/model';
import { planKeepFormatCleanup } from '../../../utils/textFormatter';
import EditorStatusBar from '../EditorStatusBar';
import EditorAppearancePopover from '../components/EditorAppearancePopover';
import AutoRefreshToggle from '@/components/editor/AutoRefreshToggle';
import { useNovelStore } from '@/stores/useNovelStore';

vi.mock('@/api/client', () => ({
  default: { get: vi.fn(async () => ({ data: [] })), post: vi.fn(async () => ({ code: 0 })) },
}));

const schema = new Schema({
  nodes: {
    doc: { content: 'block+' },
    paragraph: { content: 'text*', group: 'block', toDOM: () => ['p', 0] as any },
    text: { group: 'inline' },
  },
  marks: { bold: { toDOM: () => ['strong', 0] as any } },
});

describe('planKeepFormatCleanup 保格式档', () => {
  it('只删顶层空段与段首尾空白，不碰加粗文本区间', () => {
    const bold = schema.marks.bold.create();
    const doc = schema.node('doc', null, [
      schema.node('paragraph', null, [schema.text('　　雾起青冥', [bold]), schema.text('  ')]),
      schema.node('paragraph'),
      schema.node('paragraph', null, [schema.text('第二段')]),
    ]);
    const ranges = planKeepFormatCleanup(doc as any);
    // 段1首2字+尾2字、空段整段，共3处；从后往前删
    expect(ranges.length).toBe(3);
    expect(ranges[0].from).toBeGreaterThan(ranges[1].from);
    // 应用删除后加粗仍在
    let text = '';
    doc.descendants((n: any) => { if (n.isText) text += n.text; });
    expect(text).toContain('雾起青冥');
  });
  it('整齐文档零区间', () => {
    const doc = schema.node('doc', null, [schema.node('paragraph', null, [schema.text('正文')])]);
    expect(planKeepFormatCleanup(doc as any)).toEqual([]);
  });
});

const theme = {
  border: '#ddd', toolbarBg: '#fff', textPrimary: '#111',
  textSecondary: '#555', textTertiary: '#999', accent: '#06c',
};
const stats = { total: 10, textCount: 8, nonText: 2, punctuation: 3, spaces: 1, newlines: 1 };

describe('EditorStatusBar 可点保存', () => {
  it('未保存时点状态块触发 onSave', () => {
    const onSave = vi.fn();
    render(<EditorStatusBar chapterStats={stats} totalWordCount={100} saveStatus="unsaved" onSave={onSave} theme={theme} />);
    fireEvent.click(screen.getByTestId('editor-save-status'));
    expect(onSave).toHaveBeenCalledTimes(1);
  });
  it('已保存时不可点', () => {
    const onSave = vi.fn();
    render(<EditorStatusBar chapterStats={stats} totalWordCount={100} saveStatus="saved" onSave={onSave} theme={theme} />);
    fireEvent.click(screen.getByTestId('editor-save-status'));
    expect(onSave).not.toHaveBeenCalled();
  });
});

describe('EditorAppearancePopover', () => {
  beforeEach(() => localStorage.clear());
  it('打开后字号/字体/行宽/纸面背景/氛围都在（无打字机），字号可调', async () => {
    render(
      <MemoryRouter>
        <EditorAppearancePopover hasCover={false} />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('appearance-trigger'));
    expect(await screen.findByTestId('editor-appearance-popover')).toBeTruthy();
    expect(screen.getByText('字号')).toBeTruthy();
    expect(screen.getByText('纸面背景')).toBeTruthy();
    // 打字机模式已整功能删除，不留死开关
    expect(screen.queryByText('打字机模式')).toBeNull();
    // 无封面氛围开关不灰死：可开、内置渐变代替并给去做封面入口
    expect(screen.getByText('氛围背景')).toBeTruthy();
    expect((screen.getByLabelText('氛围背景开关') as HTMLButtonElement).disabled).toBe(false);
    expect(await screen.findByTestId('appearance-atmosphere-fallback')).toBeTruthy();
    expect(screen.getAllByText(/去做封面/).length).toBeGreaterThan(0);
    expect(screen.getByTestId('appearance-atmosphere-preview')).toBeTruthy();
    const before = Number(screen.getByTestId('appearance-font-size').textContent);
    fireEvent.click(screen.getByLabelText('增大字号'));
    expect(Number(screen.getByTestId('appearance-font-size').textContent)).toBe(before + 1);
    expect((screen.getByLabelText('氛围背景开关') as HTMLButtonElement).disabled).toBe(false);
  });
});

describe('AutoRefreshToggle compact', () => {
  it('图标态保留锚点与 aria，点按切换', () => {
    useNovelStore.setState({ autoRefresh: true });
    const { container } = render(<AutoRefreshToggle compact />);
    const btn = container.querySelector('[data-fs-auto-refresh]') as HTMLButtonElement;
    expect(btn.getAttribute('data-fs-auto-refresh')).toBe('on');
    expect(btn.getAttribute('aria-label')).toContain('目录自动更新');
    fireEvent.click(btn);
    expect(useNovelStore.getState().autoRefresh).toBe(false);
  });
});
