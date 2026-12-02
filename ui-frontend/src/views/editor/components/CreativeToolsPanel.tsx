import { useState } from 'react';
import { ThinkingBlock } from '@/components/ai/chat-renderer';
/**
 * CreativeToolsPanel — 创作工具 Tab 面板
 * 从 ChapterEditor.tsx 提取（原行 1925-2071）
 *
 * 包含润色面板和工具列表
 */
import { Typography, Button, Select, List } from 'antd';
import {
  ThunderboltOutlined,
  EditOutlined,
  TeamOutlined,
  ApartmentOutlined,
  StarOutlined,
  ToolOutlined,
  SwapOutlined,
} from '@ant-design/icons';
import { message } from 'antd';
import type { ThemeColors } from '../editorTypes';
import HunkDiffReviewCard from './HunkDiffReviewCard';
import { Icon } from '../../../design-system/icons';

const { Text } = Typography;

/* ========== 组件 Props ========== */
export interface CreativeToolsPanelProps {
  THEME: ThemeColors;
  isDark?: boolean;
  polishMode: boolean;
  setPolishMode: (v: boolean) => void;
  polishResult: string;
  polishThinking?: string;
  setPolishResult: (v: string) => void;
  polishLoading: boolean;
  polishSelectedText: string;
  polishStyle: string;
  setPolishStyle: (v: string) => void;
  handlePolish: () => Promise<void>;
  onStopPolish?: () => void;
  applyPolishResult: (overrideContent?: string) => void;
  openPolishWithSelection: () => void;
}

/* ========== 组件 ========== */
export default function CreativeToolsPanel({
  THEME,
  isDark = false,
  polishMode,
  setPolishMode,
  polishResult,
  polishThinking,
  setPolishResult,
  polishLoading,
  polishSelectedText,
  polishStyle,
  setPolishStyle,
  handlePolish,
  onStopPolish,
  applyPolishResult,
  openPolishWithSelection,
}: CreativeToolsPanelProps) {
  // 智能精修产出结果后，默认直接展示 Hunk 块级差异审查卡片（P1 体验核心）
  const [showHunkReview, setShowHunkReview] = useState(true);
  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
      {polishMode ? (
        /* 润色面板 */
        <div>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 }}>
            <Text strong style={{ color: THEME.textPrimary, fontSize: 14, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <Icon name="sparkles" size={14} tone="accent" /> 智能精修
            </Text>
            <Button size="small" type="text" onClick={() => { setPolishMode(false); setPolishResult(''); }}>
              返回工具列表
            </Button>
          </div>

          {polishSelectedText && (
            <div style={{
              padding: 10, borderRadius: 8, marginBottom: 12,
              background: THEME.cardBg, border: `1px solid ${THEME.border}`, fontSize: 12,
              color: THEME.textSecondary, maxHeight: 120, overflow: 'auto',
            }}>
              <Text type="secondary" style={{ fontSize: 11, display: 'block', marginBottom: 4 }}>选中文本：</Text>
              {polishSelectedText.slice(0, 300)}{polishSelectedText.length > 300 ? '...' : ''}
            </div>
          )}

          <div style={{ marginBottom: 12 }}>
            <Text style={{ color: THEME.textTertiary, fontSize: 12, display: 'block', marginBottom: 6 }}>精修风格</Text>
            <Select
              value={polishStyle}
              onChange={setPolishStyle}
              size="small"
              style={{ width: '100%' }}
              options={[
                { value: 'default', label: '默认润色' },
                { value: 'ancient', label: '古风语境' },
                { value: 'tense', label: '紧张战斗' },
                { value: 'psychological', label: '心理挣扎' },
                { value: 'atmosphere', label: '环境烘托' },
                { value: 'emotional', label: '情感细腻' },
                { value: 'dialogue', label: '对话优化' },
                { value: 'concise', label: '精简凝练' },
              ]}
            />
          </div>

          {polishLoading ? (
            <Button
              danger
              block
              onClick={onStopPolish}
              style={{ marginBottom: 12 }}
            >
              停止精修
            </Button>
          ) : (
            <Button
              type="primary"
              block
              onClick={handlePolish}
              style={{ marginBottom: 12 }}
            >
              开始精修
            </Button>
          )}

          {Boolean(polishThinking) && (
            <div style={{ marginBottom: 12 }}>
              <ThinkingBlock
                thinking={polishThinking!}
                isDark={Boolean(isDark)}
                isStreaming={polishLoading}
              />
            </div>
          )}

          {polishResult && (
            showHunkReview ? (
              <div style={{ marginBottom: 12 }}>
                <HunkDiffReviewCard
                  originalText={polishSelectedText}
                  revisedText={polishResult}
                  isDark={Boolean(isDark)}
                  title="精修改动逐块审查"
                  onApply={(finalText) => {
                    applyPolishResult(finalText);
                    setShowHunkReview(false);
                  }}
                  onCancel={() => setShowHunkReview(false)}
                />
              </div>
            ) : (
              <div style={{
                padding: 12, borderRadius: 8, marginBottom: 12,
                background: THEME.cardBg, border: `1px solid ${THEME.border}`,
              }}>
                <Text type="secondary" style={{ fontSize: 11, display: 'block', marginBottom: 6 }}>精修结果：</Text>
                <div style={{
                  fontSize: 13, color: THEME.textPrimary, lineHeight: 1.8,
                  maxHeight: 300, overflow: 'auto', whiteSpace: 'pre-wrap',
                }}>
                  {polishResult}
                </div>
                <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
                  <Button type="primary" size="small" onClick={() => applyPolishResult()}>
                    替换正文
                  </Button>
                  <Button size="small" icon={<SwapOutlined />} onClick={() => setShowHunkReview(true)}>
                    块级审查采纳
                  </Button>
                  <Button size="small" onClick={() => { navigator.clipboard.writeText(polishResult); message.success('已复制'); }}>
                    复制结果
                  </Button>
                </div>
              </div>
            )
          )}
        </div>
      ) : (
        /* 工具列表 */
        <>
          <Text style={{ color: THEME.textTertiary, fontSize: 12, display: 'block', marginBottom: 16 }}>
            常用创作工具
          </Text>
          <List
            dataSource={[
              { icon: <ThunderboltOutlined />, title: '一键续写', desc: '基于上下文自动续写500-1000字' },
              { icon: <EditOutlined />, title: '段落润色', desc: '优化文笔，提升表达质量', action: 'polish' },
              { icon: <TeamOutlined />, title: '角色对话生成', desc: '根据角色性格生成自然对话' },
              { icon: <ApartmentOutlined />, title: '剧情逻辑检查', desc: '检查前后文逻辑一致性' },
              { icon: <StarOutlined />, title: '金句生成', desc: '为关键场景生成点睛之笔' },
              { icon: <ToolOutlined />, title: '大纲展开', desc: '将大纲节点展开为详细内容' },
            ]}
            renderItem={item => (
              <List.Item
                style={{
                  padding: '10px 12px',
                  borderRadius: 8,
                  cursor: 'pointer',
                  border: 'none',
                  marginBottom: 4,
                }}
                className="tool-list-item"
                onClick={() => {
                  if (item.action === 'polish') openPolishWithSelection();
                }}
                onMouseEnter={e => {
                  (e.currentTarget as HTMLElement).style.background = THEME.hoverBg;
                }}
                onMouseLeave={e => {
                  (e.currentTarget as HTMLElement).style.background = 'transparent';
                }}
              >
                <List.Item.Meta
                  avatar={
                    <div
                      style={{
                        width: 36,
                        height: 36,
                        borderRadius: 8,
                        background: THEME.activeBg,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        color: THEME.accent,
                      }}
                    >
                      {item.icon}
                    </div>
                  }
                  title={
                    <Text style={{ color: THEME.textPrimary, fontSize: 13, fontWeight: 500 }}>
                      {item.title}
                    </Text>
                  }
                  description={
                    <Text style={{ color: THEME.textTertiary, fontSize: 12 }}>
                      {item.desc}
                    </Text>
                  }
                />
              </List.Item>
            )}
          />
        </>
      )}
    </div>
  );
}
