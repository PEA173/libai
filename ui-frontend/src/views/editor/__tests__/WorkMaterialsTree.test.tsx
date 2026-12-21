// @vitest-environment jsdom
/**
* 左栏「作品资料」树定向测试（菜单合并线B 后 5 节点）：
* - per-type 归一化（人物 name/alias、世界观 name/rules、伏笔 camelCase、三层 snake_case）
* - 5 节点空态明示不造假、未加载徽标「—」；剧情日志/正文/人物速查节点已下线
* - 叶子点击复用现有入口（大纲面板 Tab / 人物速览+定位 / 沉淀新建）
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
normalizeWorldLeaf,
} from '../workMaterials';

const mocks = vi.hoisted(() => ({
outlinesList: vi.fn(),
worldList: vi.fn(),
itemsList: vi.fn(),
charactersList: vi.fn(),
foreshadowList: vi.fn(),
lifecycle: vi.fn(),
clientGet: vi.fn(),
ledgerOverview: vi.fn(),
syncOutline: vi.fn(),
}));

vi.mock('@/api/creative', () => ({
outlinesApi: { list: mocks.outlinesList, create: vi.fn(), update: vi.fn(), remove: vi.fn(), reorder: vi.fn()},
worldApi: { list: mocks.worldList, create: vi.fn(), update: vi.fn(), remove: vi.fn()},
charactersApi: { list: mocks.charactersList, create: vi.fn(), update: vi.fn(), remove: vi.fn()},
foreshadowingsApi: { list: mocks.foreshadowList, checkLifecycle: mocks.lifecycle},
creativeApi: { listItems: mocks.itemsList},
plotApi: { refine: vi.fn()},
characterGraph3DApi: { syncAnalysisToOutline: mocks.syncOutline, getGraph: vi.fn()},
}));
vi.mock('@/api/client', () => ({ default: { get: mocks.clientGet}}));
vi.mock('@/api/storyLedger', () => ({ storyLedgerApi: { overview: mocks.ledgerOverview}}));

const theme = getThemedColors(false);

function emptyAll() {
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
onOpenWorldTimeline: vi.fn(),
onOpenThreeTier: vi.fn(),
onOpenStateDelta: vi.fn(),
onPeekEntity: vi.fn(),
onCreateEntitySink: vi.fn(),
onJumpToOccurrence: vi.fn(),
...overrides,
};
render(
<App>
<WorkMaterialsTree
novelId="42"
active
theme={theme}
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
it('人物/世界观/伏笔 per-type 字段', () => {
expect(normalizeCharacterLeaf({ id: 1, name: '林玄', alias: '玄哥', description: '剑仙'}))
.toMatchObject({ label: '林玄', meta: '玄哥', detail: '剑仙'});
expect(normalizeWorldLeaf({ id: 2, name: '青云宗', category: '宗门势力', rules: '禁地'}))
.toMatchObject({ label: '青云宗', meta: '宗门势力', detail: '禁地'});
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
it('5 节点齐全（剧情日志/正文/速查已下线），未加载徽标为 — 不显示假 0，且不预拉数据', () => {
renderTree();
for (const title of ['大纲', '设定', '人物', '当前状态', '伏笔']) {
expect(screen.getByText(title)).toBeInTheDocument();
}
for (const gone of ['剧情日志', '人物详档', '正文', '人物速查']) {
expect(screen.queryByText(gone)).toBeNull();
}
expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(3);
expect(mocks.charactersList).not.toHaveBeenCalled();
// 大纲行条数常显：资料分段可见即拉一次大纲计数，其余节点仍懒加载
expect(mocks.outlinesList).toHaveBeenCalledTimes(1);
});

it('三图常驻直达：不展开节点可见，人物图谱/世界观地图/时间线点击直达，旧小字链接已删', async () => {
const h = renderTree();
// 未展开任何节点，三入口已在搜索框下方常驻可见
expect(screen.getByTestId('material-graph-entries')).toBeInTheDocument();
fireEvent.click(screen.getByTestId('material-graph-characters'));
expect(h.onOpenOutlinePanel).toHaveBeenCalledWith('character', { viewMode: 'canvas' });
fireEvent.click(screen.getByTestId('material-graph-map'));
expect(h.onOpenWorldTimeline).toHaveBeenCalledWith('map');
fireEvent.click(screen.getByTestId('material-graph-timeline'));
expect(h.onOpenWorldTimeline).toHaveBeenCalledWith('timeline');
expect(screen.getByText('人物图谱')).toBeInTheDocument();
expect(screen.getByText('世界观地图')).toBeInTheDocument();
expect(screen.getByText('时间线')).toBeInTheDocument();
// 单一入口：展开人物节点后不再有旧「人物关系图」小字链接
fireEvent.click(screen.getByTestId('material-node-characters'));
expect(await screen.findByText('暂无人物档案')).toBeInTheDocument();
expect(screen.queryByText('人物关系图')).toBeNull();
});

it('空作品：展开人物/伏笔/状态全是真空态', async () => {
renderTree();
fireEvent.click(screen.getByTestId('material-node-characters'));
expect(await screen.findByText('暂无人物档案')).toBeInTheDocument();
fireEvent.click(screen.getByTestId('material-node-foreshadow'));
expect(await screen.findByText(/暂无伏笔/)).toBeInTheDocument();
fireEvent.click(screen.getByTestId('material-node-state'));
expect(await screen.findByText(/暂无状态记录/)).toBeInTheDocument();
});

it('大纲合并（2026-12-21）：左栏只留一行点跳右栏，无三按钮无「+」，箭头展开三层细纲', async () => {
const h = renderTree();
// 条数常显（0 条真空）
expect(await screen.findByText('0')).toBeInTheDocument();
// 点大纲行直达右栏唯一管理页
fireEvent.click(screen.getByTestId('material-node-outline'));
expect(h.onOpenOutlinePanel).toHaveBeenCalledWith('outline');
// 左栏不再有重复按钮
expect(screen.queryByText('AI 生成大纲')).toBeNull();
expect(screen.queryByText('同步推演')).toBeNull();
expect(screen.queryByText('新增大纲')).toBeNull();
expect(screen.queryByLabelText('新建大纲')).toBeNull();
// 箭头展开只剩三层细纲入口
fireEvent.click(screen.getByLabelText('展开三层细纲'));
expect(await screen.findByText(/三层细纲（卷\/块）/)).toBeInTheDocument();
expect(screen.getByText(/章节细纲拆解（三层）/)).toBeInTheDocument();
});

it('叶子点击复用现有入口：设定分流 Tab、人物叶子进面板+速览钮、伏笔速览', async () => {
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

fireEvent.click(screen.getByTestId('material-node-characters'));
fireEvent.click(await screen.findByText('林玄'));
expect(h.onOpenOutlinePanel).toHaveBeenCalledWith('character');
fireEvent.click(screen.getByText('速览'));
expect(h.onPeekEntity).toHaveBeenCalledWith(
expect.objectContaining({ type: 'character', name: '林玄'}),
);
fireEvent.click(screen.getByText('定位'));
expect(h.onJumpToOccurrence).toHaveBeenCalledWith('林玄');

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
// 状态节点不参与搜索、不被搜索触发加载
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

it('状态一账一行合并可点，伏笔数不重复，待确认标出', async () => {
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
const row = await screen.findByText(/状态账 · 境界 1 · 伤势 1 · 道具 2（已损毁 1） · 实体 3 · 待确认 2/);
expect(row).toBeInTheDocument();
expect(screen.queryByText(/未回收伏笔/)).toBeNull();
expect(screen.getByText('待确认 2')).toBeInTheDocument();
fireEvent.click(row);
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
