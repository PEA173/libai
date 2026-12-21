import { Typography, Tag, message } from 'antd';
import { DS_Z } from '@/design-system/tokens/layers';
import type { ThemeColors } from './editorTypes';
import { getStyleProfiles, getPresetStylePacks, type StyleProfile } from '../../utils/styleProfile';

const { Text } = Typography;

interface StyleProfileSelectorProps {
  theme: ThemeColors;
  /** 菜单合并：风格配置并入「策略与洗稿」面板，embedded 时内嵌渲染、不弹浮层、选完不关闭 */
  embedded?: boolean;
  open?: boolean;
  onClose?: () => void;
  activeStyleProfile: StyleProfile | null;
  setActiveStyleProfileState: (v: StyleProfile | null) => void;
  setActiveStyleProfile: (id: string | null) => void;
}

export default function StyleProfileSelector({
  theme,
  embedded,
  open,
  onClose,
  activeStyleProfile,
  setActiveStyleProfileState,
  setActiveStyleProfile,
}: StyleProfileSelectorProps) {
  if (!embedded && !open) return null;
  const closeAfterSelect = () => { if (!embedded) onClose?.(); };

  const presetPacks = getPresetStylePacks();
  const dynamicProfiles = getStyleProfiles();

  return (
    <div
      style={embedded ? undefined : {
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        zIndex: DS_Z.modal,
        background: 'var(--ds-alpha-black-40)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
      }}
      onClick={embedded ? undefined : onClose}
    >
      <div
        style={{
          width: embedded ? '100%' : 560,
          maxHeight: embedded ? undefined : '78vh',
          background: theme.cardBg,
          borderRadius: 12,
          border: `1px solid ${theme.border}`,
          boxShadow: 'var(--ds-shadow-floating)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          style={{
            padding: '16px 20px',
            borderBottom: `1px solid ${theme.border}`,
            display: embedded ? 'none' : 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
          }}
        >
          <Text style={{ color: theme.textPrimary, fontSize: 15, fontWeight: 600 }}>
            选择风格配置
          </Text>
          <button
            onClick={onClose}
            style={{
              border: 'none',
              background: 'transparent',
              color: theme.textTertiary,
              cursor: 'pointer',
              fontSize: 16,
            }}
          >
            ✕
          </button>
        </div>
        <div style={{ flex: 1, overflow: embedded ? 'visible' : 'auto', padding: embedded ? '4px 0' : '12px 20px' }}>
          {/* 无风格选项 */}
          <div
            style={{
              padding: '12px',
              borderRadius: 8,
              border: `1px solid ${!activeStyleProfile ? theme.accent : theme.border}`,
              background: !activeStyleProfile ? 'var(--ds-brand-50)' : theme.cardBg,
              cursor: 'pointer',
              marginBottom: 12,
              transition: 'all 0.2s',
            }}
            onClick={() => {
              setActiveStyleProfile(null);
              setActiveStyleProfileState(null);
              closeAfterSelect();
              message.success('已关闭风格配置');
            }}
          >
            <Text style={{ color: theme.textPrimary, fontSize: 13, fontWeight: 500 }}>
              不使用风格配置
            </Text>
            <Text style={{ color: theme.textTertiary, fontSize: 12, display: 'block', marginTop: 4 }}>
              AI 将按照默认风格进行创作
            </Text>
          </div>

          {/* G-001: 12 预设风格 */}
          <Text style={{ color: theme.textSecondary, fontSize: 12, fontWeight: 600, display: 'block', marginBottom: 8 }}>
            预设风格 · 12 风格包
          </Text>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 16 }}>
            {presetPacks.map((profile) => (
              <div
                key={profile.id}
                style={{
                  padding: '10px 12px',
                  borderRadius: 8,
                  border: `1px solid ${activeStyleProfile?.id === profile.id ? theme.accent : theme.border}`,
                  background: activeStyleProfile?.id === profile.id ? 'var(--ds-brand-50)' : theme.cardBg,
                  cursor: 'pointer',
                  transition: 'all 0.2s',
                }}
                onClick={() => {
                  setActiveStyleProfile(profile.id);
                  setActiveStyleProfileState(profile);
                  closeAfterSelect();
                  message.success(`已应用风格：${profile.name}`);
                }}
                title={profile.overallStyleSummary}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                  <Text style={{ color: theme.textPrimary, fontSize: 13, fontWeight: 500 }} ellipsis>
                    {profile.name}
                  </Text>
                  {activeStyleProfile?.id === profile.id && (
                    <Tag color="transparent" style={{ color: theme.accent, borderColor: 'var(--ds-brand-200)', fontSize: 10, borderRadius: 8, padding: '0 6px', margin: 0, lineHeight: '16px' }}>
                      激活
                    </Tag>
                  )}
                </div>
                <Text style={{ color: theme.textSecondary, fontSize: 11, display: 'block', lineHeight: 1.4 }} ellipsis>
                  {profile.description}
                </Text>
              </div>
            ))}
          </div>

          {/* 动态风格 */}
          <Text style={{ color: theme.textSecondary, fontSize: 12, fontWeight: 600, display: 'block', marginBottom: 8 }}>
            我的风格
          </Text>
          {dynamicProfiles.map((profile) => (
            <div
              key={profile.id}
              style={{
                padding: '12px',
                borderRadius: 8,
                border: `1px solid ${activeStyleProfile?.id === profile.id ? theme.accent : theme.border}`,
                background: activeStyleProfile?.id === profile.id ? 'var(--ds-brand-50)' : theme.cardBg,
                cursor: 'pointer',
                marginBottom: 8,
                transition: 'all 0.2s',
              }}
              onClick={() => {
                setActiveStyleProfile(profile.id);
                setActiveStyleProfileState(profile);
                closeAfterSelect();
                message.success(`已应用风格配置：${profile.name}`);
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                <Text style={{ color: theme.textPrimary, fontSize: 13, fontWeight: 500 }}>
                  {profile.name}
                </Text>
                {activeStyleProfile?.id === profile.id && (
                  <Tag color="transparent" style={{ color: theme.accent, borderColor: 'var(--ds-brand-200)', fontSize: 10, borderRadius: 8, padding: '0 6px', margin: 0 }}>
                    当前激活
                  </Tag>
                )}
              </div>
              {profile.description && (
                <Text style={{ color: theme.textSecondary, fontSize: 12, display: 'block' }}>
                  {profile.description}
                </Text>
              )}
              {profile.overallStyleSummary && (
                <Text style={{ color: theme.textTertiary, fontSize: 11, display: 'block', marginTop: 4, lineHeight: 1.5 }}>
                  {profile.overallStyleSummary}
                </Text>
              )}
            </div>
          ))}

          {dynamicProfiles.length === 0 && (
            <div style={{ textAlign: 'center', padding: '12px 0', border: `1px dashed ${theme.border}`, borderRadius: 8 }}>
              <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
                暂无自定义风格
              </Text>
              <Text style={{ color: theme.textTertiary, fontSize: 11, display: 'block', marginTop: 4 }}>
                前往「AI 功能 → 风格学习」创建
              </Text>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
