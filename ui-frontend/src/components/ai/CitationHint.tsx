import { Icon } from '@/design-system/icons';
import { CITATION_MISSING_HINT_TITLE } from '@/design-system/copy/plainCopy';
import type { CitationReport } from '../GlobalAIAssistant.types';
import { citationGap, citationGapText } from './citationGap';

/**
 * C-12（T-400）：这条回答里点名的路径 / URL 有查不到的 ⇒ 在答复下方补一行。
 *
 * 与 T-390 的 UnverifiedAnswerHint 并存，两者是不同维度：
 *   · T-390 问「这一轮有没有调工具」；
 *   · 这条问「引用本身对不对」（有工具调用也可能引错）。
 * 只报事实（哪几条没找到），不拦截、不改写正文，也不出现"幻觉/撒谎"这类判语。
 */
export function CitationHint({ report }: { report?: CitationReport | null }) {
  const gap = citationGap(report);
  if (!gap) return null;
  return (
    <div
      // T-462：闭环栈与排障都要能稳定定位这一行（原来只有 title / 行内样式，DOM 里没有钩子）
      data-testid="citation-hint"
      title={CITATION_MISSING_HINT_TITLE}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 4,
        marginTop: 4,
        fontSize: 11,
        lineHeight: '18px',
        color: 'var(--ds-text-tertiary)',
        wordBreak: 'break-all',
      }}
    >
      <Icon name="info" size={11} />
      {citationGapText(gap)}
    </div>
  );
}
