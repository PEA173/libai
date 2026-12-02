/** 全局技能面板事件：任何功能都只发事件，不跳转技能管理页。 */
export const SKILL_PANEL_OPEN_EVENT = 'skill-panel-open';

export interface SkillPanelOpenDetail {
  skillIds?: string[];
  skillId?: string;
  title?: string;
}

export function openSkillPanel(skillIds?: string[], skillId?: string, title?: string): void {
  const detail: SkillPanelOpenDetail = { skillIds, skillId, title };
  window.dispatchEvent(new CustomEvent<SkillPanelOpenDetail>(SKILL_PANEL_OPEN_EVENT, { detail }));
}
