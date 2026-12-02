/**
 * CoverPromptReadonlyCard —— 用参考图形态里的「提示词由系统自动生成」说明卡（T-274）
 *
 * 这一档刻意**没有任何输入控件**：禁用输入框等于暗示"本来能写"，
 * 而 V2 的请求体里根本没有 prompt 字段 —— 能写却发不出去就是撒谎。
 * 说明卡只交代两件事：谁在写提示词、想改要切哪一档。
 */
import React from 'react';
import { Typography } from 'antd';
import {
  COVER_PROMPT_READONLY_BODY,
  COVER_PROMPT_READONLY_SWITCH,
  COVER_PROMPT_READONLY_TITLE,
  COVER_PROMPT_READONLY_USED,
} from '../../../design-system/copy/plainCopy';
import type { CoverBlockTheme } from './blockTheme';

const { Text } = Typography;

export interface CoverPromptReadonlyCardProps {
  theme: CoverBlockTheme;
}

export const CoverPromptReadonlyCard: React.FC<CoverPromptReadonlyCardProps> = ({ theme }) => (
  <div
    data-testid="cover-prompt-readonly"
    style={{
      background: theme.groupBg,
      borderRadius: 8,
      padding: '10px 12px',
      marginBottom: 12,
    }}
  >
    <Text strong style={{ display: 'block', fontSize: 11, color: theme.textSecondary, letterSpacing: 0.5 }}>
      {COVER_PROMPT_READONLY_TITLE}
    </Text>
    <Text style={{ display: 'block', fontSize: 12, color: theme.textPrimary, marginTop: 6, lineHeight: 1.6 }}>
      {COVER_PROMPT_READONLY_BODY}
    </Text>
    <Text style={{ display: 'block', fontSize: 11, color: theme.textSecondary, marginTop: 4, lineHeight: 1.6 }}>
      {COVER_PROMPT_READONLY_USED}
    </Text>
    <Text style={{ display: 'block', fontSize: 11, color: theme.accent, marginTop: 4, lineHeight: 1.6 }}>
      {COVER_PROMPT_READONLY_SWITCH}
    </Text>
  </div>
);

export default CoverPromptReadonlyCard;
