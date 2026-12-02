/**
 * ScenePanel.tsx - 场景面板（v4.1 #39）
 *
 * 挂载于 /editor 右侧面板：展示当前章节的场景/段落。
 * 场景划分规则（确定性，0 token）：
 *  - <hr> 或全符号行（--- / *** / * * * / —— / —）为场景分隔符
 *  - h1/h2 标题开启新场景（标题作为场景名）
 *  - 其余段落归入当前场景
 * 场景颜色标注 + 点击通过 CustomEvent('editor-scene-jump') 跳转编辑器选区。
 */
import React, { useEffect, useMemo, useState } from 'react';
import { Empty, Tag, Tooltip, Button } from 'antd';
import { ReloadOutlined, AimOutlined } from '@ant-design/icons';
import { useNovelStore } from '../../stores/useNovelStore';
import type { ThemeColors } from './editorTypes';

/* ========== 场景模型 ========== */

interface SceneBlock {
  type: 'heading' | 'paragraph';
  text: string;
  level?: number;
}

export interface Scene {
  id: string;
  title: string;
  blocks: SceneBlock[];
  wordCount: number;
  color: string;
  /** 场景首段文本（用于编辑器跳转定位） */
  firstText: string;
}

const SCENE_COLORS = [
  'var(--ds-primary)',
  'var(--ds-success)',
  'var(--ds-warning)',
  'var(--ds-error)',
  'var(--ds-info)',
  'var(--ds-accent)',
  'var(--ds-status-warning-fg)',
  'var(--ds-status-error-fg)',
];

/** 场景分隔符（全符号行 / 修饰符行） */
const SCENE_BREAK_PATTERN = /^(?:\s*(?:-{3,}|\*{3,}|—{2,}|~{3,}|\* \* \*|\s*·\s*){1}\s*)$/;

/* ========== HTML 块级解析（确定性规则） ========== */

/** 去除 HTML 标签（保留文本），纯正则实现便于单测 */
function stripTags(html: string): string {
  return html
    .replace(/<br\s*\/?>/gi, ' ')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .trim();
}

/**
 * 将章节 HTML 切分为块列表，再聚合为场景。
 * 导出为纯函数便于测试。
 */
export function parseScenes(html: string): Scene[] {
  if (!html) return [];

  // 1) 提取块级元素（h1-h6 / p / hr）
  const blocks: Array<{ tag: string; text: string }> = [];
  const tagRe = /<(h[1-6]|p|hr)(?:\s[^>]*)?>([\s\S]*?)<\/\1>|<hr(?:\s[^>]*)?\/?>/gi;
  let m: RegExpExecArray | null;
  while ((m = tagRe.exec(html)) !== null) {
    const tag = m[1] ? m[1].toLowerCase() : 'hr';
    if (tag === 'hr') {
      blocks.push({ tag: 'hr', text: '' });
    } else {
      const text = stripTags(m[2] || '').replace(/\s+/g, ' ');
      blocks.push({ tag, text });
    }
  }

  // 2) 无块标记时按换行兜底切分
  if (blocks.length === 0) {
    html
      .replace(/<[^>]+>/g, '\n')
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)
      .forEach((line) => blocks.push({ tag: 'p', text: line }));
  }

  // 3) 聚合成场景
  const scenes: Scene[] = [];
  let current: Scene | null = null;

  const openScene = (): Scene => {
    const scene: Scene = {
      id: `scene-${scenes.length + 1}`,
      title: '',
      blocks: [],
      wordCount: 0,
      color: SCENE_COLORS[scenes.length % SCENE_COLORS.length],
      firstText: '',
    };
    scenes.push(scene);
    return scene;
  };

  for (const b of blocks) {
    const level = b.tag.startsWith('h') ? Number(b.tag[1]) : undefined;
    const isHeading = b.tag.startsWith('h') && (level === 1 || level === 2);
    const isBreak = b.tag === 'hr' || (b.tag === 'p' && SCENE_BREAK_PATTERN.test(b.text));
    if (isBreak || isHeading) {
      // 分隔符 / h1-h2 标题均结束当前场景（标题属于新场景，作为其名称）
      current = null;
    }
    if (isBreak) continue;
    if (!current) current = openScene();
    current.blocks.push({ type: isHeading ? 'heading' : 'paragraph', text: b.text, level });
    current.wordCount += b.text.length;
    if (isHeading && !current.title) {
      current.title = b.text;
    }
    if (!current.firstText) current.firstText = b.text;
  }

  // 4) 兜底标题：无标题场景取首段前 20 字
  scenes.forEach((s) => {
    if (!s.title) {
      s.title = s.firstText ? (s.firstText.length > 20 ? `${s.firstText.slice(0, 20)}…` : s.firstText) : '空白场景';
    }
  });

  return scenes.filter((s) => s.blocks.length > 0);
}

/* ========== 组件 ========== */

interface ScenePanelProps {
  novelId: string;
  theme: ThemeColors;
}

const ScenePanel: React.FC<ScenePanelProps> = ({ theme }) => {
  const currentChapter = useNovelStore((s) => s.currentChapter);
  const [refreshTick, setRefreshTick] = useState(0);
  const [activeSceneId, setActiveSceneId] = useState<string | null>(null);

  const scenes = useMemo(() => parseScenes(currentChapter?.content || ''), [currentChapter?.content, refreshTick]);

  // 章节切换时清空选中态
  useEffect(() => {
    setActiveSceneId(null);
  }, [currentChapter?.id]);

  const handleJump = (scene: Scene) => {
    setActiveSceneId(scene.id);
    // 与 ChapterEditor 通过 CustomEvent 通信，跳转编辑器选区并滚动可见
    window.dispatchEvent(
      new CustomEvent('editor-scene-jump', { detail: { text: scene.firstText, sceneId: scene.id } })
    );
  };

  if (!currentChapter) {
    return (
      <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
        <Empty description="未打开章节" />
      </div>
    );
  }

  const totalWords = scenes.reduce((sum, s) => sum + s.wordCount, 0);

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 12 }}>
      {/* 顶部统计 */}
      <div
        style={{
          background: theme.cardBg,
          border: `1px solid ${theme.border}`,
          borderRadius: 8,
          padding: '10px 12px',
          marginBottom: 12,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
        }}
      >
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 13, fontWeight: 500, color: theme.textPrimary, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {currentChapter.title || '未命名章节'}
          </div>
          <div style={{ fontSize: 12, color: theme.textTertiary, marginTop: 2 }}>
            {scenes.length} 个场景 · {totalWords.toLocaleString()} 字
          </div>
        </div>
        <Tooltip title="重新解析场景">
          <Button
            type="text"
            size="small"
            icon={<ReloadOutlined />}
            onClick={() => setRefreshTick((t) => t + 1)}
            style={{ color: theme.textSecondary }}
          />
        </Tooltip>
      </div>

      {scenes.length === 0 ? (
        <Empty description="当前章节暂无内容" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        scenes.map((scene, idx) => {
          const active = activeSceneId === scene.id;
          const preview = scene.blocks.find((b) => b.type === 'paragraph')?.text || scene.firstText;
          const excerpt = preview.length > 60 ? `${preview.slice(0, 60)}…` : preview;
          return (
            <div
              key={scene.id}
              onClick={() => handleJump(scene)}
              style={{
                background: active ? theme.activeBg : theme.cardBg,
                border: `1px solid ${active ? scene.color : theme.border}`,
                borderLeft: `3px solid ${scene.color}`,
                borderRadius: 8,
                padding: '8px 10px',
                marginBottom: 8,
                cursor: 'pointer',
                transition: 'all 0.2s',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                <Tag color={scene.color} style={{ margin: 0, fontSize: 10, lineHeight: '18px', border: 'none' }}>
                  S{idx + 1}
                </Tag>
                <span style={{ fontSize: 12, fontWeight: 500, color: theme.textPrimary, flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {scene.title}
                </span>
                <span style={{ fontSize: 10, color: theme.textTertiary, whiteSpace: 'nowrap' }}>
                  {scene.wordCount}字
                </span>
              </div>
              {excerpt && (
                <div style={{ fontSize: 11, color: theme.textSecondary, lineHeight: 1.5, display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                  {excerpt}
                </div>
              )}
            </div>
          );
        })
      )}

      {/* 底部操作提示 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '4px 2px', color: theme.textTertiary, fontSize: 11 }}>
        <AimOutlined />
        <span>点击场景跳转到编辑器对应段落</span>
      </div>
    </div>
  );
};

export default ScenePanel;
