/**
 * P0-4 AI 增强策略系统：唯一增强 API（/api/ai/enhance/run SSE 消费）。
 *
 * 纪律一：新增强 UI 只允许调用本函数；禁止引用 /api/ai/polish、
 * /api/ai/optimize、/api/ai/humanize、/api/ai/continue。
 */
import type {
  EnhanceFrame,
  EnhanceRunPayload,
  EnhancementIssue,
  ResolvedStrategyInfo,
  ValidatorReport,
} from '../views/editor/enhancementTypes';

export interface EnhanceStreamCallbacks {
  /** plan 帧：程序化「为什么这样改」+ 策略解析 */
  onPlan?: (issues: EnhancementIssue[], resolved: ResolvedStrategyInfo) => void;
  /** content 帧：流式正文（chunk） */
  onContent?: (content: string) => void;
  /** revise 帧：段落定向修正说明（第二次 LLM 请求，仅监控展示） */
  onRevise?: (message: string) => void;
  /** validator 帧：校验报告 */
  onValidator?: (report: ValidatorReport, round: number) => void;
  /** done 帧：终态（original/revised/report/usage） */
  onDone?: (result: {
    original: string;
    revised: string;
    report: ValidatorReport | undefined;
    usage: Record<string, number>;
  }) => void;
  /** error 帧 / 网络错误：任何失败路径（P0-4-A：正文保持原文） */
  onError?: (message: string) => void;
}

/**
 * 发起增强任务（SSE 流式）。
 * @returns AbortController — 用户「撤消/停止」时调用 controller.abort()（SSE 中断场景）
 */
export function enhanceRunStream(
  payload: EnhanceRunPayload,
  callbacks: EnhanceStreamCallbacks,
): AbortController {
  const controller = new AbortController();

  (async () => {
    try {
      const resp = await fetch('/api/ai/enhance/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      if (!resp.ok) {
        callbacks.onError?.(`HTTP ${resp.status}: ${resp.statusText}`);
        return;
      }
      const reader = resp.body?.getReader();
      if (!resp.body || !reader) {
        callbacks.onError?.('无法读取响应流');
        return;
      }
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed.startsWith('data: ')) continue;
          let frame: EnhanceFrame;
          try {
            frame = JSON.parse(trimmed.slice(6));
          } catch {
            continue; // 跳过畸形帧
          }
          switch (frame.type) {
            case 'plan':
              callbacks.onPlan?.(frame.issues || [], frame.resolved);
              break;
            case 'content':
              callbacks.onContent?.(frame.content || '');
              break;
            case 'revise':
              callbacks.onRevise?.(frame.content || '');
              break;
            case 'validator':
              callbacks.onValidator?.(frame.report, frame.round);
              break;
            case 'error':
              callbacks.onError?.(frame.content || '增强失败');
              return;
            case 'done':
              callbacks.onDone?.({
                original: frame.original ?? '',
                revised: frame.revised ?? '',
                report: frame.report,
                usage: frame.usage ?? {},
              });
              break;
          }
        }
      }
    } catch (e: any) {
      if (e?.name === 'AbortError') {
        // 主动中断（P0-4-A：仅取消展示，正文从未被写入）
        callbacks.onError?.('已取消本次增强，正文保持原文未变');
        return;
      }
      callbacks.onError?.(e?.message || '增强请求失败，正文保持原文未变');
    }
  })();

  return controller;
}