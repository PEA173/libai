/* ========================================
 * useAutoCollapseSideBar — 窄屏自动折叠（T-378）
 *
 * 本体：低于 1024px 侧栏自动退成 56px rail（deepseek-harness ui-layout/columns.ts:19-23），
 * 用户手动展开仍然可以压在中间之上——所以这里只做「变窄时收起」，
 * 从不替用户展开（展开是用户的选择，或被抽屉打开动作强制，见 MainLayout）。
 *
 * 为什么用 matchMedia 而不是监听 resize + innerWidth：断点比较要跟 CSS 用同一把尺子
 * （max-width: 1023px 与「<1024」严格等价），且 matchMedia 只在跨断点时回调，
 * 拖动窗口不会每帧触发 store 写入。
 *
 * jsdom 里没有 matchMedia（undefined）：直接返回，不抛。测试用桩装一个。
 * ======================================== */
import { useEffect } from 'react';
import { SIDEBAR_AUTO_COLLAPSE_MAX, useLayoutStore } from '@/stores/useLayoutStore';

export function useAutoCollapseSideBar(): void {
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia(`(max-width: ${SIDEBAR_AUTO_COLLAPSE_MAX}px)`);
    /* C-1/C-5：自动折叠不是用户偏好——变窄时自动收的，变宽时自动还；
       用户自己在宽屏折的（autoCollapsed=false）不替他展开。旧实现只收不还，
       800px 拖过一次回 1600 仍是图标条，像设置被改了。 */
    let autoCollapsed = false;
    const collapseIfNarrow = () => {
      const st = useLayoutStore.getState();
      if (mq.matches) {
        if (!st.sideBarCollapsed) {
          autoCollapsed = true;
          st.setSideBarCollapsed(true);
        }
      } else if (autoCollapsed) {
        autoCollapsed = false;
        st.setSideBarCollapsed(false);
      }
    };
    collapseIfNarrow();
    // addEventListener 不是所有旧内核都有；拿不到就退化成「只在挂载/每页切换时判断」
    mq.addEventListener?.('change', collapseIfNarrow);
    return () => mq.removeEventListener?.('change', collapseIfNarrow);
  }, []);
}
