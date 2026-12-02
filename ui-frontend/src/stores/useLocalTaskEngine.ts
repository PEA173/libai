/**
 * V22.6 本地任务规则引擎（Local Task Engine）
 *
 * 零 LLM token 成本：所有检测通过纯 TypeScript 规则在本地判定，
 * 数据来源为 Zustand Store 缓存 + 本地后端 CRUD API（localhost 毫秒级，60s TTL 缓存）。
 *
 * 三轨提案（V22.6 重构，废弃 polish）：
 * - creative（剧情开掘）：大纲/伏笔/人设/世界观/脑暴推演
 * - logic（逻辑修补·强核对）：物品物理冲突/OOC 偏离/伏笔断线/因果线索/守卫硬伤
 * - tension（节奏张力）：场景着陆度/对话相声化/叙事节奏/断更/字数异常
 *
 * 消费方：GlobalAIAssistant.components.tsx 的 PriorityTaskPanel（FAB 右键面板）
 */
import { create } from 'zustand';
import { useNovelStore } from './useNovelStore';
import { useFlowStore } from './useFlowStore';
import { useConnectionStore } from './useConnectionStore';
import { useMarketStore } from './useMarketStore';
import { useRankingStore } from './useRankingStore';
import { charactersApi, worldApi, foreshadowingsApi, outlinesApi, creativeApi } from '../api/creative';
import { novelApi } from '../api/novel';

export type TaskTrackType = 'creative' | 'logic' | 'tension';

export type TaskTargetFeature =
  | 'chapter_editor'    // 跳转章节编辑器
  | 'novel_detail'      // 跳转小说详情页（大纲/角色/伏笔/物品轨迹管理入口）
  | 'bookshelf'         // 回书架选择作品
  | 'ranking'           // 排行榜分析
  | 'market'            // 市场雷达
  | 'retry_connection'  // 触发后端重连
  | 'rest';             // 休息建议（无跳转）

export interface TaskProposal {
  id: string;
  trackType: TaskTrackType;
  priority: number;      // 0-100，排序用
  title: string;
  description: string;
  triggerRule: string;   // 触发的规则名（面板 Tag 展示）
  targetFeature: TaskTargetFeature;
  payload?: { chapterId?: string; novelId?: string };
}

// 每部作品的资源缓存（60s TTL，避免面板轮询打爆本地 API）
interface NovelResourceCache {
  fetchedAt: number;
  characters: Array<{ name: string; personality: string }>;
  worldCount: number;
  outlineCount: number;
  unresolvedForeshadows: Array<{ id: string; title: string; plantChapter: number }>;
  itemTrajectories: Array<{ id: string; itemName: string; currentHolder: string; currentLocation: string; status: string }>;
  chapters: Array<{ id: string; title: string; wordCount: number; updatedAt: string; order: number; summary: string }>;
  latestContent: string;  // 最新章正文（列表端点不含正文，单独拉取）
}

interface TaskEngineState {
  proposals: TaskProposal[];
  selectedNovelId: string | null;   // null = 跟随全局 currentNovel
  activeTrack: TaskTrackType;
  isComputing: boolean;
  lastComputedAt: number;
  _cache: Record<string, NovelResourceCache>;

  setSelectedNovelId: (novelId: string | null) => void;
  setActiveTrack: (track: TaskTrackType) => void;
  computeProposals: (force?: boolean) => Promise<void>;
}

const CACHE_TTL_MS = 60_000;

/** 防御性数组解包：API 响应可能是 ApiResponse<T[]> 或直接 T[] */
function unwrapList(resp: any): any[] {
  if (Array.isArray(resp)) return resp;
  if (Array.isArray(resp?.data)) return resp.data;
  return [];
}

/** 章节字段兼容读取（拦截器 camelCase 与后端原始 snake_case 双兼容） */
function normalizeChapter(c: any) {
  return {
    id: String(c?.id ?? ''),
    title: String(c?.title ?? ''),
    wordCount: Number(c?.wordCount ?? c?.word_count ?? 0),
    updatedAt: String(c?.updatedAt ?? c?.updated_at ?? ''),
    order: Number(c?.order ?? c?.chapterNumber ?? c?.chapter_number ?? 0),
    summary: String(c?.summary ?? ''),
  };
}

/** 正则元字符转义（角色名/物品名拼正则用） */
function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/** 拉取指定作品的资源（带 TTL 缓存，单项失败不影响其他规则） */
async function fetchResources(novelId: string, cache: Record<string, NovelResourceCache>, force: boolean): Promise<NovelResourceCache> {
  const cached = cache[novelId];
  if (!force && cached && Date.now() - cached.fetchedAt < CACHE_TTL_MS) return cached;

  const [charsRes, worldRes, foreRes, outlineRes, chaptersRes, itemsRes] = await Promise.allSettled([
    charactersApi.list(novelId),
    worldApi.list(novelId),
    foreshadowingsApi.list(novelId),
    outlinesApi.list(novelId),
    novelApi.listChapters(novelId),
    creativeApi.listItemTrajectories(novelId),
  ]);

  const pick = (r: PromiseSettledResult<any>) => (r.status === 'fulfilled' ? unwrapList(r.value) : []);
  const foreshadows = pick(foreRes);

  // 物品轨迹响应为 { trajectories, total } 包裹结构，单独解包
  const rawTraj = itemsRes.status === 'fulfilled' ? (itemsRes.value as any) : null;
  const trajList: any[] = Array.isArray(rawTraj?.trajectories)
    ? rawTraj.trajectories
    : Array.isArray(rawTraj?.data?.trajectories)
      ? rawTraj.data.trajectories
      : [];

  const chapters = pick(chaptersRes).map(normalizeChapter).sort((a, b) => a.order - b.order);

  // 最新章正文单独拉取（列表端点仅元数据），失败不阻断其他规则
  let latestContent = '';
  const latest = chapters.length > 0 ? chapters[chapters.length - 1] : null;
  if (latest?.id) {
    try {
      const chResp: any = await novelApi.getChapter(novelId, latest.id);
      latestContent = String(chResp?.content ?? chResp?.data?.content ?? '');
    } catch {
      latestContent = '';
    }
  }

  return {
    fetchedAt: Date.now(),
    characters: pick(charsRes).map((c: any) => ({
      name: String(c?.name ?? ''),
      personality: String(c?.personality ?? ''),
    })),
    worldCount: pick(worldRes).length,
    outlineCount: pick(outlineRes).length,
    unresolvedForeshadows: foreshadows
      .filter((f: any) => f?.status !== 'resolved' && f?.status !== 'abandoned')
      .map((f: any) => ({
        id: String(f.id),
        title: String(f.title || '未命名伏笔'),
        plantChapter: Number.parseInt(String(f?.plantChapter ?? f?.plant_chapter ?? ''), 10) || 0,
      })),
    itemTrajectories: trajList.map((t: any) => ({
      id: String(t?.id ?? ''),
      itemName: String(t?.itemName ?? t?.item_name ?? ''),
      currentHolder: String(t?.currentHolder ?? t?.current_holder ?? ''),
      currentLocation: String(t?.currentLocation ?? t?.current_location ?? ''),
      status: String(t?.status ?? 'active'),
    })),
    chapters,
    latestContent,
  };
}

/** 读取守卫聚合分（百分制），未跑过该守卫返回 null */
function guardScorePct(guardName: string): number | null {
  const results = (useNovelStore.getState().guardResults as any)?.results;
  if (!Array.isArray(results)) return null;
  const g = results.find((r: any) => r?.guard === guardName);
  if (!g || typeof g.score !== 'number') return null;
  const max = Number(g.maxScore ?? g.max_score ?? 100) || 100;
  return Math.round((g.score / max) * 100);
}

/** 对话密度：中英文引号内字符数 / 正文总长（0-1），正文为空返回 null */
function dialogueDensity(content: string): number | null {
  if (!content || content.length < 500) return null;
  let quoted = 0;
  for (const m of content.matchAll(/“([^”]{1,500})”|"([^"]{1,500})"/g)) {
    quoted += (m[1] ?? m[2] ?? '').length;
  }
  return quoted / content.length;
}

/** 21 维规则矩阵：纯本地判定，返回全部命中提案 */
function runRules(novelId: string, novelTitle: string, res: NovelResourceCache): TaskProposal[] {
  const proposals: TaskProposal[] = [];
  const novelStore = useNovelStore.getState();
  const flow = useFlowStore.getState();
  const conn = useConnectionStore.getState();
  const market = useMarketStore.getState();
  const ranking = useRankingStore.getState();
  const chapters = res.chapters;
  const latest = chapters.length > 0 ? chapters[chapters.length - 1] : null;
  const content = res.latestContent;

  // ==================== 逻辑修补轨（logic·强核对） ====================

  // L1 守卫 error 级硬伤（100）
  const findings = (novelStore.guardResults as any)?.findings;
  if (Array.isArray(findings)) {
    const errorCount = findings.filter((f: any) => f?.level === 'error').length;
    if (errorCount > 0) {
      proposals.push({
        id: 'rule_guard_error', trackType: 'logic', priority: 100,
        title: `修复 ${errorCount} 个严重质量问题`,
        description: '最近一次守卫质检检出 error 级问题（逻辑硬伤/连续性断裂），建议回到编辑器立即修复。',
        triggerRule: '守卫质检未通过',
        targetFeature: latest ? 'chapter_editor' : 'novel_detail',
        payload: { chapterId: latest?.id, novelId },
      });
    }
    // L8 守卫 warning 堆积（70）
    const warnCount = findings.filter((f: any) => f?.level === 'warning').length;
    if (warnCount > 5) {
      proposals.push({
        id: 'rule_guard_warning', trackType: 'logic', priority: 70,
        title: `清理 ${warnCount} 处质检警告`,
        description: '警告项（AI 腔/烂梗/口癖重复）已堆积超过 5 处，建议集中清理一次，避免债务滚雪球。',
        triggerRule: '质检警告堆积',
        targetFeature: latest ? 'chapter_editor' : 'novel_detail',
        payload: { chapterId: latest?.id, novelId },
      });
    }
    // L7 因果断裂线索聚合（82）：守卫 findings 中的因果/连续性/时间线矛盾类问题
    const causalHits = findings.filter((f: any) =>
      (f?.level === 'error' || f?.level === 'warning') &&
      /因果|连续性|时间线|前后矛盾|前后不一/.test(`${f?.message ?? ''}${f?.evidence ?? ''}`)
    );
    if (causalHits.length > 0) {
      proposals.push({
        id: 'rule_causal_clue', trackType: 'logic', priority: 82,
        title: `追溯 ${causalHits.length} 处因果断裂线索`,
        description: `守卫检出因果/连续性矛盾：「${String(causalHits[0]?.message ?? '').slice(0, 60)}」。建议回编辑器逐条核对，防止逻辑债务扩散。`,
        triggerRule: '因果断裂追溯',
        targetFeature: latest ? 'chapter_editor' : 'novel_detail',
        payload: { chapterId: latest?.id, novelId },
      });
    }
  }

  // L2 后端离线（95）
  if (!conn.isOnline) {
    proposals.push({
      id: 'rule_offline', trackType: 'logic', priority: 95,
      title: '后端服务离线，点击重试连接',
      description: '无法连接后端服务，AI 功能与数据同步全部不可用。请确认后端已启动后重试。',
      triggerRule: '连接检测',
      targetFeature: 'retry_connection',
    });
  }

  // L3 物品物理冲突（每类最多 3 条）：损毁物品再现（93）/ 持有者未在场（92）
  if (content) {
    const DESTROYED_STATUS = /destroyed|lost|损毁|销毁|已毁|炸毁|消耗|遗失/i;
    let itemHits = 0;
    for (const item of res.itemTrajectories) {
      if (itemHits >= 3) break;
      if (item.itemName.length < 2 || !content.includes(item.itemName)) continue;
      // L3a 已损毁/已消耗物品在最新章再次出现
      if (DESTROYED_STATUS.test(item.status)) {
        itemHits += 1;
        proposals.push({
          id: `rule_item_destroyed_${item.id}`, trackType: 'logic', priority: 93,
          title: `逻辑漏洞：已损毁道具「${item.itemName}」再次出现`,
          description: `道具「${item.itemName}」在物品轨迹档案中已标记为「${item.status}」，但最新章正文中它再次出现，存在时空穿帮。请核对是否需要补写修复/替代品来源。`,
          triggerRule: '物品损毁状态核对',
          targetFeature: 'novel_detail', payload: { novelId },
        });
        continue;
      }
      // L3b 持有者未在场
      if (item.currentHolder && !content.includes(item.currentHolder)) {
        itemHits += 1;
        proposals.push({
          id: `rule_item_conflict_${item.id}`, trackType: 'logic', priority: 92,
          title: `时空矛盾：道具「${item.itemName}」持有者不符`,
          description: `最新章提到了道具「${item.itemName}」，但物品轨迹档案记录其当前由「${item.currentHolder}」持有${item.currentLocation ? `（位于${item.currentLocation}）` : ''}，此人未在本章出现，存在物理转移穿帮风险。`,
          triggerRule: '物品轨迹物理核对',
          targetFeature: 'novel_detail', payload: { novelId },
        });
      }
    }
  }

  // L4 挂起审批草稿（90）
  if (novelStore.trustDialogId) {
    proposals.push({
      id: 'rule_pending_approval', trackType: 'logic', priority: 90,
      title: '有 AI 修改草稿等待审批',
      description: '存在未处理的行级 Diff 修改提案，建议回到编辑器打开审批抽屉，决定采纳或拒绝。',
      triggerRule: '挂起草稿待审批',
      targetFeature: latest ? 'chapter_editor' : 'novel_detail',
      payload: { chapterId: latest?.id, novelId },
    });
  }

  // L5 人设偏离 OOC 预警（88，最多 2 条）：沉默系角色在最新章高频开口
  if (content) {
    const SILENT_TAGS = /沉默寡言|惜字如金|高冷|孤僻|内向|寡言/;
    let oocHits = 0;
    for (const ch of res.characters) {
      if (oocHits >= 2) break;
      if (ch.name.length < 2 || !SILENT_TAGS.test(ch.personality)) continue;
      const speakPattern = new RegExp(`${escapeRegExp(ch.name)}[^。！？\\n]{0,6}(说|道|开口|答道|问道|喊)`, 'g');
      const speakCount = (content.match(speakPattern) || []).length;
      if (speakCount > 15) {
        oocHits += 1;
        proposals.push({
          id: `rule_ooc_${ch.name}`, trackType: 'logic', priority: 88,
          title: `人设预警：「${ch.name}」疑似 OOC`,
          description: `「${ch.name}」的人设为沉默系（${ch.personality.slice(0, 20)}），但最新章中其发言动作出现 ${speakCount} 次，角色疑似变话痨，建议核对人物动机。`,
          triggerRule: '人设偏离度检测',
          targetFeature: 'novel_detail', payload: { novelId },
        });
      }
    }
  }

  // L6 伏笔断线预警（86，最多 2 条）：埋设超 10 章且中间章节摘要零铺垫
  let abandonHits = 0;
  for (const f of res.unresolvedForeshadows) {
    if (abandonHits >= 2) break;
    if (f.plantChapter <= 0 || f.title.length < 2) continue;
    const span = chapters.length - f.plantChapter;
    if (span <= 10) continue;
    const middle = chapters.slice(f.plantChapter, chapters.length - 1);
    const hasBuildup = middle.some((c) => c.summary.includes(f.title) || c.title.includes(f.title));
    if (!hasBuildup) {
      abandonHits += 1;
      proposals.push({
        id: `rule_foreshadow_abandon_${f.id}`, trackType: 'logic', priority: 86,
        title: `线索断裂：「${f.title}」已搁置 ${span} 章`,
        description: `伏笔「${f.title}」在第 ${f.plantChapter} 章埋设，此后 ${span} 章的章节摘要中无任何侧面铺垫。为防读者遗忘，建议在本章安排一次信息透露。`,
        triggerRule: '伏笔断线检测',
        targetFeature: 'novel_detail', payload: { novelId },
      });
    }
  }

  // ==================== 节奏张力轨（tension·替代润色） ====================

  // T1 场景着陆度过低（78）：L2 守卫 scene_grounding 聚合分 < 60
  const grounding = guardScorePct('scene_grounding');
  if (grounding !== null && grounding < 60) {
    proposals.push({
      id: 'rule_scene_floating', trackType: 'tension', priority: 78,
      title: `场景漂浮：着陆度仅 ${grounding} 分`,
      description: '最新质检显示场景缺乏物件锚点与五感描写，人物宛如在白房间中对话。建议补充光线/声音/触感等环境细节。',
      triggerRule: '场景着陆度核对',
      targetFeature: latest ? 'chapter_editor' : 'novel_detail',
      payload: { chapterId: latest?.id, novelId },
    });
  }

  // T2 断更超期（75）：连载节奏断裂
  if (latest && latest.updatedAt) {
    const days = (Date.now() - new Date(latest.updatedAt).getTime()) / 86_400_000;
    if (Number.isFinite(days) && days > 3) {
      proposals.push({
        id: 'rule_hiatus', trackType: 'tension', priority: 75,
        title: `续写最新章：《${latest.title}》`,
        description: `距上次修改已过去 ${Math.floor(days)} 天，连载节奏已断裂。建议今天先续写 500 字找回手感。`,
        triggerRule: '连载节奏断裂',
        targetFeature: 'chapter_editor', payload: { chapterId: latest.id, novelId },
      });
    }
  }

  // T3 对话相声化（74）：正文引号占比精确计算，无正文时退化用 dialogue_quality 守卫分
  const density = dialogueDensity(content);
  if (density !== null && density > 0.75) {
    proposals.push({
      id: 'rule_dialogue_overload', trackType: 'tension', priority: 74,
      title: `节奏相声化：对话占比 ${Math.round(density * 100)}%`,
      description: '最新章引号内文字占比过高，缺乏动作/神态/叙事旁白支撑，行文易扁平。建议插入「神态/动作阻断」打散长对话。',
      triggerRule: '对话密度核对',
      targetFeature: latest ? 'chapter_editor' : 'novel_detail',
      payload: { chapterId: latest?.id, novelId },
    });
  } else if (density === null) {
    const dq = guardScorePct('dialogue_quality');
    if (dq !== null && dq < 60) {
      proposals.push({
        id: 'rule_dialogue_overload', trackType: 'tension', priority: 74,
        title: `对话质量偏低：守卫评分 ${dq} 分`,
        description: '最新质检显示对话质量不达标（信息密度低/相声化倾向），建议回编辑器重排对话节奏。',
        triggerRule: '对话质量评估',
        targetFeature: latest ? 'chapter_editor' : 'novel_detail',
        payload: { chapterId: latest?.id, novelId },
      });
    }
  }

  // T4 叙事节奏低分（72）：L2 守卫 narrative_rhythm 聚合分 < 60
  const rhythm = guardScorePct('narrative_rhythm');
  if (rhythm !== null && rhythm < 60) {
    proposals.push({
      id: 'rule_rhythm_low', trackType: 'tension', priority: 72,
      title: `叙事节奏失衡：评分 ${rhythm} 分`,
      description: '最新质检显示叙事节奏失衡（废话率偏高或冲突压力不足），建议压缩过渡段、强化场景钩子。',
      triggerRule: '叙事节奏核对',
      targetFeature: latest ? 'chapter_editor' : 'novel_detail',
      payload: { chapterId: latest?.id, novelId },
    });
  }

  // T5 深夜疲劳写作（68，无跳转）
  const hour = new Date().getHours();
  if ((hour >= 23 || hour < 5) && flow.typingSpeed > 0) {
    proposals.push({
      id: 'rule_midnight', trackType: 'tension', priority: 68,
      title: '深夜高负荷写作提醒',
      description: '已进入深夜时段且您仍在持续输入。建议保存进度、适当休息，灵感明天会更好。',
      triggerRule: '深夜疲劳写作',
      targetFeature: 'rest',
    });
  }

  // T6 章节字数异常（65）
  if (latest && chapters.length > 1) {
    const avg = chapters.reduce((s, c) => s + c.wordCount, 0) / chapters.length;
    if (latest.wordCount < 1000 && latest.wordCount < avg * 0.5) {
      proposals.push({
        id: 'rule_wordcount', trackType: 'tension', priority: 65,
        title: `扩写最新章：《${latest.title}》`,
        description: `本章仅 ${latest.wordCount} 字，显著低于全书平均 ${Math.floor(avg)} 字，章节体量失衡，建议补充细节描写。`,
        triggerRule: '章节字数异常',
        targetFeature: 'chapter_editor', payload: { chapterId: latest.id, novelId },
      });
    }
  }

  // ==================== 剧情开掘轨（creative） ====================

  // C1 伏笔未回收（85）：存在性提醒（与 L6 断线检测互补，不重复触发同一伏笔）
  const abandonedIds = new Set(proposals.filter((p) => p.id.startsWith('rule_foreshadow_abandon_')).map((p) => p.id.replace('rule_foreshadow_abandon_', '')));
  const pendingForeshadows = res.unresolvedForeshadows.filter((f) => !abandonedIds.has(f.id));
  if (pendingForeshadows.length > 0 && chapters.length >= 5) {
    const first = pendingForeshadows[0];
    proposals.push({
      id: 'rule_foreshadow', trackType: 'creative', priority: 85,
      title: `回收伏笔：「${first.title}」`,
      description: `已创作 ${chapters.length} 章，仍有 ${pendingForeshadows.length} 个伏笔未回收（最早：「${first.title}」），建议近期安排收线。`,
      triggerRule: '伏笔未回收',
      targetFeature: 'novel_detail', payload: { novelId },
    });
  }

  // C2 大纲缺失/滞后（80/55）
  if (res.outlineCount === 0) {
    proposals.push({
      id: 'rule_no_outline', trackType: 'creative', priority: 80,
      title: '尚未创建大纲',
      description: `《${novelTitle}》还没有任何大纲条目。先立大纲，AI 生成与守卫质检都会更精准。`,
      triggerRule: '大纲缺失',
      targetFeature: 'novel_detail', payload: { novelId },
    });
  } else if (chapters.length > res.outlineCount * 5) {
    proposals.push({
      id: 'rule_outline_lag', trackType: 'creative', priority: 55,
      title: '大纲更新滞后于章节进度',
      description: `已写 ${chapters.length} 章但大纲仅 ${res.outlineCount} 条，建议同步补充后续阶段规划。`,
      triggerRule: '大纲更新滞后',
      targetFeature: 'novel_detail', payload: { novelId },
    });
  }

  // C3 心流阻碍高位 → 写前推演（72）
  if (flow.blockerIndex > 0.6 && flow.pauseDuration > 45_000) {
    proposals.push({
      id: 'rule_writers_block', trackType: 'creative', priority: 72,
      title: '开启写前推演，打破卡文冰封',
      description: `输入阻碍指数 ${Math.round(flow.blockerIndex * 100)}%，停顿已超 45 秒。建议回编辑器调取大纲与伏笔，用脑暴引擎推演下章分支。`,
      triggerRule: '心流卡文检测',
      targetFeature: latest ? 'chapter_editor' : 'novel_detail',
      payload: { chapterId: latest?.id, novelId },
    });
  }

  // C4 核心人设缺失（70）
  if (res.characters.length < 3) {
    proposals.push({
      id: 'rule_character_lack', trackType: 'creative', priority: 70,
      title: '补充核心人物卡',
      description: `当前仅登记 ${res.characters.length} 个角色。建议至少建立 3 位核心角色档案，避免后续动机冲突。`,
      triggerRule: '核心人设缺失',
      targetFeature: 'novel_detail', payload: { novelId },
    });
  }

  // C5 世界观空白（60）
  if (res.worldCount === 0) {
    proposals.push({
      id: 'rule_world_blank', trackType: 'creative', priority: 60,
      title: '建立首条世界观设定',
      description: '世界观设定库完全空白。建议为故事初始场景登记第一条地理/规则设定，防止后期设定坍塌。',
      triggerRule: '世界设定空白',
      targetFeature: 'novel_detail', payload: { novelId },
    });
  }

  // C6 市场兼容度偏低（55）
  const compat = market.compatData;
  if (compat && !compat.is_safe) {
    const score = typeof compat.score === 'number' ? Math.round(compat.score * 100) : 0;
    proposals.push({
      id: 'rule_market', trackType: 'creative', priority: 55,
      title: '市场兼容度偏低',
      description: `当前题材与热门趋势重叠度仅 ${score}%，建议查看市场雷达报告调整标签策略。`,
      triggerRule: '市场兼容度检测',
      targetFeature: 'market',
    });
  }

  // C7 排行榜趋势信号（50）
  const reports = ranking.aiReports;
  if (Array.isArray(reports) && reports.length > 0) {
    const r0 = reports[0];
    if (r0?.category === 'warning' || r0?.category === 'opportunity') {
      proposals.push({
        id: 'rule_ranking', trackType: 'creative', priority: 50,
        title: r0.title || '排行榜有新趋势',
        description: r0.summary || '最新扫榜分析检出趋势信号，建议查看详细报告。',
        triggerRule: '榜单趋势信号',
        targetFeature: 'ranking',
      });
    }
  }

  return proposals.sort((a, b) => b.priority - a.priority);
}

export const useLocalTaskEngine = create<TaskEngineState>((set, get) => ({
  proposals: [],
  selectedNovelId: null,
  activeTrack: 'logic',
  isComputing: false,
  lastComputedAt: 0,
  _cache: {},

  setSelectedNovelId: (novelId) => {
    set({ selectedNovelId: novelId });
    void get().computeProposals(true);
  },

  setActiveTrack: (track) => set({ activeTrack: track }),

  computeProposals: async (force = false) => {
    const novelStore = useNovelStore.getState();
    const novelId = get().selectedNovelId ?? novelStore.currentNovel?.id ?? null;
    if (!novelId) {
      set({ proposals: [], lastComputedAt: Date.now() });
      return;
    }
    const novel = novelStore.novels.find((n) => String(n.id) === String(novelId)) || novelStore.currentNovel;
    const novelTitle = novel?.title || '当前作品';

    set({ isComputing: true });
    try {
      const res = await fetchResources(String(novelId), get()._cache, force);
      set((state) => ({ _cache: { ...state._cache, [String(novelId)]: res } }));
      set({ proposals: runRules(String(novelId), novelTitle, res), lastComputedAt: Date.now(), isComputing: false });
    } catch (err) {
      console.error('[LocalTaskEngine] 提案计算失败:', err);
      set({ isComputing: false });
    }
  },
}));
