/**
 * 「写描述 / 用参考图」二选一 · 纯函数层（T-274 / 设计 T-269 §1）
 *
 * 真源只有一个：既有的 creationMode 枚举；新形态是它的**派生视图**。
 * 不新增第二个可写 state —— 否则「开关显示用参考图、请求却走写描述」这种脏状态
 * 没人能一眼看出来。旧枚举值一个都不改名：老记录、深链、数据库历史天然可读，零迁移。
 */
import type { CreationMode } from '../../api/cover';

/** 顶部二选一的两个形态 */
export type CreationApproach = 'prompt' | 'reference';

/** 只存枚举原值（命名对齐 ds.cover.paramPanelWidth），不存 prompt|reference */
export const COVER_MODE_STORAGE_KEY = 'ds.cover.creationMode';

const VALID_MODES: ReadonlySet<string> = new Set<CreationMode>([
  'full_creation',
  'style_reference',
  'comp_reference',
  'style_and_comp',
]);

/** 带参考图的三个旧值（后两个在界面上已不可选，只剩 initialMode / 历史记录通道） */
export function isReferenceMode(mode: CreationMode | string | null | undefined): boolean {
  return mode === 'style_reference' || mode === 'comp_reference' || mode === 'style_and_comp';
}

/** 形态 ⇠ 枚举的唯一映射：undefined / 脏值一律落到 prompt（新用户默认写描述） */
export function deriveApproach(mode: CreationMode | string | null | undefined): CreationApproach {
  return isReferenceMode(mode) ? 'reference' : 'prompt';
}

/**
 * reference 形态的子模式：由两个槽位的实际内容推导。
 * 两槽都空 ⇒ 用上次记忆值（记忆值若是 full_creation 就回到 style_and_comp）；
 * 此时生成会被前置校验拦下（缺参考图），不会静默改成别的模式。
 */
export function deriveReferenceMode(
  styleSlot: string,
  compSlot: string,
  remembered: CreationMode,
): CreationMode {
  const hasStyle = !!styleSlot;
  const hasComp = !!compSlot;
  if (hasStyle && hasComp) return 'style_and_comp';
  if (hasStyle) return 'style_reference';
  if (hasComp) return 'comp_reference';
  return remembered === 'full_creation' ? 'style_and_comp' : remembered;
}

/** 读存储必须容忍脏数据：未知值、手改、隐私模式 → 一律回落 undefined（交给上层兜底） */
export function readStoredMode(): CreationMode | undefined {
  try {
    const raw = localStorage.getItem(COVER_MODE_STORAGE_KEY);
    return raw && VALID_MODES.has(raw) ? (raw as CreationMode) : undefined;
  } catch (err) {
    console.warn('[cover] 读取创作方式记忆失败', err);
    return undefined;
  }
}

/** 优先级：显式 prop > 存储 > 默认（写描述） */
export function resolveInitialMode(prop?: CreationMode): CreationMode {
  return prop ?? readStoredMode() ?? 'full_creation';
}

/** 只写枚举原值；写入失败不崩（隐私模式下 localStorage 会抛） */
export function persistCreationMode(mode: CreationMode): void {
  try {
    localStorage.setItem(COVER_MODE_STORAGE_KEY, mode);
  } catch (err) {
    console.warn('[cover] 记住创作方式失败', err);
  }
}
