/**
 * 技能与提示词设置 —— 旧入口的薄封装（T-223 收敛）
 *
 * 收敛前这里是一整套独立编辑器（左侧 3 个内置技能 + 正文编辑 + 修改记录），
 * 与 SkillSettingPanelHost 编同一份 skills/ 数据、却能改名、改按钮、改历史口径，
 * 于是同一功能有两套 UI 和两个名字（「AI 提示词配置」vs「Skill 设置」）。
 *
 * 现在它只做一件事：把自己翻译成 openSkillPanel()，落到唯一的面板 Host 上。
 * 新代码不要再引用本组件，直接用 <SkillSettingButton /> 或 openSkillPanel()。
 * 现存调用方（views/incubation/RankingSourceLink.tsx，T-220/T-221 正在改，本轮不动）保持不变。
 */
import { useEffect } from 'react';
import { SKILL_SETTINGS } from '@/design-system/copy/plainCopy';
import { openSkillPanel } from './skill/skillPanelEvents';

interface PromptEditModalProps {
  open: boolean;
  onClose: () => void;
}

export default function PromptEditModal({ open, onClose }: PromptEditModalProps) {
  useEffect(() => {
    if (!open) return;
    openSkillPanel(undefined, undefined, SKILL_SETTINGS);
    onClose();
  }, [open, onClose]);

  return null;
}
