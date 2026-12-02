/**
 * T-466：产出物回流 —— 把内核 `present` 的投递帧换成成果画布能渲染的条目。
 *
 * 语义（改之前先读，这几条是这一层的全部理由）：
 *   · 只认**内核真投递**：帧来自内核 session 事件 deliverables/presented（经 P-14 投影、
 *     dsh_bridge 归一化成 SSE 的 `presented`）。里面每个 path 都是内核在 present 里
 *     fs.stat 过、确实存在的文件；没有帧就没有条目 —— 画布保持空态，绝不拿模型的
 *     自述（"我已经生成了大纲"）凑内容，那是造假。
 *   · **不复制内容**：present 的语义是"把磁盘上的文件指给用户看"，内容留在源文件。
 *     所以画布里的正文是路径 + 描述，不假装读过文件、不编造摘要。
 *   · **幂等**：同一次投递（turn + callId + path）重复到达只产出一条，重连/重放不刷屏。
 */
import { useCallback } from 'react';
import type React from 'react';
import type { ArtifactDeliverable } from './AgentArtifactCanvasDrawer';

/** 一次投递里的一条文件声明（内核 PresentedFile 的镜像）。 */
export interface PresentedFile {
  path: string;
  description?: string;
}

/** SSE `presented` 帧（后端 api/ai.py 原样转发 dsh_bridge 的归一化事件）。 */
export interface PresentedFrame {
  turn?: number;
  tool_call_id?: string;
  files?: PresentedFile[];
}

/** 尾段文件名：画布的标题用它，路径全量放在正文里。 */
export function presentedBasename(path: string): string {
  const at = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
  return at === -1 ? path : path.slice(at + 1);
}

/**
 * 读取一帧投递。结构不对 / 没有文件 ⇒ 空数组（调用方据此什么都不做）。
 * @param frame 任何来源的对象（SSE data）；本函数自己判类型，不信任调用方。
 */
export function presentedFilesFrom(frame: unknown): PresentedFile[] {
  if (!frame || typeof frame !== 'object') return [];
  const raw = (frame as { files?: unknown }).files;
  if (!Array.isArray(raw)) return [];
  const out: PresentedFile[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const path = String((item as { path?: unknown }).path || '').trim();
    if (!path) continue;
    const desc = (item as { description?: unknown }).description;
    out.push({
      path,
      description: typeof desc === 'string' && desc.trim() ? desc.trim() : undefined,
    });
  }
  return out;
}

/**
 * 一帧投递 → 画布条目（每个文件一条；一个文件就是一个成果物）。
 * @param frame SSE `presented` 帧
 * @param at 创建时间（默认现在；测试可注入，保证确定性）
 */
export function presentedArtifactsFrom(frame: unknown, at: string = new Date().toISOString()): ArtifactDeliverable[] {
  const files = presentedFilesFrom(frame);
  const callId = String((frame as { tool_call_id?: unknown })?.tool_call_id || '');
  const turn = (frame as { turn?: unknown })?.turn;
  return files.map((file, index) => {
    const id = `presented-${turn ?? 'x'}-${callId || 'x'}-${index}`;
    const body = [
      `文件：${file.path}`,
      ...(file.description ? [`说明：${file.description}`] : []),
      '',
      '这份成果物是磁盘上的真实文件，画布只指向它、不复制内容。',
    ].join('\n');
    return {
      id,
      title: presentedBasename(file.path),
      type: 'generic_doc' as const,
      content: body,
      createdAt: at,
      versions: [
        {
          versionIndex: 1,
          content: body,
          createdAt: at,
          summary: file.description || '模型本轮投递的成果物',
        },
      ],
    };
  });
}

/**
 * 并入画布列表：新的在前，同 id 不重复（投递帧可能因重连重放再来一次）。
 * @param prev 现有列表
 * @param added 本帧的条目
 */
export function mergePresentedArtifacts(
  prev: ArtifactDeliverable[],
  added: ArtifactDeliverable[],
): ArtifactDeliverable[] {
  if (added.length === 0) return prev;
  const seen = new Set(prev.map((item) => item.id));
  const fresh = added.filter((item) => !seen.has(item.id));
  if (fresh.length === 0) return prev;
  return [...fresh, ...prev];
}

/**
 * 绑定到画布状态的投递处理器：把一帧投递并进列表，并把光标移到最新的一条。
 * 三个流式入口（主对话 / 群聊 / 面板）共用同一个处理器 —— 少一份拷贝就少一处漏接。
 * @param setArtifacts 列表 setter（GlobalAIAssistant 的 artifacts state）
 * @param setActiveArtifactId 当前条目 setter
 */
export function usePresentedArtifacts(
  setArtifacts: React.Dispatch<React.SetStateAction<ArtifactDeliverable[]>>,
  setActiveArtifactId: (id: string) => void,
): (frame: unknown) => void {
  return useCallback((frame: unknown) => {
    const added = presentedArtifactsFrom(frame);
    if (added.length === 0) return;
    setArtifacts((prev) => mergePresentedArtifacts(prev, added));
    setActiveArtifactId(added[0].id);
  }, [setArtifacts, setActiveArtifactId]);
}
