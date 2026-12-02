/**
 * T-013o：创作 AI 面板的入口选择（唯一的路径判定点）。
 *
 * 红线：档位绝不来自请求参数。前端只能决定「调哪个端点」——
 *   · 老路径 /api/ai/chat/stream → 后端 entrance ai_chat_stream（global 档）
 *   · 新入口 /api/agent/chat/stream → 后端服务端固定 creative 档（agent_run）
 * 两条路径的请求体完全同构（同一个 payload 构造器），差别只有 URL。
 *
 * 开关 CREATIVE_AI_TIER_ENTRY 存在后端（默认 "0"），前端只读它的状态，不自己判断档位：
 * 查询失败 / 未开启一律按「关闭」处理 → 走老路径，行为与今天逐位一致。
 */
import client from './client';
import { unwrapPayload } from './unwrap';

/** 老路径：全局 AI 助手入口（档位 global），流式事件格式与下面那条完全相同。 */
export const LEGACY_CHAT_STREAM_ENDPOINT = '/api/ai/chat/stream';
/** 新入口：服务端固定 creative 档，供创作面板使用。 */
export const CREATIVE_CHAT_STREAM_ENDPOINT = '/api/agent/chat/stream';

/**
 * 端点选择的纯函数（唯一的开关判定实现，单测直接断言它）。
 * @param creativeTierEntryEnabled 后端 CREATIVE_AI_TIER_ENTRY 是否开启
 */
export function resolveChatStreamEndpoint(creativeTierEntryEnabled: boolean): string {
  return creativeTierEntryEnabled ? CREATIVE_CHAT_STREAM_ENDPOINT : LEGACY_CHAT_STREAM_ENDPOINT;
}

let flagPromise: Promise<boolean> | null = null;

/**
 * 读后端开关状态（进程内只查一次）。
 * 任何异常/超时/非 true 的返回都按关闭处理：宁可留在今天的老路径，也不能让面板
 * 因为一次探测失败而静默换入口。
 */
export function creativeTierEntryEnabled(): Promise<boolean> {
  if (!flagPromise) {
    flagPromise = client
      .get<any, any>('/agent/creative-tier-entry')
      .then((resp) => {
        const data = unwrapPayload(resp);
        return data?.enabled === true;
      })
      .catch(() => false);
  }
  return flagPromise;
}

/** 创作面板调用处用这一个函数拿端点（开关决定走新入口还是老路径）。 */
export async function resolveCreativePanelEndpoint(): Promise<string> {
  return resolveChatStreamEndpoint(await creativeTierEntryEnabled());
}

/** 仅测试/诊断用：清掉缓存，让下一次调用重新读开关。 */
export function resetCreativeTierEntryCache(): void {
  flagPromise = null;
}
