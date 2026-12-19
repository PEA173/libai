// @vitest-environment jsdom
/**
* 左栏「作品资料」树定向测试（编辑器优化 A）：
* - per-type 归一化（人物 name/alias、世界观 name/rules、伏笔 camelCase、三层 snake_case）
* - 8 节点空态明示不造假、未加载徽标「—」
* - 叶子点击复用现有入口（大纲面板 Tab / 时间线 / 速览 / 沉淀新建）
* - 搜索全量加载 + 命中展开；单路失败只坏该节点可重试
* - OutlineManagementPanel 受控 Tab + 新建信号 + 卡片归一化
*/
import { describe, it, expect, vi, beforeEach} from 'vitest';
import { render, screen, fireEvent, waitFor} from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App} from 'antd';
import WorkMaterialsTree from '../WorkMaterialsTree';
import OutlineManagementPanel from '../OutlineManagementPanel';
import { getThemedColors} from '../editorTypes';
import {
classifyWorldTab,
extractList,
normalizeCharacterLeaf,
normalizeForeshadowLeaf,
normalizePanelItem,
normalizeThreeTierVolumes,
normalizeTimelineLeaf,
normalizeWorldLeaf,
} from '../workMaterials';

const mocks = vi.hoisted(() => ({
timelineList: vi.fn(),
outlinesList: vi.fn(),
worldList: vi.fn(),
itemsList: vi.fn(),
charactersList: vi.fn(),
foreshadowList: vi.fn(),
lifecycle: vi.fn(),
clientGet: vi.fn(),
ledgerOverview: vi.fn(),
}));

vi.mock('@/api/creative', () => ({
timelineApi: { list: mocks.timelineList},
outlinesApi: { list: mocks.outlinesList, create: vi.fn(), update: vi.fn(), remove: vi.fn(), reorder: vi.fn()},
worldApi: { list: mocks.worldList, create: vi.fn(), update: vi.fn(), remove: vi.fn()},
charactersApi: { list: mocks.charactersList, create: vi.fn(), update: vi.fn(), remove: vi.fn()},
foreshadowingsApi: { list: mocks.foreshadowList, checkLifecycle: mocks.lifecycle},
creativeApi: { listItems: mocks.itemsList},
plotApi: { refine: vi.fn()},
characterGraph3DApi: { syncAnalysisToOutline: vi.fn(), getGraph: vi.fn()},
}));
vi.mock('@/api/client', () => ({ default: { get: mocks.clientGet}}));
vi.mock('@/api/storyLedger', () => ({ storyLedgerApi: { overview: mocks.ledgerOverview}}));

const theme = getThemedColors(false);

function emptyAll() {
mocks.timelineList.mockResolvedValue({ code: 0, data: []});
mocks.outlinesList.mockResolvedValue({ code: 0, data: []});
mocks.worldList.mockResolvedValue({ code: 0, data: []});
mocks.itemsList.mockResolvedValue({ code: 0, data: []});
mocks.charactersList.mockResolvedValue({ code: 0, data: []});
mocks.foreshadowList.mockResolvedValue({ code: 0, data: []});
mocks.lifecycle.mockResolvedValue({ code: 0, data: { score: 100, dormant_count: 0}});
mocks.clientGet.mockResolvedValue({
code: 0,
data: { current_realms: {}, active_injuries: [], inventory_ledger: {}, volumes: []},
});
mocks.ledgerOverview.mockResolvedValue({
scope_key: 'novel:42', entities: 0, facts: 0, events: 0,
foreshadows_open: 0, knowledge: 0, resources: 0, pending_changes: 0, stale_facts: 0,
});
}

function renderTree(overrides: Record<string, any> = {}) {
const handlers = {
onOpenOutlinePanel: vi.fn(),
onOpenTimeline: vi.fn(),
onOpenThreeTier: vi.fn(),
onOpenStateDelta: vi.fn(),
onPeekEntity: vi.fn(),
onCreateEntitySink: vi.fn(),
onJumpToOccurrence: vi.fn(),
onShowChapters: vi.fn(),
onAddChapter: vi.fn(),
onSelectChapter: vi.fn(),
...overrides,
};
render(
<App>
<WorkMaterialsTree
novelId="42"
active
theme={theme}
chapters={[
{ key: 'c1', index: 1, title: '开局', wordCount: 2000, summary: '主角登场'},
{ key: 'c2', index: 2, title: '转折', wordCount: 3000, summary: ''},
]}
currentChapterId="c1"
currentChapterIndex={1}
{...handlers}
/>
</App>,
);
return handlers;
}

beforeEach(() => {
// antd responsiveObserver 依赖 window.matchMedia，jsdom 未实现
(window as any).matchMedia = (query: string) => ({
matches: false,
media: query,
onchange: null,
addListener: () => {},
removeListener: () => {},
addEventListener: () => {},
removeEventListener: () => {},
dispatchEvent: () => false,
});
vi.clearAllMocks();
localStorage.clear();
emptyAll();
});

describe('workMaterials 归一化', () => {
it('人物/世界观/时间线/伏笔 per-type 字段', () => {
expect(normalizeCharacterLeaf({ id: 1, name: '林玄', alias: '玄哥', description: '剑仙'}))
.toMatchObject({ label: '林玄', meta: '玄哥', detail: '剑仙'});
expect(normalizeWorldLeaf({ id: 2, name: '青云宗', category: '宗门势力', rules: '禁地'}))
.toMatchObject({ label: '青云宗', meta: '宗门势力', detail: '禁地'});
expect(normalizeTimelineLeaf({ id: 3, title: '万道大典', timeLabel: '开元三年', chapter: '5', importance: 'high'}).meta)
.toBe('开元三年｜第5章｜重要');
// 伏笔 camelCase（后端 _convert_list_to_camel_case）
expect(normalizeForeshadowLeaf({ id: 4, title: '玉佩', status: 'planted', plantChapter: '1', resolveChapter: '30'}).meta)
.toBe('已埋｜埋于第1章｜回收第30章');
// 伏笔 snake_case 也能吃
expect(normalizeForeshadowLeaf({ id: 4, title: '玉佩', status: 'resolved', plant_chapter: '1'}).meta)
.toContain('已回收');
});

it('三层细纲 snake_case 卷归一化 + 世界观 Tab 分流同面板口径', () => {
const vols = normalizeThreeTierVolumes({
volumes: [{ volume_index: 1, volume_title: '第一卷', chunks: [{ chapters: [{}, {}]}]}],
});
expect(vols[0]).toMatchObject({ label: '第一卷', meta: '块 1｜章 2'});
expect(classifyWorldTab({ category: '地理据点'})).toBe('geography');
expect(classifyWorldTab({ category: '宗门势力'})).toBe('factions');
expect(classifyWorldTab({ category: '法则体系'})).toBe('world');
});

it('面板卡片归一化：人物/世界观不再空白', () => {
expect(normalizePanelItem('character', { id: 1, name: '林玄', alias: '主角', description: '小传'}))
.toMatchObject({ title: '林玄', content: '小传', tags: '主角'});
expect(normalizePanelItem('world', { id: 2, name: '天道', category: '法则', rules: '九重'}))
.toMatchObject({ title: '天道', content: '九重', category: '法则'});
expect(extractList({ code: 0, data: [1]})).toEqual([1]);
expect(extractList({ code: 0, data: null})).toBeNull();
});
});

describe('WorkMaterialsTree', () => {
it('8 节点齐全，未加载徽标为 — 不显示假 0，且不预拉数据', () => {
renderTree();
for (const title of ['剧情日志', '大纲', '设定', '人物详档', '正文', '当前状态', '人物速查', '伏笔']) {
expect(screen.getByText(title)).toBeInTheDocument();
}
expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(5);
expect(screen.getByText('2 章')).toBeInTheDocument();
expect(mocks.charactersList).not.toHaveBeenCalled();
expect(mocks.outlinesList).not.toHaveBeenCalled();
});

it('空作品：展开人物/伏笔/状态全是真空态', async () => {
renderTree();
fireEvent.click(screen.getByTestId('material-node-characters'));
expect(await screen.findByText('暂无人物档案')).toBeInTheDocument();
fireEvent.click(screen.getByTestId('material-node-foreshadow'));
expect(await screen.findByText(/暂无伏笔/)).toBeInTheDocument();
fireEvent.click(screen.getByTestId('material-node-state'));
expect(await screen.findByText(/暂无状态记录/)).toBeInTheDocument();
fireEvent.click(screen.getByTestId('material-node-log'));
expect(await screen.findByText(/暂无剧情事件/)).toBeInTheDocument();
});

it('叶子点击复用现有入口：设定分流 Tab、速查速览、伏笔速览', async () => {
mocks.worldList.mockResolvedValue({
code: 0,
data: [{ id: 9, name: '青云宗', category: '宗门势力', description: '正道'}],
});
mocks.charactersList.mockResolvedValue({
code: 0,
data: [{ id: 7, name: '林玄', alias: '玄哥', personality: '隐忍', description: '剑仙'}],
});
mocks.foreshadowList.mockResolvedValue({
code: 0,
data: [{ id: 5, title: '玉佩之谜', status: 'planted', plantChapter: '1', description: '来历不明'}],
});
const h = renderTree();

fireEvent.click(screen.getByTestId('material-node-world'));
fireEvent.click(await screen.findByText('青云宗'));
expect(h.onOpenOutlinePanel).toHaveBeenCalledWith('factions');

fireEvent.click(screen.getByTestId('material-node-quick'));
fireEvent.click(await screen.findByText('林玄'));
expect(h.onPeekEntity).toHaveBeenCalledWith(
expect.objectContaining({ type: 'character', name: '林玄'}),
);

fireEvent.click(screen.getByTestId('material-node-foreshadow'));
fireEvent.click(await screen.findByText('玉佩之谜'));
expect(h.onPeekEntity).toHaveBeenCalledWith(
expect.objectContaining({ type: 'foreshadow', name: '玉佩之谜'}),
);
expect(screen.getByText('未回收 1')).toBeInTheDocument();
});

it('搜索触发全量加载并展开命中节点，无命中明示', async () => {
mocks.charactersList.mockResolvedValue({
code: 0,
data: [{ id: 7, name: '林玄', alias: '', description: ''}],
});
renderTree();
fireEvent.change(screen.getByLabelText('搜索作品资料'), { target: { value: '林玄'}});
await waitFor(() => expect(mocks.outlinesList).toHaveBeenCalled());
expect(await screen.findAllByText('林玄')).not.toHaveLength(0);
expect(screen.getAllByText('无匹配').length).toBeGreaterThan(0);
// 06 不参与搜索、不被搜索触发加载
expect(mocks.ledgerOverview).not.toHaveBeenCalled();
});

it('单路失败只坏该节点，可重试恢复', async () => {
mocks.charactersList.mockRejectedValueOnce(new Error('boom'));
renderTree();
fireEvent.click(screen.getByTestId('material-node-characters'));
expect(await screen.findByText('人物档案加载失败')).toBeInTheDocument();
mocks.charactersList.mockResolvedValue({
code: 0,
data: [{ id: 7, name: '林玄', alias: '', description: ''}],
});
fireEvent.click(screen.getByText('点击重试'));
expect(await screen.findByText('林玄')).toBeInTheDocument();
});

it('06 两套账分行标注不合并计数，待确认标出', async () => {
mocks.clientGet.mockResolvedValue({
code: 0,
data: {
current_realms: { 林玄: '筑基'},
active_injuries: [{ from_chapter: 1, injury: '骨折'}],
inventory_ledger: { 玉佩: { status: 'held'}, 符箓: { status: 'consumed'}},
},
});
mocks.ledgerOverview.mockResolvedValue({
scope_key: 'novel:42', entities: 3, facts: 5, events: 2,
foreshadows_open: 1, knowledge: 0, resources: 0, pending_changes: 2, stale_facts: 0,
});
const h = renderTree();
fireEvent.click(screen.getByTestId('material-node-state'));
expect(await screen.findByText(/境界锚点 1（物理增量）/)).toBeInTheDocument();
expect(screen.getByText(/道具账 2（已损毁 1）/)).toBeInTheDocument();
expect(screen.getByText(/状态账：实体 3 · 未回收伏笔 1 · 待确认变更 2/)).toBeInTheDocument();
expect(screen.getByText('待确认 2')).toBeInTheDocument();
fireEvent.click(screen.getByText(/境界锚点 1/));
expect(h.onOpenStateDelta).toHaveBeenCalled();
});
});

describe('OutlineManagementPanel 受控 Tab', () => {
it('受控 activeTab 切换 + 新建信号打开新增弹窗 + 人物卡片不空白', async () => {
mocks.charactersList.mockResolvedValue({
code: 0,
data: [{ id: 7, name: '林玄', alias: '主角', description: '身负仇怨的剑仙'}],
});
const onTab = vi.fn();
const onHandled = vi.fn();
const { rerender} = render(
<App>
<OutlineManagementPanel
novelId="42"
theme={theme}
isDark={false}
activeTab="character"
onActiveTabChange={onTab}
/>
</App>,
);
// 人物卡片标题来自 name 归一化（此前读 title 恒空白）
expect(await screen.findByText('林玄')).toBeInTheDocument();

rerender(
<App>
<OutlineManagementPanel
novelId="42"
theme={theme}
isDark={false}
activeTab="world"
onActiveTabChange={onTab}
createRequestSignal={1}
onCreateRequestHandled={onHandled}
/>
</App>,
);
await waitFor(() => {
expect(document.querySelector('.ant-modal-title')?.textContent || '').toContain('新增');
});
expect(onHandled).toHaveBeenCalled();
});
});
