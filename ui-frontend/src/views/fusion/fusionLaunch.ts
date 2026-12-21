/**
 * 熔炼启动的即时反馈通道。
 *
 * 点「开始熔炼」后要先读章节、落库、提炼骨架，这些长准备以前全堵在
 * 选书弹窗里，AI 面板要等全部做完才打开——用户只看到弹窗转圈，
 * 以为没进对话。现在点击瞬间先派发 preparing 事件：统一 AI 面板
 * 立即打开并显示阶段/百分比，准备在后台继续；成功后由既有的
 * global-ai:start-fusion-smelt 接手发短指令，失败/取消派发对应 phase
 * 在面板里明示，不假装已开始。
 */
export type FusionPreparingPhase = 'preparing' | 'failed' | 'cancelled';

export interface FusionPreparingDetail {
  phase: FusionPreparingPhase;
  /** 面板里显示的阶段文案，如「正在读取《X》第 3/10 章」 */
  text: string;
  /** 0–100；拿不到真实进度时不传，面板只显示阶段不编百分比 */
  percent?: number;
  /** 已选源书书名，面板标题行用 */
  books?: string[];
}

export const FUSION_PREPARING_EVENT = 'global-ai:fusion-preparing';
/** 面板里点「取消准备」时派发；正在准备的一方监听后中止 */
export const FUSION_PREPARING_CANCEL_EVENT = 'global-ai:fusion-preparing-cancel';
/** 准备失败后在面板里点「重新选书」时派发；熔炉工作台监听后重开选书弹窗 */
export const FUSION_REOPEN_PICKER_EVENT = 'global-ai:fusion-reopen-picker';

export function dispatchFusionPreparing(detail: FusionPreparingDetail): void {
  window.dispatchEvent(new CustomEvent(FUSION_PREPARING_EVENT, { detail }));
}
