/**
 * 分析完成事件总线（V23）
 *
 * 创作作品分析（AnalysisGatePanel / 自动分析 / 增量分析）完成后广播，
 * 6 个工具页（人物图谱/世界地图/时间线/百科/势力/冲突）订阅后自动 refetch，
 * 避免「分析完了工具页还是空」的陈旧状态。
 */

type AnalysisEvent = {
  readerNovelId: string;
  /** 本次分析覆盖的章节数 */
  chaptersAnalyzed?: number;
  /** 是否全部章节已完成分析 */
  allDone?: boolean;
};

type Listener = (evt: AnalysisEvent) => void;

const listeners = new Set<Listener>();

/** 广播一次分析完成事件 */
export function emitAnalysisDone(evt: AnalysisEvent): void {
  listeners.forEach((fn) => {
    try {
      fn(evt);
    } catch (e) {
      console.error('[analysisBus] 订阅者处理失败:', e);
    }
  });
}

/** 订阅分析完成事件，返回取消订阅函数 */
export function onAnalysisDone(fn: Listener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

/** 清空所有订阅（测试/热更新用） */
export function clearAnalysisListeners(): void {
  listeners.clear();
}
