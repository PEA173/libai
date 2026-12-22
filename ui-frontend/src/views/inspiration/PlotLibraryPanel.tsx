/**
* 剧情库面板（2026-12-21）：并入灵感暂存箱与编辑器素材箱，单一入口不另开页面。
* 入口按卡文类型（没冲突/没爽点/没过渡/人物没事干），可按题材/功能标签筛选搜索；
* 组合器跨类抽 2-3 张卡强制加一条限制条件。点卡片送进 AI 对话上下文（预填不自动发送）。
*/
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import { useMemo, useState} from 'react';
import { Alert, Button, Card, Empty, Input, Segmented, Select, Space, Tag, Typography, message} from 'antd';
import { MergeCellsOutlined, RobotOutlined, SearchOutlined} from '@ant-design/icons';
import {
ALL_FUNCTIONS,
PLOT_GENRES,
STUCK_META,
buildPlotCombo,
filterPlotCards,
genreById,
plotCardToPrompt,
type PlotCard,
type PlotCombo,
type StuckType,
} from './plotLibraryData';
import { useGlobalAIAssistantStore} from '../../stores/useGlobalAIAssistantStore';

const { Text, Paragraph} = Typography;

const CLICHE_LABEL: Record<number, { text: string; color: string}> = {
1: { text: '老套 1/5 · 较新鲜', color: 'green'},
2: { text: '老套 2/5 · 可用', color: 'lime'},
3: { text: '老套 3/5 · 需改造', color: 'gold'},
4: { text: '老套 4/5 · 必须改造', color: 'orange'},
5: { text: '老套 5/5 · 不改造不许用', color: 'red'},
};

export function sendPlotPromptToAssistant(prompt: string): boolean {
const store = useGlobalAIAssistantStore.getState();
store.setPendingPrompt(prompt);
store.setOpen(true);
return useGlobalAIAssistantStore.getState().pendingPrompt === prompt;
}

interface PlotLibraryPanelProps {
/** 编辑器素材箱等宿主可接管发送（关闭弹窗等）；不传则直接送统一 AI 面板 */
onSend?: (prompt: string) => void;
compact?: boolean;
}

export default function PlotLibraryPanel({ onSend, compact}: PlotLibraryPanelProps) {
const [stuck, setStuck] = useState<StuckType | 'all'>('all');
const [genreId, setGenreId] = useState<string | undefined>(undefined);
const [func, setFunc] = useState<string | undefined>(undefined);
const [keyword, setKeyword] = useState('');
const [combo, setCombo] = useState<PlotCombo | null>(null);
const [expandedId, setExpandedId] = useState<string | null>(null);

const cards = useMemo(
() =>
filterPlotCards({
genreId,
stuck: stuck === 'all'? undefined: stuck,
func,
keyword,
}),
[genreId, stuck, func, keyword],
);
const genre = genreId? genreById(genreId): undefined;

const send = (prompt: string) => {
if (onSend) {
onSend(prompt);
return;
}
if (sendPlotPromptToAssistant(prompt)) {
message.success('已送进 AI 对话，改好再发');
} else {
message.error('没送进去，请重试');
}
};

const renderCard = (card: PlotCard) => {
const g = genreById(card.genreId);
const expanded = expandedId === card.id;
const cliche = CLICHE_LABEL[card.cliche];
return (
<Card
key={card.id}
size="small"
style={{ width: '100%'}}
title={
<Space wrap size={6}>
<Text strong>{card.title}</Text>
<Tag color="geekblue">{g?.name}</Tag>
<Tag>{card.stage}</Tag>
<Tag color={cliche.color}>{cliche.text}</Tag>
</Space>
}
extra={
<Space size={4}>
<Button size="small" type="link" onClick={() => setExpandedId(expanded? null: card.id)}>
{expanded? '收起': '详情'}
</Button>
<Button size="small" type="primary" icon={<RobotOutlined />} onClick={() => send(plotCardToPrompt(card))}>
送进创作
</Button>
</Space>
}
>
<Space orientation="vertical" size={4} style={{ width: '100%'}}>
<Text>{card.conflict}</Text>
<Text type="secondary">爽点：{card.payoff} · 代价：{card.cost}</Text>
<Space wrap size={4}>
{card.functions.map((f) => (
<Tag key={f} color="purple">{f}</Tag>
))}
{card.stuck.map((s) => (
<Tag key={s}>{STUCK_META[s].label}</Tag>
))}
</Space>
{expanded && (
<Space orientation="vertical" size={2} style={{ width: '100%', marginTop: 4}}>
<Text type="secondary">前置条件：{card.precondition}</Text>
<Text type="secondary">谁想要什么：{card.want}</Text>
<Text type="secondary">阻力：{card.resistance}</Text>
<Text type="secondary">后续钩子：{card.hook}</Text>
<Text type="secondary">改造提示：{card.remix}</Text>
<Text type="secondary">与同类差异：{card.diff}</Text>
</Space>
)}
</Space>
</Card>
);
};

return (
<Space orientation="vertical" size="middle" style={{ width: '100%'}}>
<Alert
type="info"
showIcon
title="卡文时按问题找剧情：先选你卡在哪，再挑卡片送进创作。老套程度高的卡不改造不许用，改造靠换动机、加代价、加规则、换视角，不是换名词。"
description="覆盖 12 类题材（偏男频升级向，权谋/种田偏古言）；现言情感、职场、真科幻、电竞、灵异暂未覆盖，不硬凑。"
/>

<Segmented
value={stuck}
onChange={(v) => setStuck(v as StuckType | 'all')}
options={[
{ value: 'all', label: '全部'},
...(Object.keys(STUCK_META) as StuckType[]).map((k) => ({
value: k,
label: STUCK_META[k].label,
})),
]}
/>
{stuck!== 'all' && <Text type="secondary">{STUCK_META[stuck].hint}</Text>}

<Space wrap>
<Select
allowClear
placeholder="按题材"
style={{ width: 150}}
value={genreId}
onChange={setGenreId}
options={PLOT_GENRES.map((g) => ({ value: g.id, label: `${g.name}（${g.audience}）`}))}
/>
<Select
allowClear
showSearch
filterOption={pinyinFilterOption}
placeholder="按功能标签"
style={{ width: 150}}
value={func}
onChange={setFunc}
options={ALL_FUNCTIONS.map((f) => ({ value: f, label: f}))}
/>
<Input
allowClear
prefix={<SearchOutlined />}
placeholder="搜冲突、爽点、改造提示"
style={{ width: compact? 200: 260}}
value={keyword}
onChange={(e) => setKeyword(e.target.value)}
/>
<Button icon={<MergeCellsOutlined />} onClick={() => setCombo(buildPlotCombo())}>
组合器：跨类混搭
</Button>
<Text type="secondary">共 {cards.length} 张卡</Text>
</Space>

{genre && (
<Card size="small" title={`${genre.name}阶段链：走到哪步，下一步通常发生什么`}>
<Space orientation="vertical" size={4} style={{ width: '100%'}}>
<Text>{genre.chain.map((step, i) => `${i + 1}. ${step}`).join('　→　')}</Text>
<Text type="secondary">{genre.note}</Text>
</Space>
</Card>
)}

{combo && (
<Card
size="small"
title="组合器混搭方案"
extra={
<Space size={4}>
<Button size="small" onClick={() => setCombo(buildPlotCombo())}>换一组</Button>
<Button size="small" type="primary" icon={<RobotOutlined />} onClick={() => send(combo.prompt)}>
送进创作
</Button>
</Space>
}
>
<Space orientation="vertical" size={4} style={{ width: '100%'}}>
{combo.cards.map((card) => (
<Text key={card.id}>
{card.title}：{card.conflict}
</Text>
))}
<Text strong>强制限制条件：{combo.constraint}</Text>
<Paragraph type="secondary" style={{ marginBottom: 0}}>
混搭前先回答谁想要什么、阻力、代价、与同类差异，答不出就换一组。
</Paragraph>
</Space>
</Card>
)}

{cards.length === 0? (
<Empty description="没有符合的卡片，换个卡文类型或清掉筛选再试" />
): (
<Space orientation="vertical" size="small" style={{ width: '100%'}}>
{cards.map(renderCard)}
</Space>
)}
</Space>
);
}
