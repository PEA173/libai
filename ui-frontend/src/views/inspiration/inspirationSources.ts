/* ========================================
 * inspirationSources — 灵感暂存箱的来源分类（唯一真源）
 *
 * 2026-11-06（T-368）：这 8 项以前只长在 InspirationBox 的「来源」下拉里，
 * 左栏（panelKind: 'materials-nav'）要把它们列成导航，于是抽到这里：
 * 下拉、左栏、以及 test 断言共用同一份 —— 三处各写一份就会出现
 * 「左栏点得到、下拉里没有」的两套分类。
 *
 * value 是后端 source_type 的原始取值，'' 表示不过滤（全部来源）。
 * ======================================== */

export interface InspirationSourceOption {
  value: string;
  label: string;
}

/** 来源筛选选项（业务场景入口） */
export const SOURCE_FILTERS: InspirationSourceOption[] = [
  { value: '', label: '全部来源' },
  { value: 'manual', label: '我的灵感' },
  { value: 'reading', label: '阅读收藏' },
  { value: 'ai_reader', label: 'AI-Reader 分析' },
  { value: 'ranking', label: 'AI扫榜对标' },
  { value: 'book_analysis', label: '拆书分析' },
  { value: 'fusion_result', label: '融合结果' },
  { value: 'imported_work', label: '来自作品' },
];

/** 左栏与下拉共用的 URL 参数名：只要这一处，改动不会漏掉另一边 */
export const SOURCE_PARAM = 'source';
