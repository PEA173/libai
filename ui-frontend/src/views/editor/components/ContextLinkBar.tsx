/**
 * ContextLinkBar — 上下文关联面板
 * 从 ChapterEditor.tsx 提取（原行 1463-1573）
 *
 * 编辑区上方的上下文关联控制栏：开关、字数、章节快捷选择
 */
import { Typography, Space, Tooltip, Switch, InputNumber, Tag } from 'antd';
import { ShareAltOutlined, QuestionCircleOutlined } from '@ant-design/icons';
import type { ThemeColors } from '../editorTypes';
import ContextBudgetBar from '../../../components/ContextBudgetBar';
import { useSettingsStore } from '@/stores/useSettingsStore';

const { Text } = Typography;

/* ========== 组件 Props ========== */
export interface ContextLinkBarProps {
  THEME: ThemeColors;
  contextEnabled: boolean;
  setContextEnabled: (v: boolean) => void;
  contextCharCount: number;
  setContextCharCount: (v: number) => void;
  contextChapterCount: number | null;
  setContextChapterCount: (v: number | null) => void;
  novelId?: string;
  chapterId?: string;
  lockedText?: string;
}

/* ========== 组件 ========== */
/* 2026-09-30 起不再独立成行（用户要求移到编辑器工具栏）：本组件作为
   EditorToolbar 行尾「上下文关联」按钮的 Popover 内容渲染，根样式相应改为
   弹层形态（定宽、纵向排布、无行级边框背景）。 */
export default function ContextLinkBar({
  THEME,
  contextEnabled,
  setContextEnabled,
  contextCharCount,
  setContextCharCount,
  contextChapterCount,
  setContextChapterCount,
  novelId,
  chapterId,
}: ContextLinkBarProps) {
  return (
    <div
      style={{
        width: 440,
        display: 'flex',
        flexDirection: 'column',
        gap: 12,
        padding: '2px 0',
      }}
    >
      {/* 头部标题与总开关 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingBottom: 6, borderBottom: `1px solid ${THEME.border}` }}>
        <Space size={6} align="center">
          <ShareAltOutlined style={{ color: contextEnabled ? THEME.accent : THEME.textTertiary, fontSize: 14 }} />
          <Text style={{ color: contextEnabled ? THEME.textPrimary : THEME.textSecondary, fontSize: 13, fontWeight: 600 }}>
            正文前文关联
          </Text>
          <Tooltip title="关：续写/改写不带前面章节的正文。开：按下面字数和章节范围带。平台、大纲、人物设定一直带，不受这个开关影响。">
            <QuestionCircleOutlined style={{ color: THEME.textTertiary, fontSize: 12, cursor: 'pointer' }} />
          </Tooltip>
        </Space>
        <Space size={6} align="center">
          <Text style={{ fontSize: 12, color: contextEnabled ? THEME.accent : THEME.textTertiary }}>
            {contextEnabled ? '已开启' : '已关闭'}
          </Text>
          <Switch
            size="small"
            checked={contextEnabled}
            onChange={setContextEnabled}
            style={{ background: contextEnabled ? THEME.accent : undefined }}
          />
        </Space>
      </div>

      <div style={{ fontSize: 12, color: THEME.textSecondary, lineHeight: 1.6 }}>
        平台、大纲、人物设定一直带给 AI。这个开关只管前面章节的正文：关了不带，开了才带。
        你点续写会带本章已写的结尾，点审稿会带本章，划选会带选中的一段——这是你点的，不受开关影响。
      </div>

      {contextEnabled && (
        <>
          {/* 关联字数设置 */}
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <Space size={4} align="center">
              <Text style={{ color: THEME.textSecondary, fontSize: 12, minWidth: 80 }}>关联前文字数:</Text>
              <InputNumber
                size="small"
                min={500}
                max={30000}
                step={500}
                value={contextCharCount}
                onChange={v => setContextCharCount(v || 2000)}
                style={{
                  width: 78,
                  background: THEME.cardBg,
                  borderColor: THEME.border,
                }}
                styles={{
                  input: {
                    color: THEME.textPrimary,
                    fontSize: 12,
                    height: 24,
                    padding: '0 6px',
                  },
                }}
              />
              <Text style={{ color: THEME.textTertiary, fontSize: 11 }}>字</Text>
            </Space>
            <Space size={4}>
              {[2000, 5000, 10000, 20000].map(cnt => {
                const active = contextCharCount === cnt;
                return (
                  <Tag
                    key={cnt}
                    onClick={() => setContextCharCount(cnt)}
                    style={{
                      cursor: 'pointer',
                      fontSize: 11,
                      margin: 0,
                      padding: '0 6px',
                      borderRadius: 10,
                      borderColor: active ? THEME.accent : THEME.border,
                      background: active ? THEME.accent : 'transparent',
                      color: active ? 'var(--ds-text-on-brand)' : THEME.textTertiary,
                    }}
                  >
                    {cnt >= 10000 ? `${cnt / 10000}万字` : `${cnt}字`}
                  </Tag>
                );
              })}
            </Space>
          </div>

          {/* 快捷选择关联章节 */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Text style={{ color: THEME.textSecondary, fontSize: 12, minWidth: 80 }}>关联章节范围:</Text>
            <Space size={6} align="center" wrap>
              {[
                { count: 1, label: '上一章' },
                { count: 3, label: '最近3章' },
                { count: 5, label: '最近5章' },
              ].map(opt => {
                const active = contextChapterCount === opt.count;
                return (
                  <Tag
                    key={opt.count}
                    style={{
                      color: active ? 'var(--ds-text-on-brand)' : THEME.textSecondary,
                      borderColor: active ? THEME.accent : THEME.border,
                      background: active ? THEME.accent : 'transparent',
                      cursor: 'pointer',
                      fontSize: 11,
                      borderRadius: 10,
                      padding: '0 8px',
                      margin: 0,
                    }}
                    onClick={() => setContextChapterCount(active ? null : opt.count)}
                  >
                    {opt.label}
                  </Tag>
                );
              })}
              <Tag
                style={{
                  color: contextChapterCount === null ? 'var(--ds-text-on-brand)' : THEME.textSecondary,
                  borderColor: contextChapterCount === null ? THEME.accent : THEME.border,
                  background: contextChapterCount === null ? THEME.accent : 'transparent',
                  cursor: 'pointer',
                  fontSize: 11,
                  borderRadius: 10,
                  padding: '0 8px',
                  margin: 0,
                }}
                onClick={() => setContextChapterCount(null)}
              >
                不限制
              </Tag>
            </Space>
          </div>

          {/* 上下文预算显式化（P0-003）与模型容量说明 */}
          <div style={{ paddingTop: 8, borderTop: `1px solid ${THEME.border}` }}>
            <ContextBudgetBar novelId={novelId} chapterId={chapterId} />
            <Text style={{ color: THEME.textTertiary, fontSize: 11, display: 'block', marginTop: 6, lineHeight: 1.4 }}>
              {useSettingsStore.getState().currentModelId
                ? '带得越多越耗 token，也越慢；够用就行。'
                : '尚未选择默认模型，请先在「模型配置」中添加并设为默认模型。'}
            </Text>
          </div>
        </>
      )}

      {!contextEnabled && (
        <div style={{ padding: '8px 0', textAlign: 'center' }}>
          <Text style={{ color: THEME.textTertiary, fontSize: 12 }}>
            前面章节的正文不会带给 AI。每本书单独记这个开关，刷新、切章都保持。
          </Text>
        </div>
      )}
    </div>
  );
}
