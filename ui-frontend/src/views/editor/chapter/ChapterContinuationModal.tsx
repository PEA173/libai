import React from 'react';
import { Modal, Input, InputNumber } from 'antd';
import type { ThemeColors } from '../editorTypes';

export interface ChapterContinuationModalProps {
  open: boolean;
  onCancel: () => void;
  onStart: (instruction: string, targetWords: number) => void;
  writeInstruction: string;
  setWriteInstruction: (val: string) => void;
  writeTarget: number;
  setWriteTarget: (val: number) => void;
  isStreamingActive: boolean;
  theme: ThemeColors;
}

export const ChapterContinuationModal: React.FC<ChapterContinuationModalProps> = ({
  open,
  onCancel,
  onStart,
  writeInstruction,
  setWriteInstruction,
  writeTarget,
  setWriteTarget,
  isStreamingActive,
  theme,
}) => {
  return (
    <Modal
      title="AI 续写（门禁隔离）"
      open={open}
      onCancel={onCancel}
      onOk={() => {
        onCancel();
        onStart(writeInstruction.trim(), writeTarget);
      }}
      okText="开始续写"
      cancelText="取消"
      width={480}
      okButtonProps={{ disabled: isStreamingActive }}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12, paddingTop: 4 }}>
        <div style={{ fontSize: 12, color: theme.textTertiary, lineHeight: 1.6 }}>
          点开始即把本章末尾约 3000 字发给模型作续写起点；大纲/人物/世界观默认带，
          前文章节与历史片段只在工具栏「上下文」开启时才带。从正文结尾流式续写；
          生成文本先隔离预览，过章末钩子/人物状态等门禁
          才写入正文，未过门禁、重复拼接、半截句或字数偏差过大时会待你采纳或丢弃，
          不会直接插入保存。写期间正文锁定，写入后可一键撤销，原文绝不会被改写。
        </div>
        <Input.TextArea
          rows={3}
          value={writeInstruction}
          onChange={(e) => setWriteInstruction(e.target.value)}
          placeholder="续写要求（可留空=顺接前文自然续写）。例：让杜凌薇登场，与主角在训练场正面冲突"
          maxLength={500}
          showCount
        />
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 12, color: theme.textSecondary }}>本次续写字数</span>
          <InputNumber
            min={0}
            max={5000}
            step={100}
            value={writeTarget}
            onChange={(v) => setWriteTarget(Number(v) || 0)}
            style={{ width: 120 }}
          />
          <span style={{ fontSize: 11, color: theme.textTertiary }}>0 = 不限定（约 1000~1800 字收束）</span>
        </div>
      </div>
    </Modal>
  );
};
