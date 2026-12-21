/**
 * localModelPanels.tsx — 「本地模型」三块面板（2026-12-11 从「模型配置」迁出）
 *
 * 为什么搬：硬件检测、按显存推荐、全网 GGUF 检索本质上是**本地推理引擎**的事，
 * 原先长在「模型配置（云端模型/提供商）」页底部，用户要在两页之间来回找。
 * 现在这三块各自自持数据，可以被设置页「本地推理引擎」直接复用；
 * 「模型配置」只保留云端模型与提供商配置。
 *
 * 每个面板只依赖后端只读接口 + 全局下载 store（useDownloadStore），
 * 不读页面级 state —— 这样才能在两个页面之间自由摆放。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { App as AntdApp, Button, Card, Collapse, Input, Progress, Space, Spin, Tag, Tooltip, Typography } from 'antd';
import {
  CheckCircleOutlined,
  CloudDownloadOutlined,
  DownloadOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  QuestionCircleOutlined,
  ReloadOutlined,
  StopOutlined,
  ThunderboltOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import { Icon } from '../../design-system/icons';
import type { IconName } from '../../design-system/icons/Icon';
import client, { aiClient } from '../../api/client';
import { healthApi, type HardwareDiagnostic } from '../../api/health';
import type { VramInfo } from '../../api/localEngine';
import { useDownloadStore } from '../../stores/useDownloadStore';
import { getModelParamSize, getVramRange, HighlightedText, parseGgufQuant, splitSearchTerms } from './modelConfigHelpers';
import {
  GGUF_SEARCH_EMPTY,
  GGUF_SEARCH_EMPTY_HINT,
  GGUF_SEARCH_RELAXED,
  GGUF_SEARCH_RELAXED_EMPTY,
} from '../../design-system/copy/plainCopy';

const { Text } = Typography;

const C = {
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)',
  success: 'var(--ds-success)',
  warning: 'var(--ds-warning)',
  error: 'var(--ds-error)',
  accent: 'var(--ds-accent)',
} as const;

const CARD_STYLE: React.CSSProperties = {
  marginTop: 20,
  background: 'var(--ds-surface)',
  borderRadius: 16,
  border: '1px solid var(--ds-border)',
  boxShadow: 'none',
};

/* ============================ 显存水位（硬件卡内嵌） ============================ */

/** 显存数值统一格式：<=0 视为没有读数，用短横线而不是 0.0 GB */
export const formatGb = (value: number): string => (value > 0 ? value.toFixed(1) + ' GB' : '—');

/** 水位档位 → 颜色；未知档位不猜，用三级文字色 */
export const vramLevelColor = (level: string): string => {
  if (level === 'critical') return C.error;
  if (level === 'low') return C.warning;
  if (level === 'medium' || level === 'high') return C.success;
  return C.textTertiary;
};

export interface OllamaPerfInfo {
  kvCacheType: string;
  flashAttentionEnabled: boolean;
  flashAttentionSupported: boolean;
}

/**
 * 显存水位条 + 四项读数 + Ollama 引擎开关说明。
 *
 * 曾经是独立一张「显存」卡片，跟在硬件卡后面 —— 同一件事（本机显卡还能吃多少）
 * 被拆成两张卡，用户要上下对照。现在作为硬件卡的一个区块渲染，不再单独成卡。
 * 不包 Card：外层可能是硬件卡，也可能是超时态里的兜底卡片。
 */
export function VramWaterline({
  vram,
  ollamaPerf,
  showLabel = true,
}: {
  vram: VramInfo;
  ollamaPerf?: OllamaPerfInfo | null;
  showLabel?: boolean;
}) {
  const total = vram.totalVramGb;
  const usedPercent = total > 0 ? Math.min(100, Math.round((vram.usedVramGb / total) * 100)) : 0;

  return (
    <div>
      {showLabel ? (
        <Text style={{ display: 'block', fontSize: 12, color: C.textSecondary, marginBottom: 6 }}>
          显存水位
        </Text>
      ) : null}
      {vram.hasGpu ? (
        <>
          <Progress percent={usedPercent} strokeColor={vramLevelColor(vram.level)} showInfo={false} />
          <Space size={16} wrap style={{ marginTop: 6 }}>
            <Text style={{ color: C.textSecondary }}>总量 {formatGb(total)}</Text>
            <Text style={{ color: C.textSecondary }}>已用 {formatGb(vram.usedVramGb)}</Text>
            <Text style={{ color: C.textSecondary }}>物理空闲 {formatGb(vram.freeVramGb)}</Text>
            <Tooltip title="已扣除系统桌面与驱动安全预留，本地模型推荐按此上限匹配">
              <Text style={{ color: C.textPrimary, cursor: 'help' }}>
                模型可用上限 {formatGb(vram.effectiveFreeVramGb)}
              </Text>
            </Tooltip>
            <Tag>{vram.text}</Tag>
          </Space>
          {vram.modelName ? (
            <Text style={{ display: 'block', marginTop: 8, color: C.textTertiary }}>
              驻留模型：{vram.modelName}（{vram.inferenceMode === 'gpu' ? '显存推理' : 'CPU/内存推理'}）
            </Text>
          ) : null}
        </>
      ) : (
        <Text style={{ color: C.textSecondary }}>
          没有检测到独立显卡：本地模型会跑在 CPU 上，速度会慢很多。下面推荐列表仍按 CPU 可用内存给出保守选择，
          但更建议使用云端模型。
        </Text>
      )}
      {ollamaPerf ? (
        <Text style={{ display: 'block', marginTop: 8, color: C.textTertiary }}>
          Ollama 引擎开关：KV cache {ollamaPerf.kvCacheType} ·{' '}
          {ollamaPerf.flashAttentionEnabled
            ? 'Flash Attention 已开'
            : ollamaPerf.flashAttentionSupported
              ? 'Flash Attention 可用但未开'
              : 'Flash Attention 不支持（显卡架构低于 SM7.0）'}
        </Text>
      ) : null}
    </div>
  );
}

/* ============================ 本地模型文件 ============================ */

export interface LocalModelFile {
  filename: string;
  size: number;
  size_human: string;
  registered: boolean;
}

/** 模块级短缓存：同一页多个面板都要「这个模型下过没有」，不必各打一次接口 */
let localFilesCache: { at: number; data: LocalModelFile[] } = { at: 0, data: [] };

export function useLocalModelFiles(refreshKey = 0): LocalModelFile[] {
  const [files, setFiles] = useState<LocalModelFile[]>(localFilesCache.data);
  useEffect(() => {
    let alive = true;
    if (Date.now() - localFilesCache.at < 5000 && localFilesCache.data.length) {
      setFiles(localFilesCache.data);
      return () => {
        alive = false;
      };
    }
    client
      .get('/ollama/local-models')
      .then((res: any) => {
        const list: LocalModelFile[] = Array.isArray(res?.data?.models) ? res.data.models : [];
        localFilesCache = { at: Date.now(), data: list };
        if (alive) setFiles(list);
      })
      .catch(() => {
        /* 读不到就当没有，下载按钮会照常发起下载（后端会按已存在文件续传） */
      });
    return () => {
      alive = false;
    };
  }, [refreshKey]);
  return files;
}

/** 文件名 ↔ 仓库名匹配：归一后必须全等（可差量化后缀），子串不算已安装——
 *  否则 Qwen3 会被 Qwen3.5 的文件冒认「已安装」，下载按钮被吞。 */
export function findLocalFile(files: LocalModelFile[], repoOrName: string): LocalModelFile | null {
  const norm = (v: string) => String(v || '')
    .toLowerCase()
    .replace(/\.gguf$/, '')
    .replace(/[^a-z0-9]/g, '')
    .replace(/gguf$/, '');
  const target = norm(String(repoOrName || '').split('/').pop() || '');
  if (!target) return null;
  const quantSuffix = /(q[0-9][a-z0-9]*|f16|bf16|fp16)$/;
  return (
    files.find((file) => {
      const fileNorm = norm(file.filename);
      if (fileNorm === target) return true;
      // 只允许差一个量化后缀：目标带量化而文件不带，或反之
      return fileNorm.replace(quantSuffix, '') === target.replace(quantSuffix, '')
        && (quantSuffix.test(fileNorm) !== quantSuffix.test(target)
          || fileNorm.replace(quantSuffix, '') === target);
    }) || null
  );
}

/* ============================ 统一下载按钮 ============================ */

interface ModelDownloadActionProps {
  /** 下载任务的 key（后端 download_tasks 的键；推荐项用模型名，检索结果用仓库 id） */
  modelKey: string;
  url?: string;
  /** 本机已有该文件时直接显示「已下载」，不再给下载按钮 */
  downloaded?: boolean;
  registered?: boolean;
  label?: string;
  /** 突出显示（黄金首选推荐那种） */
  emphasis?: boolean;
}

/**
 * 一个下载位的状态机：未开始 → 下载；下载中 → 进度/暂停/取消；暂停 → 继续/取消；
 * 成功 → 已安装；失败 → 重试。**点下去必须立刻可见**，这是「点了没反应」的根治点。
 */
export function ModelDownloadAction({
  modelKey,
  url,
  downloaded,
  registered,
  label = '下载',
  emphasis,
}: ModelDownloadActionProps) {
  const { message } = AntdApp.useApp();
  const { downloads, startDownload, pauseDownload, resumeDownload, cancelDownload } = useDownloadStore();
  const ds = downloads[modelKey];

  if (!url) {
    return (
      <Tooltip title="这条推荐没有收录下载直链">
        <Button
          size="small"
          icon={<DownloadOutlined />}
          onClick={() => message.warning('这条推荐没有收录下载直链，换一条或到「全网 GGUF 检索」里找同名文件')}
        >
          暂无下载
        </Button>
      </Tooltip>
    );
  }

  if ((!ds || ds.status === 'idle') && downloaded) {
    return (
      <Tag color={registered ? 'success' : 'blue'} icon={<CheckCircleOutlined />} style={{ margin: 0 }}>
        {registered ? '已安装' : '已下载未注册'}
      </Tag>
    );
  }

  if (!ds || ds.status === 'idle') {
    return (
      <Button
        type="primary"
        size="small"
        icon={emphasis ? <ThunderboltOutlined /> : <CloudDownloadOutlined />}
        style={emphasis ? { background: C.success, borderColor: C.success } : undefined}
        onClick={() => {
          void startDownload(modelKey, url);
        }}
      >
        {label}
      </Button>
    );
  }

  if (ds.status === 'downloading') {
    const mb = ds.bytes ? (ds.bytes / 1024 / 1024).toFixed(0) : '0';
    const totalMb = ds.total ? (ds.total / 1024 / 1024).toFixed(0) : '?';
    const speed = ds.speed ? (ds.speed / 1024 / 1024).toFixed(1) : '0.0';
    return (
      <div style={{ width: 280 }} data-testid={`download-progress-${modelKey}`}>
        <Progress percent={ds.progress} size="small" status="active" strokeColor={C.success} />
        <div
          style={{
            fontSize: 10,
            color: C.textTertiary,
            fontFamily: 'var(--ds-font-mono)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 8,
          }}
        >
          <span>
            {mb}/{totalMb} MB · {speed} MB/s
          </span>
          <Space size={2}>
            <Button
              type="text"
              size="small"
              icon={<PauseCircleOutlined />}
              aria-label="暂停下载"
              onClick={() => {
                void pauseDownload(modelKey);
              }}
              style={{ fontSize: 11, color: C.warning }}
            />
            <Button
              type="text"
              size="small"
              icon={<StopOutlined />}
              aria-label="取消下载"
              onClick={() => {
                void cancelDownload(modelKey);
              }}
              style={{ fontSize: 11, color: C.error }}
            />
          </Space>
        </div>
      </div>
    );
  }

  if (ds.status === 'paused') {
    return (
      <Space size={4}>
        <Progress percent={ds.progress} size="small" status="exception" strokeColor={C.warning} style={{ width: 120, margin: 0 }} />
        <Button
          type="text"
          size="small"
          icon={<PlayCircleOutlined />}
          onClick={() => {
            void resumeDownload(modelKey, url);
          }}
          style={{ fontSize: 11, color: C.success }}
        >
          继续
        </Button>
        <Button
          type="text"
          size="small"
          icon={<StopOutlined />}
          aria-label="取消下载"
          onClick={() => {
            void cancelDownload(modelKey);
          }}
          style={{ fontSize: 11, color: C.error }}
        />
      </Space>
    );
  }

  if (ds.status === 'success') {
    return (
      <Tag color="success" icon={<CheckCircleOutlined />} style={{ margin: 0 }}>
        已安装
      </Tag>
    );
  }

  return (
    <Button
      size="small"
      danger
      icon={<DownloadOutlined />}
      onClick={() => {
        void startDownload(modelKey, url);
      }}
    >
      重试
    </Button>
  );
}

/* ============================ ① 硬件检测与模型推荐 ============================ */

interface HardwareDiagnosticCardProps {
  /** 下载成功后让外层刷新（例如「已下载模型」列表） */
  onModelChanged?: () => void;
  /** 显存水位明细（来自引擎快照）：有值就并进本卡，不再单独出一张「显存」卡 */
  vram?: VramInfo | null;
  /** Ollama 引擎开关（KV cache / Flash Attention），并进本卡页脚 */
  ollamaPerf?: OllamaPerfInfo | null;
  /** 「刷新全部」时顺带刷新外层的引擎快照 */
  onRefresh?: () => void;
}

export function HardwareDiagnosticCard({ onModelChanged, vram, ollamaPerf, onRefresh }: HardwareDiagnosticCardProps) {
  const [hw, setHw] = useState<HardwareDiagnostic | null>(null);
  const [loading, setLoading] = useState(true);
  const [disk, setDisk] = useState<{ free_gb: number; total_gb: number; path: string } | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const files = useLocalModelFiles(refreshKey);

  const loadDisk = useCallback(async () => {
    try {
      const res: any = await healthApi.getDiskSpace();
      if (res?.success && res?.data) setDisk(res.data);
    } catch {
      /* 磁盘读不到不影响主流程 */
    }
  }, []);

  const load = useCallback(async (force = false) => {
    setLoading(true);
    try {
      const res: any = await healthApi.getHardwareDiagnostic(force);
      if (res?.success && res?.data) setHw(res.data);
    } catch {
      /* 硬件读不到 → 显示「无法获取硬件信息」，不假装有数据 */
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    void loadDisk();
  }, [load, loadDisk]);

  // 有下载完成时把文件清单刷新一次，卡片上顺势变成「已安装」
  const finishedRef = useRef(0);
  const { downloads } = useDownloadStore();
  const successCount = useMemo(
    () => Object.values(downloads).filter((state) => state?.status === 'success').length,
    [downloads],
  );
  useEffect(() => {
    if (successCount > finishedRef.current) {
      finishedRef.current = successCount;
      setRefreshKey((key) => key + 1);
      onModelChanged?.();
    }
  }, [successCount, onModelChanged]);

  const renderRows = (status: 'perfect' | 'standard' | 'deconstruction') => {
    const list = (hw?.recommendations || []).filter((m) =>
      status === 'deconstruction' ? m.tag_type === 'deconstruction' : m.status === status,
    );
    return list.map((m) => {
      const local = findLocalFile(files, m.name);
      return (
        <div
          key={`${status}:${m.ollama_tag || m.name}`}
          style={{
            padding: '10px 12px',
            borderRadius: 8,
            border: '1px solid ' + (status === 'perfect' ? C.success : status === 'standard' ? C.warning : C.accent),
            background: 'var(--ds-surface-hover)',
            marginBottom: 8,
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <div style={{ flex: 1, minWidth: 200 }}>
              <Space size={8} wrap>
                <Text strong style={{ color: C.textPrimary }}>
                  {m.name}
                </Text>
                <Tag color={status === 'perfect' ? 'success' : status === 'standard' ? 'warning' : 'purple'} style={{ margin: 0, fontSize: 11 }}>
                  {m.category}
                </Tag>
                <Text type="secondary" style={{ fontSize: 11 }}>
                  {m.params_b}B · {m.required_vram_gb}GB 显存
                </Text>
              </Space>
              <Text style={{ fontSize: 12, color: C.textTertiary, display: 'block', marginTop: 4 }}>{m.reason}</Text>
            </div>
            <ModelDownloadAction
              modelKey={m.name}
              url={m.download_url}
              downloaded={Boolean(local)}
              registered={Boolean(local?.registered)}
              label="一键下载"
            />
          </div>
        </div>
      );
    });
  };

  const items = [
    (hw?.recommendations || []).some((m) => m.status === 'perfect')
      ? {
          key: 'perfect',
          label: (
            <span style={{ fontWeight: 600, color: C.textPrimary, fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <Icon name="check-circle" size={13} tone="success" /> 100% 显卡加速的通用模型
            </span>
          ),
          children: <Space direction="vertical" size="small" style={{ width: '100%' }}>{renderRows('perfect')}</Space>,
        }
      : null,
    (hw?.recommendations || []).some((m) => m.status === 'standard')
      ? {
          key: 'standard',
          label: (
            <span style={{ fontWeight: 600, color: C.textPrimary, fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <Icon name="circle-dot" size={13} tone="warning" /> CPU+GPU 混合也能跑的模型
            </span>
          ),
          children: <Space direction="vertical" size="small" style={{ width: '100%' }}>{renderRows('standard')}</Space>,
        }
      : null,
    (hw?.recommendations || []).some((m) => m.tag_type === 'deconstruction')
      ? {
          key: 'deconstruction',
          label: (
            <span style={{ fontWeight: 600, color: C.textPrimary, fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <Icon name="scroll" size={13} tone="secondary" /> 爆款拆书 / 长文分析专家模型
            </span>
          ),
          children: <Space direction="vertical" size="small" style={{ width: '100%' }}>{renderRows('deconstruction')}</Space>,
        }
      : null,
  ].filter((item): item is NonNullable<typeof item> => item != null);

  return (
    <Card
      title={
        <span style={{ fontSize: 14, fontWeight: 600, color: C.textPrimary }}>
          <ThunderboltOutlined style={{ marginRight: 6, color: C.warning }} />
          硬件检测与可用模型
        </span>
      }
      extra={
        <Button
          size="small"
          icon={<ReloadOutlined />}
          onClick={() => {
            void load(true);
            void loadDisk();
            setRefreshKey((key) => key + 1);
            onRefresh?.();
          }}
        >
          重新检测硬件
        </Button>
      }
      style={CARD_STYLE}
      styles={{ body: { padding: 20 } }}
    >
      {loading ? (
        <Spin size="small" />
      ) : hw ? (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 12 }}>
            <div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                系统内存
              </Text>
              <br />
              <Text strong style={{ color: C.textPrimary }}>
                {hw.ram_gb} GB
              </Text>
            </div>
            <div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                GPU
              </Text>
              <br />
              <Text strong style={{ color: C.textPrimary }}>
                {hw.gpu_name || '未检测到'}
              </Text>
            </div>
            <div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                显存
              </Text>
              <br />
              <Text strong style={{ color: C.textPrimary }}>
                {(vram?.hasGpu ? vram.totalVramGb : hw.vram_gb) > 0
                  ? `${vram?.hasGpu ? vram.totalVramGb : hw.vram_gb} GB`
                  : '无'}
              </Text>
              {vram?.hasGpu ? (
                <Text style={{ display: 'block', fontSize: 11, color: C.textSecondary }}>
                  模型可用 <Text style={{ fontSize: 11, color: C.textPrimary }}>{formatGb(vram.effectiveFreeVramGb)}</Text>
                </Text>
              ) : null}
            </div>
            <div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                磁盘可用空间{disk?.path && /^[A-Za-z]$/.test(disk.path.charAt(0)) ? `（${disk.path.charAt(0).toUpperCase()} 盘）` : ''}
              </Text>
              <br />
              {disk ? (
                <Text strong style={{ color: disk.free_gb < 10 ? C.error : disk.free_gb < 30 ? C.warning : C.textPrimary }}>
                  {disk.free_gb} GB
                  <Text type="secondary" style={{ fontSize: 11, marginLeft: 4 }}>
                    / {disk.total_gb} GB
                  </Text>
                </Text>
              ) : (
                <Text type="secondary">检测中...</Text>
              )}
            </div>
          </div>
          {vram ? (
            <div style={{ borderTop: '1px solid var(--ds-border)', paddingTop: 12 }}>
              <VramWaterline vram={vram} ollamaPerf={ollamaPerf} />
            </div>
          ) : null}
          {disk && disk.free_gb < 10 ? (
            <div
              style={{
                padding: '8px 12px',
                borderRadius: 6,
                background: 'var(--ds-surface-hover)',
                border: '1px solid var(--ds-border)',
                fontSize: 12,
                color: C.error,
              }}
            >
              磁盘剩余空间不足 {disk.free_gb} GB，部分大模型可能无法下载。建议清理磁盘空间后再下载。
            </div>
          ) : null}
          {items.length > 0 ? <Collapse ghost items={items} /> : null}
        </Space>
      ) : (
        <Text type="secondary">无法获取硬件信息</Text>
      )}
    </Card>
  );
}

/* ============================ ② GGUF 端侧推荐（按显存分级） ============================ */

type RecZone = 'writing' | 'analysis' | 'learning';

interface RecZoneModel {
  name: string;
  tag: string;
  size: string;
  vram_required: string;
  desc: string;
  download_url?: string;
  [key: string]: unknown;
}

const ZONE_META: Record<
  RecZone,
  { label: string; icon: IconName; tone: 'success' | 'accent' | 'secondary'; border: string; tagColor: string }
> = {
  writing: { label: '极速续写区（低延迟，100% 显卡加速）', icon: 'edit', tone: 'success', border: C.success, tagColor: 'success' },
  analysis: { label: 'AI 扫榜与数据分析推荐区', icon: 'trending', tone: 'accent', border: C.accent, tagColor: 'purple' },
  learning: { label: '学习引擎专属分析区', icon: 'brain', tone: 'secondary', border: C.warning, tagColor: 'orange' },
};

export function GgufZoneRecommendCard({
  onModelChanged,
  embed = false,
}: {
  onModelChanged?: () => void;
  /** true = 只渲染内容，不套 Card —— 给合并后的「GGUF 模型推荐与检索」卡当分段面板用 */
  embed?: boolean;
}) {
  const [data, setData] = useState<Record<string, RecZoneModel[]> | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshKey, setRefreshKey] = useState(0);
  const files = useLocalModelFiles(refreshKey);

  const load = useCallback(async (force = false) => {
    setLoading(true);
    try {
      const res: any = await client.get('/health/local-model-recs', { params: { force_refresh: force } });
      if (res?.success && res?.data) setData(res.data);
    } catch {
      /* 推荐读不到 → 整块不渲染，避免空折叠让人以为「就是没有」 */
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const finishedRef = useRef(0);
  const { downloads } = useDownloadStore();
  const successCount = useMemo(
    () => Object.values(downloads).filter((state) => state?.status === 'success').length,
    [downloads],
  );
  useEffect(() => {
    if (successCount > finishedRef.current) {
      finishedRef.current = successCount;
      setRefreshKey((key) => key + 1);
      onModelChanged?.();
    }
  }, [successCount, onModelChanged]);

  /* A14：推荐读不到不静默消失——独立成卡也给明示卡+重试（现挂载为 embed，
     独立挂载点若再出现同样不漏）；与「真没有匹配模型」严格区分。 */
  if (!loading && !data) {
    const notice = (
      <Space direction="vertical" size={8}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          这次没拿到按显存分级的推荐（显存探测失败或模型库暂时不可达，不等于没有推荐模型）。
        </Text>
        <Button size="small" onClick={() => void load(true)}>
          重新读取推荐
        </Button>
      </Space>
    );
    return embed ? notice : <Card title="本地模型推荐">{notice}</Card>;
  }

  const items = (Object.keys(ZONE_META) as RecZone[]).map((zone) => {
    const meta = ZONE_META[zone];
    const list = (data?.[`${zone}_zone`] as RecZoneModel[] | undefined) || [];
    return {
      key: zone,
      label: (
        <span style={{ fontWeight: 600, color: C.textPrimary, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <Icon name={meta.icon} size={13} tone={meta.tone} /> {meta.label}
          <Text type="secondary" style={{ fontSize: 11, fontWeight: 400 }}>
            （{list.length}）
          </Text>
        </span>
      ),
      children: (
        <Space direction="vertical" size="small" style={{ width: '100%' }}>
          {list.length === 0 ? (
            <Text type="secondary" style={{ fontSize: 12 }}>
              这一档当前没有匹配到你显存的模型。
            </Text>
          ) : (
            list.map((model) => {
              const local = findLocalFile(files, model.name);
              return (
                <div
                  key={model.name}
                  style={{
                    padding: '12px 16px',
                    borderRadius: 8,
                    border: '1px solid ' + meta.border,
                    background: 'var(--ds-surface-hover)',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                    <div style={{ flex: 1, minWidth: 200 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <Text strong style={{ color: C.textPrimary }}>
                          {model.name}
                        </Text>
                        <Tag color={meta.tagColor} style={{ fontSize: 11 }}>
                          {model.tag}
                        </Tag>
                        <Tag style={{ fontSize: 11 }}>{model.size}</Tag>
                        <Text type="secondary" style={{ fontSize: 11 }}>
                          显存需求: {model.vram_required}
                        </Text>
                      </div>
                      <Text style={{ fontSize: 12, color: C.textTertiary, display: 'block', marginTop: 4 }}>{model.desc}</Text>
                    </div>
                    <ModelDownloadAction
                      modelKey={model.name}
                      url={model.download_url}
                      downloaded={Boolean(local)}
                      registered={Boolean(local?.registered)}
                      label="下载"
                    />
                  </div>
                </div>
              );
            })
          )}
        </Space>
      ),
    };
  });

  const body = loading ? (
    <Spin size="small" />
  ) : (
    <Collapse ghost items={items} defaultActiveKey={['writing']} />
  );

  const refreshButton = (
    <Button
      size="small"
      icon={<ReloadOutlined />}
      onClick={() => {
        void load(true);
        setRefreshKey((key) => key + 1);
      }}
    >
      刷新推荐
    </Button>
  );

  if (embed) {
    return (
      <div>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            flexWrap: 'wrap',
            marginBottom: 8,
          }}
        >
          <Text style={{ fontSize: 12, color: C.textSecondary }}>
            按用途分三档（续写 / 扫榜分析 / 学习），只收当前显存跑得动的模型，点开哪档看哪档。
          </Text>
          {refreshButton}
        </div>
        {body}
      </div>
    );
  }

  return (
    <Card
      title={<span style={{ fontSize: 14, color: C.textPrimary }}>GGUF 端侧模型推荐（按显存分级）</span>}
      extra={refreshButton}
      style={CARD_STYLE}
      styles={{ body: { padding: 20 } }}
    >
      {body}
    </Card>
  );
}

/* ============================ ③ 全网 GGUF 模型检索 ============================ */

const SEARCH_HISTORY_KEY = 'ollama_search_history';

function readSearchHistory(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(SEARCH_HISTORY_KEY) || '[]');
    return Array.isArray(raw) ? raw.filter((item) => typeof item === 'string') : [];
  } catch {
    return [];
  }
}

export function GgufSearchCard({
  onModelChanged,
  embed = false,
}: {
  onModelChanged?: () => void;
  /** true = 只渲染内容，不套 Card —— 给合并后的「GGUF 模型推荐与检索」卡当分段面板用 */
  embed?: boolean;
}) {
  const { message } = AntdApp.useApp();
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(false);
  const [results, setResults] = useState<Array<Record<string, any>>>([]);
  const [relaxed, setRelaxed] = useState(false);
  const [terms, setTerms] = useState<string[]>([]);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [history, setHistory] = useState<string[]>(() => readSearchHistory());
  const [refreshKey, setRefreshKey] = useState(0);
  const files = useLocalModelFiles(refreshKey);
  const [userVram, setUserVram] = useState(6);

  useEffect(() => {
    healthApi
      .getHardwareDiagnostic()
      .then((res: any) => {
        if (res?.success && res?.data?.vram_gb) setUserVram(Number(res.data.vram_gb) || 6);
      })
      .catch(() => {
        /* 拿不到显存就按 6G 显示提示，不阻断检索 */
      });
  }, []);

  const finishedRef = useRef(0);
  const { downloads } = useDownloadStore();
  const successCount = useMemo(
    () => Object.values(downloads).filter((state) => state?.status === 'success').length,
    [downloads],
  );
  useEffect(() => {
    if (successCount > finishedRef.current) {
      finishedRef.current = successCount;
      setRefreshKey((key) => key + 1);
      onModelChanged?.();
    }
  }, [successCount, onModelChanged]);

  const saveHistory = useCallback((value: string) => {
    setHistory((prev) => {
      const next = [value, ...prev.filter((item) => item !== value)].slice(0, 8);
      try {
        localStorage.setItem(SEARCH_HISTORY_KEY, JSON.stringify(next));
      } catch {
        /* 隐私模式下写不进就算了 */
      }
      return next;
    });
  }, []);

  const removeHistory = useCallback((value: string) => {
    setHistory((prev) => {
      const next = prev.filter((item) => item !== value);
      try {
        localStorage.setItem(SEARCH_HISTORY_KEY, JSON.stringify(next));
      } catch {
        /* 同上 */
      }
      return next;
    });
  }, []);

  const runSearch = useCallback(
    async (raw?: string) => {
      const value = (raw ?? query).trim();
      if (!value) return;
      setQuery(value);
      setLoading(true);
      setResults([]);
      setRelaxed(false);
      setTerms(splitSearchTerms(value));
      try {
        const resp: any = await aiClient.post('/ollama/remote-search', { query: value, limit: 5 });
        const payload: any =
          resp && typeof resp === 'object' && 'status' in resp && 'headers' in resp && resp.data ? resp.data : resp;
        const list: any[] = Array.isArray(payload) ? payload : Array.isArray(payload?.data) ? payload.data : [];
        setResults(list);
        setRelaxed(Boolean(payload?.relaxed ?? payload?.data?.relaxed));
        const rawTerms = payload?.terms ?? payload?.data?.terms;
        if (Array.isArray(rawTerms) && rawTerms.length > 0) setTerms(rawTerms.map((term: any) => String(term)));
        saveHistory(value);
      } catch (e: unknown) {
        const err = e as { message?: string };
        message.error('检索失败: ' + (err.message || '网络连接异常，请检查网络'));
      } finally {
        setLoading(false);
      }
    },
    [query, message, saveHistory],
  );

  const downloadUrlOf = (provider: string, repoId: string, filename: string) =>
    provider === 'ModelScope'
      ? `https://modelscope.cn/api/v1/models/${repoId}/repo?Revision=master&FilePath=${filename}`
      : `https://huggingface.co/${repoId}/resolve/main/${filename}`;

  const content = (
      <div data-testid="gguf-search-body">
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 12, flexWrap: 'wrap' }}>
        {embed ? null : (
          <div
            style={{
              width: 34,
              height: 34,
              borderRadius: 9,
              background: 'var(--ds-surface-selected)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <Icon name="search" size={17} tone="accent" />
          </div>
        )}
        {embed ? (
          <Text style={{ fontSize: 12, color: C.textSecondary }}>
            本地清单里没有的，从 HuggingFace 与魔搭社区现找
          </Text>
        ) : (
          <>
            <Text strong style={{ color: C.textPrimary }}>
              全网 GGUF 模型检索
            </Text>
            <Text type="secondary" style={{ fontSize: 12 }}>
              （HuggingFace + 魔搭社区）
            </Text>
          </>
        )}
        <Tooltip
          title={
            <div style={{ fontSize: 11, lineHeight: 1.8, padding: 4 }}>
              <strong>模型参数量 (B) 与标准显存对照表：</strong>
              <br />
              <span style={{ color: 'var(--ds-success)' }}>1.5B ~ 2B</span>：约需 <strong>1.5G - 2.5G</strong> 显存（轻量级）
              <br />
              <span style={{ color: 'var(--ds-info)' }}>7B ~ 8B</span>：约需 <strong>5G - 8G</strong> 显存（网文黄金规格）
              <br />
              <span style={{ color: 'var(--ds-info)' }}>12B ~ 14B</span>：约需 <strong>8G - 12G</strong> 显存（中重度）
              <br />
              <span style={{ color: 'var(--ds-error)' }}>26B ~ 32B</span>：约需 <strong>16G - 24G</strong> 显存（推荐 3090/4090）
              <br />
              <span style={{ color: 'var(--ds-error)' }}>70B ~ 72B</span>：约需 <strong>40G - 48G</strong> 显存（多卡运行）
              <br />
              <em style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }}>※ 基于 Q4_K_M 量化规格，含 KV Cache 预留。</em>
            </div>
          }
          styles={{ container: { maxWidth: 350 } }}
        >
          <QuestionCircleOutlined style={{ color: 'var(--ds-text-tertiary)', cursor: 'pointer', fontSize: 14 }} />
        </Tooltip>
      </div>

      <div style={{ display: 'flex', gap: 8 }}>
        <Input
          placeholder="输入模型关键词，如 gemma、qwen、llama..."
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onPressEnter={() => {
            void runSearch();
          }}
          style={{ flex: 1 }}
        />
        <Button
          type="primary"
          icon={<CloudDownloadOutlined />}
          loading={loading}
          onClick={() => {
            void runSearch();
          }}
        >
          检索
        </Button>
      </div>

      {history.length > 0 && results.length === 0 && !loading ? (
        <div style={{ marginTop: 8 }}>
          <Text type="secondary" style={{ fontSize: 11 }}>
            搜索记录
          </Text>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 4 }}>
            {history.map((item) => (
              <Tag
                key={item}
                style={{ cursor: 'pointer', maxWidth: 200, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                onClick={() => {
                  void runSearch(item);
                }}
                closable
                onClose={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  removeHistory(item);
                }}
                color={item === query ? 'blue' : undefined}
              >
                {item}
              </Tag>
            ))}
          </div>
        </div>
      ) : null}

      {results.length > 0 ? (
        <div style={{ marginTop: 12 }}>
          {relaxed ? (
            <div data-testid="gguf-search-relaxed" style={{ marginBottom: 8, fontSize: 11, color: C.textSecondary }}>
              {GGUF_SEARCH_RELAXED}
            </div>
          ) : null}
          {results.map((model, idx: number) => {
            const ggufFiles = (model.gguf_files || []) as Array<Record<string, any>>;
            const recommended = ggufFiles.find((f) => f.is_recommended);
            const advanced = ggufFiles.filter((f) => !f.is_recommended);
            const isExpanded = expanded.has(idx);
            const localFile = findLocalFile(files, model.repo_id);
            const dlUrl = (filename: string) => downloadUrlOf(model.provider, model.repo_id, filename);

            return (
              <div
                key={idx}
                style={{
                  padding: '10px 12px',
                  borderRadius: 8,
                  border: '1px solid var(--ds-border)',
                  background: 'var(--ds-surface-hover)',
                  marginBottom: 8,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 4 }}>
                  <Space size={8} wrap>
                    <Tag color={model.provider === 'ModelScope' ? 'orange' : 'blue'} style={{ fontSize: 10, margin: 0 }}>
                      {model.provider}
                    </Tag>
                    <Text strong style={{ fontSize: 13 }} data-testid="gguf-result-name">
                      <HighlightedText text={model.name || model.repo_id} terms={terms} />
                    </Text>
                    {(() => {
                      const quant = parseGgufQuant(recommended?.filename || model.name || model.repo_id);
                      if (!quant) return null;
                      return (
                        <Tag color="geekblue" style={{ margin: 0, fontSize: 10 }}>
                          {quant}
                        </Tag>
                      );
                    })()}
                    {localFile ? (
                      <Tag color={localFile.registered ? 'success' : 'warning'} style={{ margin: 0, fontSize: 10 }}>
                        {localFile.registered ? '已下载并注册' : '已下载未注册'}
                      </Tag>
                    ) : null}
                    {(() => {
                      const ps = getModelParamSize(model.repo_id);
                      if (!ps) return null;
                      const vr = getVramRange(ps);
                      const overloaded = vr.minVram > userVram;
                      return (
                        <Space size={4} style={{ marginLeft: 4 }}>
                          <Tag color="purple" style={{ margin: 0, fontSize: 10 }}>
                            {ps} 规格
                          </Tag>
                          <span style={{ fontSize: 10, color: C.textTertiary }}>(显存: {vr.range})</span>
                          {overloaded ? (
                            <Tag color="orange" icon={<WarningOutlined />} style={{ margin: 0, fontSize: 10 }}>
                              超出您显存 ({userVram}G)
                            </Tag>
                          ) : null}
                        </Space>
                      );
                    })()}
                  </Space>
                  <Text type="secondary" style={{ fontSize: 11 }}>
                    {model.likes
                      ? `星标 ${Number(model.likes).toLocaleString()} · 下载量 ${Number(model.downloads || 0).toLocaleString()}`
                      : `下载量: ${Number(model.downloads || 0).toLocaleString()}`}
                  </Text>
                </div>

                {model.author || model.description ? (
                  <div data-testid="gguf-result-meta" style={{ marginTop: 4, fontSize: 11, color: C.textSecondary, lineHeight: 1.7 }}>
                    {model.author ? (
                      <span style={{ marginRight: 10 }}>
                        作者：<HighlightedText text={model.author} terms={terms} />
                      </span>
                    ) : null}
                    {model.description ? (
                      <span>
                        简介：<HighlightedText text={model.description} terms={terms} />
                      </span>
                    ) : null}
                  </div>
                ) : null}

                {recommended ? (
                  <div
                    style={{
                      marginTop: 8,
                      background: 'var(--ds-surface-hover)',
                      border: '1px solid var(--ds-success)',
                      borderRadius: 8,
                      padding: '10px 14px',
                    }}
                  >
                    <div style={{ fontSize: 11, color: C.success, fontWeight: 600, marginBottom: 4 }}>
                      ⭐ 针对您当前配置的黄金首选推荐（直接下载此文件即可）
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      {localFile ? (
                        <Tag color={localFile.registered ? 'success' : 'warning'} icon={localFile.registered ? <CheckCircleOutlined /> : undefined} style={{ fontSize: 12 }}>
                          {localFile.registered ? '已安装' : '已下载未注册'}
                        </Tag>
                      ) : (
                        <ModelDownloadAction
                          modelKey={model.repo_id}
                          url={dlUrl(recommended.filename)}
                          emphasis
                          label={`${String(recommended.filename).split('/').pop()} (${recommended.size_gb} GB)`}
                        />
                      )}
                      <span style={{ fontSize: 12, color: C.textSecondary }}>
                        {recommended.suitability?.mode_label || ''}{' '}
                        {recommended.suitability?.reason ? `- ${recommended.suitability.reason}` : ''}
                      </span>
                    </div>
                  </div>
                ) : null}

                {advanced.length > 0 ? (
                  <div style={{ marginTop: 8 }}>
                    <Button
                      type="text"
                      size="small"
                      onClick={() => {
                        const next = new Set(expanded);
                        if (next.has(idx)) next.delete(idx);
                        else next.add(idx);
                        setExpanded(next);
                      }}
                      style={{ padding: 0, fontSize: 11, color: C.accent }}
                    >
                      {isExpanded ? '收起其他进阶规格 ▲' : `展开其他 ${advanced.length} 个进阶规格... ▼`}
                    </Button>
                    {isExpanded ? (
                      <div
                        style={{
                          marginTop: 8,
                          display: 'flex',
                          flexWrap: 'wrap',
                          gap: 6,
                          background: 'var(--ds-surface-hover)',
                          padding: 10,
                          borderRadius: 6,
                        }}
                      >
                        {advanced.map((file, fi: number) => (
                          <Tooltip key={fi} title={file.suitability?.reason || ''}>
                            {localFile ? (
                              <Tag color={localFile.registered ? 'success' : 'warning'} style={{ fontSize: 10 }}>
                                {String(file.filename).split('/').pop()} · 已下载
                              </Tag>
                            ) : (
                              <Button
                                size="small"
                                style={{ fontSize: 11, height: 24 }}
                                onClick={() => {
                                  const store = useDownloadStore.getState();
                                  void store.startDownload(model.repo_id, dlUrl(file.filename));
                                }}
                              >
                                {String(file.filename).split('/').pop()} · {file.size_gb}GB
                              </Button>
                            )}
                          </Tooltip>
                        ))}
                      </div>
                    ) : null}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      ) : null}

      {results.length === 0 && !loading && query ? (
        <div data-testid="gguf-search-empty" style={{ marginTop: 12, textAlign: 'center', padding: '16px 0' }}>
          <Text type="secondary" style={{ fontSize: 13 }}>
            {GGUF_SEARCH_EMPTY}
          </Text>
          <br />
          <Text type="secondary" style={{ fontSize: 11, marginTop: 4, display: 'block' }}>
            {relaxed ? GGUF_SEARCH_RELAXED_EMPTY : GGUF_SEARCH_EMPTY_HINT}
          </Text>
        </div>
      ) : null}
      </div>
  );

  if (embed) return content;

  return (
    <Card style={CARD_STYLE} styles={{ body: { padding: 20 } }}>
      {content}
    </Card>
  );
}
