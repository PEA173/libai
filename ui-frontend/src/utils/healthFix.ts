/**
* 本地体检「一键修复」的纯函数层。
*
* 原则：只把有问题的段落送模型定向改，不整章重写；
* 改完逐段对比预览，用户采纳才拼回正文。
* 本模块不发请求、不碰编辑器，方便单测。
*/
import {
AI_CLICHE_PHRASES,
LOCAL_REDLINE_WORDS,
type LocalProseMetrics,
} from './localProseMetrics';

export interface HealthFixIssue {
kind: 'cliche' | 'redline' | 'dense' | 'burstiness' | 'dialogue';
label: string;
}

export interface HealthFixParagraph {
/** 在原文段落数组中的下标 */
index: number;
before: string;
reasons: string[];
}

export interface HealthFixPlan {
issues: HealthFixIssue[];
paragraphs: HealthFixParagraph[];
/** 原文按段切分（保留空段，拼回时不丢结构） */
allParagraphs: string[];
}

const DENSE_LIMIT = 180;
/** 一次最多送几段，避免一次调用太长、模型改串 */
export const HEALTH_FIX_MAX_PARAGRAPHS = 8;

function effectiveLen(s: string): number {
return (s.match(/[\u4e00-\u9fa5A-Za-z0-9]/g) || []).length;
}

/** 体检结果里哪些算「有问题、值得一键修复」 */
export function collectHealthIssues(m: LocalProseMetrics): HealthFixIssue[] {
const issues: HealthFixIssue[] = [];
if (m.humanScore === null) return issues;
if (m.clicheTotalCount > 0) {
issues.push({ kind: 'cliche', label: `AI 套话 ${m.clicheTotalCount} 处`});
}
if (m.redlineTotalCount > 0) {
issues.push({ kind: 'redline', label: `红线词 ${m.redlineTotalCount} 处`});
}
if (m.denseParagraphCount > 0) {
issues.push({ kind: 'dense', label: `超长段 ${m.denseParagraphCount} 处`});
}
if (m.burstinessScore < 60) {
issues.push({ kind: 'burstiness', label: '句长太整齐'});
}
if (m.dialoguePercent < 15 || m.dialoguePercent > 65) {
issues.push({
kind: 'dialogue',
label: m.dialoguePercent < 15? `对话太少（${m.dialoguePercent}%）`: `对话太多（${m.dialoguePercent}%）`,
});
}
return issues;
}

/**
* 挑出要送修的段落：含套话/红线词的段、超长段优先；
* 只有句长/对话问题时，挑最长的几段叙述段去调整节奏。
*/
export function buildHealthFixPlan(text: string, m: LocalProseMetrics): HealthFixPlan {
const issues = collectHealthIssues(m);
const allParagraphs = String(text || '').split('\n');
if (!issues.length) return { issues, paragraphs: [], allParagraphs};

const picked = new Map<number, string[]>();
const add = (index: number, reason: string) => {
const arr = picked.get(index) || [];
if (!arr.includes(reason)) arr.push(reason);
picked.set(index, arr);
};

allParagraphs.forEach((para, index) => {
if (!para.trim()) return;
for (const phrase of AI_CLICHE_PHRASES) {
if (para.includes(phrase)) add(index, `套话「${phrase}」`);
}
for (const word of LOCAL_REDLINE_WORDS) {
if (para.includes(word)) add(index, `红线词「${word}」`);
}
if (effectiveLen(para) > DENSE_LIMIT) add(index, '段落太长');
});

const hasRhythmIssue = issues.some((i) => i.kind === 'burstiness' || i.kind === 'dialogue');
if (hasRhythmIssue && picked.size < 4) {
// 句长/对话问题没有具体落点：挑最长的叙述段调整节奏，最多补到 4 段
const byLength = allParagraphs
.map((para, index) => ({ index, len: effectiveLen(para)}))
.filter((p) => p.len >= 40)
.sort((a, b) => b.len - a.len);
for (const p of byLength) {
if (picked.size >= 4) break;
add(p.index, issues.some((i) => i.kind === 'burstiness')? '句长太整齐': '对话占比失衡');
}
}

const paragraphs = [...picked.entries()]
.sort((a, b) => a[0] - b[0])
.slice(0, HEALTH_FIX_MAX_PARAGRAPHS)
.map(([index, reasons]) => ({ index, before: allParagraphs[index], reasons}));

return { issues, paragraphs, allParagraphs};
}

/** 给润色通道的定向要求（focus 列表） */
export function healthFixFocus(plan: HealthFixPlan): string[] {
const focus = [
'只改表达不改剧情、设定、人物关系和信息量，不新增情节',
'逐段输出，每段前保留 \u3010\u6bb5N\u3011 标记（N 为段号），段数和顺序与输入完全一致，不要合并或拆出新段',
'改后字数与原文接近，不要扩写',
];
for (const issue of plan.issues) {
if (issue.kind === 'cliche') focus.push('把 AI 套话换成具体动作、细节或大白话，不要换另一句套话');
if (issue.kind === 'redline') focus.push('去掉红线词，换成不触碰审核红线的说法，意思尽量保留');
if (issue.kind === 'dense') focus.push('超长段在自然停顿处拆成 2-3 段，段间用空行分隔');
if (issue.kind === 'burstiness') focus.push('句长错开：长句拆短、短句合并，长短交替，不要句句等长');
if (issue.kind === 'dialogue') focus.push('对话占比失衡时，把原文已暗示的说话内容写成对话，或把过密对话改回叙述，不编新台词情节');
}
return focus;
}

/** 把待修段落拼成带标记的一次请求文本 */
export function buildHealthFixRequestText(plan: HealthFixPlan): string {
return plan.paragraphs
.map((p, i) => `\u3010\u6bb5${i + 1}\u3011（问题：${p.reasons.join('、')}）\n${p.before}`)
.join('\n\n');
}

export interface HealthFixResultItem {
index: number;
before: string;
after: string;
reasons: string[];
changed: boolean;
}

/**
* 解析模型返回：必须逐段带标记且段数对齐。
* 对不齐返回 null，调用方明示失败、不许猜着拼回正文。
*/
export function parseHealthFixResponse(
responseText: string,
plan: HealthFixPlan,
): HealthFixResultItem[] | null {
const text = String(responseText || '').trim();
if (!text ||!plan.paragraphs.length) return null;
const parts = text.split(/\u3010\u6bb5(\d+)\u3011/).slice(1);
// parts 形如 [序号, 正文, 序号, 正文,...]
if (parts.length!== plan.paragraphs.length * 2) return null;
const items: HealthFixResultItem[] = [];
for (let i = 0; i < plan.paragraphs.length; i += 1) {
const seq = Number(parts[i * 2]);
if (seq!== i + 1) return null;
const after = parts[i * 2 + 1].replace(/^（问题：[^）]*）/, '').trim();
if (!after) return null;
const para = plan.paragraphs[i];
items.push({
index: para.index,
before: para.before,
after,
reasons: para.reasons,
changed: after!== para.before.trim(),
});
}
return items;
}

/** 采纳后拼回全文：只替换送修段，其余段原样保留 */
export function applyHealthFixToText(plan: HealthFixPlan, items: HealthFixResultItem[]): string {
const all = [...plan.allParagraphs];
for (const item of items) {
all[item.index] = item.after;
}
return all.join('\n');
}
