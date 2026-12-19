/** 微插件四槽位口径（与后端 VALID_SLOTS 一致）：装完出现在哪，由槽位决定。 */
export type MicroPluginSlot = 'nav_page' | 'editor_panel' | 'incubation_widget' | 'command';

export interface MicroPluginSlotMeta {
  value: MicroPluginSlot;
  label: string;
  hint: string;
}

export const MICRO_PLUGIN_SLOTS: MicroPluginSlotMeta[] = [
  { value: 'nav_page', label: '导航独立页', hint: '出现在左侧「插件」组，点开是整页工具' },
  {
    value: 'editor_panel',
    label: '编辑器扩展',
    hint: '章节编辑器「扩展」面板里运行，能读章节/划词，写回须你逐次确认',
  },
  {
    value: 'incubation_widget',
    label: '孵化小部件',
    hint: '孵化项目工作区里运行，带当前项目上下文',
  },
  { value: 'command', label: '命令面板', hint: 'Ctrl+Shift+P 搜到后弹窗运行，不占导航' },
];

export const MICRO_PLUGIN_SLOT_LABEL: Record<string, string> = Object.fromEntries(
  MICRO_PLUGIN_SLOTS.map((s) => [s.value, s.label]),
);

export function normalizeSlots(raw: unknown): MicroPluginSlot[] {
  const valid = new Set(MICRO_PLUGIN_SLOTS.map((s) => s.value));
  const arr = Array.isArray(raw) ? raw : [];
  const out = arr.filter((x): x is MicroPluginSlot => valid.has(x as MicroPluginSlot));
  return out.length > 0 ? [...new Set(out)] : ['nav_page'];
}
