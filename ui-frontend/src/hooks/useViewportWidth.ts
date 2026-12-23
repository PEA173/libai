import { useEffect, useState } from 'react';

/**
 * 窗口宽度（响应式）。
 *
 * 为什么要有这个 hook：AI 面板的让位量（MainLayout 的 marginRight）和面板自身宽度
 * 都要按窗口宽度收口，而 render 里直接读 `window.innerWidth` **不会随窗口缩放重算**。
 * 实测：1920 下打开创作 AI 助手面板，再把窗口拖窄到 1100，marginRight 仍停在 800px，
 * 编辑器 main 算下来是 0 —— 正文整个消失，必须关掉面板再打开才恢复。
 *
 * 只在 resize 时 setState；React 对相同数值会 bail out，所以拖窗口不会造成连环渲染。
 */
export function useViewportWidth(): number {
  const [width, setWidth] = useState<number>(() =>
    typeof window === 'undefined' ? 1280 : window.innerWidth
  );

  useEffect(() => {
    let rafId: number | null = null;
    const onResize = () => {
      if (rafId !== null) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = null;
        setWidth(window.innerWidth);
      });
    };
    // 挂载后补读一次：首帧的 state 初值可能与实际视口不一致（如窗口刚被 DevTools 改过）
    setWidth(window.innerWidth);
    window.addEventListener('resize', onResize);
    return () => {
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      window.removeEventListener('resize', onResize);
    };
  }, []);

  return width;
}

/** 窗口高度（响应式）：面板高度/纵向钳制同理不能 render 读 innerHeight，
 *  纵向拖窗后不重算会停在旧高、底边出屏或留大缝。 */
export function useViewportHeight(): number {
  const [height, setHeight] = useState<number>(() =>
    typeof window === 'undefined' ? 1000 : window.innerHeight
  );
  useEffect(() => {
    let rafId: number | null = null;
    const onResize = () => {
      if (rafId !== null) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = null;
        setHeight(window.innerHeight);
      });
    };
    setHeight(window.innerHeight);
    window.addEventListener('resize', onResize);
    return () => {
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      window.removeEventListener('resize', onResize);
    };
  }, []);
  return height;
}
