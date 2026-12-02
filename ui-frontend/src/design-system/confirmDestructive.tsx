/* ========================================
 * confirmDestructive — 不可逆操作的确认框（全站唯一一份）
 *
 * 为什么要抽出来：删除同一个孵化项目有**两个入口**（侧栏行的 ✕ / 卡片与工作区 ⋮ 菜单），
 * 两边各写一份文案。侧栏那份只剩一句「确定删除「新建孵化项目」吗？」，而列表里同时躺着
 * 六个同名项目——既没说清删的是哪一条，也没说清会丢什么。已有一个项目
 * （13 张来源卡 / 393,990 字节）就是在"看着像确认"的框里被顺手删掉的。
 *
 * 确认框只有两件职责：**核对身份**、**交代代价**。少任何一件都是假确认。
 * 所以本模块把这两件做成必填字段，并把默认焦点放在「取消」上——
 * 不可逆动作不该被一次回车完成。
 * ======================================== */
import type { ModalFuncProps } from 'antd';

export interface DestructiveSpec {
  /** 动作标题，例：删除孵化项目《青玉坠的身世之谜》？ */
  title: string;
  /** 核对身份：让用户确认"是这一条，而不是旁边那条"（同名越多越重要） */
  identity: string[];
  /** 代价：会清掉什么。**只许报真实计数**，虚报等于把可信度花掉 */
  consequence: string[];
  /** 红字那句后果（例：本地库与后端记录一并删除，不可恢复。） */
  warning: string;
  /** 补充说明（例：已关联的正式作品不会被删除，只是失去孵化来源。） */
  note?: string;
  okText?: string;
  onConfirm: () => void;
}

/** 纯函数：spec → antd 参数。抽出来是为了能在 jsdom 里断言"焦点在取消上"这件事 */
export function destructiveModalProps(spec: DestructiveSpec): ModalFuncProps {
  const lines = [
    spec.identity.length > 0
      ? [
          <div key="h" className="ds-confirm-hint">
            核对是哪一条：
          </div>,
          ...spec.identity.map((t, i) => (
            <div key={`i${i}`} className="ds-confirm-line ds-confirm-id">
              {t}
            </div>
          )),
        ]
      : null,
    spec.consequence.length > 0
      ? spec.consequence.map((t, i) => (
          <div key={`c${i}`} className="ds-confirm-line">
            {t}
          </div>
        ))
      : null,
    <div key="w" className="ds-confirm-warn">
      {spec.warning}
    </div>,
    spec.note ? (
      <div key="n" className="ds-confirm-hint">
        {spec.note}
      </div>
    ) : null,
  ].flat();

  return {
    title: spec.title,
    content: <div className="ds-confirm-body">{lines}</div>,
    okText: spec.okText ?? '删除',
    okButtonProps: { danger: true },
    cancelText: '取消',
    /**
     * 焦点给「取消」。必须走这个 prop：antd 的 confirm 有自己的 `autoFocusButton`
     * （默认 'ok'），实测它盖掉按钮级 `autoFocus`——只写 cancelButtonProps.autoFocus
     * 时，真浏览器里回车照样把项目删了（e2e/delete-confirm.spec.ts 第 2 步抓到）。
     */
    autoFocusButton: 'cancel',
    onOk: () => spec.onConfirm(),
  };
}

/**
 * @param confirm 传 `App.useApp()` 的 `modal.confirm`（吃主题与暗色），
 *                不要传静态 `Modal.confirm`（项目规则：走 `<App>` 上下文）。
 */
export function confirmDestructive(
  confirm: (props: ModalFuncProps) => unknown,
  spec: DestructiveSpec,
): void {
  confirm(destructiveModalProps(spec));
}
