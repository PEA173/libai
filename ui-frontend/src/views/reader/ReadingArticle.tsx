/**
 * ReadingArticle — 阅读正文共用渲染（B58）：阅读器与编辑器「阅读预览」
 * 用同一套排版（字号/行高/段距/主题色都读 readingPrefs 唯一真源），
 * 预览看到的即阅读器里看到的。
 */
import { Typography } from 'antd';
import { readingThemeColors, type ReadingTheme } from './readingPrefs';

const { Title } = Typography;

export function ReadingArticle({
  title,
  paragraphs,
  fontSize,
  theme,
}: {
  title: string;
  paragraphs: string[];
  fontSize: number;
  theme: ReadingTheme;
}) {
  const colors = readingThemeColors(theme);
  return (
    <div
      data-testid="reading-article"
      style={{
        background: colors.bg,
        color: colors.color,
        fontSize,
        lineHeight: 1.9,
        padding: '28px 32px',
        minHeight: '100%',
        boxSizing: 'border-box',
      }}
    >
      <Title level={3} style={{ marginBottom: 28, color: colors.color, fontWeight: 700 }}>
        {title}
      </Title>
      {paragraphs.length === 0 ? (
        <p style={{ opacity: 0.65 }}>本章暂无正文。</p>
      ) : (
        paragraphs.map((text, i) => (
          <p key={i} style={{ margin: '0 0 1em', textIndent: '2em' }}>
            {text}
          </p>
        ))
      )}
    </div>
  );
}
