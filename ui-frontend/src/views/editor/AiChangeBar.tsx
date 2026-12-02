/**
 * 双流派融合②③：AI 改动留痕条 + 前后对比弹窗
 *
 * AI 写进正文后如果什么都不留，作者第二天就分不清哪段是自己写的、哪段是 AI 改的，
 * 想反悔也没处反悔。所以：正文里高亮改动区间（见 AiChangeHighlight），
 * 正文上方常驻一条「改了什么」，带「看前后对比」和「回滚」两个出口。
 */
import { useMemo, useState } from 'react';
import { Button, Modal, Space } from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import { DiffOutlined, RollbackOutlined, CheckOutlined } from '@ant-design/icons';
import type { ThemeColors } from './editorTypes';
import type { AiChangeSnapshot } from './extensions/AiChangeHighlight';
import { diffSegments, diffStats } from '../../utils/textDiff';

interface AiChangeBarProps {
  theme: ThemeColors;
  snapshot: AiChangeSnapshot | null;
  onRollback: () => void;
  onDismiss: () => void;
}

export default function AiChangeBar({ theme, snapshot, onRollback, onDismiss }: AiChangeBarProps) {
  const [diffOpen, setDiffOpen] = useState(false);
  const [charLevel, setCharLevel] = useState(false);
  const segments = useMemo(
    () => (snapshot ? diffSegments(snapshot.before, snapshot.after, { charLevel }) : []),
    [snapshot, charLevel],
  );
  const stats = useMemo(
    () => (snapshot ? diffStats(snapshot.before, snapshot.after, { charLevel }) : { added: 0, removed: 0 }),
    [snapshot, charLevel],
  );
  if (!snapshot) return null;

  return (
    <>
      <div
        data-testid="ai-change-bar"
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          marginBottom: 8,
          padding: '6px 10px',
          borderRadius: 8,
          border: `1px solid ${theme.border}`,
          background: 'var(--ds-brand-50, var(--ds-bg-layout))',
          fontSize: 12,
          color: theme.textSecondary,
        }}
      >
        <span style={{ color: theme.accent, fontWeight: 600 }}>
          AI 已改动（{snapshot.label}）
        </span>
        <span>新增 {stats.added} 字 · 删除 {stats.removed} 字</span>
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
          <Button size="small" icon={<DiffOutlined />} onClick={() => setDiffOpen(true)}>
            看前后对比
          </Button>
          <Button size="small" icon={<RollbackOutlined />} onClick={onRollback}>
            回滚
          </Button>
          <Button size="small" type="text" icon={<CheckOutlined />} onClick={onDismiss} title="改动没问题，去掉高亮" />
        </span>
      </div>

      <Modal
        open={diffOpen}
        title={
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingRight: 32 }}>
            <span>{`AI 改动前后对比（${snapshot.label}）`}</span>
            <Space size={8}>
              <Button
                size="small"
                type={charLevel ? 'primary' : 'default'}
                onClick={() => setCharLevel(true)}
              >
                逐字精细对比
              </Button>
              <Button
                size="small"
                type={!charLevel ? 'primary' : 'default'}
                onClick={() => setCharLevel(false)}
              >
                分句对比
              </Button>
            </Space>
          </div>
        }
        onCancel={() => setDiffOpen(false)}
        footer={[
          <Button key="rollback" icon={<RollbackOutlined />} onClick={() => { onRollback(); setDiffOpen(false); }}>
            回滚这次改动
          </Button>,
          <Button key="ok" type="primary" onClick={() => { onDismiss(); setDiffOpen(false); }}>
            改动没问题
          </Button>,
        ]}
        width={panelWidth(720)}
      >
        <div style={{ maxHeight: '60vh', overflowY: 'auto', fontSize: 13, lineHeight: 2 }}>
          {segments.map((seg, i) => (
            <span
              key={i}
              style={
                seg.op === 'del'
                  ? {
                      color: theme.textTertiary,
                      textDecoration: 'line-through',
                      background: 'var(--ds-error-bg, var(--ds-bg-layout))',
                      borderRadius: 2,
                    }
                  : seg.op === 'add'
                    ? { color: theme.textPrimary, background: 'var(--ds-brand-100)', borderRadius: 2 }
                    : { color: theme.textSecondary }
              }
            >
              {seg.text}
            </span>
          ))}
        </div>
        <div style={{ marginTop: 10, fontSize: 11.5, color: theme.textTertiary }}>
          删除线 = 改动前；蓝底 = 改动后。句子级对比（中文逐字 diff 反而看不出重点）。
        </div>
      </Modal>
    </>
  );
}
