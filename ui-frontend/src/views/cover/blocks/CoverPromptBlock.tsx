/**
 * CoverPromptBlock —— 「写描述」形态的提示词块（T-267 搬运 + T-274 归属）
 *
 * 行为一字未改：能写、能看出是扫榜带进来的、留空交给后端按风格与作品信息生成。
 * T-274 只改了它的归属：现在只在「写描述」形态渲染。
 */
import React from 'react';
import { Button, Input, Tag, Typography } from 'antd';
import { DownOutlined, ThunderboltOutlined, UpOutlined } from '@ant-design/icons';
import {
  COVER_NEGATIVE_PLACEHOLDER,
  COVER_NEGATIVE_TOGGLE,
  COVER_PROMPT_AI_WRITE,
  COVER_PROMPT_AUTO_HINT,
  COVER_PROMPT_BLOCK_TITLE,
  COVER_PROMPT_BLOCK_TOGGLE,
  COVER_PROMPT_COUNT,
  COVER_PROMPT_MAX_LENGTH,
  COVER_PROMPT_PLACEHOLDER,
  COVER_PROMPT_PREFILL_BADGE,
  COVER_PROMPT_PREFILL_CLEAR,
} from '../../../design-system/copy/plainCopy';
import type { CoverBlockTheme } from './blockTheme';

const { Text } = Typography;
const { TextArea } = Input;

export interface CoverPromptBlockProps {
  prompt: string;
  negativePrompt: string;
  /** 这次的内容是从扫榜带进来的（不标出来，用户分不清哪些字是自己写的） */
  prefill: boolean;
  open: boolean;
  negativeOpen: boolean;
  theme: CoverBlockTheme;
  onPromptChange: (value: string) => void;
  onNegativeChange: (value: string) => void;
  onToggleOpen: () => void;
  onToggleNegative: () => void;
  onClearPrefill: () => void;
  onAiWritePrompt?: () => void;
  aiWritingPrompt?: boolean;
}

export const CoverPromptBlock: React.FC<CoverPromptBlockProps> = ({
  prompt,
  negativePrompt,
  prefill,
  open,
  negativeOpen,
  theme,
  onPromptChange,
  onNegativeChange,
  onToggleOpen,
  onToggleNegative,
  onClearPrefill,
  onAiWritePrompt,
  aiWritingPrompt,
}) => (
  <div data-testid="cover-group-prompt" style={{ background: theme.groupBg, borderRadius: 8, padding: '12px 12px 0', marginBottom: 12 }}>
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
      <Text style={{ fontSize: 11, color: theme.textSecondary, fontWeight: 600, letterSpacing: 0.5 }}>
        {COVER_PROMPT_BLOCK_TITLE}
      </Text>
      {prefill && (
        <Tag
          color="blue"
          data-testid="cover-prompt-prefill-badge"
          style={{ fontSize: 10, borderRadius: 4, marginInlineEnd: 0 }}
        >
          {COVER_PROMPT_PREFILL_BADGE}
        </Tag>
      )}
      <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 2 }}>
        {onAiWritePrompt && (
          <Button
            size="small"
            type="link"
            loading={aiWritingPrompt}
            icon={<ThunderboltOutlined />}
            data-testid="cover-prompt-ai-write"
            style={{ paddingInline: 4, fontSize: 11 }}
            onClick={onAiWritePrompt}
          >
            {COVER_PROMPT_AI_WRITE}
          </Button>
        )}
        {prefill && (
          <Button
            size="small" type="link" style={{ paddingInline: 4, fontSize: 11 }}
            data-testid="cover-prompt-prefill-clear"
            onClick={onClearPrefill}
          >
            {COVER_PROMPT_PREFILL_CLEAR}
          </Button>
        )}
        <Button
          size="small" type="text"
          data-testid="cover-prompt-toggle"
          aria-label={COVER_PROMPT_BLOCK_TOGGLE(open)}
          title={COVER_PROMPT_BLOCK_TOGGLE(open)}
          icon={open ? <UpOutlined /> : <DownOutlined />}
          onClick={onToggleOpen}
        />
      </div>
    </div>

    {open && (
      <>
        <div style={{ marginBottom: 10 }}>
          <TextArea
            data-testid="cover-prompt-input"
            value={prompt}
            onChange={(e) => onPromptChange(e.target.value)}
            placeholder={COVER_PROMPT_PLACEHOLDER}
            autoSize={{ minRows: 3, maxRows: 8 }}
            maxLength={COVER_PROMPT_MAX_LENGTH}
            style={{ fontSize: 12 }}
          />
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginTop: 4 }}>
            <Text style={{ fontSize: 10, color: theme.textSecondary }}>{COVER_PROMPT_AUTO_HINT}</Text>
            <Text data-testid="cover-prompt-count" style={{ fontSize: 10, color: theme.textSecondary, flexShrink: 0 }}>
              {COVER_PROMPT_COUNT(prompt.length, COVER_PROMPT_MAX_LENGTH)}
            </Text>
          </div>
        </div>

        <div style={{ marginBottom: 10 }}>
          <Button
            type="text" size="small"
            data-testid="cover-negative-toggle"
            aria-label={COVER_NEGATIVE_TOGGLE(negativeOpen)}
            icon={negativeOpen ? <UpOutlined /> : <DownOutlined />}
            onClick={onToggleNegative}
            style={{ paddingInline: 0, fontSize: 11, color: theme.textSecondary, height: 22 }}
          >
            {COVER_NEGATIVE_TOGGLE(negativeOpen)}
          </Button>
          {negativeOpen && (
            <>
              <TextArea
                data-testid="cover-negative-input"
                value={negativePrompt}
                onChange={(e) => onNegativeChange(e.target.value)}
                placeholder={COVER_NEGATIVE_PLACEHOLDER}
                autoSize={{ minRows: 2, maxRows: 6 }}
                maxLength={COVER_PROMPT_MAX_LENGTH}
                style={{ fontSize: 12, marginTop: 6 }}
              />
              <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 4 }}>
                <Text data-testid="cover-negative-count" style={{ fontSize: 10, color: theme.textSecondary }}>
                  {COVER_PROMPT_COUNT(negativePrompt.length, COVER_PROMPT_MAX_LENGTH)}
                </Text>
              </div>
            </>
          )}
        </div>
      </>
    )}
  </div>
);

export default CoverPromptBlock;
