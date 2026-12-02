/**
 * 动态风格学习 + G-001 预设风格 - 辅助函数
 * 用于在 AI 创作流程中注入用户学习的风格配置
 * G-001: 新增 12 预设风格 (preset-*) 数据驱动，复用同套 State/Prompt 注入
 */

export interface StyleFeature {
  name: string;
  description: string;
  examples: string[];
}

export interface StyleProfile {
  id: string;
  name: string;
  description: string;
  styleFeatures: StyleFeature[];
  overallStyleSummary: string;
  createdAt: string;
  updatedAt: string;
}

export interface StyleProfilesData {
  profiles: StyleProfile[];
  activeProfileId: string | null;
}

const STORAGE_KEY = 'dynamic-style-profiles';

import { PRESET_STYLE_PACKS } from '../data/presetStylePacks';

export function getPresetStylePacks(): StyleProfile[] {
  return PRESET_STYLE_PACKS;
}

export function getAllStyleProfiles(): StyleProfile[] {
  return [...PRESET_STYLE_PACKS, ...getStyleProfiles()];
}

/**
 * 从 localStorage 获取当前激活的风格配置 (兼容预设)
 */
export function getActiveStyleProfile(): StyleProfile | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const data: StyleProfilesData = JSON.parse(raw);
    if (!data.activeProfileId) return null;
    // 先查预设 (preset-*)
    const preset = PRESET_STYLE_PACKS.find((p) => p.id === data.activeProfileId);
    if (preset) return preset;
    if (!Array.isArray(data.profiles)) return null;
    return data.profiles.find((p) => p.id === data.activeProfileId) || null;
  } catch {
    return null;
  }
}

/**
 * 获取所有动态风格配置列表 (不含预设，兼容旧调用)
 */
export function getStyleProfiles(): StyleProfile[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const data: StyleProfilesData = JSON.parse(raw);
    return Array.isArray(data.profiles) ? data.profiles : [];
  } catch {
    return [];
  }
}

/**
 * 设置激活的风格配置
 */
export function setActiveStyleProfile(profileId: string | null): void {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const data: StyleProfilesData = raw
      ? JSON.parse(raw)
      : { profiles: [], activeProfileId: null };
    data.activeProfileId = profileId;
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch {
    // ignore
  }
}

/**
 * 将风格配置注入到系统提示词中
 */
export function injectStyleToPrompt(basePrompt: string, styleProfile: StyleProfile | null): string {
  if (!styleProfile) return basePrompt;

  const parts: string[] = [basePrompt];

  // 注入整体风格摘要
  if (styleProfile.overallStyleSummary) {
    parts.push(`\n\n【风格要求】请按照以下整体风格进行创作：${styleProfile.overallStyleSummary}`);
  }

  // 注入具体风格特征
  if (Array.isArray(styleProfile.styleFeatures) && styleProfile.styleFeatures.length > 0) {
    const featuresText = styleProfile.styleFeatures
      .map((f) => {
        let text = `- ${f.name}`;
        if (f.description) text += `：${f.description}`;
        if (Array.isArray(f.examples) && f.examples.length > 0) {
          text += `（示例：${f.examples.join('、')}）`;
        }
        return text;
      })
      .join('\n');
    parts.push(`\n\n【具体风格特征】\n${featuresText}`);
  }

  // 注入配置名称作为参考
  if (styleProfile.name) {
    parts.push(`\n\n【风格配置】当前应用的风格配置：「${styleProfile.name}」`);
  }

  return parts.join('');
}

/**
 * 构建带有风格注入的 AI 消息数组
 */
export function buildMessagesWithStyle(
  baseSystemPrompt: string,
  messages: Array<{ role: string; content: string }>,
  styleProfile?: StyleProfile | null
): Array<{ role: string; content: string }> {
  const profile = styleProfile ?? getActiveStyleProfile();
  const enhancedSystemPrompt = injectStyleToPrompt(baseSystemPrompt, profile);

  const result = [...messages];
  const systemIdx = result.findIndex((m) => m.role === 'system');

  if (systemIdx >= 0) {
    result[systemIdx] = {
      ...result[systemIdx],
      content: enhancedSystemPrompt,
    };
  } else {
    result.unshift({ role: 'system', content: enhancedSystemPrompt });
  }

  return result;
}
