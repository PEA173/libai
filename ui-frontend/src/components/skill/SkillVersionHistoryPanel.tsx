/**
 * 技能版本历史面板（技能版本层的唯一前端入口）。
 *
 * 显示：当前生效版本号 + 来源标记（内置原版 / 内置→用户副本）+ 历史版本列表
 * （版本号、来源、作者、时间、变更摘要、内容哈希）、逐行 diff、「回滚到此版本」。
 * 回滚走 Popconfirm 二次确认：追加新版本并生效，历史版本一版不删。
 */
import { useCallback, useEffect, useState } from 'react';
import type { CSSProperties } from 'react';
import { App, Button, Empty, Popconfirm, Space, Spin, Tag, Typography } from 'antd';
import { DiffOutlined, HistoryOutlined, RollbackOutlined } from '@ant-design/icons';
import { skillApi } from '@/api/skill';
import type { SkillVersionDiff, SkillVersionList } from '@/api/skill';

const { Text } = Typography;

/** 版本来源 → 标签色（沿用仓库既有 Tag 语义色，不写字面量颜色） */
const ORIGIN_COLOR: Record<string, string> = {
  builtin: 'blue',
  derived: 'purple',
  restore: 'orange',
  rollback: 'volcano',
};

/** diff 逐行着色：只取 --ds-* 令牌，不新增硬编码颜色 */
const LINE_STYLE: Record<string, CSSProperties> = {
  add: { background: 'var(--ds-success-soft)', color: 'var(--ds-success)' },
  remove: { background: 'var(--ds-error-soft)', color: 'var(--ds-error)' },
  hunk: { color: 'var(--ds-text-tertiary)', fontWeight: 600 },
  header: { color: 'var(--ds-text-tertiary)' },
  context: { color: 'var(--ds-text-secondary)' },
};

interface Props {
  /** 技能 id（内置技能才有版本层） */
  skillId: string;
  /** 回滚成功后让父组件重新加载正文 */
  onRolledBack?: () => void;
}

export default function SkillVersionHistoryPanel({ skillId, onRolledBack }: Props) {
  const { message } = App.useApp();
  const [data, setData] = useState<SkillVersionList | null>(null);
  const [loading, setLoading] = useState(false);
  const [diffVersion, setDiffVersion] = useState<number | null>(null);
  const [diff, setDiff] = useState<SkillVersionDiff | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [rolling, setRolling] = useState(false);

  const load = useCallback(async () => {
    if (!skillId) return;
    setLoading(true);
    try {
      const res: any = await skillApi.versions(skillId);
      const payload = res?.data ?? null;
      if (payload && Array.isArray(payload.items)) {
        setData(payload as SkillVersionList);
      } else {
        setData(null);
        if (res?.message) message.warning(res.message);
      }
    } catch (e: any) {
      setData(null);
      message.error(`版本历史加载失败：${e?.message || '未知错误'}`);
    } finally {
      setLoading(false);
    }
  }, [skillId, message]);

  useEffect(() => {
    setDiff(null);
    setDiffVersion(null);
    void load();
  }, [load]);

  const toggleDiff = async (version: number) => {
    if (diffVersion === version) {
      setDiffVersion(null);
      setDiff(null);
      return;
    }
    setDiffLoading(true);
    try {
      const res: any = await skillApi.versionDiff(skillId, version);
      const payload = res?.data ?? null;
      if (payload && Array.isArray(payload.lines)) {
        setDiff(payload as SkillVersionDiff);
        setDiffVersion(version);
      } else {
        setDiff(null);
        setDiffVersion(null);
        message.warning(res?.message || '该版本没有可对比的上一版');
      }
    } catch (e: any) {
      message.error(`diff 加载失败：${e?.message || '未知错误'}`);
    } finally {
      setDiffLoading(false);
    }
  };

  const rollback = async (version: number) => {
    setRolling(true);
    try {
      const res: any = await skillApi.rollbackVersion(skillId, version, 'settings_panel', `回滚到 v${version}`);
      if (res?.code !== 0 && res?.code !== undefined) {
        message.error(res?.message || '回滚失败');
        return;
      }
      message.success(res?.message || `已回滚到 v${version}`);
      setDiff(null);
      setDiffVersion(null);
      await load();
      onRolledBack?.();
    } catch (e: any) {
      message.error(`回滚失败：${e?.message || '未知错误'}`);
    } finally {
      setRolling(false);
    }
  };

  const items = data?.items ?? [];
  const effective = data?.effective_version ?? 0;

  return (
    <div style={{ marginTop: 14, borderTop: '1px solid var(--ds-border)', paddingTop: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
        <HistoryOutlined />
        <Text strong style={{ fontSize: 12 }}>版本历史</Text>
        <Tag color="geekblue" style={{ margin: 0 }}>当前生效 v{effective || '—'}</Tag>
        {data?.source === 'user_copy' ? (
          <Tag color="purple" style={{ margin: 0 }}>内置 → 用户副本</Tag>
        ) : (
          <Tag style={{ margin: 0 }}>内置原版</Tag>
        )}
        {!!data?.derived_from && (
          <Text type="secondary" style={{ fontSize: 10 }}>派生自 {data.derived_from}</Text>
        )}
        <div style={{ flex: 1 }} />
        <Text type="secondary" style={{ fontSize: 10 }}>{items.length} 个版本</Text>
      </div>

      {loading ? (
        <div style={{ textAlign: 'center', padding: 12 }}><Spin size="small" /></div>
      ) : items.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无版本记录" />
      ) : (
        <div style={{ marginTop: 6 }}>
          {items.map((it) => (
            <div key={it.version} style={{ padding: '6px 0', borderBottom: '1px dashed var(--ds-border)' }}>
              <Space size={6} wrap>
                <Tag color={ORIGIN_COLOR[it.origin] || 'default'} style={{ margin: 0 }}>
                  v{it.version} · {it.origin_label || it.origin}
                </Tag>
                {it.is_effective && <Tag color="geekblue" style={{ margin: 0 }}>生效中</Tag>}
                <Text style={{ fontSize: 11 }}>{it.author || '未知'}</Text>
                <Text type="secondary" style={{ fontSize: 10 }}>{it.created_at}</Text>
                <Text type="secondary" style={{ fontSize: 10 }}>{it.content_len} 字</Text>
                <Text type="secondary" style={{ fontSize: 10, fontFamily: 'var(--ds-font-mono)' }}>
                  #{String(it.content_hash || '').slice(0, 8)}
                </Text>
                {!!it.summary && <Text style={{ fontSize: 11 }}>{it.summary}</Text>}
              </Space>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4 }}>
                <Button
                  size="small" type="link" icon={<DiffOutlined />}
                  style={{ fontSize: 11, padding: 0, height: 18 }}
                  onClick={() => void toggleDiff(it.version)}
                >
                  {diffVersion === it.version ? '收起 diff' : '对比上一版'}
                </Button>
                <Popconfirm
                  title={`回滚到 v${it.version}？`}
                  description="将用该版本内容生成一个新的生效版本；历史版本不会被删除，可随时再回滚。"
                  okText="确认回滚" cancelText="取消"
                  disabled={it.is_effective || rolling}
                  onConfirm={() => void rollback(it.version)}
                >
                  <Button
                    size="small" type="link" danger icon={<RollbackOutlined />}
                    style={{ fontSize: 11, padding: 0, height: 18 }}
                    disabled={it.is_effective || rolling}
                  >
                    回滚到此版本
                  </Button>
                </Popconfirm>
              </div>
              {diffVersion === it.version && (
                <div style={{ marginTop: 6 }}>
                  {diffLoading ? (
                    <Spin size="small" />
                  ) : !diff ? (
                    <Text type="secondary" style={{ fontSize: 10 }}>无 diff</Text>
                  ) : (
                    <>
                      <Text type="secondary" style={{ fontSize: 10 }}>
                        v{diff.base_version} → v{diff.target_version} · +{diff.added} / -{diff.removed}
                      </Text>
                      <div style={{
                        marginTop: 4, maxHeight: 200, overflow: 'auto', fontSize: 10,
                        padding: 8, borderRadius: 6, background: 'var(--ds-canvas-secondary)',
                        fontFamily: 'var(--ds-font-mono)', lineHeight: 1.6,
                      }}>
                        {diff.lines.map((line, idx) => (
                          <div
                            key={`${diff.target_version}-${idx}`}
                            style={{ whiteSpace: 'pre-wrap', ...(LINE_STYLE[line.type] || undefined) }}
                          >
                            {line.text || ' '}
                          </div>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
