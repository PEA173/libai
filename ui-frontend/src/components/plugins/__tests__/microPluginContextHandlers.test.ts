import { describe, it, expect, vi, beforeEach } from 'vitest';
import {
  buildNovelContextHandlers,
  computeTodayWords,
  fetchFirstChapterContext,
  formatBookTitle,
  stripBookTitleMarks,
  trimCreativeItems,
} from '../microPluginContextHandlers';
import { buildIncubationContextHandlers } from '../IncubationPluginWidgets';

const mockCharactersList = vi.fn();
const mockOutlinesList = vi.fn();
const mockForeshadowingsList = vi.fn();
const mockListChapters = vi.fn();
const mockGetChapter = vi.fn();
const mockClientGet = vi.fn();
const mockGetProject = vi.fn();

vi.mock('@/api/creative', () => ({
  charactersApi: { list: (...args: any[]) => mockCharactersList(...args) },
  outlinesApi: { list: (...args: any[]) => mockOutlinesList(...args) },
  foreshadowingsApi: { list: (...args: any[]) => mockForeshadowingsList(...args) },
}));

vi.mock('@/api/novel', () => ({
  novelApi: {
    listChapters: (...args: any[]) => mockListChapters(...args),
    getChapter: (...args: any[]) => mockGetChapter(...args),
  },
}));

vi.mock('@/api/client', () => ({
  default: { get: (...args: any[]) => mockClientGet(...args) },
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
  mockClientGet.mockResolvedValue({ data: [] });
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
    expect(chars.source).toBe('charactersApi.list + GET /relationships');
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


describe('官方模板宿主修复（字段映射/关系/今日字数/伏笔/书名）', () => {
  it('trimCreativeItems 不剥空 description/alias/personality/background', () => {
    const [item] = trimCreativeItems([
      {
        id: 1,
        name: '林晚',
        alias: '主角',
        description: '女主简介',
        personality: '冷静',
        background: '出身寒门',
      },
    ]);
    expect(item).toMatchObject({
      name: '林晚',
      title: '林晚',
      description: '女主简介',
      content: '女主简介',
      alias: '主角',
      personality: '冷静',
      background: '出身寒门',
      identity: '主角',
    });
  });

  it('人物附带关系边：顶层去重边表 + 每人双向 relations', async () => {
    mockCharactersList.mockResolvedValue({
      data: [
        { id: 1, name: '甲', alias: '主角', description: '甲简介', personality: '稳', background: '甲背景' },
        { id: 2, name: '乙', alias: '', description: '乙简介', personality: '', background: '' },
        { id: 3, name: '丙', description: '' },
      ],
    });
    mockClientGet.mockResolvedValue({
      data: [
        { id: 10, source_character_id: 1, target_character_id: 2, relation_type: '师徒', description: '拜师', affinity_score: 80 },
        { id: 11, source_character_id: 2, target_character_id: 3, relation_type: '对手', description: '' },
        { id: 12, source_character_id: 1, target_character_id: 999, relation_type: '幽灵边', description: '' },
      ],
    });
    const h = buildNovelContextHandlers({ novelId: 'n1', novelTitle: '《书》', unboundMessage: unbound });
    const res: any = await h.getCharacters!();
    expect(mockClientGet).toHaveBeenCalledWith('/relationships', { params: { novel_id: 'n1' } });
    expect(res.relationCount).toBe(2);
    expect(res.relations).toHaveLength(2);
    expect(res.relationships).toBe(res.relations);
    expect(res.skippedRelations).toBe(1);
    const jia = res.characters.find((c: any) => c.name === '甲');
    const yi = res.characters.find((c: any) => c.name === '乙');
    expect(jia.description).toBe('甲简介');
    expect(jia.relations).toEqual([
      expect.objectContaining({ target: '乙', label: '师徒', description: '拜师' }),
    ]);
    // 乙两端都挂：与甲（入边）+ 与丙（出边），卡片不再「暂无关系记录」
    expect(yi.relations.map((r: any) => `${r.target}:${r.label}`).sort()).toEqual(['丙:对手', '甲:师徒']);
    expect((h.getBook!() as any).novelTitle).toBe('书');
  });

  it('关系接口失败：人物照常返回并明示降级，不编造关系', async () => {
    mockCharactersList.mockResolvedValue({ data: [{ id: 1, name: '甲', description: '简介' }] });
    mockClientGet.mockRejectedValue(new Error('boom'));
    const h = buildNovelContextHandlers({ novelId: 'n1', unboundMessage: unbound });
    const res: any = await h.getCharacters!();
    expect(res.characters).toHaveLength(1);
    expect(res.relations).toEqual([]);
    expect(res.relationsDegraded).toBe(true);
    expect(res.relationsNote).toContain('不是作品没有关系');
  });

  it('getStats todayWords：今日新建章节求和，今日改旧章明示未计入', async () => {
    const now = new Date();
    const todayIso = now.toISOString();
    const yesterday = new Date(now.getTime() - 24 * 3600 * 1000).toISOString();
    const h = buildNovelContextHandlers({
      novelId: 'n1',
      chapters: [
        { id: 'c1', novelId: 'n1', title: '旧章', wordCount: 1000, createdAt: yesterday, updatedAt: todayIso },
        { id: 'c2', novelId: 'n1', title: '今日新章', wordCount: 2000, createdAt: todayIso, updatedAt: todayIso },
        { id: 'c3', novelId: 'n1', title: '更早章', wordCount: 3000, createdAt: yesterday, updatedAt: yesterday },
      ],
      unboundMessage: unbound,
    });
    const stats: any = await h.getStats!();
    expect(stats.todayWords).toBe(2000);
    expect(stats.todayCreatedChapters).toBe(1);
    expect(stats.todayEditedChapters).toBe(1);
    expect(stats.todayWordsNote).toContain('未计入');
    expect(stats.totalWords).toBe(6000);
  });

  it('computeTodayWords：无时间字段明示 null 不造假；空书为真 0', () => {
    const noTime = computeTodayWords([{ id: 'c1', wordCount: 100 }]);
    expect(noTime.todayWords).toBeNull();
    expect(noTime.todayWordsNote).toContain('算不出');
    expect(computeTodayWords([]).todayWords).toBe(0);
  });

  it('getForeshadows：真书伏笔库只读映射（状态/埋设/计划回收）', async () => {
    mockForeshadowingsList.mockResolvedValue({
      data: [
        { id: 1, title: '旧伤疤', description: '左手腕', status: 'planted', plantChapter: '第3章', resolveChapter: '第30章', category: 'mainline', priority: 5 },
        { id: 2, title: '玉佩', description: '', status: 'resolved', plantChapter: '第1章', resolveChapter: '第9章' },
      ],
    });
    const h = buildNovelContextHandlers({ novelId: 'n1', unboundMessage: unbound });
    const res: any = await h.getForeshadows();
    expect(mockForeshadowingsList).toHaveBeenCalledWith('n1');
    expect(res.count).toBe(2);
    expect(res.readOnly).toBe(true);
    expect(res.foreshadows[0]).toMatchObject({
      title: '旧伤疤', done: false, planted: '第3章', plantChapter: '第3章', planned: '第30章',
    });
    expect(res.foreshadows[1].done).toBe(true);
    const unboundH = buildNovelContextHandlers({ novelId: null, unboundMessage: unbound });
    await expect(unboundH.getForeshadows()).rejects.toThrow(unbound);
  });

  it('双书名号去重：裸书名与展示书名都只包一层', () => {
    expect(stripBookTitleMarks('《诡语者联盟》')).toBe('诡语者联盟');
    expect(stripBookTitleMarks('《《诡语者联盟》》')).toBe('诡语者联盟');
    expect(formatBookTitle('《诡语者联盟》')).toBe('《诡语者联盟》');
    expect(formatBookTitle('诡语者联盟')).toBe('《诡语者联盟》');
    expect(formatBookTitle('')).toBe('');
  });

  it('fetchFirstChapterContext：章数 + 首章摘录（按章号排序，不拿当前章冒充）', async () => {
    mockListChapters.mockResolvedValue({
      data: {
        chapters: [
          { id: 'c2', title: '第2章', chapter_number: 2, word_count: 10 },
          { id: 'c1', title: '第1章', chapter_number: 1, word_count: 10 },
        ],
      },
    });
    mockGetChapter.mockResolvedValue({ data: { content: '<p>首章开头。</p><p>第二段。</p>' } });
    const ctx = await fetchFirstChapterContext('n1');
    expect(ctx.chaptersCount).toBe(2);
    expect(ctx.firstChapterId).toBe('c1');
    expect(ctx.firstChapterExcerpt).toContain('首章开头');
    expect(mockGetChapter).toHaveBeenCalledWith('n1', 'c1');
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
    await expect(h.getForeshadows!()).rejects.toThrow('读不到真书伏笔库');
    expect(mockCharactersList).not.toHaveBeenCalled();
    expect(mockForeshadowingsList).not.toHaveBeenCalled();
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
    expect(chars.source).toBe('charactersApi.list + GET /relationships');
    const stats: any = await h.getStats!();
    expect(stats.totalWordCount).toBe(300);
    mockForeshadowingsList.mockResolvedValue({
      data: [{ id: 1, title: '旧伤疤', status: 'planted', plantChapter: '第3章', resolveChapter: '第30章' }],
    });
    const fore: any = await h.getForeshadows!();
    expect(mockForeshadowingsList).toHaveBeenCalledWith('n1');
    expect(fore.foreshadows[0]).toMatchObject({ title: '旧伤疤', planted: '第3章', planned: '第30章' });
  });
});
