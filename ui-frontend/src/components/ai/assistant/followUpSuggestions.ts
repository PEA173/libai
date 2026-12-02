/**
 * followUpSuggestions & tabSharingHelpers
 *
 * 1) 0-token Contextual Follow-up Pills:
 *    在最新一条已完成的 AI 回复下方生成 1~3 个贴合当前回复内容的圆角追问气泡（对标 ChatGPT 回复底部的后续建议按钮）。
 * 2) Open Workspace Tab Sharing Helpers:
 *    把当前打开的工作区标签页（小说 / 孵化项目 / 扫榜榜单 / 内置浏览器 / 独立工具页）整理成统一的图标、类型名与结构化上下文片段。
 */
import type { EditorTab } from '@/stores/useEditorTabsStore';

export interface FollowUpSuggestion {
  label: string;
  prompt: string;
}

const MAX_FOLLOW_UPS = 3;

/** 从最新一条 AI 回复内容中提取 1~3 个高相关下一步追问气泡（纯前端 0 token） */
export function deriveFollowUpSuggestions(
  content: string,
  ctx?: { pathname?: string; tabTitle?: string },
): FollowUpSuggestion[] {
  const text = (content || '').trim();
  if (!text || text.length < 30) return [];

  const lower = text.toLowerCase();
  const picks: FollowUpSuggestion[] = [];
  const push = (label: string, prompt: string) => {
    if (picks.length >= MAX_FOLLOW_UPS) return;
    if (picks.some((p) => p.label === label)) return;
    picks.push({ label, prompt });
  };

  // 1. 榜单 / 市场 / 短剧改编分析类回复
  if (/(榜单|热榜|蓝海|红海|品类|在读|书荒|短剧|改编|付费|跨平台)/.test(text)) {
    if (/短剧|改编|漫剧/.test(text)) {
      push('拆解前3集爽点钩子', '基于上面的短剧改编分析，帮我具体设计前 3 集的黄金开篇钩子与卡点节奏。');
    } else {
      push('评估短剧改编潜力', '结合上面分析的榜单趋势，评估哪些方向最具备短剧改编和商业变现潜力？');
    }
    push('生成差异化新书方案', '基于上面的趋势分析，给我生成 2 个具备差异化切入点的新书选题（含书名、金手指与开篇钩子）。');
    push('提炼避坑要点', '针对上面提到的热门方向，列出新手作者最容易踩的 3 个同质化雷区及规避方法。');
    return picks;
  }

  // 2. 大纲 / 细纲 / 节拍 / 剧情推演类回复
  if (/(大纲|细纲|节拍|第一[章幕节]|卷纲|反转|剧情线|主线|冲突)/.test(text)) {
    push('细化第1章正文', '请把上面规划的开篇直接扩写成极具网文节奏感的第一章正文（约 2000 字，结尾留强钩子）。');
    push('排查毒点与逻辑漏洞', '请站在挑剔老书虫的视角，审查上面的剧情设计有没有降智毒点、节奏拖沓或逻辑硬伤。');
    push('强化结尾钩子', '给这个阶段设计 3 个更有悬念和追读欲的章末断章钩子。');
    return picks;
  }

  // 3. 人设 / 角色 / 反派 / 世界观 / 金手指类回复
  if (/(人设|主角|反派|配角|人物|金手指|系统|世界观|势力|境界)/.test(text)) {
    push('设计首次高光场面', '基于上面的人设与设定，构思主角第一次惊艳登场或反杀打脸的高光桥段。');
    push('补全人物关系与冲突', '围绕这些核心角色，梳理他们之间的利益博弈、情感纠葛与后续反转空间。');
    push('检查设定自洽性', '排查上述设定在写到中后期时最容易崩坏的地方，并提前给出补丁规则。');
    return picks;
  }

  // 4. 正文 / 续写 / 润色 / 对话类回复
  if (/(“[^”]{6,}”|「[^」]{6,}」)/.test(text) && text.length >= 200) {
    push('按网文节奏再精修', '把上面这段正文再精修一遍：砍掉冗余铺垫、拉快动作与情绪节奏、增强画面感。');
    push('续写下一段冲突', '顺着上面的结尾自然续写 500~800 字，把冲突推向更高潮并在末尾留悬念。');
    push('检查错别字与语病', '逐句检查上面这段正文是否有错别字、视角切换生硬或对话口吻雷同的问题。');
    return picks;
  }

  // 5. 诊断 / 审查 / 风险 / 建议类回复
  if (/(风险|问题|建议|优化|排查|不足|缺陷|避坑|毒点)/.test(text)) {
    push('给出具体修改示例', '针对你刚指出的核心问题，直接给我一份改写前后的对比示例。');
    push('按优先级排执行顺序', '把上面这些建议按“见效最快/影响最大”排个优先级，告诉我先改哪一步。');
    return picks;
  }

  // 6. 代码 / 工具 / 通用回复
  if (lower.includes('```')) {
    push('解释关键逻辑', '用更简洁的白话解释上面方案的核心逻辑和注意事项。');
  }
  const tabHint = ctx?.tabTitle ? `结合当前「${ctx.tabTitle}」` : '基于上面的内容';
  push('继续深入展开', `${tabHint}，把上面最关键的一点继续往深里展开，给出可直接落地的细节。`);
  push('整理成可执行清单', '把上面的核心结论整理成一份简明的可执行行动清单。');
  return picks;
}

export function getTabKindIcon(tab: Pick<EditorTab, 'kind' | 'path'>): string {
  if (tab.kind === 'browser') return '🌐';
  if (tab.kind === 'novel') return '📖';
  if (tab.kind === 'project') return '🧪';
  if (tab.path.startsWith('/ranking')) return '📊';
  if (tab.path.startsWith('/fusion')) return '🔥';
  if (tab.path.startsWith('/cover')) return '🎨';
  if (tab.path.startsWith('/settings')) return '⚙️';
  return '📑';
}

export function getTabKindLabel(tab: Pick<EditorTab, 'kind' | 'path'>): string {
  if (tab.kind === 'browser') return '内置网页';
  if (tab.kind === 'novel') return '作品编辑';
  if (tab.kind === 'project') return '孵化项目';
  if (tab.path.startsWith('/ranking/cross-platform')) return '跨平台趋势';
  if (tab.path.startsWith('/ranking/insight')) return 'AI 榜单解读';
  if (tab.path.startsWith('/ranking')) return 'AI 扫榜/排行榜';
  if (tab.path.startsWith('/fusion')) return '百书熔炉';
  return '工作区标签页';
}
