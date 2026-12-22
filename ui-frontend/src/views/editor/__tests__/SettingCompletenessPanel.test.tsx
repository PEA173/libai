/** @vitest-environment jsdom */
/**
 * 批5 设定完整度面板单测：分数口径明示、逐项清单、点去修回调、
 * 空方面一键入口、查不到不摆假分数、Aris 登记只带分数不带标题。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import SettingCompletenessPanel from '../SettingCompletenessPanel';
import { novelApi, type SettingCompleteness } from '@/api/novel';
import { useScreenRegistryStore } from '@/stores/useScreenRegistryStore';
import type { ThemeColors } from '../editorTypes';

vi.mock('@/api/novel', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/novel')>();
  return {
    ...actual,
    novelApi: {
      ...actual.novelApi,
      getSettingCompleteness: vi.fn(),
      exportSettingBookWiki: vi.fn(),
      autoCompleteCoarseScan: vi.fn(),
      autoCompleteDeepExtract: vi.fn(),
      autoCompleteApply: vi.fn(),
    },
  };
});

const THEME = {
  bg: '#fff', cardBg: '#fff', border: '#eee', textPrimary: '#111',
  textSecondary: '#555', textTertiary: '#999', accent: '#00f',
  accentHover: '#00d', editorBg: '#fff', toolbarBg: '#fff',
  hoverBg: '#f5f5f5', activeBg: '#eef',
} as ThemeColors;

const DATA: SettingCompleteness = {
  novelId: 'n1',
  title: '验收书',
  overallScore: 42,
  formula: '总分 = 六个方面平均分；某方面一条数据都没有记 0 分，不排除、不虚高',
  issueTotal: 4,
  counts: { characters: 3, locations: 5, events: 3, foreshadowings: 3 },
  domains: [
    {
      key: 'aspects', label: '世界设定九方面', score: 22, total: 9, ok: 2, applicable: true,
      formula: '已覆盖方面数 ÷ 9', summary: '已覆盖 2/9 方面', emptyHint: '',
      issueCount: 1,
      issues: [{
        kind: 'empty_aspect', id: 'history', name: '历史',
        detail: '还没有历史设定（纪元、起源、古史与重大往事）',
        fix: { type: 'aspect_create', aspect_key: 'history', label: '新建历史设定' },
      }],
    },
    {
      key: 'locations', label: '地点', score: 60, total: 5, ok: 3, applicable: true,
      formula: '已定位地点 ÷ 总地点', summary: '共 5 个地点，已定位 3 个，未定位 2 个',
      emptyHint: '', issueCount: 2,
      issues: [
        {
          kind: 'unlocated_location', id: 3, name: '孤岛',
          detail: '未定位：无父级、无下级，地图上也没保存坐标',
          fix: { type: 'map', entity_id: 3, label: '去地图定位' },
        },
        {
          kind: 'unlocated_location', id: 4, name: '无名谷',
          detail: '未定位：无父级、无下级，地图上也没保存坐标',
          fix: { type: 'map', entity_id: 4, label: '去地图定位' },
        },
      ],
    },
    {
      key: 'events', label: '时间线事件', score: 0, total: 0, ok: 0, applicable: false,
      formula: '已关联人物或地点的事件 ÷ 总事件', summary: '共 0 个事件',
      emptyHint: '还没有时间线事件：去时间线新增，或从大纲/正文提取。',
      issueCount: 0, issues: [],
    },
    {
      key: 'foreshadowings', label: '伏笔', score: 67, total: 3, ok: 2, applicable: true,
      formula: '（已回收 + 未回收但有回收章节）÷ 总伏笔',
      summary: '共 3 条伏笔，未回收 2 条，其中没回收计划 1 条', emptyHint: '',
      issueCount: 1,
      issues: [{
        kind: 'unresolved_foreshadow', id: 9, name: '黑袍人身份',
        detail: '未回收，也没写回收章节（没有回收计划）',
        fix: { type: 'foreshadow', foreshadow_id: 9, name: '黑袍人身份', label: '打开这条伏笔' },
      }],
    },
  ],
};

function renderPanel(onFix = vi.fn(), onDomainAction = vi.fn()) {
  render(
    <SettingCompletenessPanel
      novelId="n1"
      theme={THEME}
      isDark={false}
      active
      onFix={onFix}
      onDomainAction={onDomainAction}
    />,
  );
  return { onFix, onDomainAction };
}

describe('设定完整度面板', () => {
  beforeEach(() => {
    vi.mocked(novelApi.getSettingCompleteness).mockReset();
    vi.mocked(novelApi.exportSettingBookWiki).mockReset();
    useScreenRegistryStore.setState({ entries: {} });
  });

  it('显示总分/口径/逐项清单，点去修回调带落点', async () => {
    vi.mocked(novelApi.getSettingCompleteness).mockResolvedValue(DATA);
    const { onFix } = renderPanel();
    await waitFor(() => expect(screen.getByTestId('completeness-score').textContent).toBe('42%'));
    expect(screen.getByText(/不排除、不虚高/)).toBeDefined();
    expect(screen.getByTestId('completeness-issue-unlocated_location-3').textContent).toContain('孤岛');
    expect(screen.getByTestId('completeness-issue-unlocated_location-4').textContent).toContain('无名谷');
    fireEvent.click(screen.getByTestId('completeness-fix-unlocated_location-3'));
    expect(onFix).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'unlocated_location',
      fix: expect.objectContaining({ type: 'map', entity_id: 3 }),
    }));
    fireEvent.click(screen.getByTestId('completeness-fix-empty_aspect-history'));
    expect(onFix).toHaveBeenCalledWith(expect.objectContaining({
      fix: expect.objectContaining({ type: 'aspect_create', aspect_key: 'history' }),
    }));
  });

  it('空方面明说缺什么并给一键入口', async () => {
    vi.mocked(novelApi.getSettingCompleteness).mockResolvedValue(DATA);
    const { onDomainAction } = renderPanel();
    await waitFor(() => expect(screen.getByTestId('completeness-empty-events')).toBeDefined());
    expect(screen.getByTestId('completeness-empty-events').textContent).toContain('还没有时间线事件');
    fireEvent.click(screen.getByTestId('completeness-empty-events-create'));
    expect(onDomainAction).toHaveBeenCalledWith('events', 'create');
    // 抽取统一走全书补全弹窗（单一入口）：先本地粗扫，同意勾选前精抽按钮禁用
    vi.mocked(novelApi.autoCompleteCoarseScan).mockResolvedValue({
      chapters_scanned: 106, total_chars: 227652,
      characters: [{ name: '马修' }], locations: [],
      deep_extract_estimate: {
        sampled_chapter_count: 40, total_chapters: 106, segment_count: 7,
        estimated_total_tokens: 90000, estimated_input_tokens: 40000,
      },
    } as any);
    fireEvent.click(screen.getByTestId('completeness-empty-events-extract'));
    await waitFor(() => expect(screen.getByTestId('auto-complete-consent')).toBeDefined());
    expect(novelApi.autoCompleteCoarseScan).toHaveBeenCalledWith('n1');
    const startBtn = screen.getByTestId('auto-complete-start-deep') as HTMLButtonElement;
    expect(startBtn.disabled).toBe(true);
    fireEvent.click(screen.getByTestId('auto-complete-consent-checkbox'));
    await waitFor(() => expect((screen.getByTestId('auto-complete-start-deep') as HTMLButtonElement).disabled).toBe(false));
  });

  it('查不到不摆假分数，给重试', async () => {
    vi.mocked(novelApi.getSettingCompleteness).mockRejectedValue(new Error('后端没重启'));
    renderPanel();
    await waitFor(() => expect(screen.getByText(/不是 0 分/)).toBeDefined());
    expect(screen.queryByTestId('completeness-score')).toBeNull();
  });

  it('Aris 登记只带完成度与待修数，不带条目标题', async () => {
    vi.mocked(novelApi.getSettingCompleteness).mockResolvedValue(DATA);
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('completeness-score')).toBeDefined());
    const entry = useScreenRegistryStore.getState().entries['setting-completeness'];
    expect(entry?.label).toBe('设定完整度');
    expect(entry?.detail).toBe('完成度42% · 待修4项');
    expect(entry?.detail).not.toContain('孤岛');
  });

  it('导出设定书真调后端并触发下载', async () => {
    vi.mocked(novelApi.getSettingCompleteness).mockResolvedValue(DATA);
    vi.mocked(novelApi.exportSettingBookWiki).mockResolvedValue(
      new Blob(['<html>设定书</html>'], { type: 'text/html' }));
    const createObjectURL = vi.fn(() => 'blob:fake');
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('completeness-export')).toBeDefined());
    fireEvent.click(screen.getByTestId('completeness-export'));
    await waitFor(() => expect(novelApi.exportSettingBookWiki).toHaveBeenCalledWith('n1'));
    await waitFor(() => expect(clickSpy).toHaveBeenCalled());
    clickSpy.mockRestore();
  });
});
