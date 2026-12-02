/**
 * CoverApproachSwitch —— 「写描述 / 用参考图」顶部二选一（T-274）
 *
 * 为什么是 Segmented 而不是两张卡：面板最窄 280px，两张卡会吃掉 80px+ 纵向空间，
 * 把「封面文字」挤出首屏；而顶部二选一是互斥的全局开关，语义上就是分段控制器。
 *
 * 为什么 sticky：控件跟着滚走的话，用户滚到「参数」区想换形态就得先滚回顶部 ——
 * 固定在滚动区顶部后，切换时视口不动、控件始终在手边，两件事一起解决。
 */
import React, { useCallback } from 'react';
import { Segmented } from 'antd';
import { DS_Z } from '../../../design-system/tokens/layers';
import {
  COVER_APPROACH_ARIA_LABEL,
  COVER_APPROACH_PROMPT,
  COVER_APPROACH_REFERENCE,
} from '../../../design-system/copy/plainCopy';
import type { CreationApproach } from '../coverApproach';
import type { CoverBlockTheme } from './blockTheme';

export interface CoverApproachSwitchProps {
  approach: CreationApproach;
  onChange: (next: CreationApproach) => void;
  theme: CoverBlockTheme;
}

const OPTIONS = [
  { value: 'prompt', label: COVER_APPROACH_PROMPT },
  { value: 'reference', label: COVER_APPROACH_REFERENCE },
];

export const CoverApproachSwitch: React.FC<CoverApproachSwitchProps> = ({ approach, onChange, theme }) => {
  /* 分段控制器自己只认 ←/→；这里补 Enter（真实浏览器里 Enter 不会选中 radio，
     所以不会和原生行为打架）。够不着鼠标的人也能换档。 */
  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent) => {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      onChange(approach === 'prompt' ? 'reference' : 'prompt');
    },
    [approach, onChange],
  );

  return (
    <div
      data-testid="cover-approach-switch"
      role="group"
      aria-label={COVER_APPROACH_ARIA_LABEL}
      onKeyDown={handleKeyDown}
      style={{
        position: 'sticky',
        top: 0,
        zIndex: DS_Z.panel,
        // 必须是不透明底色：内容会从它下面滚过去，透出来就成了两层字叠在一起
        background: theme.panelBg,
        paddingTop: 2,
        paddingBottom: 8,
        marginBottom: 10,
        borderBottom: '1px solid ' + theme.panelBorder,
      }}
    >
      <Segmented
        block
        size="small"
        value={approach}
        onChange={(value) => onChange(value as CreationApproach)}
        options={OPTIONS}
      />
    </div>
  );
};

export default CoverApproachSwitch;
