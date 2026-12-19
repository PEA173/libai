/**
 * workMaterials.ts — 左栏「作品资料」树的数据归一化层（纯函数，无请求）。
 *
 * 背景（plan-left §4 坑 1/2）：后端各域字段名不一致，且 camelCase 转换不一致：
 * - 人物：name / alias / description / personality（无 title/content）
 * - 世界观：name / category / description / rules（snake_case 原样）
 * - 大纲：title / content / chapter_range / sort_order（snake_case 原样）
 * - 时间线 / 伏笔 / 备忘：经 _convert_list_to_camel_case（timeLabel / plantChapter…）
 * - 三层细纲：后端 snake_case（volume_title / chunk_name…），前端类型写的是 camelCase
 * 通用 CreativeItem{title,content} 是假契约，组件层不许再直接读 name/title 双字段，
 * 一律先经这里 per-type 归一化成 {id,label,meta,detail,raw}。
 */

export type MaterialNodeKey =
  | 'log' // 01 剧情日志（timeline_events + 章节摘要视图）
  | 'outline' // 02 大纲
  | 'world' // 03 设定
  | 'characters' // 04 人物详档
  | 'body' // 05 正文
  | 'state' // 06 当前状态
  | 'quick' // 07 人物速查（与 04 同源视图）
  | 'foreshadow'; // 08 伏笔

export interface MaterialLeaf {
  id: string;
  label: string;
  /** 一行次级信息：分类 / 状态 / 章号等；无真实数据时为空串，不编造 */
  meta: string;
  /** 正文/描述（搜索也匹配它） */
  detail: string;
  raw: any;
}

/** 大纲管理面板的六个 Tab key（与 OutlineManagementPanel tabItems 一致） */
export type OutlinePanelTab =
  | 'outline'
  | 'world'
  | 'character'
  | 'geography'
  | 'timeline'
  | 'factions';

const str = (v: unknown): string => (v === null || v === undefined ? '' : String(v).trim());

const joinMeta = (parts: Array<string | number | null | undefined>): string =>
  parts.map((p) => str(p)).filter(Boolean).join('｜');

/**
 * 从接口返回里取列表：兼容信封 {code,data:[...]}、负载 {data:[...]}、裸数组。
 * 注意与 api/unwrap 的分工：unwrapPayload 只解一层信封；这里再容忍
 * items/list 这类「负载里还有一层数组键」的旧形状，取不到返回 null（调用方判失败，
 * 不把「形状不对」当成空列表造假空态）。
 */
export function extractList(res: unknown): any[] | null {
  if (Array.isArray(res)) return res;
  if (!res || typeof res !== 'object') return null;
  const box = res as Record<string, unknown>;
  if (Array.isArray(box.data)) return box.data;
  const data = box.data as Record<string, unknown> | undefined;
  if (data && typeof data === 'object') {
    if (Array.isArray(data.data)) return data.data;
    if (Array.isArray(data.items)) return data.items;
    if (Array.isArray(data.list)) return data.list;
  }
  if (Array.isArray(box.items)) return box.items;
  return null;
}

/** 从接口返回里取对象负载（信封一层；负载本身是对象时原样）。取不到返回 null。 */
export function extractObject(res: unknown): Record<string, any> | null {
  if (!res || typeof res !== 'object' || Array.isArray(res)) return null;
  const box = res as Record<string, any>;
  if (box.data && typeof box.data === 'object' && !Array.isArray(box.data)) {
    // 少数旧端点负载里再套一层 data；仅当外层没有业务字段时才下钻，
    // 避免把 {data: {...业务字段}} 误剥（unwrap.ts 警告过的赌法，这里用字段存在性判定）。
    const inner = box.data.data;
    if (inner && typeof inner === 'object' && !Array.isArray(inner)) {
      const outerKeys = Object.keys(box.data).filter((k) => k !== 'data');
      if (outerKeys.length === 0) return inner;
    }
    return box.data;
  }
  if ('code' in box && 'data' in box) return null; // 信封负载为 null/标量：如实无对象
  return box;
}

/* ==================== per-type 归一化 ==================== */

const IMPORTANCE_LABEL: Record<string, string> = {
  critical: '核心',
  high: '重要',
  normal: '普通',
  medium: '普通',
  low: '次要',
  minor: '次要',
};

export function normalizeTimelineLeaf(raw: any): MaterialLeaf {
  const chapter = str(raw?.chapter);
  return {
    id: str(raw?.id),
    label: str(raw?.title) || str(raw?.name) || '未命名事件',
    meta: joinMeta([
      str(raw?.timeLabel) || str(raw?.time_label),
      chapter ? (chapter.startsWith('第') ? chapter : `第${chapter}章`) : '',
      IMPORTANCE_LABEL[str(raw?.importance)] || '',
    ]),
    detail: str(raw?.description) || str(raw?.content),
    raw,
  };
}

export function normalizeOutlineLeaf(raw: any, currentChapterId?: string): MaterialLeaf {
  const range = str(raw?.chapter_range) || str(raw?.chapterRange);
  let rangeLabel = range;
  if (range.startsWith('chapter:')) {
    const cid = range.slice('chapter:'.length);
    rangeLabel = currentChapterId && cid === String(currentChapterId) ? '本章大纲' : '章节大纲';
  }
  return {
    id: str(raw?.id),
    label: str(raw?.title) || str(raw?.name) || '未命名大纲',
    meta: rangeLabel,
    detail: str(raw?.content) || str(raw?.description),
    raw,
  };
}

/** 与 OutlineManagementPanel 地理/势力过滤同口径的关键词分流（同数据同规则，不另 invent） */
export function classifyWorldTab(raw: any): OutlinePanelTab {
  const category = str(raw?.category);
  const tags = str(raw?.tags);
  if (
    category.includes('地理') || category.includes('据点') || category.includes('城池') ||
    category.includes('秘境') || tags.includes('地理')
  ) return 'geography';
  if (
    category.includes('势力') || category.includes('宗门') || category.includes('门派') ||
    category.includes('阵营') || category.includes('冲突') || tags.includes('势力')
  ) return 'factions';
  return 'world';
}

export function normalizeWorldLeaf(raw: any): MaterialLeaf {
  return {
    id: str(raw?.id),
    label: str(raw?.name) || str(raw?.title) || '未命名设定',
    meta: str(raw?.category),
    detail: str(raw?.description) || str(raw?.rules) || str(raw?.content),
    raw,
  };
}

export function normalizeItemLeaf(raw: any): MaterialLeaf {
  return {
    id: `item-${str(raw?.id)}`,
    label: str(raw?.name) || str(raw?.title) || '未命名物品',
    meta: joinMeta([str(raw?.status), str(raw?.rarity), str(raw?.category)]),
    detail: str(raw?.effect) || str(raw?.description) || str(raw?.content),
    raw,
  };
}

export function normalizeCharacterLeaf(raw: any): MaterialLeaf {
  return {
    id: str(raw?.id),
    label: str(raw?.name) || str(raw?.title) || '未命名人物',
    meta: str(raw?.alias) || str(raw?.tags),
    detail: str(raw?.description) || str(raw?.background) || str(raw?.content),
    raw,
  };
}

export const FORESHADOW_STATUS_LABEL: Record<string, string> = {
  planted: '已埋',
  open: '已埋',
  fermenting: '推进中',
  advanced: '推进中',
  resolved: '已回收',
  paid: '已回收',
  abandoned: '已弃',
};

export function isForeshadowResolved(raw: any): boolean {
  const s = str(raw?.status);
  return s === 'resolved' || s === 'paid' || s === 'abandoned';
}

export function normalizeForeshadowLeaf(raw: any): MaterialLeaf {
  const plant = str(raw?.plantChapter) || str(raw?.plant_chapter);
  const resolve = str(raw?.resolveChapter) || str(raw?.resolve_chapter);
  const status = str(raw?.status);
  return {
    id: str(raw?.id),
    label: str(raw?.title) || str(raw?.name) || '未命名伏笔',
    meta: joinMeta([
      FORESHADOW_STATUS_LABEL[status] || status,
      plant ? `埋于${plant.startsWith('第') ? plant : `第${plant}章`}` : '',
      resolve ? `回收${resolve.startsWith('第') ? resolve : `第${resolve}章`}` : '',
    ]),
    detail: str(raw?.description) || str(raw?.content),
    raw,
  };
}

/** 三层细纲卷叶子：后端 snake_case 与前端 camelCase 双吃 */
export function normalizeThreeTierVolumes(plan: any): MaterialLeaf[] {
  const volumes = Array.isArray(plan?.volumes) ? plan.volumes : [];
  return volumes.map((vol: any, i: number) => {
    const chunks = Array.isArray(vol?.chunks) ? vol.chunks : [];
    const chapterCount = chunks.reduce(
      (n: number, c: any) => n + (Array.isArray(c?.chapters) ? c.chapters.length : 0),
      0,
    );
    const title = str(vol?.volumeTitle) || str(vol?.volume_title);
    const idx = vol?.volumeIndex ?? vol?.volume_index ?? i + 1;
    return {
      id: `vol-${idx}`,
      label: title || `第${idx}卷`,
      meta: `块 ${chunks.length}｜章 ${chapterCount}`,
      detail: str(vol?.volumeTheme) || str(vol?.volume_theme) || str(vol?.volumeGoal) || str(vol?.volume_goal),
      raw: vol,
    };
  });
}

/* ==================== 大纲面板卡片归一化 ==================== */

export interface PanelItem {
  id: string;
  title: string;
  content: string;
  category?: string;
  tags?: string;
  chapter_range?: string;
  order?: number;
  [key: string]: any;
}

/**
 * OutlineManagementPanel 的卡片/表单只认 title/content/category/tags/chapter_range，
 * 后端人物/世界观/时间线/物品不返回这组字段——面板取数后必须先过这里，
 * 否则卡片标题与正文空白（plan-left §4 坑 1）。raw 字段原样保留在展开结果里，
 * 编辑提交时由面板按 tab 映射回后端字段名。
 */
export function normalizePanelItem(
  kind: 'outline' | 'world' | 'character' | 'timeline' | 'item',
  raw: any,
): PanelItem {
  const base: PanelItem = {
    ...raw,
    id: str(raw?.id),
    title: '',
    content: '',
  };
  switch (kind) {
    case 'character':
      base.title = str(raw?.name) || str(raw?.title);
      base.content = str(raw?.description) || str(raw?.background) || str(raw?.content);
      base.tags = str(raw?.alias) || str(raw?.tags);
      break;
    case 'world':
      base.title = str(raw?.name) || str(raw?.title);
      base.content = str(raw?.description) || str(raw?.rules) || str(raw?.content);
      base.category = str(raw?.category);
      break;
    case 'item':
      base.title = str(raw?.name) || str(raw?.title);
      base.content = str(raw?.effect) || str(raw?.description) || str(raw?.content);
      base.category = str(raw?.category) || '神兵至宝';
      break;
    case 'timeline':
      base.title = str(raw?.title) || str(raw?.name);
      base.content = str(raw?.description) || str(raw?.content);
      break;
    default: // outline
      base.title = str(raw?.title) || str(raw?.name);
      base.content = str(raw?.content) || str(raw?.description);
      base.chapter_range = str(raw?.chapter_range) || str(raw?.chapterRange);
      base.order = raw?.sort_order ?? raw?.sortOrder ?? raw?.order;
      break;
  }
  return base;
}

/** 搜索匹配：名称 + meta + detail，大小写不敏感（与章节目录搜索同口径） */
export function leafMatches(leaf: MaterialLeaf, keyword: string): boolean {
  const kw = keyword.trim().toLowerCase();
  if (!kw) return true;
  return (
    leaf.label.toLowerCase().includes(kw) ||
    leaf.meta.toLowerCase().includes(kw) ||
    leaf.detail.toLowerCase().includes(kw)
  );
}
