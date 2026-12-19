/**
 * 批4C 自适应纯函数：能自动判定的不让作者手动点/手填。
 * - 拆书 ID：粘贴链接/多行/空格分隔自动提取、去重；
 * - 阶段推进：点「下一步」且本阶段检查无阻断、有内容时自动确认完成；
 * - 构思开关：记住上次选择，下次不用重选。
 */

/** 从任意粘贴文本提取书籍 ID：纯数字串、链接路径里的长数字、逗号/空格/换行分隔均可，去重保序 */
export function parseBookIds(raw: string): string[] {
  if (!raw) return [];
  const out: string[] = [];
  const seen = new Set<string>();
  // 先按分隔符切块，块内取最长的数字串（链接里 ID 通常是最长一段）
  for (const chunk of raw.split(/[\s,，;；、|]+/)) {
    const t = chunk.trim();
    if (!t) continue;
    const nums = t.match(/\d{4,}/g);
    const id = nums ? nums.sort((a, b) => b.length - a.length)[0] : (/^\d+$/.test(t) ? t : '');
    if (id && !seen.has(id)) {
      seen.add(id);
      out.push(id);
    }
  }
  return out;
}

/** 单本拆书：书名可空（后端按 ID 拆，书名只作展示），自动用 ID 占位，不再拦着让作者手填 */
export function deconstructDisplayTitle(title: string, bookId: string): string {
  const t = title.trim();
  return t || `书籍 ${bookId}`;
}

export interface StageAutoCompleteInput {
  /** 当前阶段是否已有内容（已录入/已确认） */
  hasContent: boolean;
  /** 本阶段阻断项数（blocking，不回退） */
  blockingCount: number;
  /** 是否已手动确认完成 */
  alreadyCompleted: boolean;
  /** 是否向前推进（下一步/跳到更后阶段） */
  movingForward: boolean;
}

/** 向前推进 + 有内容 + 检查无阻断 => 自动确认本阶段完成，省一次手动点；任一不满足不自动 */
export function shouldAutoCompleteStage(i: StageAutoCompleteInput): boolean {
  return i.movingForward && i.hasContent && i.blockingCount === 0 && !i.alreadyCompleted;
}

/** 来源已有产出素材 => 自动视为已处理，不再要求手动点「确认完成」 */
export function shouldAutoCompleteSource(producedCount: number, alreadyCompleted: boolean): boolean {
  return producedCount > 0 && !alreadyCompleted;
}

export interface IdeationPrefs {
  count: number;
  fuseMode: boolean;
  fuseStyle: string;
  readOpeningChapters: boolean;
  autoSelectOn: boolean;
  alsoSaveGlobal: boolean;
}

export const IDEATION_PREFS_KEY = 'libai_ideation_prefs_v1';
export const IDEATION_PREFS_DEFAULT: IdeationPrefs = {
  count: 3,
  fuseMode: true,
  fuseStyle: 'auto',
  readOpeningChapters: false,
  autoSelectOn: true,
  alsoSaveGlobal: false,
};

const FUSE_STYLES = new Set(['auto', 'fast_payoff', 'brainhole_rule', 'persona_contrast', 'suspense_long']);

/** 读上次构思开关选择；坏数据回落默认，数值钳制到控件范围 */
export function loadIdeationPrefs(storage?: Pick<Storage, 'getItem'> | null): IdeationPrefs {
  try {
    const raw = (storage ?? window.localStorage).getItem(IDEATION_PREFS_KEY);
    if (!raw) return { ...IDEATION_PREFS_DEFAULT };
    const p = JSON.parse(raw) as Partial<IdeationPrefs>;
    return {
      count: Number.isFinite(p.count) ? Math.min(30, Math.max(1, Math.round(Number(p.count)))) : IDEATION_PREFS_DEFAULT.count,
      fuseMode: typeof p.fuseMode === 'boolean' ? p.fuseMode : IDEATION_PREFS_DEFAULT.fuseMode,
      fuseStyle: typeof p.fuseStyle === 'string' && FUSE_STYLES.has(p.fuseStyle) ? p.fuseStyle : 'auto',
      readOpeningChapters: typeof p.readOpeningChapters === 'boolean' ? p.readOpeningChapters : false,
      autoSelectOn: typeof p.autoSelectOn === 'boolean' ? p.autoSelectOn : true,
      alsoSaveGlobal: typeof p.alsoSaveGlobal === 'boolean' ? p.alsoSaveGlobal : false,
    };
  } catch {
    return { ...IDEATION_PREFS_DEFAULT };
  }
}

export function saveIdeationPrefs(prefs: IdeationPrefs, storage?: Pick<Storage, 'setItem'> | null): void {
  try {
    (storage ?? window.localStorage).setItem(IDEATION_PREFS_KEY, JSON.stringify(prefs));
  } catch {
    /* 记忆失败不打断创作 */
  }
}
