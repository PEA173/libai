/**
 * ModelEffortControl —— 三处 AI 面板**共用的模型 + 思考强度控件**（T-363）。
 *
 * 真实现在 AIModelControl（T-343 把「选模型」和「选思考强度」合成一个控件：
 * 收起态显示「模型短名 · 强度」，点开上半选模型、下半选强度）。
 * 本文件固定正式入口名，并把它在面板里的**摆放形态**（AiPanelModelBar：包状态点、
 * 窄面板压缩、写 data-testid）一并导出 —— 三处 import 同一个模块，
 * 就不可能出现「一处是 antd Select、一处是胶囊」。
 *
 * 纪律：面板不许直接 import AIModelControl（那是第二份摆放实现），
 * 一律走本文件或 AiPanelAnatomy 的 AiPanelModelBar。t363 测试会拦。
 */
export { AIModelControl } from './AIModelControl';
export { AiPanelModelBar as ModelEffortControl } from './AiPanelAnatomy';
