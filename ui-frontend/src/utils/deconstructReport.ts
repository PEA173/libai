/**
 * deconstructReport.ts — 拆书 coverage 成果渲染（批1B）
 *
 * 后端拆书返回的 coverage 里有商业拆解报告 / 开篇精拆 / 节奏统计等 v3 成果，
 * 排行榜与题材雷达此前只渲染 genes 四项、其余整段丢弃，用户花了模型额度
 * 拆出的报告看不到、存进灵感箱的也只是书名作者等元数据。
 * 这里把 coverage 的报告类字段通用渲染成 Markdown，两处共用同一口径。
 */

const SECTION_TITLES: Array<[string, string]> = [
  ['report', '商业拆解报告'],
  ['opening', '开篇精拆'],
  ['pacing', '节奏统计'],
];

function renderValue(value: unknown, depth: number): string[] {
  if (value === null || value === undefined) return [];
  if (typeof value === 'string') {
    const text = value.trim();
    return text ? [text] : [];
  }
  if (typeof value === 'number' || typeof value === 'boolean') return [String(value)];
  if (Array.isArray(value)) {
    const lines: string[] = [];
    for (const item of value) {
      if (item === null || item === undefined || item === '') continue;
      if (typeof item === 'object') {
        const sub = renderValue(item, depth + 1);
        if (sub.length) lines.push(...sub.map((l) => `- ${l}`));
      } else {
        lines.push(`- ${String(item)}`);
      }
    }
    return lines;
  }
  if (typeof value === 'object') {
    const lines: string[] = [];
    for (const [key, v] of Object.entries(value as Record<string, unknown>)) {
      if (v === null || v === undefined || v === '') continue;
      if (typeof v === 'object') {
        const sub = renderValue(v, depth + 1);
        if (sub.length) {
          lines.push(`${'#'.repeat(Math.min(3 + depth, 6))} ${key}`);
          lines.push(...sub);
        }
      } else {
        lines.push(`- **${key}**：${String(v)}`);
      }
    }
    return lines;
  }
  return [];
}

/** coverage → 报告 Markdown；没有报告类成果时返回空串（不编占位）。 */
export function coverageReportMarkdown(coverage: unknown): string {
  if (!coverage || typeof coverage !== 'object') return '';
  const cov = coverage as Record<string, unknown>;
  const sections: string[] = [];
  for (const [key, title] of SECTION_TITLES) {
    const lines = renderValue(cov[key], 0);
    if (lines.length) sections.push(`## ${title}\n${lines.join('\n')}`);
  }
  const degraded = Array.isArray(cov.degraded) ? cov.degraded.filter(Boolean) : [];
  if (degraded.length) {
    sections.push(`> ⚠️ 本次拆书有降级环节：${degraded.join('、')}，相关结论请谨慎参考。`);
  }
  if (cov.cached_full) {
    sections.push('> ℹ️ 本书此前已拆过，本次直接载入历史结果（未重新调用模型）。');
  }
  return sections.join('\n\n');
}
