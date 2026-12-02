/**
 * T-430 · 冷启动的实测样本账（不再做剩余时间预测，见下）
 *
 * 事实前提（T-392 实测，已提交 7fa65a6）：
 *   t_boot（内核冷启动，spawn → 内核 session 事件）= 8.13 / 8.14 / 8.27 秒（热缓存），
 *   冷的时候 11.77 ~ 13.09 秒；--session-id 复用省不掉它。
 *
 * T-441 之后这里**只做一件事**：把这个软件自己实测过的 boot 耗时记成一本账
 * （最近 {@link BOOT_SAMPLE_MAX} 次）+ 读中位数，供排障与后续调优查。
 *
 * 曾经在这里算过「预计还需 N 秒」并上屏（T-430）—— 那条已按本体
 * （RunningStatus.tsx:20-40 只有一个指示器 + 已用时）整条删除：剩余时间是猜的，
 * 猜错就是撒谎。所以本模块**不再导出任何预测函数**，界面也不再引用它做倒计时。
 *
 * 落盘用 localStorage 但**不是可信数据**：读不到/写不进/内容坏了都当没有样本
 * （返回空数组 / null），不影响对话，也不影响界面任何一行字。
 */

/** localStorage 键（值是一个数字数组，单位毫秒） */
export const BOOT_SAMPLE_KEY = 'ds_ai_boot_samples_ms';

/** 只用最近几次样本算中位数（比平均值抗一次抖动） */
export const BOOT_SAMPLE_MAX = 5;

/** 样本合理区间（毫秒）：小于 200ms 不可能是真启动，大于 120s 多半是用户在等模型 */
export const BOOT_SAMPLE_MIN_MS = 200;
export const BOOT_SAMPLE_MAX_MS = 120000;

/** 只要有 getItem/setItem 就行（测试可注入，不必真浏览器） */
export type BootSampleStore = {
  getItem: (key: string) => string | null;
  setItem: (key: string, value: string) => void;
};

function pickStore(store?: BootSampleStore | null): BootSampleStore | null {
  if (store) return store;
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null;
    return window.localStorage;
  } catch {
    // 隐私模式 / 被禁用：没有样本就不是错误，界面退回实测区间
    return null;
  }
}

function sane(value: unknown): number | null {
  const n = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(n)) return null;
  if (n < BOOT_SAMPLE_MIN_MS || n > BOOT_SAMPLE_MAX_MS) return null;
  return n;
}

/**
 * 读实测样本（按记录先后，最多 {@link BOOT_SAMPLE_MAX} 条）。
 * 解析失败/内容不是数组都当没有样本，不抛。
 */
export function bootSamples(store?: BootSampleStore | null): number[] {
  const s = pickStore(store);
  if (!s) return [];
  try {
    const raw = s.getItem(BOOT_SAMPLE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const list = parsed.map(sane).filter((n): n is number => n !== null);
    return list.slice(-BOOT_SAMPLE_MAX);
  } catch {
    return [];
  }
}

/**
 * 记下一次实测 boot 耗时（毫秒）。只留最近 {@link BOOT_SAMPLE_MAX} 条。
 * 写盘失败只当这次没记上，不影响对话。
 * @param ms - spawn（准确说是请求发出）到内核 session 事件的实际耗时
 */
export function pushBootSample(ms: number, store?: BootSampleStore | null): void {
  const value = sane(ms);
  if (value === null) return;
  const s = pickStore(store);
  if (!s) return;
  try {
    const next = [...bootSamples(s), value].slice(-BOOT_SAMPLE_MAX);
    s.setItem(BOOT_SAMPLE_KEY, JSON.stringify(next));
  } catch {
    // 写不进就是没有样本，界面自会退化成实测区间
  }
}

/**
 * 最近几次实测 boot 耗时的中位数（毫秒）。这是一本**实测账**的读数，不是预测：
 * 界面不拿它倒计时（T-441 已删），只用来回答「这台机器最近冷启动通常多久」。
 * @returns 样本为空时 null —— 没测过就说没测过，不许拿默认值充数
 */
export function bootMedianMs(store?: BootSampleStore | null): number | null {
  const list = bootSamples(store);
  if (list.length === 0) return null;
  const sorted = [...list].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  const median = sorted.length % 2 === 0
    ? (sorted[mid - 1] + sorted[mid]) / 2
    : sorted[mid];
  return Number.isFinite(median) ? median : null;
}
