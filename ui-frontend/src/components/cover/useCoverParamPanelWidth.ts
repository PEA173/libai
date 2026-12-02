/**
 * useCoverParamPanelWidth —— 「封面参数」面板宽度的唯一一份运行时状态（T-230）
 *
 * 为什么抽成 hook 而不是写在 CoverStudio 里：拖拽 / 键盘 ←/→ / 双击复位 / 刷新读取
 * 这四条路径必须改同一个数，边界也只夹一处。抽出来后，单测可以拿这个 hook 搭一台
 * 最小面板，跑的就是页面里真正在跑的那段代码，而不是测试里重写一遍的仿制品。
 *
 * 两层宽度：
 *  · storedWidth  —— 用户意图（落 localStorage 的值，只受静态 [280, 520] 约束）；
 *  · width        —— 实际渲染宽（再叠一道「视口 45%」上限，窗口变窄时自动收）。
 * 窗变宽后 storedWidth 还在，面板会跟着回到用户当初拖的位置。
 */
import { useCallback, useEffect, useState } from 'react';
import {
  COVER_PARAM_DEFAULT_WIDTH,
  clampCoverParamWidth,
  readCoverParamWidth,
  saveCoverParamWidth,
} from './coverParamPanelResize';

export interface CoverParamPanelWidthApi {
  /** 可直接落到 style.width 的宽度（已按视口夹过） */
  width: number;
  /** 用户意图宽度（未按视口夹） */
  storedWidth: number;
  viewportWidth?: number;
  /** 提交一个新宽度：夹边界 + 落盘 + 重渲染，三步一次做完 */
  commit: (next: number) => void;
  /** 双击 / Home：回默认宽 */
  reset: () => void;
}

export function useCoverParamPanelWidth(): CoverParamPanelWidthApi {
  const [storedWidth, setStoredWidth] = useState<number>(() => readCoverParamWidth());
  const [viewportWidth, setViewportWidth] = useState<number | undefined>(
    () => (typeof window === 'undefined' ? undefined : window.innerWidth),
  );

  useEffect(() => {
    const onResize = () => setViewportWidth(window.innerWidth);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const commit = useCallback((next: number) => {
    setStoredWidth(saveCoverParamWidth(clampCoverParamWidth(next, viewportWidth)));
  }, [viewportWidth]);

  const reset = useCallback(() => {
    setStoredWidth(saveCoverParamWidth(COVER_PARAM_DEFAULT_WIDTH));
  }, []);

  return {
    width: clampCoverParamWidth(storedWidth, viewportWidth),
    storedWidth,
    viewportWidth,
    commit,
    reset,
  };
}
