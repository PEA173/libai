/**
 * EditorStatusBar.tsx
 * 编辑器底部状态栏组件
 *
 * 功能：
 * - 记事本标准字数统计（含 Hover 详情气泡）
 * - 最后修改时间显示
 * - 本地/云端同步状态指示（三态：已保存 / 本地暂存 / 同步中）
 */
import React, { useMemo } from 'react';
import { Space, Popover, Typography, Tooltip } from 'antd';
import { CheckCircleOutlined, CloudSyncOutlined, SaveOutlined } from '@ant-design/icons';

const { Text } = Typography;
import type { NotepadStats } from '../../hooks/useWordCountStats';

/** 编辑器保存状态三态 */
export type SaveStatus = 'saved' | 'saving' | 'unsaved';

interface EditorStatusBarProps {
  chapterStats: NotepadStats;
  totalWordCount: number;
  lastModifiedAt?: string;
  // P0-004 选中文本字数 + 目标进度
  selectedTextCount?: number;
  targetWords?: number;
  /** 锁定的选中文本，非空时显示锁定状态指示 */
  lockedText?: string;
  /** 保存同步状态：saved=已同步 | saving=同步中 | unsaved=本地暂存 */
  saveStatus?: SaveStatus;
  theme: {
    border: string;
    toolbarBg: string;
    textPrimary: string;
    textSecondary: string;
    textTertiary: string;
    accent: string;
  };
}

const EditorStatusBar: React.FC<EditorStatusBarProps> = ({
  chapterStats,
  totalWordCount,
  lastModifiedAt,
  selectedTextCount,
  targetWords,
  lockedText,
  saveStatus,
  theme,
}) => {
  const progressPct = targetWords && targetWords > 0 ? Math.min(100, Math.round((chapterStats.textCount / targetWords) * 100)) : null;

  /** 三态同步指示灯：saved=绿点 | unsaved=黄点 | saving=灰动画 */
  const syncIndicator = useMemo(() => {
    if (!saveStatus || saveStatus === 'saved') {
      return {
        color: 'var(--ds-success)',
        icon: <CheckCircleOutlined style={{ fontSize: 11 }} />,
        label: '已保存',
        tip: '内容已同步到服务器',
      };
    }
    if (saveStatus === 'saving') {
      return {
        color: theme.textTertiary,
        icon: <CloudSyncOutlined style={{ fontSize: 11 }} spin />,
        label: '同步中',
        tip: '正在保存至服务器…',
      };
    }
    // unsaved
    return {
      color: 'var(--ds-warning)',
      icon: <SaveOutlined style={{ fontSize: 11 }} />,
      label: '本地暂存',
      tip: '内容已在本地离线保护，网络恢复后自动同步',
    };
  }, [saveStatus]);
  return (
    /* 不再自带 36px 条与上边框：整条状态栏由壳持有，本组件只出内容
       （渲染位置见 StatusBarHost.tsx 的 portal 论证）。
       这里必须是**一个有 gap 的盒子**而不是 Fragment：portal 落进的是壳右组里
       的同一个 .ant-space-item，两组之间拿不到 antd Space 的 gap——
       实测渲染出来是「总字数：25,707最后修改：2026-06-26 01:27」贴在一起。 */
    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 16 }}>
      <Space size={16} align="center">
        <Popover
          content={
            <div style={{ padding: '4px 0', minWidth: 220 }}>
              <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 8, color: theme.textPrimary }}>
                本章字符统计详情
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                <span style={{ color: theme.textSecondary, fontSize: 12 }}>总字符数（含空白换行）</span>
                <span style={{ fontWeight: 600, color: theme.textPrimary, fontSize: 12 }}>{chapterStats.total.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4, paddingLeft: 12 }}>
                <span style={{ color: theme.textSecondary, fontSize: 12 }}>正文字数（汉字/字母/数字）</span>
                <span style={{ fontWeight: 600, color: theme.textPrimary, fontSize: 12 }}>{chapterStats.textCount.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4, paddingLeft: 12 }}>
                <span style={{ color: theme.textSecondary, fontSize: 12 }}>非文本字符数</span>
                <span style={{ fontWeight: 600, color: theme.textPrimary, fontSize: 12 }}>{chapterStats.nonText.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4, paddingLeft: 24 }}>
                <span style={{ color: theme.textTertiary, fontSize: 11 }}>标点符号</span>
                <span style={{ color: theme.textSecondary, fontSize: 11 }}>{chapterStats.punctuation.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4, paddingLeft: 24 }}>
                <span style={{ color: theme.textTertiary, fontSize: 11 }}>空白字符</span>
                <span style={{ color: theme.textSecondary, fontSize: 11 }}>{chapterStats.spaces.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', paddingLeft: 24 }}>
                <span style={{ color: theme.textTertiary, fontSize: 11 }}>换行符</span>
                <span style={{ color: theme.textSecondary, fontSize: 11 }}>{chapterStats.newlines.toLocaleString()}</span>
              </div>
            </div>
          }
          trigger="hover"
          placement="top"
        >
          <Text style={{ color: theme.textTertiary, fontSize: 12, cursor: 'default' }}>
            本章字数：<span style={{ color: theme.textSecondary }}>{chapterStats.textCount.toLocaleString()}</span>
          </Text>
        </Popover>
        <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
          总字数：<span style={{ color: theme.textSecondary }}>{totalWordCount.toLocaleString()}</span>
        </Text>
        {selectedTextCount !== undefined && selectedTextCount > 0 && (
          <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
            选中：<span style={{ color: theme.textSecondary }}>{selectedTextCount.toLocaleString()}</span>
          </Text>
        )}
        {progressPct !== null && (
          <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
            目标{targetWords?.toLocaleString()}：<span style={{ color: progressPct >= 100 ? 'var(--ds-success)' : progressPct >= 80 ? 'var(--ds-warning)' : theme.textSecondary }}>{progressPct}%</span>
          </Text>
        )}
        {lockedText && (
          <Text style={{ color: theme.accent, fontSize: 12 }}>
            {'\u{1F512}'} 锁定：{lockedText.length}字
          </Text>
        )}
      </Space>

      <Space size={16} align="center">
        <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
          最后修改：<span style={{ color: theme.textSecondary }}>{lastModifiedAt || '--'}</span>
        </Text>
        {/* H.2 — 保存同步状态指示灯（三态）*/}
        <Tooltip title={syncIndicator.tip} placement="top">
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              color: syncIndicator.color,
              fontSize: 11,
              cursor: 'default',
              userSelect: 'none',
            }}
          >
            {syncIndicator.icon}
            <span>{syncIndicator.label}</span>
          </span>
        </Tooltip>
      </Space>
    </div>
  );
};

export default EditorStatusBar;
