/**
 * Aris 性格（六边形简版，2026-12-19 瘦身）
 *
 * 日常只露：六维雷达 + 点选维度拖动设定 + 锁定 + 自动学习开关。
 * 场景切换 / 移动证据 / 版本回滚 / 生效文本折进卡内「高级」。
 * 作者档案已并入「记忆」节（AuthorProfileSection），待确认学习单列
 * 一节（PendingLearningSection），本组件不再重复承载。
 * 底色锁定只读、六边形演变机制不变（后端强制无跳帧上限）。
 */
import { useCallback, useEffect, useState } from 'react';
import {
  Alert, Button, Card, Slider, Space, Spin,
  Switch, Tag, Typography, message,
} from 'antd';
import {
  personaCenterApi,
  type CompiledPersona,
  type HexagonChange,
  type HexagonState,
  type HexagonVersion,
  type PersonaDimension,
} from '@/api/personaCenter';

const { Text, Paragraph } = Typography;

function humanReason(reason: string, version: number): string {
  if (version === 1 || reason === 'initial' || reason === '初始基准') return '初始';
  return reason
    .replace(/direct/g, '直接').replace(/proactive/g, '主动')
    .replace(/detail/g, '细致').replace(/warmth/g, '温暖')
    .replace(/humor/g, '幽默').replace(/explore/g, '探索');
}

const DIM_ORDER: PersonaDimension[] = ['direct', 'proactive', 'detail', 'warmth', 'humor', 'explore'];
const DIM_LABEL: Record<PersonaDimension, string> = {
  direct: '直接', proactive: '主动', detail: '细致',
  warmth: '温暖', humor: '幽默', explore: '探索',
};
// 标签留足外推间距：画布比图形大一圈，标签锚点按方向对齐，
 // 数值 100 时标签也不压顶点/边（2026-12-19 用户截图重合修复）
const SIZE = 320;
const CENTER = SIZE / 2;
const RADIUS = 92;
const LABEL_RADIUS = 126;

function point(index: number, value: number): [number, number] {
  const angle = (Math.PI / 3) * index - Math.PI / 2;
  const r = (RADIUS * Math.max(0, Math.min(100, value))) / 100;
  return [CENTER + r * Math.cos(angle), CENTER + r * Math.sin(angle)];
}

function polygon(values: Record<PersonaDimension, number>): string {
  return DIM_ORDER.map((d, i) => point(i, values[d]).join(',')).join(' ');
}

export default function PersonaHexagonSection() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [scene] = useState('global'); // 全局基准；场景对话时自适应
  const [hex, setHex] = useState<HexagonState | null>(null);
  const [selected, setSelected] = useState<PersonaDimension>('direct');
  const [changes, setChanges] = useState<HexagonChange[]>([]);
  const [versions, setVersions] = useState<HexagonVersion[]>([]);
  const [compiled, setCompiled] = useState<CompiledPersona | null>(null);
  const [busy, setBusy] = useState('');

  const loadScene = useCallback(async (nextScene: string, dim: PersonaDimension) => {
    const [h, v, c] = await Promise.all([
      personaCenterApi.hexagon(nextScene),
      personaCenterApi.versions(nextScene),
      personaCenterApi.changes(nextScene, dim),
    ]);
    setHex(h.hexagon);
    setVersions(v.versions || []);
    setChanges(c.changes || []);
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        await loadScene('global', 'direct');
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : '性格加载失败');
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [loadScene]);

  const selectDim = async (dim: PersonaDimension) => {
    setSelected(dim);
    try {
      const c = await personaCenterApi.changes(scene, dim);
      setChanges(c.changes || []);
    } catch {
      setChanges([]);
    }
  };

  const manualSet = async (dim: PersonaDimension, value: number) => {
    if (!hex || hex.values[dim] === value) return;
    setBusy(`manual-${dim}`);
    try {
      const r = await personaCenterApi.manual(scene, { [dim]: value });
      setHex(r.state);
      const v = await personaCenterApi.versions(scene);
      setVersions(v.versions || []);
      message.success(`${DIM_LABEL[dim]}已设为 ${value}`);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '设定失败');
    } finally {
      setBusy('');
    }
  };

  const toggleLock = async (dim: PersonaDimension, locked: boolean) => {
    try {
      const r = await personaCenterApi.lock(scene, dim, locked);
      setHex(r.state);
      message.success(locked ? `${DIM_LABEL[dim]}已锁定，自动学习不动它` : `${DIM_LABEL[dim]}已解锁`);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '锁定操作失败');
    }
  };

  const toggleAutoLearn = async (enabled: boolean) => {
    try {
      const r = await personaCenterApi.pause(scene, !enabled);
      setHex(r.state);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '操作失败');
    }
  };

  const rollback = async (version: number) => {
    setBusy(`rollback-${version}`);
    try {
      const r = await personaCenterApi.rollback(scene, version);
      setHex(r.state);
      await loadScene(scene, selected);
      message.success(`已回到第 ${version} 版`);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '回滚失败');
    } finally {
      setBusy('');
    }
  };

  const previewCompile = async () => {
    setBusy('compile');
    try {
      const r = await personaCenterApi.compilePreview(scene);
      setCompiled(r.compiled);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '预览失败');
    } finally {
      setBusy('');
    }
  };

  if (loading) {
    return (
      <div style={{ padding: 24, textAlign: 'center' }}>
        <Spin /> <Text type="secondary">正在加载性格…</Text>
      </div>
    );
  }

  return (
    <div>
      {error ? <Alert type="warning" showIcon message={error} style={{ marginBottom: 12 }} /> : null}
      {hex ? (
        <Card
          size="small"
          extra={(
            <Space>
              <Text type="secondary">{hex.paused ? '自动学习已关' : '自动学习开着'}</Text>
              <Switch
                checked={!hex.paused}
                onChange={(v) => void toggleAutoLearn(v)}
                aria-label="自动学习"
              />
            </Space>
          )}
        >
          <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
            <svg width={SIZE} height={SIZE} viewBox={`0 0 ${SIZE} ${SIZE}`} style={{ maxWidth: '100%', height: 'auto', flexShrink: 0 }} role="img" aria-label="性格六边形">
              {[25, 50, 75, 100].map((ring) => (
                <polygon
                  key={ring}
                  points={polygon(Object.fromEntries(DIM_ORDER.map((d) => [d, ring])) as Record<PersonaDimension, number>)}
                  fill="none"
                  stroke="var(--ds-canvas-tertiary)"
                />
              ))}
              {DIM_ORDER.map((d, i) => {
                const [x, y] = point(i, 100);
                return <line key={d} x1={CENTER} y1={CENTER} x2={x} y2={y} stroke="var(--ds-border)" />;
              })}
              <polygon points={polygon(hex.baseline)} fill="none" stroke="var(--ds-text-disabled)" strokeDasharray="4 3" />
              <polygon
                points={polygon(hex.values)}
                fill="color-mix(in srgb, var(--ds-accent) 16%, transparent)"
                stroke="var(--ds-accent)"
                strokeWidth={2}
                style={{ transition: 'all 0.6s ease' }}
              />
              {DIM_ORDER.map((d, i) => {
                const [x, y] = point(i, hex.values[d]);
                const angle = (Math.PI / 3) * i - Math.PI / 2;
                const lx = CENTER + LABEL_RADIUS * Math.cos(angle);
                const ly = CENTER + LABEL_RADIUS * Math.sin(angle);
                const anchor = Math.cos(angle) > 0.3 ? 'start'
                  : Math.cos(angle) < -0.3 ? 'end' : 'middle';
                const locked = hex.locked.includes(d);
                return (
                  <g key={d} onClick={() => void selectDim(d)} style={{ cursor: 'pointer' }}>
                    <circle
                      cx={x} cy={y} r={selected === d ? 7 : 5}
                      fill={locked ? 'var(--ds-warning)' : 'var(--ds-accent)'}
                      stroke="var(--ds-surface)" strokeWidth={2}
                    />
                    <text
                      x={lx} y={ly} textAnchor={anchor} dominantBaseline="middle"
                      fontSize={13} fill="var(--ds-text-primary)"
                    >
                      {DIM_LABEL[d]} {Math.round(hex.values[d])}{locked ? ' 🔒' : ''}
                    </text>
                  </g>
                );
              })}
            </svg>
            <div style={{ flex: 1, minWidth: 280 }}>
              <Space wrap size={4} style={{ marginBottom: 8 }}>
                {DIM_ORDER.map((d) => (
                  <Button
                    key={d}
                    size="small"
                    type={selected === d ? 'primary' : 'default'}
                    onClick={() => void selectDim(d)}
                  >
                    {DIM_LABEL[d]}
                  </Button>
                ))}
              </Space>
              <Space wrap style={{ marginBottom: 4 }}>
                <Text strong>{DIM_LABEL[selected]} {Math.round(hex.values[selected])}</Text>
                <Text type="secondary">
                  {hex.locked.includes(selected)
                    ? '已锁定：自动学习不动它'
                    : '未锁定：自动学习可微调'}
                </Text>
                <Switch
                  checked={hex.locked.includes(selected)}
                  onChange={(v) => void toggleLock(selected, v)}
                  aria-label={`锁定${DIM_LABEL[selected]}`}
                />
              </Space>
              <Slider
                min={0}
                max={100}
                value={Math.round(hex.values[selected])}
                disabled={busy === `manual-${selected}`}
                onChangeComplete={(v) => void manualSet(selected, v)}
                aria-label={`${DIM_LABEL[selected]}强度`}
              />
              <Paragraph type="secondary" style={{ margin: 0, fontSize: 12 }}>
                拖动直接生效。{hex.paused
                  ? '自动学习已关，数值不会自己变。'
                  : '自动学习开着：你纠正它、或说「直接一点」这类风格要求，数值会小步微调并记入变化记录。'}
              </Paragraph>
            </div>
          </div>

          <details style={{ marginTop: 8 }}>
            <summary style={{ fontSize: 12, cursor: 'pointer', color: 'var(--ds-text-secondary)' }}>
              高级：变化记录与版本
            </summary>
            <div style={{ marginTop: 12 }}>
              <Paragraph type="secondary" style={{ fontSize: 13, marginBottom: 12 }}>
                场景自适应，不用手动选：写作页自动用「写作」性格，孵化/熔炼用「孵化」，
                扫榜页用「扫榜」，封面页用「封面」，插件页用「代码」，其余用这里的全局基准。
                学习信号自动落到当时场景的档案；本页显示和拖动的是全局基准。
              </Paragraph>
              <div style={{ marginBottom: 12 }}>
                <Text strong>{DIM_LABEL[selected]}的变化记录</Text>
                {changes.length === 0 ? (
                  <Paragraph type="secondary" style={{ margin: '4px 0 0' }}>还没有移动过。你纠正它、或说「直接一点 / 细致一点」这类风格要求，这里就会有记录。</Paragraph>
                ) : (
                  <Space direction="vertical" size={4} style={{ width: '100%', marginTop: 6 }}>
                    {changes.slice(0, 6).map((c) => (
                      <div key={c.id}>
                        <Tag color={c.delta >= 0 ? 'green' : 'orange'}>
                          {c.old_value.toFixed(1)} → {c.new_value.toFixed(1)}
                        </Tag>
                        <Text type="secondary">
                          {c.evidence || c.source}
                        </Text>
                      </div>
                    ))}
                  </Space>
                )}
              </div>
              <Space wrap>
                <Text strong>版本</Text>
                {versions.slice(0, 8).map((v) => (
                  <Space key={v.version} size={4}>
                    <Tag>{humanReason(v.reason, v.version)}</Tag>
                    {v.version !== hex.version ? (
                      <Button
                        size="small"
                        loading={busy === `rollback-${v.version}`}
                        onClick={() => void rollback(v.version)}
                      >
                        回到 v{v.version}
                      </Button>
                    ) : null}
                  </Space>
                ))}
                <Button size="small" loading={busy === 'compile'} onClick={() => void previewCompile()}>
                  查看生效文本
                </Button>
              </Space>
              {compiled ? (
                <pre style={{
                  marginTop: 10, padding: 12, background: 'var(--ds-surface-raised)',
                  border: '1px solid var(--ds-border)', borderRadius: 6,
                  whiteSpace: 'pre-wrap', fontSize: 12, maxHeight: 320, overflow: 'auto',
                }}
                >
                  {compiled.text}
                </pre>
              ) : null}
            </div>
          </details>
        </Card>
      ) : null}
    </div>
  );
}
