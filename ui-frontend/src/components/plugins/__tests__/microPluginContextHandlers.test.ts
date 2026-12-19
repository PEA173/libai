import { describe, it, expect, vi, beforeEach } from 'vitest';
import { buildNovelContextHandlers } from '../microPluginContextHandlers';
import { buildIncubationContextHandlers } from '../IncubationPluginWidgets';

const mockCharactersList = vi.fn();
const mockOutlinesList = vi.fn();
const mockListChapters = vi.fn();
const mockGetProject = vi.fn();

vi.mock('@/api/creative', () => ({
  charactersApi: { list: (...args: any[]) => mockCharactersList(...args) },
  outlinesApi: { list: (...args: any[]) => mockOutlinesList(...args) },
}));

vi.mock('@/api/novel', () => ({
  novelApi: { listChapters: (...args: any[]) => mockListChapters(...args) },
}));

vi.mock('@/api/client', () => ({
  default: { get: vi.fn() },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

vi.mock('@/stores/useIncubationStore', () => ({
  useIncubationStore: { getState: () => ({ getProject: mockGetProject }) },
}));

vi.mock('@/stores/useNovelStore', () => ({
  useNovelStore: (selector?: any) =>
    typeof selector === 'function'
      ? selector({ chapters: [], currentChapter: null })
      : { chapters: [], currentChapter: null },
}));

const unbound = '当前未绑定作品';

beforeEach(() => {
  vi.clearAllMocks();
});

describe('buildNovelContextHandlers（nav_page/command 共用）', () => {
  it('未绑定作品时三读全部明示错误，不造假', async () => {
    const h = buildNovelContextHandlers({ novelId: null, unboundMessage: unbound });
    await expect(h.getCharacters!()).rejects.toThrow(unbound);
    await expect(h.getOutline!()).rejects.toThrow(unbound);
    await expect(h.getStats!()).rejects.toThrow(unbound);
    expect(mockCharactersList).not.toHaveBeenCalled();
  });

  it('人物/大纲走真实接口并带别名字段', async () => {
    mockCharactersList.mockResolvedValue({
      data: [{ id: 'p1', title: '林晚', content: '女主', order: 1 }],
    });
    mockOutlinesList.mockResolvedValue({ data: [{ id: 'o1', title: '卷一', content: '大纲', order: 1 }] });
    const h = buildNovelContextHandlers({ novelId: 'n1', novelTitle: '书', unboundMessage: unbound });
    const chars: any = await h.getCharacters!();
    expect(mockCharactersList).toHaveBeenCalledWith('n1');
    expect(chars.characters[0]).toMatchObject({ title: '林晚', name: '林晚', description: '女主' });
    expect(chars.source).toBe('charactersApi.list');
    const outline: any = await h.getOutline!();
    expect(outline.outlines[0].title).toBe('卷一');
    expect(outline.source).toBe('outlinesApi.list');
  });

  it('大纲接口失败降级为简介+章节目录并明示不是大纲', async () => {
    mockOutlinesList.mockRejectedValue(new Error('boom'));
    const h = buildNovelContextHandlers({
      novelId: 'n1',
      novelSummary: '简介',
      chapters: [{ id: 'c1', novelId: 'n1', title: '第1章', wordCount: 100, order: 1 }],
      unboundMessage: unbound,
    });
    const outline: any = await h.getOutline!();
    expect(outline.degraded).toBe(true);
    expect(outline.note).toContain('不是大纲内容');
    expect(outline.chapters).toEqual([{ id: 'c1', title: '第1章', order: 1 }]);
  });

  it('字数：店内章节求和、当前章实时文本替换存量、带 totalWords 别名', async () => {
    const h = buildNovelContextHandlers({
      novelId: 'n1',
      chapters: [
        { id: 'c1', novelId: 'n1', title: '第1章', wordCount: 100, order: 1 },
        { id: 'c2', novelId: 'n1', title: '第2章', wordCount: 200, order: 2 },
        { id: 'cx', novelId: 'other', title: '别书章', wordCount: 999, order: 1 },
      ],
      currentChapter: { id: 'c1', novelId: 'n1', title: '第1章', content: '<p>一二 三</p>' },
      unboundMessage: unbound,
    });
    const stats: any = await h.getStats!();
    expect(stats.chapterWordCount).toBe(3);
    expect(stats.totalWordCount).toBe(203);
    expect(stats.totalWords).toBe(203);
    expect(stats.chapterCount).toBe(2);
    expect(mockListChapters).not.toHaveBeenCalled();
  });

  it('字数：店内无该作品章节时拉后端章节列表 word_count 求和', async () => {
    mockListChapters.mockResolvedValue({
      data: {
        chapters: [
          { id: 'c1', title: '第1章', word_count: 500, chapter_number: 1 },
          { id: 'c2', title: '第2章', word_count: 700, chapter_number: 2 },
        ],
      },
    });
    const h = buildNovelContextHandlers({ novelId: 'n9', chapters: [], unboundMessage: unbound });
    const stats: any = await h.getStats!();
    expect(mockListChapters).toHaveBeenCalledWith('n9');
    expect(stats.totalWordCount).toBe(1200);
    expect(stats.chapterCount).toBe(2);
    expect(stats.degraded).toBe(false);
  });
});

describe('buildIncubationContextHandlers（incubation_widget）', () => {
  const baseProject = {
    project_id: 'proj1',
    linked_novel_id: null,
    blueprint: { title: '孵化书', intro: '简介', character_direction: '双主角', plot_direction: '升级流' },
    stage_contents: {
      characters: { draft: '林晚：女主', fields: { 男主: '顾沉' } },
      outline: { draft: '卷一大纲', fields: {} },
    },
  };

  it('未关联作品：人物/大纲给孵化阶段真内容并明示来源，字数明示错误', async () => {
    mockGetProject.mockReturnValue(baseProject);
    const h = buildIncubationContextHandlers('proj1', '孵化书', { projectId: 'proj1' }, [], null);
    const chars: any = await h.getCharacters!();
    expect(chars.characters.map((c: any) => c.content)).toEqual(['林晚：女主', '顾沉', '双主角']);
    expect(chars.note).toContain('不是人物库条目');
    const outline: any = await h.getOutline!();
    expect(outline.outlines.map((o: any) => o.content)).toEqual(['卷一大纲', '升级流']);
    await expect(h.getStats!()).rejects.toThrow('尚未关联正式作品');
    expect(mockCharactersList).not.toHaveBeenCalled();
  });

  it('未关联且阶段未填写：空列表+明示，不编造', async () => {
    mockGetProject.mockReturnValue({
      ...baseProject,
      blueprint: { title: '孵化书', intro: '', character_direction: '', plot_direction: '' },
      stage_contents: {},
    });
    const h = buildIncubationContextHandlers('proj1', '孵化书', {}, [], null);
    const chars: any = await h.getCharacters!();
    expect(chars.characters).toEqual([]);
    expect(chars.note).toContain('还没有填写');
  });

  it('已关联作品：走真实接口与章节求和', async () => {
    mockGetProject.mockReturnValue({ ...baseProject, linked_novel_id: 'n1' });
    mockCharactersList.mockResolvedValue({ data: [{ id: 'p1', title: '林晚', content: '女主' }] });
    const h = buildIncubationContextHandlers(
      'proj1',
      '孵化书',
      {},
      [{ id: 'c1', novelId: 'n1', title: '第1章', wordCount: 300, order: 1 }],
      null,
    );
    const chars: any = await h.getCharacters!();
    expect(mockCharactersList).toHaveBeenCalledWith('n1');
    expect(chars.source).toBe('charactersApi.list');
    const stats: any = await h.getStats!();
    expect(stats.totalWordCount).toBe(300);
  });
});
