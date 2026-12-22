/**
 * SettingCompletenessPanel.tsx — 设定完整度检查（批5，大纲管理第六页签，单一入口）。
 *
 * 一眼看全这本书设定还缺什么：六个方面完成度（九方面/人物/地点/事件/伏笔/大纲）
 * + 逐项问题清单（未定位地点/未关联事件/未收伏笔/无关系人物/空设定方面…），
 * 每项点「去修」直达地图清单/时间线/人物图谱/对应页签并定位。
 * 算分在后端一处（setting_completeness.py），口径随数据下发明示；某方面没数据
 * 记 0 分并给一键产生入口（新建/抽取），不假报完成度高。
 * 设定书导出接已有后端离线 Wiki（此前无前端入口），汇编全部设定真源。
 * Aris 画面登记：只登记「设定完整度开着 · 完成度X% · 待修N项」，不登记条目标题。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Empty, Progress, Spin, Tag, Typography, message } from 'antd';
import {
  DownloadOutlined,
  ReloadOutlined,
  RobotOutlined,
  PlusOutlined,
  ToolOutlined,
} from '@ant-design/icons';
import {
  novelApi,
  type SettingCompleteness,
  type SettingCompletenessDomain,
  type SettingCompletenessIssue,
} from '@/api/novel';
import { dsStatic } from '@/design-system/tokens/static';
import { useScreenRegistration } from '@/stores/useScreenRegistryStore';
import type { ThemeColors } from './editorTypes';
import ImportAutoCompleteModal from './ImportAutoCompleteModal';

const { Text } = Typography;

export type CompletenessDomainAction =
  | 'create' // 当前方面对应的新建（页签/地图/时间线/伏笔，按方面分发）
  | 'extract' // 从已有正文抽取设定
  | 'outline-ai'; // AI 生成大纲

export interface SettingCompletenessPanelProps {
  novelId: string;
  theme: ThemeColors;
  isDark: boolean;
  /** 页签是否正开着（Aris 登记 + 首次打开才拉数据） */
  active: boolean;
  /** 点一条问题的「去修」 */
  onFix: (issue: SettingCompletenessIssue) => void;
  /** 空方面的一键产生入口 */
  onDomainAction: (domainKey: string, action: CompletenessDomainAction) => void;
}

const ISSUE_PREVIEW = 10;

function scoreColor(score: number): string {
  if (score >= 80) return dsStatic['success-500'];
  if (score >= 50) return dsStatic['warning-500'];
  return dsStatic['error-500'];
}

/** 空方面给哪些一键入口（按方面分发，落点由大纲面板/编辑器接） */
function emptyActions(domain: SettingCompletenessDomain): Array<{
  action: CompletenessDomainAction;
  label: string;
  icon: React.ReactNode;
}> {
  const createLabel: Record<string, string> = {
    aspects: '新建世界观设定',
    characters: '新建人物',
    locations: '去地图加地点',
    events: '去时间线加事件',
    foreshadowings: '新增伏笔',
    outlines: '手动新增大纲',
  };
  const actions: Array<{ action: CompletenessDomainAction; label: string; icon: React.ReactNode }> = [
    { action: 'create', label: createLabel[domain.key] || '新建', icon: <PlusOutlined /> },
  ];
  if (domain.key === 'outlines') {
    actions.push({ action: 'outline-ai', label: 'AI 生成大纲', icon: <RobotOutlined /> });
  } else {
    actions.push({ action: 'extract', label: '从正文抽取设定', icon: <RobotOutlined /> });
  }
  return actions;
}

export default function SettingCompletenessPanel({
  novelId,
  theme,
  isDark,
  active,
  onFix,
  onDomainAction,
}: SettingCompletenessPanelProps) {
  const [data, setData] = useState<SettingCompleteness | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [autoCompleteOpen, setAutoCompleteOpen] = useState(false);
  const loadedForRef = useRef<string>('');

  const load = useCallback(async () => {
    if (!novelId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await novelApi.getSettingCompleteness(String(novelId));
      setData(res);
      loadedForRef.current = String(novelId);
    } catch (e: any) {
      // 查不到 ≠ 完整度 0：明说失败给重试，不摆假分数
      setError(e?.response?.data?.detail || e?.message || '完整度检查读取失败');
    } finally {
      setLoading(false);
    }
  }, [novelId]);

  // 首次打开页签才拉；切书重拉。修完回来点「重新检查」刷新。
  useEffect(() => {
    if (active && loadedForRef.current !== String(novelId)) {
      void load();
    }
  }, [active, novelId, load]);

  useScreenRegistration(
    'setting-completeness',
    active && data
      ? {
          label: '设定完整度',
          detail: `完成度${data.overallScore}% · 待修${data.issueTotal}项`,
        }
      : null,
  );

  const handleExport = async () => {
    if (!novelId || exporting) return;
    setExporting(true);
    try {
      const blob = await novelApi.exportSettingBookWiki(String(novelId));
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `${data?.title || '作品'}-设定书.html`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      message.success(
        `设定书已导出（${Math.max(1, Math.round(blob.size / 1024))} KB，含人物/关系/地点/事件/伏笔/大纲/世界观/物品）`,
      );
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '设定书导出失败');
    } finally {
      setExporting(false);
    }
  };

  const border = isDark ? dsStatic['neutral-800'] : dsStatic['neutral-200'];
  const cardBg = isDark ? dsStatic['neutral-900'] : dsStatic['neutral-0'];

  if (loading && !data) {
    return (
      <div data-testid="completeness-panel" style={{ padding: 32, textAlign: 'center' }}>
        <Spin description="正在检查设定完整度…" />
      </div>
    );
  }
  if (error && !data) {
    return (
      <div data-testid="completeness-panel" style={{ padding: 24 }}>
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={`完整度没查到（不是 0 分）：${error}`}
        >
          <Button size="small" icon={<ReloadOutlined />} onClick={() => void load()}>
            重新检查
          </Button>
        </Empty>
      </div>
    );
  }
  if (!data) {
    return (
      <div data-testid="completeness-panel" style={{ padding: 24 }}>
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="打开页签后开始检查">
          <Button size="small" onClick={() => void load()}>
            开始检查
          </Button>
        </Empty>
      </div>
    );
  }

  return (
    <div
      data-testid="completeness-panel"
      style={{ height: '100%', overflow: 'auto', padding: '10px 12px', color: theme.textPrimary }}
    >
      {/* 总分头：分数 + 口径 + 导出/重查 */}
      <div
        style={{
          display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap',
          padding: '10px 12px', border: `1px solid ${border}`, borderRadius: 10,
          background: cardBg, marginBottom: 10,
        }}
      >
        <div style={{ textAlign: 'center', minWidth: 76 }}>
          <div
            data-testid="completeness-score"
            style={{ fontSize: 30, fontWeight: 700, lineHeight: 1.1, color: scoreColor(data.overallScore) }}
          >
            {data.overallScore}%
          </div>
          <Text type="secondary" style={{ fontSize: 11 }}>设定库完整度</Text>
        </div>
        <div style={{ flex: 1, minWidth: 180 }}>
          <Text style={{ fontSize: 12.5, display: 'block' }}>
            待修 {data.issueTotal} 项
            {data.issueTotal === 0 ? '——六个方面都查过，没有发现缺口' : '，逐项点「去修」直达定位'}
          </Text>
          <details style={{ marginTop: 2 }}>
            <summary style={{ fontSize: 11.5, cursor: 'pointer', opacity: 0.65 }}>分数怎么算的</summary>
            <Text type="secondary" style={{ fontSize: 11.5 }}>{data.formula}</Text>
          </details>
          <Text type="secondary" style={{ fontSize: 11.5, display: 'block', marginTop: 2 }}
            data-testid="completeness-counts">
            已有：世界观设定 {data.counts.world_settings ?? 0} 条 · 人物 {data.counts.characters ?? 0} 人
            · 地点 {data.counts.locations ?? 0} 个 · 事件 {data.counts.events ?? 0} 个
            · 伏笔 {data.counts.foreshadowings ?? 0} 条 · 大纲 {data.counts.outlines ?? 0} 条。
            分数只看设定库登记得全不全，不代表作品写得好不好。
          </Text>
        </div>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          {data.issueTotal > 0 && (
            <Button
              size="small"
              type="primary"
              icon={<RobotOutlined />}
              data-testid="completeness-extract-all"
              onClick={() => setAutoCompleteOpen(true)}
            >
              一键从正文补全
            </Button>
          )}
          <Button
            size="small"
            icon={<ReloadOutlined />}
            loading={loading}
            data-testid="completeness-refresh"
            onClick={() => void load()}
          >
            重新检查
          </Button>
          <Button
            size="small"
            type="primary"
            icon={<DownloadOutlined />}
            loading={exporting}
            data-testid="completeness-export"
            onClick={() => void handleExport()}
            style={{ background: dsStatic['brand-500'] }}
          >
            导出设定书
          </Button>
        </div>
      </div>

      <div data-testid="completeness-overview" style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 10 }}>
        {data.domains.map((d) => (
          <button
            key={d.key}
            type="button"
            onClick={() => document.querySelector(`[data-testid="completeness-domain-${d.key}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
            style={{
              border: `1px solid ${border}`, borderRadius: 999, background: cardBg, cursor: 'pointer',
              padding: '4px 10px', fontSize: 12, color: theme.textPrimary,
              display: 'inline-flex', gap: 6, alignItems: 'center',
            }}
          >
            {d.label}
            <strong style={{ color: d.applicable ? scoreColor(d.score) : undefined }}>
              {d.applicable ? `${d.score}%` : '未登记'}
            </strong>
            {d.issueCount > 0 && <span style={{ opacity: 0.65 }}>待修{d.issueCount}</span>}
          </button>
        ))}
      </div>

      {data.domains.map((domain) => {
        const isEmpty = !domain.applicable || (domain.key === 'aspects'
          ? Boolean(domain.emptyHint)
          : domain.total === 0);
        const showAll = Boolean(expanded[domain.key]);
        const visibleIssues = showAll ? domain.issues : domain.issues.slice(0, ISSUE_PREVIEW);
        return (
          <div
            key={domain.key}
            data-testid={`completeness-domain-${domain.key}`}
            style={{
              border: `1px solid ${border}`, borderRadius: 10, background: cardBg,
              padding: '10px 12px', marginBottom: 10,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <Text strong style={{ fontSize: 13 }}>{domain.label}</Text>
              {domain.applicable ? (
                <Tag
                  style={{ margin: 0, fontSize: 11 }}
                  color={domain.score >= 80 ? 'success' : domain.score >= 50 ? 'warning' : 'error'}
                >
                  {domain.score}%
                </Tag>
              ) : (
                <Tag style={{ margin: 0, fontSize: 11 }}>未登记 · 不计入总分</Tag>
              )}
              {domain.issueCount > 0 ? (
                <Text type="secondary" style={{ fontSize: 11.5 }}>待修 {domain.issueCount} 项</Text>
              ) : domain.applicable ? (
                <Text type="secondary" style={{ fontSize: 11.5 }}>无缺口</Text>
              ) : (
                <Text type="secondary" style={{ fontSize: 11.5 }}>还没登记，下面有一键入口</Text>
              )}
            </div>
            <Progress
              percent={domain.score}
              size="small"
              showInfo={false}
              strokeColor={scoreColor(domain.score)}
              style={{ margin: '6px 0 4px' }}
            />
            <Text style={{ fontSize: 12, display: 'block' }}>{domain.summary}</Text>
            <details style={{ marginTop: 2 }}>
              <summary style={{ fontSize: 11, cursor: 'pointer', opacity: 0.6 }}>算法</summary>
              <Text type="secondary" style={{ fontSize: 11 }}>{domain.formula}</Text>
            </details>

            {isEmpty && domain.emptyHint && (
              <div data-testid={`completeness-empty-${domain.key}`} style={{ marginTop: 8 }}>
                <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 6 }}>
                  {domain.emptyHint}
                </Text>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  {emptyActions(domain).map((a) => (
                    <Button
                      key={a.action}
                      size="small"
                      icon={a.icon}
                      data-testid={`completeness-empty-${domain.key}-${a.action}`}
                      onClick={() => (a.action === 'extract' ? setAutoCompleteOpen(true) : onDomainAction(domain.key, a.action))}
                    >
                      {a.label}
                    </Button>
                  ))}
                </div>
              </div>
            )}

            {visibleIssues.length > 0 && (
              <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
                {visibleIssues.map((issue) => (
                  <div
                    key={`${issue.kind}-${issue.id}`}
                    data-testid={`completeness-issue-${issue.kind}-${issue.id}`}
                    style={{
                      display: 'flex', alignItems: 'center', gap: 8,
                      padding: '6px 8px', borderRadius: 8,
                      background: isDark ? dsStatic['neutral-850'] : dsStatic['neutral-50'],
                    }}
                  >
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <Text strong style={{ fontSize: 12.5 }}>{issue.name}</Text>
                      <Text
                        type="secondary"
                        style={{ fontSize: 11.5, display: 'block' }}
                      >
                        {issue.detail}
                      </Text>
                    </div>
                    <Button
                      size="small"
                      icon={<ToolOutlined />}
                      data-testid={`completeness-fix-${issue.kind}-${issue.id}`}
                      onClick={() => onFix(issue)}
                      style={{ flexShrink: 0 }}
                    >
                      {issue.fix.label || '去修'}
                    </Button>
                  </div>
                ))}
                {domain.issues.length > ISSUE_PREVIEW && (
                  <Button
                    size="small"
                    type="link"
                    style={{ alignSelf: 'flex-start', padding: 0 }}
                    onClick={() =>
                      setExpanded((prev) => ({ ...prev, [domain.key]: !showAll }))}
                  >
                    {showAll
                      ? '收起'
                      : `展开全部 ${domain.issueCount} 项（先显示 ${ISSUE_PREVIEW} 项）`}
                  </Button>
                )}
              </div>
            )}
          </div>
        );
      })}
      <ImportAutoCompleteModal
        novelId={String(novelId)}
        open={autoCompleteOpen}
        onClose={() => setAutoCompleteOpen(false)}
        onApplied={() => { void load(); }}
      />
    </div>
  );
}