/**
* useAutoIncubation - AI 全自动孵化（真自动）
*
* 一次点击跑完所有步：生成 → 合同质检 → 不合格自动重生成（最多 3 次）→
* 自动写入对应阶段（不再手动「继续/采纳」）。重试耗尽仍不合格：写入但明示降级，
* 不假报完成。熔炼蓝图已覆盖的步直接落蓝图内容跳过生成，不与熔炼对话重复生成；
* 已有正式内容的步跳过；只有 AI 草稿未写入的步直接写入不重生成。
* 步骤合并：定位/书名/简介为一组（数据层仍三 key 顺序连跑）。
*/
import { useCallback, useEffect, useMemo, useRef, useState} from 'react';
import type { IncubationProject, IncubationStageKey} from '@/types/incubation';
import type { useAutoSaveIncubation} from '@/hooks/useAutoSaveIncubation';
import { generateStage, type GenerateStageResult} from '@/api/incubate';
import { buildIncubateContext} from '@/utils/incubationContext';
import { adoptAiResult} from '@/utils/incubationAdopt';
import type { RoutedStage} from '@/lib/deconDimensions';
import { useCardPoolStore} from '@/stores/useCardPoolStore';
import { useFusionStore} from '@/stores/useFusionStore';

export const AUTO_STEP_ORDER: IncubationStageKey[] = [
'category', 'title', 'intro', 'world', 'gold_finger', 'characters', 'outline',
];
export const SHORT_AUTO_STEP_ORDER: IncubationStageKey[] = [
'category', 'title', 'intro', 'characters', 'outline',
];
/** UI 合并组：定位·书名·简介一组，不再拆成三步摆给用户 */
export const AUTO_STEP_GROUPS: { label: string; stages: IncubationStageKey[]}[] = [
{ label: '定位 · 书名 · 简介', stages: ['category', 'title', 'intro']},
{ label: '世界观', stages: ['world']},
{ label: '金手指', stages: ['gold_finger']},
{ label: '核心人设', stages: ['characters']},
{ label: '主线大纲', stages: ['outline']},
];
export const SHORT_AUTO_STEP_GROUPS: { label: string; stages: IncubationStageKey[]}[] = [
{ label: '定位 · 标题 · 导语', stages: ['category', 'title', 'intro']},
{ label: '核心人设与冲突', stages: ['characters']},
{ label: '节拍与反转大纲', stages: ['outline']},
];

export type AutoIncubationStatus = 'idle' | 'running' | 'paused' | 'done';
export type AutoStepOutcome = 'done' | 'degraded' | 'fusion' | 'skipped';
export interface AutoStepInfo { outcome: AutoStepOutcome; issues: string[]; attempts: number}

export interface AutoIncubationState {
status: AutoIncubationStatus;
currentIndex: number;
results: Partial<Record<IncubationStageKey, GenerateStageResult>>;
stepInfo: Partial<Record<IncubationStageKey, AutoStepInfo>>;
error: string | null;
}

interface UseAutoIncubationOptions {
project: IncubationProject;
autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

const MAX_ATTEMPTS = 3;

function genVersionId(): string {
return `av_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

export function formatStageResult(_stage: IncubationStageKey, r: GenerateStageResult): string {
if (r.text) return r.text;
if (r.fields) {
return Object.entries(r.fields)
.filter(([, v]) => v && v.trim())
.map(([k, v]) => `${k}：${v}`)
.join('\n');
}
return '';
}

/** 熔炼蓝图对某步的覆盖文本（有则不重复生成） */
function fusionCover(stage: IncubationStageKey): string {
const bp = useFusionStore.getState().blueprint;
if (!bp) return '';
const map: Partial<Record<IncubationStageKey, string>> = {
world: bp.worldview,
gold_finger: bp.pleasure_mechanism,
characters: bp.characters,
outline: [bp.main_conflict, bp.plot_framework].filter(Boolean).join('\n'),
};
const t = (map[stage] || '').trim();
return t.length >= 40? t: '';
}

export function useAutoIncubation({ project, autoSave}: UseAutoIncubationOptions) {
const [state, setState] = useState<AutoIncubationState>({
status: 'idle', currentIndex: -1, results: {}, stepInfo: {}, error: null,
});
const cancelRef = useRef(false);
const runningRef = useRef(false);
const latestRef = useRef({
ai_content: project.ai_content,
ai_versions: project.ai_versions,
user_versions: project.user_versions,
stage_contents: project.stage_contents,
blueprint: project.blueprint,
});
useEffect(() => {
if (runningRef.current) return; // 运行中以本地最新为准，防旧闭包覆盖
latestRef.current = {
ai_content: project.ai_content,
ai_versions: project.ai_versions,
user_versions: project.user_versions,
stage_contents: project.stage_contents,
blueprint: project.blueprint,
};
}, [project.ai_content, project.ai_versions, project.user_versions, project.stage_contents, project.blueprint]);
const addGenerationRecord = useCardPoolStore((s) => s.addGenerationRecord);
const activeStepOrder = project.blueprint?.story_length === 'short'
? SHORT_AUTO_STEP_ORDER: AUTO_STEP_ORDER;

const snapshot = useCallback((): IncubationProject => ({
...project,
ai_content: latestRef.current.ai_content,
ai_versions: latestRef.current.ai_versions,
user_versions: latestRef.current.user_versions,
stage_contents: latestRef.current.stage_contents,
blueprint: latestRef.current.blueprint,
}), [project]);

/** 该步是否已有正式内容（已写入阶段/蓝图）→ 跳过不覆盖 */
const hasAdopted = useCallback((stage: IncubationStageKey): boolean => {
const l = latestRef.current;
if (String((l.ai_content as any)?.[stage]?.accepted || '').trim()) return true;
const sc: any = (l.stage_contents as any)?.[stage]?? {};
if (String(sc.draft || '').trim()) return true;
if (sc.fields && Object.values(sc.fields).some((v) => String(v || '').trim())) return true;
const bp: any = l.blueprint?? {};
if (stage === 'title') return Boolean(String(bp.title || '').trim());
if (stage === 'intro') return Boolean(String(bp.intro || bp.lead || '').trim());
if (stage === 'category') return Boolean(String(bp.category || '').trim() && (bp.core_genres?.length || bp.key_tags?.length));
return false;
}, []);

/** 把结果自动写入阶段并同步 latestRef（下一步上下文读最新） */
const writeResult = useCallback((stage: IncubationStageKey, res: GenerateStageResult, content: string): string[] => {
const l = latestRef.current;
const version = { id: genVersionId(), action: 'auto_incubate', content, created_at: new Date().toISOString()};
const ai_content = {
...l.ai_content,
[stage]: {...(l.ai_content as any)[stage], generated: content, generated_fields: res.fields?? {}},
};
const ai_versions = {
...l.ai_versions,
[stage]: [...((l.ai_versions as any)?.[stage]?? []), version],
};
latestRef.current = {...l, ai_content, ai_versions};
autoSave.schedule({ ai_content, ai_versions} as any, { flush: true});
const { written} = adoptAiResult({
project: snapshot(), stage, content, fields: res.fields, source: 'adopt_ai', autoSave,
});
// 同步 latest 的阶段/蓝图镜像，供下一步上下文与 hasAdopted
const cur = latestRef.current;
const sc: any = {...(cur.stage_contents as any)};
const bp: any = {...(cur.blueprint as any)};
if (stage === 'title') { bp.title = content.replace(/[《》]/g, ''); sc.title = {...sc.title, draft: bp.title};}
else if (stage === 'intro') { bp.intro = content; if (bp.story_length === 'short') bp.lead = content; sc.intro = {...sc.intro, draft: content};}
else if (res.fields && Object.keys(res.fields).length) {
sc[stage] = {...sc[stage], fields: {...(sc[stage]?.fields?? {}),...res.fields}};
if (stage === 'category') {
if (res.fields.category &&!bp.category) bp.category = res.fields.category;
const split = (s?: string) => (s || '').split(/[、，,/\s]+/).map((x) => x.trim()).filter(Boolean);
if (!bp.core_genres?.length) bp.core_genres = split(res.fields.core_genres || res.fields.genres);
if (!bp.key_tags?.length) bp.key_tags = split(res.fields.key_tags || res.fields.tags);
}
} else {
sc[stage] = {...sc[stage], draft: content};
}
latestRef.current = {
...cur,
stage_contents: sc,
blueprint: bp,
ai_content: {...cur.ai_content, [stage]: {...(cur.ai_content as any)[stage], accepted: content}},
};
void addGenerationRecord({
kind: 'auto_incubate', project_id: project.project_id,
input: `全自动孵化：${stage}`, output: content.slice(0, 200),
});
return written;
}, [autoSave, snapshot, addGenerationRecord, project.project_id]);

const setStep = useCallback((stage: IncubationStageKey, info: AutoStepInfo, res?: GenerateStageResult) => {
setState((s) => ({
...s,
stepInfo: {...s.stepInfo, [stage]: info},
results: res? {...s.results, [stage]: res}: s.results,
}));
}, []);

/** 单步：已有正式内容跳过 / 熔炼蓝图覆盖落盘 / 生成+质检重试+自动写入 */
const runStep = useCallback(async (stage: IncubationStageKey, index: number, force = false): Promise<boolean> => {
setState((s) => ({...s, status: 'running', currentIndex: index, error: null}));
if (!force && hasAdopted(stage)) {
setStep(stage, { outcome: 'skipped', issues: [], attempts: 0});
return true;
}
if (!force) {
const cover = fusionCover(stage);
if (cover) {
const res: GenerateStageResult = { stage, text: cover, quality: { passed: true, issues: [], degraded: false}};
writeResult(stage, res, cover);
setStep(stage, { outcome: 'fusion', issues: [], attempts: 0}, res);
return true;
}
// 只有 AI 草稿未写入：直接写入，不重复生成
const gen = String((latestRef.current.ai_content as any)?.[stage]?.generated || '').trim();
if (gen) {
const res: GenerateStageResult = {
stage, text: gen,
fields: (latestRef.current.ai_content as any)?.[stage]?.generated_fields,
};
const written = writeResult(stage, res, gen);
setStep(stage, {
outcome: written.length? 'done': 'degraded',
issues: written.length? []: ['草稿未能解析出可写入字段，已留草稿'],
attempts: 0,
}, res);
return true;
}
}
let best: { res: GenerateStageResult; issues: string[]; attempts: number} | null = null;
for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
if (cancelRef.current) return false;
const baseCtx = buildIncubateContext(snapshot() as any, stage as RoutedStage);
const fusionState = useFusionStore.getState();
const fusionLines: string[] = [];
if (fusionState.session) {
const picked = (fusionState.session.assets?? []).filter((a) => a.selected).slice(0, 8);
if (picked.length) {
fusionLines.push(
`\n` +
picked.map((a, i) => `${i + 1}. [${a.source_work_title || '灵感'}] ${String(a.modified_content || a.content || '').slice(0, 140)}`).join('\n'),
);
}
}
if (fusionState.blueprint) {
const bp = fusionState.blueprint;
const parts = [
bp.positioning && `商业定位：${bp.positioning}`,
bp.story_core && `故事核心：${bp.story_core}`,
bp.main_conflict && `核心冲突：${bp.main_conflict}`,
bp.opening_hook && `开篇钩子：${bp.opening_hook}`,
bp.pleasure_mechanism && `爽点机制：${bp.pleasure_mechanism}`,
].filter(Boolean);
if (parts.length) fusionLines.push(`\n${parts.join('\n')}`);
}
const ctx = fusionLines.length
? {...baseCtx, sources_text: [fusionLines.join('\n\n'), baseCtx.sources_text].filter(Boolean).join('\n\n')}
: baseCtx;
const res = await generateStage(stage, ctx);
if (cancelRef.current) return false;
if (!res) continue; // 服务失败也自动重试，耗尽才停并说清
const issues = res.quality?.issues?? (res.degraded? ['本步为降级产出']: []);
if (!best || issues.length < best.issues.length) best = { res, issues, attempts: attempt};
if (res.quality?.passed || issues.length === 0) break;
}
if (!best) {
setState((s) => ({
...s, status: 'paused', currentIndex: index,
error: `「${stage}」连续 ${MAX_ATTEMPTS} 次生成失败（AI 服务不可用或超时），已停在这一步，点继续重试`,
}));
return false;
}
const content = formatStageResult(stage, best.res);
if (!content.trim()) {
setState((s) => ({...s, status: 'paused', currentIndex: index, error: `「${stage}」生成为空，已停在这一步，点继续重试`}));
return false;
}
const written = writeResult(stage, best.res, content);
const issues = [...best.issues];
if (!written.length) issues.push('未能解析出可写入字段，原文已留草稿');
setStep(stage, {
outcome: issues.length? 'degraded': 'done',
issues, attempts: best.attempts,
}, best.res);
return true;
}, [hasAdopted, writeResult, setStep, snapshot]);

const runFrom = useCallback(async (startIndex: number) => {
if (runningRef.current) return;
runningRef.current = true;
cancelRef.current = false;
try {
for (let i = startIndex; i < activeStepOrder.length; i++) {
const ok = await runStep(activeStepOrder[i], i);
if (!ok || cancelRef.current) {
setState((s) => ({...s, status: 'paused'}));
return;
}
}
setState((s) => ({...s, status: 'done', currentIndex: -1}));
} finally {
runningRef.current = false;
}
}, [runStep, activeStepOrder]);

/** 开始：一次跑完；已完成步跳过。全部完成时再点 = 全部重新生成 */
const start = useCallback(() => {
if (activeStepOrder.every((st) => hasAdopted(st))) {
// 全部重跑：清 accepted 标记让每步强制生成（正式内容会被新结果覆盖，版本留痕）
void (async () => {
if (runningRef.current) return;
runningRef.current = true;
cancelRef.current = false;
try {
for (let i = 0; i < activeStepOrder.length; i++) {
const ok = await runStep(activeStepOrder[i], i, true);
if (!ok || cancelRef.current) { setState((s) => ({...s, status: 'paused'})); return;}
}
setState((s) => ({...s, status: 'done', currentIndex: -1}));
} finally { runningRef.current = false;}
})();
return;
}
void runFrom(0);
}, [activeStepOrder, hasAdopted, runFrom, runStep]);

const pause = useCallback(() => {
cancelRef.current = true;
setState((s) => (s.status === 'running'? {...s, status: 'paused', error: '已手动暂停，点继续从这一步接着跑'}: s));
}, []);

const resume = useCallback(() => {
void runFrom(Math.max(0, state.currentIndex));
}, [state.currentIndex, runFrom]);

const regenerate = useCallback((stage: IncubationStageKey) => {
if (runningRef.current) return;
const idx = activeStepOrder.indexOf(stage);
if (idx < 0) return;
const prev = state.status;
runningRef.current = true;
cancelRef.current = false;
void runStep(stage, idx, true)
.then((ok) => { if (ok) setState((s) => ({...s, status: prev === 'running'? 'done': prev, error: null}));})
.finally(() => { runningRef.current = false;});
}, [runStep, state.status, activeStepOrder]);

return useMemo(
() => ({ state, start, pause, resume, regenerate}),
[state, start, pause, resume, regenerate],
);
}

export type UseAutoIncubationReturn = ReturnType<typeof useAutoIncubation>;
