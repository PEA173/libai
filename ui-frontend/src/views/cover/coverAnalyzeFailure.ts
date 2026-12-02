/**
 * T-425：封面参考图「分析」失败的分类（唯一判定口）
 *
 * 现场（真机取证）：
 *   · 本机视觉引擎（llama-server，127.0.0.1:8090）没起；
 *   · 后端 call_llm 的优雅降级把上游原文拼进 detail：
 *     「AI 服务暂时不可用，请稍后重试或使用本地模型。 (Last error: All connection attempts failed)」；
 *   · 界面把它当人话弹出来（半截英文），另一条横幅又说「分析服务暂时繁忙」——
 *     两条都不是用户能拿去做事的句子。
 *
 * 结论：界面只认「哪一类失败」，从不显示后端/上游原文。
 *   分类依据：后端返回的那句中性说法（逐字匹配，对不上就是 unknown）。
 *   message / action 一律来自 plainCopy.COVER_ANALYZE_FAILURE_COPY。
 */
import {
  COVER_ANALYZE_FAILURE_COPY,
  type CoverAnalyzeFailureCopy,
  type CoverAnalyzeFailureKind,
} from '../../design-system/copy/plainCopy';

/** 后端返回的中性说法 → 类别（逐字匹配；对不上就不猜） */
const MESSAGE_TO_KIND: Record<string, CoverAnalyzeFailureKind> = {};
for (const key of Object.keys(COVER_ANALYZE_FAILURE_COPY) as CoverAnalyzeFailureKind[]) {
  MESSAGE_TO_KIND[COVER_ANALYZE_FAILURE_COPY[key].message] = key;
}

function readDetail(err: unknown): string {
  const data = (err as { response?: { data?: { detail?: unknown; message?: unknown } } })?.response?.data;
  const raw = typeof data?.detail === 'string' ? data.detail : data?.message;
  return typeof raw === 'string' ? raw.trim() : '';
}

/**
 * 把一次失败的 axios 错误归到八类之一。永远不返回原文——
 * 认不出来就是 unknown（界面只说「这次没分析成功，可以再试一次」）。
 */
export function classifyAnalyzeFailure(err: unknown): CoverAnalyzeFailureKind {
  const detail = readDetail(err);
  if (detail && MESSAGE_TO_KIND[detail]) return MESSAGE_TO_KIND[detail];
  return 'unknown';
}

/** 按类别取文案（失败类别已经算好时用，避免重复解包 err） */
export function analyzeFailureCopyOf(kind: CoverAnalyzeFailureKind): CoverAnalyzeFailureCopy {
  return COVER_ANALYZE_FAILURE_COPY[kind] ?? COVER_ANALYZE_FAILURE_COPY.unknown;
}
