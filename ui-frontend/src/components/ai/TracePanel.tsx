/**
 * TracePanel —— 三处 AI 面板**共用的轨迹**（T-363）。
 *
 * 轨迹与步骤卡同源：两边读的都是 useTraceStore 里的真实 SSE 事件（没有事件就说没有，
 * 不造数据）。本文件只是把 components/ai/AssistantTrajectory 的正式名字固定下来，
 * 面板一律从这里 import，避免「创作面板直接摸 TracePanel、孵化和全局走
 * AssistantTrajectory」这种两套入口。
 */
export {
  AssistantTrajectoryView as TracePanel,
  TrajectoryTabLabel,
  useAssistantTraceEventCount,
} from './AssistantTrajectory';
export type {
  AssistantTrajectoryViewProps,
  TrajectoryTabLabelProps,
} from './AssistantTrajectory';
