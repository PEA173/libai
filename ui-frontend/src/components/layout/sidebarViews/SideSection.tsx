/* ========================================
 * SideSection — 侧栏容器里的一个「段」
 *
 * 对齐 VS Code 实测结构：一个侧栏容器纵向并列多个段，段头自己就是折叠按钮
 * （可访问名形如「资源管理器部分: xxx」），段级动作长在段头右侧而不是容器头。
 *
 * 段头做成真正的 <button>：可 Tab 聚焦、Enter/Space 原生可触发，不需要手写
 * keydown。动作区做它的兄弟节点而不是塞进按钮里——<button> 套 <button> 是
 * 非法 DOM，React 会告警且屏幕阅读器读不出嵌套项；同时动作区仍 stopPropagation，
 * 防日后有人在段头行上加点击处理时把折叠一起触发。
 * ======================================== */
import { useId, type MouseEvent, type ReactNode } from 'react';
import { Icon } from '@/design-system/icons';

export interface SideSectionProps {
  /** 段类型名，如「章节」「大纲」；渲染成「章节部分: 当前作品名」 */
  title: string;
  /** 内容名，可空（空则只显示「章节部分」） */
  objectName?: string | null;
  collapsed: boolean;
  onToggle: () => void;
  /** 段级就地动作，渲染在段头右侧 */
  actions?: ReactNode;
  /**
   * 折叠时保留子树（display:none）而不卸载：children 里有 portal 宿主时必须用——
   * 卸载会让页面侧退回「原地渲染浮层」兜底，目录盖正文（2026-09-30 实测）。
   */
  keepMounted?: boolean;
  children: ReactNode;
}

export default function SideSection({
  title,
  objectName,
  collapsed,
  onToggle,
  actions,
  keepMounted,
  children,
}: SideSectionProps) {
  const bodyId = useId();
  const label = objectName ? `${title}部分: ${objectName}` : `${title}部分`;

  const stopActions = (e: MouseEvent<HTMLDivElement>) => {
    e.stopPropagation();
  };

  const bodyRendered = keepMounted || !collapsed;

  return (
    <section className="ds-side-section">
      <div className="ds-side-section-head">
        <button
          type="button"
          className="ds-side-section-toggle"
          aria-expanded={!collapsed}
          aria-controls={bodyRendered ? bodyId : undefined}
          onClick={onToggle}
        >
          <Icon name={collapsed ? 'chevron-right' : 'chevron-down'} size={12} />
          <span className="ds-side-section-title">{label}</span>
        </button>
        {actions != null && (
          <div className="ds-side-section-actions" onClick={stopActions}>
            {actions}
          </div>
        )}
      </div>
      {bodyRendered && (
        <div
          id={bodyId}
          className="ds-side-section-body"
          style={collapsed ? { display: 'none' } : undefined}
          hidden={collapsed}
        >
          {children}
        </div>
      )}
    </section>
  );
}
