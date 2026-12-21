/** @vitest-environment jsdom */
/**
* P0 线 C：分数口径明示 / 平台详情可达 / 上下文按作品记忆。
* 渲染级验句段无对白不评分与平台未设引导；其余源码级钉口径。
*/
import { describe, it, expect, vi} from 'vitest';
import { render, screen, fireEvent, waitFor} from '@testing-library/react';
import { readFileSync} from 'node:fs';
import { resolve} from 'node:path';
import { MicroAestheticDrawer} from '../MicroAestheticDrawer';
import { PlatformPresetDropdown} from '../PlatformPresetDropdown';

const preset = {
presetId: 'fanqie_burst',
name: '番茄爆款流',
badge: '番茄',
targetPlatform: 'fanqie',
corePhilosophy: '快节奏',
openingGoldenRule: '前三章立冲突',
chapterPacingQuota: '每章一爽点',
structureBlueprint: ['第1章冲突'],
microRules: [],
systemPromptFragment: '',
};

vi.mock('@/api/client', () => ({
// 与真 client 一致：拦截器已解包，拿到的是 {code,message,data} 信封
unwrapData: (resp: any) => resp?.data?.data ?? resp?.data,
client: {
post: vi.fn((url: string) => {
if (url.includes('/platform-presets/apply')) {
return Promise.resolve({ code: 200, message: 'success', data: { ...preset, persisted: true } });
}
return Promise.resolve({
code: 0,
data: {
aesthetic_score: null,
score_status: 'insufficient_data',
level: 'unscored',
dialogue_analysis: {
warnings: [],
active_character_count: 0,
dialogue_total: 0,
pair_comparisons: [],
data_status: 'insufficient_dialogue',
},
syntax_analysis: { isomorphic_clusters: [], isomorphism_rate: 0},
leading_echo_analysis: { leading_echo_clusters: [], abnormal_freq_openers: {}},
warnings: [],
actionable_suggestions: [],
},
});
}),
get: vi.fn((url: string) => {
if (url.includes('/active')) return Promise.resolve({ code: 200, message: 'success', data: null});
return Promise.resolve({ code: 200, message: 'success', data: { presets: [preset]}});
}),
},
}));

describe('P0-C 句段节奏无对白不评分', () => {
it('无对白时明示不评分，不判性格反差、不给满分', async () => {
render(<MicroAestheticDrawer open onClose={() => {}} chapterContent="他推门而入。雨停了。" />);
await waitFor(() => {
expect(screen.queryByText(/数据不足，不评分/)).not.toBeNull();
});
expect(screen.queryByText(/性格反差明显/)).toBeNull();
expect(screen.queryByText(/100 \/ 100/)).toBeNull();
expect(screen.queryByText(/不可直接比较/)).not.toBeNull();
});
});

describe('P0-C 平台未设引导与详情可达（compact）', () => {
it('compact 态详情钮可达，未设时引导点选且能看详情再选', async () => {
render(<PlatformPresetDropdown novelId={42} />);
await waitFor(() => {
expect(screen.queryByText(/平台未设 · 点选/)).not.toBeNull();
});
fireEvent.click(screen.getByLabelText('查看平台预设详情'));
await waitFor(() => {
expect(screen.queryByText(/还没选目标平台/)).not.toBeNull();
});
fireEvent.click(screen.getByText('看详情'));
await waitFor(() => {
expect(screen.queryByText(/黄金开篇准则/)).not.toBeNull();
});
expect(screen.queryByText('选为本书平台')).not.toBeNull();
});

it('选平台真落库：后端回 persisted 时报成功、按钮换名并记住（回归：曾多读一层误报未落库）', async () => {
localStorage.clear();
render(<PlatformPresetDropdown novelId={42} />);
await waitFor(() => {
expect(screen.queryByText(/平台未设 · 点选/)).not.toBeNull();
});
fireEvent.click(screen.getByLabelText('查看平台预设详情'));
await waitFor(() => {
expect(screen.queryByText('选为本书平台')).not.toBeNull();
});
fireEvent.click(screen.getByText('选为本书平台'));
await waitFor(() => {
expect(screen.queryByText(/本书已切换至/)).not.toBeNull();
});
expect(screen.queryByText(/切换未落库/)).toBeNull();
expect(localStorage.getItem('lzh_platform_preset_42')).toBe('fanqie_burst');
});
});

describe('P0-C 分数口径与上下文口径（源码级）', () => {
const read = (rel: string) => readFileSync(resolve(__dirname, rel), 'utf-8');

it('审稿弹窗无 SABC 硬映射，无分明示未评分', () => {
const src = read('../EditorToolbar.tsx');
expect(src).not.toContain('derivedGrade');
expect(src).toContain('未评分');
expect(src).toContain('不可直接比较');
});

it('体检条明示启发式口径', () => {
const src = read('../EditorHealthStrip.tsx');
expect(src).toContain('启发式');
expect(src).toContain('不可直接比较');
});

it('上下文开关按作品记忆、默认关；非正文默认接通', () => {
const editor = read('../ChapterEditor.tsx');
expect(editor).toContain('lzh_editor_context_${name}_${activeNovelId');
expect(editor).toContain("return v !== null ? v === 'true' : false;");
const bar = read('../components/ContextLinkBar.tsx');
expect(bar).toContain('非正文上下文默认接通');
expect(bar).toContain('按本书记忆');
const inline = read('../hooks/useInlineAI.ts');
expect(inline).toContain('resolveCanonicalContext');
expect(inline).not.toContain('contextEnabled? (canonicalContext?? null): null');
});
});
