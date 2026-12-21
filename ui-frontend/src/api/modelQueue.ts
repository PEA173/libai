/**
 * 模型队列明示（AI 等待反馈）：后端登记了正在占用模型的长任务
 * （导入识别/抽取设定/审稿/AI 续写），等待时轮询这里，
 * 把「前面有什么在跑、已跑多久」说给作者听，不许干等没反应。
 */
import { client } from './client';

export interface ModelQueueItem {
  label: string;
  elapsed_seconds: number;
}

export async function fetchModelQueue(): Promise<ModelQueueItem[]> {
  try {
    const res: any = await client.get('/creative/model-queue');
    const active = res?.data?.active ?? res?.active;
    return Array.isArray(active) ? active : [];
  } catch {
    return [];
  }
}

/** 把队列拼成一句人话；excludeLabel 是自己这件任务，不算「前面排队」 */
export function formatQueueAhead(items: ModelQueueItem[], excludeLabel: string): string {
  const others = items.filter((i) => i.label !== excludeLabel);
  if (!others.length) return '';
  const desc = others
    .map((i) => `「${i.label}」已运行 ${i.elapsed_seconds} 秒`)
    .join('、');
  return `前面有任务在占用同一模型：${desc}，本次可能要排队等它跑完`;
}
