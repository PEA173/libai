/**
 * T-422 收口：**实现只有一份**，在 `@/views/ai-tools/ModelPickerModal`。
 *
 * 这个文件只做转出口 —— 「一键拉取模型」（views/ai-tools/ModelConfig.tsx）与
 * 「模型管理 → 获取可用模型」（components/ai/ModelManagerModal.tsx）两扇门
 * 拿到的是同一个组件对象，口径不会再分叉（搜索 + 动态全选 + 只写 id + 无计数/分页 +
 * 已在目录里的项不进候选）。改口径请改实现文件，不要在这里长第二份实现。
 */
export * from '@/views/ai-tools/ModelPickerModal';
export { default } from '@/views/ai-tools/ModelPickerModal';
