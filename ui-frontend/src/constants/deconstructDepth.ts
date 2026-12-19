/**
 * 拆书深度/范围档位（单一事实来源）
 *
 * 排行榜页「AI 一键拆书」弹窗与孵化中心「AI 扫榜」面板共用同一份档位定义，
 * 避免两处档位/超时各自漂移（AGENTS.md 规则 A：同质功能必须消融）。
 *
 * channel:
 * - cookie：仅前 10 章免费正文（快速，依赖番茄 Cookie 有效性）
 * - book_source：番茄免费部分 + 书源 VIP 部分
 */
export interface DeconstructDepth {
  key: string;
  label: string;
  channel: 'cookie' | 'book_source';
  /** 前 N 章；null = 全本 */
  max: number | null;
  /** 请求超时（毫秒）：随章节数伸缩，全本给足 30 分钟 */
  timeout: number;
  /** 长线抽样：>0 时仅全书均匀取 N 个窗口拆（报告/台账只代表抽样段） */
  sampleWindows?: number;
}

export const DECONSTRUCT_DEPTHS: DeconstructDepth[] = [
  { key: 'quick', label: '快速 · 前 10 章', channel: 'cookie', max: 10, timeout: 180_000 },
  { key: 'std', label: '标准 · 前 50 章', channel: 'book_source', max: 50, timeout: 600_000 },
  { key: 'deep', label: '深度 · 前 100 章（推荐）', channel: 'book_source', max: 100, timeout: 900_000 },
  { key: 'extreme', label: '超深 · 前 200 章', channel: 'book_source', max: 200, timeout: 1_800_000 },
  // 方案 A：全本预估上限提到 60 分钟（异步任务化后此值主要用于耗时预期与警告阈值）
  { key: 'full', label: '全本（耗时可能很久）', channel: 'book_source', max: null, timeout: 3_600_000 },
  // 长线抽样：全书均匀取 6 窗（首窗固定含开篇），少量调用覆盖全书跨度；
  // 官方拆书方法提醒「火文精髓不会只在开篇里」，但连续拆全本成本高——折中档
  { key: 'sample', label: '长线抽样 · 全书 6 窗', channel: 'book_source', max: null, timeout: 1_800_000, sampleWindows: 6 },
];

/** 默认档位：深度 · 前 100 章（两处历史默认一致） */
export const DEFAULT_DECONSTRUCT_DEPTH_KEY = 'deep';

/** 按 key 找档位；找不到（含历史持久化值）回退默认档 */
export function findDeconstructDepth(key: string): DeconstructDepth {
  return (
    DECONSTRUCT_DEPTHS.find((d) => d.key === key) ??
    DECONSTRUCT_DEPTHS.find((d) => d.key === DEFAULT_DECONSTRUCT_DEPTH_KEY)!
  );
}

/** 批4B 类别1/4：拆书深度两页共享同一份上次选择，不再每页重选、两页各记各的 */
const DEPTH_STORAGE_KEY = 'libai_deconstruct_depth';
export function loadDeconstructDepthKey(): string {
  try {
    const v = localStorage.getItem(DEPTH_STORAGE_KEY) || '';
    return DECONSTRUCT_DEPTHS.some((d) => d.key === v) ? v : DEFAULT_DECONSTRUCT_DEPTH_KEY;
  } catch { return DEFAULT_DECONSTRUCT_DEPTH_KEY; }
}
export function saveDeconstructDepthKey(key: string): void {
  try { localStorage.setItem(DEPTH_STORAGE_KEY, findDeconstructDepth(key).key); } catch { /* 本页生效 */ }
}

/** 档位的可读范围文案（状态行/日志/Tooltip 共用） */
export function depthRangeText(d: DeconstructDepth): string {
  if (d.sampleWindows) return `全书抽样 ${d.sampleWindows} 窗`;
  return d.max === null ? '全本' : `前 ${d.max} 章`;
}
