/**
* useScreenRegistryStore — 当前画面登记表（Aris 画面感知，2026-12-21）
*
* 问题：Aris 只知道绑定了哪本书/哪一章，不知道用户在哪个页面、开着什么
* 面板、面板里是什么状态（截图：右边大纲管理开着且 0 条，Aris 全然不知）。
* 旧机制把页面环境全压在「引用当前页」开关后面，默认关 = 全瞎。
*
* 口径（用户定）：位置和状态自动知道，不让用户管开关；正文内容仍走显式
* 引用。所以登记的只能是「在哪、开着什么、几条、选了什么」这类位置/状态，
* 绝不登记章节正文。设定/大纲条目标题也不登记——标题本身是创作内容，
* Aris 需要时走工具查，不靠画面登记偷偷带。
*
* 用法：页面/面板在自己身上调 useScreenRegistration(id, entry|null)，
* 开着就登记、关掉传 null 或卸载自动注销。页面本身的名字由路由层
* （pageTitle 表）统一给，不用每页登记；这里只登记页内面板与关键状态。
*/
import { useEffect} from 'react';
import { create} from 'zustand';

export interface ScreenEntry {
/** 面板/区域名，如「大纲管理」「AI成文工作台」「作品资料」 */
label: string;
/** 关键状态，如「大纲剧情页签 · 大纲0条」「第3步 · 人设」；只写状态不写正文 */
detail?: string;
}

interface ScreenRegistryState {
entries: Record<string, ScreenEntry>;
register: (id: string, entry: ScreenEntry) => void;
unregister: (id: string) => void;
}

export const useScreenRegistryStore = create<ScreenRegistryState>((set) => ({
entries: {},
register: (id, entry) =>
set((prev) => {
const old = prev.entries[id];
if (old && old.label === entry.label && old.detail === entry.detail) return prev;
return { entries: {...prev.entries, [id]: entry}};
}),
unregister: (id) =>
set((prev) => {
if (!(id in prev.entries)) return prev;
const next = {...prev.entries};
delete next[id];
return { entries: next};
}),
}));

/** 面板/页面登记自己：entry 为 null 表示没开（自动注销），卸载自动注销。 */
export function useScreenRegistration(id: string, entry: ScreenEntry | null): void {
const label = entry?.label;
const detail = entry?.detail;
useEffect(() => {
if (!label) return undefined;
useScreenRegistryStore.getState().register(id, { label, detail});
return () => useScreenRegistryStore.getState().unregister(id);
}, [id, label, detail]);
}

/** 胶囊短文案：章节编辑器 · 大纲管理开着 · 大纲0条 */
export function describeScreenCapsule(
pageLabel: string,
entries: Record<string, ScreenEntry>,
): string {
const parts = [pageLabel];
for (const e of Object.values(entries)) {
parts.push(`${e.label}开着`);
if (e.detail) parts.push(e.detail);
}
return parts.join(' · ');
}

/** 进对话的画面说明：只有位置与状态，明说不含正文，防模型脑补内容。 */
export function describeScreenForPrompt(
pageLabel: string,
entries: Record<string, ScreenEntry>,
): string {
const panels = Object.values(entries)
.map((e) => (e.detail? `${e.label}（${e.detail}）`: e.label))
.join('、');
const panelText = panels? `，开着：${panels}`: '，没有额外面板开着';
return `用户现在在「${pageLabel}」${panelText}。这是位置与状态信息，不含正文内容；用户说「这个/这里/右边」时默认指当前画面，涉及具体内容时用工具查或请用户引用，不要脑补。`;
}
