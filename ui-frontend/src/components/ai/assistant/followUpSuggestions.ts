/**
 * followUpSuggestions & tabSharingHelpers
 *
 * 1) 0-token Contextual Follow-up Pills:
 *    在最新一条已完成的 AI 回复下方生成 1~3 个贴合当前任务的追问气泡。
 *    历史教训：早期实现按固定顺序“第一个关键词命中就 return”，回复里只要出现
 *    “人设/冲突/建议”等举例词，就会压过真正的任务主题（抖音投稿、MCP 登录…），
 *    给出三个无关的小说建议。现在改为：
 *      a. 回复里明确写的「下一步：回复“登录”」优先；
 *      b. 主题按关键词得分竞争，并参考本轮用户原话；
 *      c. 没有明确主题才给通用追问，绝不把小说建议当万能默认项。
 * 2) Open Workspace Tab Sharing Helpers:
 *    把当前打开的工作区标签页整理成统一的图标、类型名与结构化上下文片段。
 */
import type { EditorTab } from '@/stores/useEditorTabsStore';

export interface FollowUpSuggestion {
  label: string;
  prompt: string;
  /** P0-5：生成来源，落审计便于排查误推。decision=待决策选项本身，heuristic=关键词兜底 */
  source?: 'decision' | 'task' | 'function' | 'model' | 'heuristic';
}

const MAX_FOLLOW_UPS = 3;

export interface FollowUpContext {
  pathname?: string;
  tabTitle?: string;
  /** 本轮用户原话：比 AI 回复里的举例更能代表任务主题 */
  lastUserMessage?: string;
}

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/** 关键词命中次数；同一词最多计 3 次，避免长回复里的重复举例淹没主题。 */
function keywordScore(text: string, words: string[]): number {
  let score = 0;
  for (const word of words) {
    const re = new RegExp(escapeRegExp(word), 'gi');
    const hits = text.match(re)?.length || 0;
    if (hits > 0) score += Math.min(hits, 3) * (word.length >= 3 ? 2 : 1);
  }
  return score;
}

/**
 * 回复里明确写了「下一步：回复“登录”…」时，推荐必须优先承接这个动作。
 * 否则用户还得自己从长文里找下一步，底部却给三个无关的小说建议。
 */
/**
 * P0-5：枚举式待决策解析——「下一步二选一：①…②…」「二选一：1. … 2. …」。
 * 2026-12-17 截图实证：模型给二选一，胶囊却因关键词命中人物组给平行话题。
 * 解析出的选项就是胶囊本身（source=decision），且抑制一切启发式胶囊。
 */
function enumeratedChoicePicks(text: string): FollowUpSuggestion[] {
  const marker = text.search(/二选一|下一步|接下来|请选择|你选/);
  if (marker < 0) return [];
  const tail = text.slice(marker, marker + 600);
  const circled = [...tail.matchAll(/[①②③]\s*([^①②③\n]{2,60})/g)]
    .map((m) => m[1].trim().replace(/[。；;，,]$/, ''));
  const numbered = circled.length >= 2 ? circled
    : [...tail.matchAll(/(?:^|\n)\s*[12][.、)]\s*([^\n]{2,60})/g)]
      .map((m) => m[1].trim().replace(/[。；;，,]$/, ''));
  const options = [...new Set(numbered.filter(Boolean))].slice(0, 2);
  if (options.length < 2) return [];
  return options.map((option) => ({
    label: option.length > 18 ? `${option.slice(0, 17)}…` : option,
    prompt: option,
    source: 'decision' as const,
  }));
}

function explicitNextStepPicks(text: string): FollowUpSuggestion[] {
  const out: FollowUpSuggestion[] = [];
  const push = (label: string, prompt: string) => {
    if (!out.some((p) => p.label === label)) out.push({ label, prompt });
  };
  const match = text.match(/(?:下一步|接下来)(?:建议)?[：:]\s*([^\n]+)/);
  if (!match) return out;
  const line = match[1].trim();
  const quoted = line.match(/[「“"]([^」”"]{1,24})[」”"]/);
  if (quoted && /登录|授权|扫码|确认|继续|重试|升级|安装/.test(line + quoted[1])) {
    const token = quoted[1].trim();
    push(`回复「${token}」继续`, token);
  }
  if (/install\.ps1|CLI.{0,12}(?:升级|新版)|升级.{0,8}CLI/.test(line)) {
    push('处理 CLI 升级', '帮我处理刚才提到的 CLI 升级：先确认当前版本和升级命令，需要我手动执行时把步骤说清楚。');
  }
  if (/换.{0,6}模型/.test(line)) {
    push('换个模型继续', '刚才那一轮没完成，帮我选一个当前可用的模型继续，不要重复执行已经成功的写操作。');
  }
  if (/重新登录|重新授权|扫码|二维码/.test(line) && !quoted) {
    push('继续登录授权', '继续完成刚才的登录授权流程，把需要我操作的步骤和二维码发给我。');
  }
  return out.slice(0, 2);
}

/**
 * 回复里以列表形式给出的「“看看我最近发的 10 个作品数据”」是最直接的可执行追问。
 * 优先复用原话，避免放着真实任务不用，另给一组泛化建议。
 */
function quotedExamplePicks(text: string): FollowUpSuggestion[] {
  const out: FollowUpSuggestion[] = [];
  const lines = text.split(/\r?\n/);
  for (const line of lines) {
    const m = line.match(/^\s*(?:[-*•]|\d+[.、])\s*[「“"]([^」”"]{4,60})[」”"]\s*$/);
    if (!m) continue;
    const prompt = m[1].trim();
    let label = prompt;
    if (/作品数据/.test(prompt)) label = '查看作品数据';
    else if (/文案.*提取|提取.*文案/.test(prompt)) label = '提取视频文案';
    else if (/评论/.test(prompt)) label = '查看视频评论';
    else if (/投稿|发布/.test(prompt)) label = '处理视频投稿';
    else if (/AI\s*分身/i.test(prompt)) label = '创建 AI 分身';
    else if (label.length > 14) label = `${label.slice(0, 13)}…`;
    if (!out.some((p) => p.prompt === prompt)) out.push({ label, prompt });
    if (out.length >= MAX_FOLLOW_UPS) break;
  }
  return out;
}

interface SuggestionGroup {
  id: string;
  score: (text: string) => number;
  picks: FollowUpSuggestion[];
}

const GROUPS: SuggestionGroup[] = [
  {
    id: 'douyin',
    score: (t) => keywordScore(t, [
      '抖音', 'douyin', '作品数据', '投稿', '视频文案', '视频评论', 'AI 分身', 'AI分身',
      '女主播', '短视频', '创作者中心', '扫码授权', '评论互动',
    ]),
    picks: [
      { label: '查看最近作品数据', prompt: '继续刚才的抖音任务，查看我最近发布的作品数据，挑出表现最好和最差的各一条并说明原因。' },
      { label: '提取视频文案', prompt: '继续刚才的抖音任务，提取指定视频的完整文案，并整理成可复用的选题与开头钩子。' },
      { label: '查看视频评论', prompt: '继续刚才的抖音任务，查看这个视频下的评论，归纳观众最关心的问题和可跟进的选题。' },
    ],
  },
  {
    id: 'tools',
    score: (t) => keywordScore(t, [
      'MCP', 'CLI', '工具调用', '技能', '授权', '登录', '二维码', '安装', '升级',
      '连接状态', '适配器', '命令', '脚本', '浏览器', '插件', '进程', '端口',
    ]),
    picks: [
      { label: '检查当前连接状态', prompt: '继续刚才的任务，检查相关工具和账号的当前连接状态，确认哪些步骤已经成功、哪些还没完成。' },
      { label: '列出还能执行的操作', prompt: '基于刚才的执行结果，列出现在还能直接帮我完成的操作，并优先继续未完成的那一步。' },
      { label: '处理刚才的待办', prompt: '继续处理刚才提到的待办事项；执行写操作前先告诉我你准备做什么。' },
    ],
  },
  {
    id: 'ranking',
    score: (t) => keywordScore(t, [
      '榜单', '热榜', '蓝海', '红海', '品类', '在读', '书荒', '短剧', '改编', '付费',
      '跨平台', '番茄', '起点', '红果', '趋势', '选题',
    ]),
    picks: [
      { label: '生成差异化新书方案', prompt: '基于上面的趋势分析，给我生成 2 个具备差异化切入点的新书选题（含书名、金手指与开篇钩子）。' },
      { label: '提炼避坑要点', prompt: '针对上面提到的热门方向，列出新手作者最容易踩的 3 个同质化雷区及规避方法。' },
      { label: '评估短剧改编潜力', prompt: '结合上面分析的榜单趋势，评估哪些方向最具备短剧改编和商业变现潜力。' },
    ],
  },
  {
    id: 'outline',
    score: (t) => keywordScore(t, [
      '大纲', '细纲', '节拍', '卷纲', '剧情线', '主线', '章节规划', '第一卷', '第一章',
      '反转', '冲突', '钩子', '伏笔',
    ]),
    picks: [
      { label: '细化第1章正文', prompt: '请把上面规划的开篇直接扩写成极具网文节奏感的第一章正文（约 2000 字，结尾留强钩子）。' },
      { label: '排查毒点与逻辑漏洞', prompt: '请站在挑剔老书虫的视角，审查上面的剧情设计有没有降智毒点、节奏拖沓或逻辑硬伤。' },
      { label: '强化结尾钩子', prompt: '给这个阶段设计 3 个更有悬念和追读欲的章末断章钩子。' },
    ],
  },
  {
    id: 'characters',
    score: (t) => keywordScore(t, [
      '人设', '主角', '反派', '配角', '人物关系', '金手指', '世界观', '势力', '境界', '角色卡',
    ]),
    picks: [
      { label: '设计首次高光场面', prompt: '基于上面的人设与设定，构思主角第一次惊艳登场或反杀打脸的高光桥段。' },
      { label: '补全人物关系与冲突', prompt: '围绕这些核心角色，梳理他们之间的利益博弈、情感纠葛与后续反转空间。' },
      { label: '检查设定自洽性', prompt: '排查上述设定在写到中后期时最容易崩坏的地方，并提前给出补丁规则。' },
    ],
  },
  {
    id: 'prose',
    score: (t) => (
      keywordScore(t, ['续写', '润色', '正文', '文笔', '错别字', '语病', '精修', '段落'])
      + ((/“[^”]{6,}”|「[^」]{6,}」/.test(t) && t.length >= 200) ? 4 : 0)
    ),
    picks: [
      { label: '按网文节奏再精修', prompt: '把上面这段正文再精修一遍：砍掉冗余铺垫、拉快动作与情绪节奏、增强画面感。' },
      { label: '续写下一段冲突', prompt: '顺着上面的结尾自然续写 500~800 字，把冲突推向更高潮并在末尾留悬念。' },
      { label: '检查错别字与语病', prompt: '逐句检查上面这段正文是否有错别字、视角切换生硬或对话口吻雷同的问题。' },
    ],
  },
  {
    id: 'review',
    score: (t) => keywordScore(t, [
      '审查', '审稿', '风险', '缺陷', '不足', '优化建议', '排查', '避坑', '毒点', '质量检查',
    ]),
    picks: [
      { label: '给出具体修改示例', prompt: '针对你刚指出的核心问题，直接给我一份改写前后的对比示例。' },
      { label: '按优先级排执行顺序', prompt: '把上面这些建议按“见效最快/影响最大”排个优先级，告诉我先改哪一步。' },
    ],
  },
];

/** 从最新回复 + 本轮用户原话中提取 1~3 个高相关下一步追问气泡（纯前端 0 token） */
export function deriveFollowUpSuggestions(
  content: string,
  ctx?: FollowUpContext,
): FollowUpSuggestion[] {
  const text = (content || '').trim();
  if (!text || text.length < 30) return [];

  const picks: FollowUpSuggestion[] = [];
  const seen = new Set<string>();
  const push = (p: FollowUpSuggestion) => {
    if (picks.length >= MAX_FOLLOW_UPS) return;
    if (seen.has(p.label)) return;
    seen.add(p.label);
    picks.push(p);
  };

  // 0) P0-5 待决策优先：枚举式二选一的选项就是胶囊本身，
  //    禁止再给平行话题胶囊（截图回归：二选一时不得出现人物组预置文案）。
  const decisionPicks = enumeratedChoicePicks(text);
  if (decisionPicks.length > 0) return decisionPicks;

  // 1) 明确写出的“下一步”优先级最高；其次是回复中列出的可执行示例原话。
  explicitNextStepPicks(text).forEach(push);
  if (picks.length < MAX_FOLLOW_UPS) quotedExamplePicks(text).forEach(push);

  // 2) 主题按得分竞争，不再“第一个关键词命中就 return”。
  const userText = String(ctx?.lastUserMessage || '').trim();
  const scored = GROUPS
    .map((g) => {
      const replyScore = g.score(text);
      // 用户原话权重更高，但只取前 500 字，避免长引用/附件把主题带偏。
      const userScore = userText ? g.score(userText.slice(0, 500)) * 2 : 0;
      return { group: g, score: replyScore + userScore };
    })
    .filter((x) => x.score >= 4)
    .sort((a, b) => b.score - a.score);

  const winner = scored[0];
  if (winner) {
    // P0-5：关键词启发式只作兜底并标 source=heuristic，可查误推来源
    winner.group.picks.forEach((p) => { p.source = p.source ?? 'heuristic'; });
    // 只补同一主题的建议；第二名除非分数接近（说明确实是复合任务），否则不混域。
    winner.group.picks.forEach(push);
    if (picks.length < MAX_FOLLOW_UPS && scored[1] && scored[1].score >= winner.score * 0.75) {
      scored[1].group.picks.slice(0, 1).forEach(push);
    }
  }

  // 3) 没有明确主题时才给通用追问；小说类建议绝不作为所有任务的默认项。
  if (picks.length === 0) {
    if (text.toLowerCase().includes('```')) {
      push({ label: '解释关键逻辑', prompt: '用更简洁的白话解释上面方案的核心逻辑和注意事项。' });
    }
    const tabHint = ctx?.tabTitle ? `结合当前「${ctx.tabTitle}」` : '基于上面的内容';
    push({ label: '继续深入展开', prompt: `${tabHint}，把上面最关键的一点继续往深里展开，给出可直接落地的细节。` });
    push({ label: '整理成可执行清单', prompt: '把上面的核心结论整理成一份简明的可执行行动清单。' });
  }
  return picks.slice(0, MAX_FOLLOW_UPS);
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
