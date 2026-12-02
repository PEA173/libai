import React from 'react';
import type { ThemeColors } from '../editorTypes';

interface ChapterEditorStylesProps {
  theme: ThemeColors;
}

export const ChapterEditorStyles: React.FC<ChapterEditorStylesProps> = React.memo(({ theme }) => {
  return (
    <style>{`
      .tiptap {
        outline: none;
        min-height: 500px;
        padding: 16px 0;
      }
      .tiptap p {
        text-indent: 2em;
        margin: 0 0 12px;
      }
      /* 双流派融合②：AI 刚改动过的段落——accent 底色 + 左侧竖条，
         一直亮到作者点「知道了」或回滚（不自动消失，免得改完就忘了改在哪） */
      .ai-change-mark {
        background: var(--ds-accent-soft);
        box-shadow: inset 3px 0 0 0 var(--ds-accent);
        border-radius: 2px;
      }
      .tiptap p.is-editor-empty:first-child::before {
        content: attr(data-placeholder);
        float: left;
        color: ${theme.textTertiary};
        pointer-events: none;
        height: 0;
        font-style: italic;
      }
      .tiptap h1, .tiptap h2, .tiptap h3 {
        text-indent: 0;
        margin: 16px 0 8px;
      }
      .tiptap ul, .tiptap ol {
        padding-left: 2em;
        margin: 8px 0;
      }
      .tiptap li {
        text-indent: 0;
      }
      .tiptap mark {
        background-color: var(--ds-warning-bg, var(--ds-accent-soft));
        border-radius: 2px;
        padding: 0 2px;
      }
    `}</style>
  );
});

ChapterEditorStyles.displayName = 'ChapterEditorStyles';
