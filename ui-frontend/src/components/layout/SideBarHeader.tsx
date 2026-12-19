/* ========================================
 * SideBarHeader — 侧栏头部**唯一**渲染器（T-408 · P1-1；T-418 拆成两行）
 *
 * 本体（deepseek-harness ui-sidebar/SidebarRoot.tsx:270-310）的侧栏顶只有一行：
 * 品牌/标题 + 折叠钮；内容区各自的东西都长在**它下面**，不是各自画一条头。
 * 我们原先三处视图各有一套头：作品/孵化是「Segmented + 两个裸 style 按钮」，
 * 浏览器是「标题 + 开关」，其余是「一段纯文字」——同一个 34px 的槽三种画法，
 * 折叠钮的位置也跟着变（审计 S-13 / §4 A7）。所以头收成一份。
 *
 * T-418（用户拍板，方案 B）：一行装不下。第一行标题 + 折叠钮 + 视图动作的固有宽度
 * 是 175.4px（标题 37.5 + 间距 6 + 分段 89.9 + 折叠钮 22 + 两侧内边距 20），
 * 侧栏一旦窄于它（实测 177px），antd Segmented 是 position:relative，会从左边压住
 * 静态定位的折叠钮并抢走点击——「折叠钮被裁一半」就是这么来的。分段挪到**第二行**
 * 独占，两行彻底不争宽度，第一行的折叠钮才能稳定拿到 28×28 的命中区。
 *
 * 断言见 components/layout/__tests__/sideBarMerged.test.tsx（三处视图同源）
 * 与 __tests__/sideBarT418.test.tsx（两行结构与折叠钮命中区）。
 * ======================================== */
import type { ReactNode } from 'react';
import { Icon } from '@/design-system/icons';
import { Tooltip } from '@/design-system/overlays';

/** 第二行（视图切换）的稳定 id：第一行那颗切换钮的 aria-controls 指它 */
export const SIDE_SWITCH_ROW_ID = 'ds-side-bar-switch-row';

export interface SideBarHeaderProps {
  /** 头部标题：视图名（导航型正文用自己的名字，如「设置」）。
   *  P0-2：作品/孵化视图不再传「工作区」——顶栏已有品牌名，这一行只留分段切换。 */
  title?: string;
  /** 收起侧栏（折叠成 56px rail）；单层顶栏后折叠钮在顶栏左端，
   *  内置浏览器面板头不再传（不渲染第二颗）。 */
  onCollapse?: () => void;
  /** 视图动作：渲染在第一行右端、折叠钮左边（如「收起作品/孵化切换」） */
  actions?: ReactNode;
  /** 视图切换槽：只有需要切的视图才传（作品 ↔ 孵化），与标题同行渲染（P0-2 合并一行） */
  children?: ReactNode;
}

export default function SideBarHeader({ title, onCollapse, actions, children }: SideBarHeaderProps) {
  return (
    <div className="ds-side-bar-header" data-side-header="true">
      <div className="ds-side-bar-head-row">
        <div className="ds-side-bar-head-main">
          {title ? (
            <span className="ds-side-bar-title" data-side-header-title="true">{title}</span>
          ) : null}
          {/* P0-2：分段切换并入第一行（原第二行独占，侧栏最小宽 200 已容得下
              分段+开合钮+折叠钮）；id 保留，开合钮 aria-controls 仍指它。 */}
          {children ? (
            <span className="ds-side-bar-head-switch" id={SIDE_SWITCH_ROW_ID}>
              {children}
            </span>
          ) : null}
          {actions}
        </div>
        {onCollapse ? (
          <Tooltip title="收起侧栏 (Ctrl+B)" placement="bottomRight">
            <button
              type="button"
              className="ds-side-bar-collapse"
              aria-label="切换主侧栏"
              aria-expanded
              onClick={onCollapse}
            >
              <Icon name="panel-left" size={16} />
            </button>
          </Tooltip>
        ) : null}
      </div>
    </div>
  );
}
