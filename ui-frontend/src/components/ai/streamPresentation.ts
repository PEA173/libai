/**
 * 流式呈现的运行时读数（P0-5 起不再做“二次假打字”）。
 *
 * 历史背景：T-359 曾在渲染层用 `full.slice(0, n)` 把整段文本按 90 字/秒切开，
 * 因为当时内核只按 step 提交整段正文。P-09 之后内核已经发 `text_delta`，
 * 再切一次就是假动画：模型出字快、界面却慢，停止/断网后文字还会继续动。
 *
 * 当前职责只有两条：
 * 1. 已用时（从本轮开始到现在）；
 * 2. 零帧读数（自上一次有新内容以来多久）。
 * 真正的正文增量由 `chat-renderer` 直接渲染，本文件不再产生任何内容。
 */
import { useEffect, useState } from 'react';
import { assistantRunningElapsed } from '../../design-system/copy/plainCopy';

/**
 * 流式期间的「已用时」（秒）。首字前与思考阶段共用一个口径。
 * @param active - 是否仍在进行中（结束后停止计时并保留最后一次读数）
 * @returns 从挂载开始已经过去的秒数
 */
export function useElapsedSeconds(active: boolean): number {
  const [secs, setSecs] = useState<number>(0);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setSecs((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return secs;
}

/**
 * T-451 · 「多久没有新内容」的读数（秒）。
 *
 * 与 {@link useElapsedSeconds} 的区别：那个是「这一轮用了多久」，这个只算
 * **自上一次有新内容以来的时长** —— token 变了就归零。
 * 为什么要两个读数：用户需要知道「还在动但很慢」（已用时在涨）和
 * 「一个字都没来」（这个读数在涨）不是一回事。后端/传输层不给也没关系，
 * 这一层只数「渲染树有没有收到新内容」，两条通道（SSE/WS）都一样。
 *
 * @param active - 这一轮是否还在进行中（结束后停表，读数不再变）
 * @param token  - 任何能代表「有新内容到达」的值（这里传 timeline 引用）
 */
export function useStallSeconds(active: boolean, token: unknown): number {
  const [secs, setSecs] = useState<number>(0);
  useEffect(() => {
    if (!active) {
      setSecs(0);
      return;
    }
    setSecs(0);
    const timer = setInterval(() => setSecs((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, [active, token]);
  return secs;
}

/** 零帧多久算「长时间没字」：与传输层 STALL_NOTICE_MS 同口径（15 秒） */
export const STALL_NOTICE_AFTER_S = 15;

/* ── T-441 · 运行中只有一行 ────────────────────────────────────
 * 依据 docs/audit/parity-domainA-conversation.md D1-6 与本体 RunningStatus.tsx:20-40：
 * 本体只有一个运行指示器 + 已用时，没有阶段名、也不会预测剩余时间。
 * 原来这里的五档阶段名与 liveStageHint 的「预计还需 N 秒」都是额外发明的一层，
 * 且估错就是撒谎 —— 已整条删除。
 * 秒数仍只由本地计时器给（{@link useElapsedSeconds}），
 * 事件断流时读数照样在涨 —— 界面始终「在动」。
 */

/**
 * 运行中那一行的文案（唯一口径）。
 * @param seconds - 本地计时器读数（已用秒数）
 */
export function liveRunningText(seconds: number): string {
  return assistantRunningElapsed(seconds);
}
