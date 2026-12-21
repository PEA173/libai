/**
 * TokenUsagePanel.tsx
 * 全局 Token 用量显示组件
 *
 * 功能：
 * 1. 常态下：在 Footer 右侧展示轻量的"用量药丸"
 * 2. 悬浮/点击时：弹出 Popover 大盘卡片，展示近7天趋势图 + 详细 Token 指标表格
 * 3. 未点击柱状图单日：下方表格展示近7天按「日期×模型」展开的全部有用量明细（过滤 total_tokens/request_count=0）
 * 4. 点击柱状图单日：下方表格仅展示该日期下有模型用量的模型明细（过滤用量为0的模型）
 */
import { useEffect, useState, memo, useCallback, useMemo, useRef } from 'react';
import { Popover, Table, Tag, Progress, Button, Tooltip } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import {
  Bar, Line, XAxis, YAxis, CartesianGrid, Tooltip as RechartsTooltip,
  Legend, ResponsiveContainer, ComposedChart,
} from 'recharts';
import { tokenApi } from '../api/token';
import type { TokenLogResponse, TokenHistoryItem } from '../api/token';
import { DS_Z } from '@/design-system/tokens/layers';

const formatBeijingTime = (ts?: string) => {
  const date = ts ? new Date(ts) : new Date();
  return date.toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    hour12: false,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  }).replace(/\//g, '-');
};

/** 将 "2026-07-20" 格式化为 "07-20" */
const shortDate = (d: string) => d.slice(5);

const PANEL_STORAGE_KEY = 'lizuihaoshi_token_usage_panel_size_v1';
const PANEL_DEFAULT_SIZE = { width: 840, height: 520 };
const PANEL_MIN_WIDTH = 480;
const PANEL_MIN_HEIGHT = 320;
const PANEL_MAX_WIDTH_RATIO = 0.95;
const PANEL_MAX_HEIGHT_RATIO = 0.88;

function clamp(n: number, min: number, max: number) {
  return Math.max(min, Math.min(max, n));
}

function loadPanelSize(): { width: number; height: number } {
  const fallback = { ...PANEL_DEFAULT_SIZE };
  try {
    const raw = localStorage.getItem(PANEL_STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    const w = Number(parsed?.width);
    const h = Number(parsed?.height);
    if (!Number.isFinite(w) || !Number.isFinite(h)) return fallback;
    const maxW = Math.floor(window.innerWidth * PANEL_MAX_WIDTH_RATIO);
    const maxH = Math.floor(window.innerHeight * PANEL_MAX_HEIGHT_RATIO);
    return {
      width: clamp(Math.round(w), PANEL_MIN_WIDTH, Math.max(PANEL_MIN_WIDTH, maxW)),
      height: clamp(Math.round(h), PANEL_MIN_HEIGHT, Math.max(PANEL_MIN_HEIGHT, maxH)),
    };
  } catch {
    return fallback;
  }
}

const TokenUsagePanel = memo(function TokenUsagePanel() {
  const [data, setData] = useState<TokenLogResponse[]>([]);
  const [history, setHistory] = useState<TokenHistoryItem[]>([]);
  const [dateDetail, setDateDetail] = useState<TokenLogResponse[]>([]);
  const [historyDetails, setHistoryDetails] = useState<TokenLogResponse[]>([]);
  const [loading, setLoading] = useState(false);
  /* 拉不到用量 ≠ 用量为 0：后端忙/超时时旧实现 data=[] 显示「今日用量 0」假报。
     hasLoaded 区分真 0 与未知；拉取失败保留上次真值并标 stale。 */
  const [hasLoaded, setHasLoaded] = useState(false);
  const [fetchFailed, setFetchFailed] = useState(false);
  /* 后端明示今日有没有记账行：无行 ≠ 用量 0（尚未调用或记账没落），
     显示「—」并在 title 明示，不假报 0（2026-12-20）。 */
  const [hasData, setHasData] = useState(false);
  const [beijingTime, setBeijingTime] = useState('');
  const [selectedModel, setSelectedModel] = useState<string | null>(null);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [panelSize, setPanelSize] = useState<{ width: number; height: number }>(() => {
    if (typeof window === 'undefined') return { ...PANEL_DEFAULT_SIZE };
    return loadPanelSize();
  });
  const [popoverOpen, setPopoverOpen] = useState(false);
  const [isResizing, setIsResizing] = useState(false);
  const dragRef = useRef<{ mode: 'left' | 'top' | 'corner' | null; startX: number; startY: number; startW: number; startH: number }>({
    mode: null, startX: 0, startY: 0, startW: 0, startH: 0,
  });
  const panelRef = useRef<HTMLDivElement>(null);
  const rafRef = useRef<number | null>(null);
  const pendingSizeRef = useRef<{ width: number; height: number }>(panelSize);

  // 同步 pending 与真实尺寸
  useEffect(() => { pendingSizeRef.current = panelSize; }, [panelSize]);

  const panelScale = useMemo(() => clamp(panelSize.width / PANEL_DEFAULT_SIZE.width, 0.7, 1.15), [panelSize.width]);

  useEffect(() => {
    if (!popoverOpen) return;
    const updateTime = () => setBeijingTime(formatBeijingTime());
    updateTime();
    const interval = setInterval(updateTime, 1000);
    return () => clearInterval(interval);
  }, [popoverOpen]);

  // Esc 关闭用量浮层
  useEffect(() => {
    if (!popoverOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setPopoverOpen(false); };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [popoverOpen]);

  // 自动轮询 Token 用量（挂载时立即拉取，之后每 30 秒刷新）
  useEffect(() => {
    fetchUsage();
    const poll = setInterval(fetchUsage, 30_000);
    return () => clearInterval(poll);
  }, [selectedModel]);

  // 点击日期后加载该日期各模型明细；未点击时加载近7天全部日期×模型明细
  useEffect(() => {
    if (!selectedDate) {
      setDateDetail([]);
      return;
    }
    tokenApi.getUsageByDate(selectedDate).then(d => setDateDetail(d)).catch(() => setDateDetail([]));
  }, [selectedDate]);

  // 未选中单日时：拉取近7天按 日期×模型 展开的汇总，用于展示全部模型
  useEffect(() => {
    if (selectedDate) {
      setHistoryDetails([]);
      return;
    }
    tokenApi.getHistoryDetails(7, selectedModel || undefined)
      .then(d => setHistoryDetails(d))
      .catch(() => setHistoryDetails([]));
  }, [selectedDate, selectedModel, history]);

  // 持久化面板尺寸（本地存储，重启不丢失）
  useEffect(() => {
    try {
      localStorage.setItem(PANEL_STORAGE_KEY, JSON.stringify(panelSize));
    } catch { /* ignore quota */ }
  }, [panelSize]);

  // 视口变化时若已存尺寸超出则自动收敛
  useEffect(() => {
    const onResize = () => {
      const maxW = Math.floor(window.innerWidth * PANEL_MAX_WIDTH_RATIO);
      const maxH = Math.floor(window.innerHeight * PANEL_MAX_HEIGHT_RATIO);
      setPanelSize(prev => {
        const nextW = clamp(prev.width, PANEL_MIN_WIDTH, Math.max(PANEL_MIN_WIDTH, maxW));
        const nextH = clamp(prev.height, PANEL_MIN_HEIGHT, Math.max(PANEL_MIN_HEIGHT, maxH));
        if (nextW === prev.width && nextH === prev.height) return prev;
        return { width: nextW, height: nextH };
      });
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  // 清理 rAF
  useEffect(() => () => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
  }, []);

  const fetchUsage = async () => {
    setLoading(true);
    try {
      // 今日与历史解耦：历史拉不到不许拖住今日真值（旧 Promise.all 一失败
      // 整批作废），今日拉不到才算失败并保留上次真值。
      const [todayRes, historyRes] = await Promise.allSettled([
        tokenApi.getTodayUsage(),
        tokenApi.getHistoryUsage(7, selectedModel || undefined),
      ]);
      if (historyRes.status === 'fulfilled') {
        setHistory(historyRes.value || []);
      } else {
        console.warn("Failed to fetch token usage history", historyRes.reason);
      }
      if (todayRes.status === 'fulfilled') {
        setData(todayRes.value.data || []);
        setHasData(todayRes.value.hasData);
        setHasLoaded(true);
        setFetchFailed(false);
        if (todayRes.value.timestamp) setBeijingTime(formatBeijingTime(todayRes.value.timestamp));
      } else {
        setFetchFailed(true);
        console.warn("Failed to fetch token usage", todayRes.reason);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleModelClick = useCallback((modelName: string) => {
    setSelectedModel(prev => prev === modelName ? null : modelName);
  }, []);

  const handleBarClick = useCallback((date: string) => {
    setSelectedDate(prev => prev === date ? null : date);
  }, []);

  const totalTodayTokens = data.reduce((acc, curr) => acc + curr.total_tokens, 0);
  const totalTodayRequests = data.reduce((acc, curr) => acc + (curr.request_count || 0), 0);
  /* 底栏数字口径：真有记账且总量>0 才显数字；无记账行、或有请求却总量 0
     （记账异常）都显「—」并明示，绝不假报 0。 */
  const usageState: 'unknown' | 'no-data' | 'anomaly' | 'ok' =
    !hasLoaded ? 'unknown'
    : !hasData ? 'no-data'
    : totalTodayTokens <= 0 ? 'anomaly'
    : 'ok';
  const usageTitle =
    usageState === 'unknown'
      ? (fetchFailed ? '用量暂时拉不到（后端忙或未响应），不是 0' : '用量加载中…')
      : usageState === 'no-data'
        ? '今日暂无用量记录（尚未调用模型，或记账未落），不是 0；点击看明细'
        : usageState === 'anomaly'
          ? `今日有 ${totalTodayRequests} 次请求但记账总量为 0（记账异常），不是真 0；点击看明细`
          : fetchFailed
            ? '用量刷新失败，显示上次数据；点击看明细'
            : '今日 Token 用量，点击看明细';

  // 拖拽上/左边框缩放（rAF 节流 + DOM 直写，消除 React 每像素重渲染卡顿）
  const startDrag = useCallback((mode: 'left' | 'top' | 'corner', e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const startW = panelRef.current?.offsetWidth ?? panelSize.width;
    const startH = panelRef.current?.offsetHeight ?? panelSize.height;
    dragRef.current = { mode, startX: e.clientX, startY: e.clientY, startW, startH };
    pendingSizeRef.current = { width: startW, height: startH };
    setIsResizing(true);

    const applyDomSize = (w: number, h: number) => {
      if (panelRef.current) {
        panelRef.current.style.width = `${w}px`;
        panelRef.current.style.height = `${h}px`;
        const s = clamp(w / PANEL_DEFAULT_SIZE.width, 0.7, 1.15);
        panelRef.current.style.setProperty('--panel-scale', String(s));
      }
    };

    let rafPending = false;
    let nextW = startW;
    let nextH = startH;

    const flush = () => {
      rafPending = false;
      rafRef.current = null;
      applyDomSize(nextW, nextH);
    };

    const onMove = (ev: MouseEvent) => {
      const { mode: m, startX, startY, startW: sw, startH: sh } = dragRef.current;
      if (!m) return;
      const maxW = Math.floor(window.innerWidth * PANEL_MAX_WIDTH_RATIO);
      const maxH = Math.floor(window.innerHeight * PANEL_MAX_HEIGHT_RATIO);
      if (m === 'left' || m === 'corner') {
        nextW = clamp(sw + (startX - ev.clientX), PANEL_MIN_WIDTH, Math.max(PANEL_MIN_WIDTH, maxW));
      } else {
        nextW = sw;
      }
      if (m === 'top' || m === 'corner') {
        nextH = clamp(sh + (startY - ev.clientY), PANEL_MIN_HEIGHT, Math.max(PANEL_MIN_HEIGHT, maxH));
      } else {
        nextH = sh;
      }
      pendingSizeRef.current = { width: nextW, height: nextH };
      if (!rafPending) {
        rafPending = true;
        rafRef.current = requestAnimationFrame(flush);
      }
    };

    const onUp = () => {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      // 确保最终尺寸落盘
      applyDomSize(pendingSizeRef.current.width, pendingSizeRef.current.height);
      setPanelSize({ ...pendingSizeRef.current });
      dragRef.current.mode = null;
      setIsResizing(false);
      document.body.style.userSelect = '';
      document.body.style.cursor = '';
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };

    document.body.style.userSelect = 'none';
    document.body.style.cursor = mode === 'left' ? 'ew-resize' : mode === 'top' ? 'ns-resize' : 'nwse-resize';
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }, []);

  // 有用量判定：请求数>0 或总token>0 即视为有使用
  const hasUsage = useCallback((item: { request_count?: number; total_tokens?: number }) =>
    (item.request_count || 0) > 0 || (item.total_tokens || 0) > 0, []);

  const filteredDateDetail = useMemo(() => dateDetail.filter(d => hasUsage(d as any)), [dateDetail, hasUsage]);
  const filteredHistoryDetails = useMemo(() => historyDetails.filter(d => hasUsage(d as any)), [historyDetails, hasUsage]);

  // 未点击单日：展示近7天全部「日期×模型」明细（已过滤无用量）；点击单日：仅该日期模型明细
  // 排序：日期最新在顶（用户要求）；同一天内「新调用的模型」排上方（按最近调用时间倒序），
  // 没有时间戳的历史行再按总 token 降序。
  const tableData = useMemo(() => {
    const rows = selectedDate ? filteredDateDetail : filteredHistoryDetails;
    return [...rows].sort((a: any, b: any) => {
      if (!selectedDate && a.date_utc !== b.date_utc) {
        return a.date_utc < b.date_utc ? 1 : -1;
      }
      const la = String(a.last_used_at || '');
      const lb = String(b.last_used_at || '');
      if (la !== lb) {
        if (!la) return 1;
        if (!lb) return -1;
        return la < lb ? 1 : -1;
      }
      const ta = (a.input_cached || 0) + (a.input_uncached || 0) + (a.output_tokens || 0);
      const tb = (b.input_cached || 0) + (b.input_uncached || 0) + (b.output_tokens || 0);
      return tb - ta;
    });
  }, [selectedDate, filteredDateDetail, filteredHistoryDetails]);

  // 大数字缩写：数字增多后列宽不够会截断（用户反馈）——万位以上用 k/M 缩写保证完整显示
  const fmtTokens = useCallback((n: number) => {
    if (!n) return '0';
    if (n >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
    if (n >= 1e4) return `${(n / 1e3).toFixed(1)}k`;
    return n.toLocaleString();
  }, []);

  // 字体自适应辅助：基于 --panel-scale 变量
  const fs = useCallback((n: number) => `calc(var(--panel-scale,1) * ${n}px)`, []);

  const providerColumn = {
    title: <span style={{ fontSize: fs(12), fontWeight: 600 }}>供应商</span>,
    dataIndex: 'provider_name',
    key: 'provider_name',
    width: 102,
    ellipsis: true as const,
    render: (text: string, record: any) => {
      const label = (text || record?.providerName || '').trim();
      if (!label) {
        return <span style={{ color: 'var(--ds-text-tertiary)', fontSize: fs(11) }}>-</span>;
      }
      return (
        <Tag
          color="geekblue"
          title={label}
          style={{ fontSize: fs(11), maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis', marginInlineEnd: 0 }}
        >
          {label}
        </Tag>
      );
    },
  };

  // 未点击：展示「日期 + 模型名称 + 供应商」三列；点击单日：展示「模型名称 + 供应商」（日期由顶部 Tag 体现）
  const leadingColumns = selectedDate
    ? [
        {
          title: <span style={{ fontSize: fs(12), fontWeight: 600 }}>模型名称</span>,
          dataIndex: 'model_name',
          key: 'model_name',
          ellipsis: true as const,
          render: (text: string) => <Tag color="blue" title={text} style={{ fontFamily: 'monospace', fontSize: fs(11), maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' }}>{text}</Tag>,
        },
        providerColumn,
      ]
    : [
        {
          title: <span style={{ fontSize: fs(12), fontWeight: 600 }}>日期</span>,
          dataIndex: 'date_utc',
          key: 'date_utc',
          width: 92,
          ellipsis: true as const,
          render: (text: string) => <Tag color="orange" style={{ fontFamily: 'monospace', fontSize: fs(11) }}>{text}</Tag>,
        },
        {
          title: <span style={{ fontSize: fs(12), fontWeight: 600 }}>模型名称</span>,
          dataIndex: 'model_name',
          key: 'model_name',
          ellipsis: true as const,
          render: (text: string) => <Tag color="blue" title={text} style={{ fontFamily: 'monospace', fontSize: fs(11), maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' }}>{text}</Tag>,
        },
        providerColumn,
      ];

  const columns = [
    ...leadingColumns,
    {
      title: <span style={{ fontSize: fs(12), fontWeight: 600 }}>请求次数</span>,
      dataIndex: 'request_count',
      key: 'request_count',
      align: 'center' as const,
      width: 78,
      ellipsis: true as const,
      render: (val: number) => <span style={{ fontFamily: 'monospace', fontWeight: 'bold', fontSize: fs(12), whiteSpace: 'nowrap' }}>{val} 次</span>,
    },
    {
      title: <span style={{ fontSize: fs(12), fontWeight: 600 }}>缓存命中率</span>,
      dataIndex: 'cache_hit_ratio',
      key: 'cache_hit_ratio',
      width: 108,
      render: (val: string) => (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
          <span style={{ fontFamily: 'monospace', fontSize: fs(11), whiteSpace: 'nowrap' }}>{val}</span>
          <Progress percent={parseFloat(val)} size="small" showInfo={false} strokeColor="var(--ds-success)" style={{ flex: 1, minWidth: 28, maxWidth: 56 }} />
        </div>
      ),
    },
    {
      title: <span style={{ fontSize: fs(12), fontWeight: 600, whiteSpace: 'nowrap' }}>缓存命中输入</span>,
      dataIndex: 'input_cached',
      key: 'input_cached',
      align: 'right' as const,
      width: 112,
      render: (val: number) => <span style={{ color: 'var(--ds-success)', fontFamily: 'monospace', fontSize: fs(11), whiteSpace: 'nowrap' }}>{fmtTokens(val)}</span>,
    },
    {
      title: <span style={{ fontSize: fs(12), fontWeight: 600, whiteSpace: 'nowrap' }}>未命中输入</span>,
      dataIndex: 'input_uncached',
      key: 'input_uncached',
      align: 'right' as const,
      width: 108,
      render: (val: number) => <span style={{ color: 'var(--ds-warning)', fontFamily: 'monospace', fontSize: fs(11), whiteSpace: 'nowrap' }}>{fmtTokens(val)}</span>,
    },
    {
      title: <span style={{ fontSize: fs(12), fontWeight: 600 }}>输出</span>,
      dataIndex: 'output_tokens',
      key: 'output_tokens',
      align: 'right' as const,
      width: 96,
      ellipsis: true as const,
      render: (val: number) => <span style={{ color: 'var(--ds-text-primary)', fontFamily: 'monospace', fontSize: fs(11), whiteSpace: 'nowrap' }}>{fmtTokens(val)}</span>,
    },
  ];

  const resetPanelSize = useCallback(() => {
    setPanelSize({ ...PANEL_DEFAULT_SIZE });
    try { localStorage.removeItem(PANEL_STORAGE_KEY); } catch { /* ignore */ }
  }, []);

  const popoverContent = (
    <div
      ref={panelRef}
      style={{
        position: 'relative',
        width: `${panelSize.width}px`,
        height: `${panelSize.height}px`,
        maxWidth: '90vw',
        maxHeight: '88vh',
        background: 'var(--ds-bg-surface-elevated, var(--ds-surface))',
        backdropFilter: 'blur(8px)',
        borderRadius: 8,
        overflow: 'hidden',
        display: 'flex',
        flexDirection: 'column',
        boxSizing: 'border-box',
        // 字体与布局随面板宽度自适应，消除横向滚动
        ['--panel-scale' as any]: String(panelScale),
        fontSize: 'calc(var(--panel-scale) * 12px)',
        willChange: isResizing ? ('width, height' as any) : undefined,
        contain: 'layout paint' as any,
      }}
    >
      {/* 左边框拖拽手柄（固定在外壳，不随滚动） */}
      <div
        onMouseDown={(e) => startDrag('left', e)}
        title="拖拽左边框调整宽度"
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          bottom: 0,
          width: 8,
          cursor: 'ew-resize',
          background: 'transparent',
          zIndex: DS_Z.control,
        }}
        onMouseEnter={(e) => { (e.currentTarget as HTMLDivElement).style.background = 'var(--ds-accent-subtle)'; }}
        onMouseLeave={(e) => { (e.currentTarget as HTMLDivElement).style.background = 'transparent'; }}
      />
      {/* 上边框拖拽手柄 */}
      <div
        onMouseDown={(e) => startDrag('top', e)}
        title="拖拽上边框调整高度"
        style={{
          position: 'absolute',
          left: 0,
          right: 0,
          top: 0,
          height: 8,
          cursor: 'ns-resize',
          background: 'transparent',
          zIndex: DS_Z.control,
        }}
        onMouseEnter={(e) => { (e.currentTarget as HTMLDivElement).style.background = 'var(--ds-accent-subtle)'; }}
        onMouseLeave={(e) => { (e.currentTarget as HTMLDivElement).style.background = 'transparent'; }}
      />
      {/* 左上角落手柄（同时调宽高，双击重置） */}
      <div
        onMouseDown={(e) => startDrag('corner', e)}
        onDoubleClick={resetPanelSize}
        title="拖拽角落同时调整宽高，双击重置默认大小"
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          width: 14,
          height: 14,
          cursor: 'nwse-resize',
          background: 'linear-gradient(135deg, var(--ds-accent-subtle) 0 50%, transparent 50%)',
          borderTopLeftRadius: 8,
          zIndex: DS_Z.control,
        }}
      />

      <div style={{ flex: 1, overflow: 'auto', padding: '8px 8px 8px 12px' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, paddingBottom: 8, borderBottom: '1px solid var(--ds-border-subtle)', flexWrap: 'wrap', gap: 4 }}>
        <span style={{ fontSize: fs(14), fontWeight: 'bold', color: 'var(--ds-text-primary)' }}>⚡ 今日大模型 Token 结算大盘</span>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: fs(12), color: 'var(--ds-text-secondary)', fontFamily: 'monospace' }}>日期 (北京时间)：{beijingTime}</span>
          <Tooltip title="刷新 Token 用量数据">
            <Button
              type="text"
              size="small"
              icon={<ReloadOutlined spin={loading} />}
              loading={loading}
              onClick={(e) => {
                e.stopPropagation();
                void fetchUsage();
              }}
              aria-label="刷新 Token 用量数据"
              style={{ fontSize: fs(12), color: 'var(--ds-text-secondary)' }}
            >
              刷新
            </Button>
          </Tooltip>
        </div>
      </div>

      {/* 近 7 天 Token 消耗概览柱状图 */}
      <div style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
          <span style={{ fontSize: fs(13), fontWeight: 600, color: 'var(--ds-text-secondary)' }}>近 7 天 Token 消耗概览</span>
          {selectedModel && (
            <Tag color="blue" closable onClose={() => setSelectedModel(null)} style={{ fontSize: fs(11), margin: 0 }}>
              {selectedModel}
            </Tag>
          )}
          {selectedDate && (
            <Tag color="orange" closable onClose={() => setSelectedDate(null)} style={{ fontSize: fs(11), margin: 0 }}>
              {selectedDate} (点击柱状图切换)
            </Tag>
          )}
        </div>
        <ResponsiveContainer width="100%" height={180}>
          <ComposedChart data={history} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--ds-border-subtle)" />
            <XAxis dataKey="date" tickFormatter={shortDate} fontSize={Math.round(11 * panelScale)} tickLine={false} />
            <YAxis fontSize={Math.round(10 * panelScale)} tickLine={false} axisLine={false} tickFormatter={(v: number) => v >= 1000 ? `${(v / 1000).toFixed(0)}k` : String(v)} />
            <RechartsTooltip
              formatter={(value: any, name: any) => [Number(value).toLocaleString(), name]}
              labelFormatter={(label: any) => `日期: ${label}`}
            />
            <Legend wrapperStyle={{ fontSize: Math.round(11 * panelScale) }} />
            <Bar dataKey="input_cached" name="输入(cache命中)" stackId="a" fill="var(--ds-brand-600)" radius={[0, 0, 0, 0]}
              onClick={(_entry: any, index: number) => { const item = history[index]; if (item) handleBarClick(item.date); }}
              style={{ cursor: 'pointer' }}
            />
            <Bar dataKey="input_uncached" name="输入(cache未命中)" stackId="a" fill="var(--ds-brand-500)"
              onClick={(_entry: any, index: number) => { const item = history[index]; if (item) handleBarClick(item.date); }}
              style={{ cursor: 'pointer' }}
            />
            <Bar dataKey="output_tokens" name="输出" stackId="a" fill="var(--ds-brand-300)" radius={[2, 2, 0, 0]}
              onClick={(_entry: any, index: number) => { const item = history[index]; if (item) handleBarClick(item.date); }}
              style={{ cursor: 'pointer' }}
            />
            <Line dataKey="total_tokens" name="Token总使用量" stroke="var(--ds-text-tertiary)" strokeWidth={1.5} dot={{ r: 3 }} type="monotone" />
          </ComposedChart>
        </ResponsiveContainer>
      </div>

      {/* Token 明细表格：未选中日期=近7天全部 日期×模型 明细；选中日期=该日期模型明细；自适应面板宽度，无需横向滚动 */}
      <Table
        dataSource={tableData}
        columns={columns}
        rowKey={(record: any) => (selectedDate ? record.model_name : `${record.date_utc}__${record.model_name}`)}
        pagination={false}
        size="small"
        loading={loading}
        tableLayout="fixed"
        scroll={{ x: undefined }}
        locale={{
          emptyText: selectedDate
            ? `${selectedDate} 暂无模型用量记录`
            : (!hasLoaded
              ? '用量暂时拉不到（后端忙或未响应），不是 0'
              : history.length > 0 && filteredHistoryDetails.length === 0
                ? '近7天暂无模型用量记录（已过滤空日期）'
                : '暂无用量记录（尚未调用模型，或记账未落）'),
        }}
        onRow={selectedDate ? undefined : (record: any) => ({
          onClick: () => handleModelClick(record.model_name),
          style: {
            cursor: 'pointer',
            background: selectedModel === record.model_name ? 'var(--ds-accent-subtle)' : undefined,
          },
        })}
        summary={(pageData) => {
          let totalCached = 0;
          let totalUncached = 0;
          let totalOut = 0;
          pageData.forEach(({ input_cached, input_uncached, output_tokens }) => {
            totalCached += input_cached || 0;
            totalUncached += input_uncached || 0;
            totalOut += output_tokens || 0;
          });
          const totalReq = pageData.reduce((acc, curr) => acc + (curr.request_count || 0), 0);
          if (selectedDate) {
            return (
              <Table.Summary.Row style={{ background: 'var(--ds-bg-canvas-secondary)', fontWeight: 'bold' }}>
                <Table.Summary.Cell index={0}>合计</Table.Summary.Cell>
                <Table.Summary.Cell index={1}></Table.Summary.Cell>
                <Table.Summary.Cell index={2}>{totalReq} 次</Table.Summary.Cell>
                <Table.Summary.Cell index={3}></Table.Summary.Cell>
                <Table.Summary.Cell index={4}>{fmtTokens(totalCached)}</Table.Summary.Cell>
                <Table.Summary.Cell index={5}>{fmtTokens(totalUncached)}</Table.Summary.Cell>
                <Table.Summary.Cell index={6}>{fmtTokens(totalOut)}</Table.Summary.Cell>
              </Table.Summary.Row>
            );
          }
          return (
            <Table.Summary.Row style={{ background: 'var(--ds-bg-canvas-secondary)', fontWeight: 'bold' }}>
              <Table.Summary.Cell index={0}>合计</Table.Summary.Cell>
              <Table.Summary.Cell index={1}></Table.Summary.Cell>
              <Table.Summary.Cell index={2}></Table.Summary.Cell>
              <Table.Summary.Cell index={3}>{totalReq} 次</Table.Summary.Cell>
              <Table.Summary.Cell index={4}></Table.Summary.Cell>
              <Table.Summary.Cell index={5}>{totalCached.toLocaleString()}</Table.Summary.Cell>
              <Table.Summary.Cell index={6}>{totalUncached.toLocaleString()}</Table.Summary.Cell>
              <Table.Summary.Cell index={7}>{totalOut.toLocaleString()}</Table.Summary.Cell>
            </Table.Summary.Row>
          );
        }}
      />
      </div>
    </div>
  );

  return (
    <Popover
      content={popoverContent}
      title={null}
      trigger="click"
      placement="topRight"
      getPopupContainer={() => document.body}
      zIndex={DS_Z.slashMenu}
      styles={{ root: { maxWidth: '95vw' }, container: { padding: 0, background: 'transparent' } }}
      open={isResizing ? true : popoverOpen}
      onOpenChange={(visible) => {
        if (isResizing) return;
        setPopoverOpen(visible);
        if (visible) fetchUsage();
      }}
    >
      <div
        className="ds-token-usage-trigger"
        data-usage-loaded={hasLoaded ? 'true' : 'false'}
        data-usage-stale={fetchFailed && hasLoaded ? 'true' : 'false'}
        data-usage-state={usageState}
        title={usageTitle}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            setPopoverOpen((prev) => {
              const next = !prev;
              if (next) fetchUsage();
              return next;
            });
          }
        }}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 6,
          height: 22,
          padding: '0 8px',
          background: 'var(--ds-pill-bg)',
          border: '1px solid var(--ds-border)',
          borderRadius: 6,
          cursor: 'pointer',
          transition: 'background 0.15s ease, border-color 0.15s ease',
          userSelect: 'none',
          whiteSpace: 'nowrap',
        }}
      >
        <span
          style={{
            width: 6,
            height: 6,
            borderRadius: '50%',
            flexShrink: 0,
            background: totalTodayTokens > 0 ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)',
          }}
        />
        <span
          style={{
            fontSize: 11.5,
            lineHeight: '18px',
            color: 'var(--ds-text-secondary)',
            fontVariantNumeric: 'tabular-nums',
          }}
        >
          今日用量{' '}
          <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)' }}>
            {usageState !== 'ok'
              ? '—'
              : totalTodayTokens >= 1e6
              ? `${(totalTodayTokens / 1e6).toFixed(2)}M`
              : totalTodayTokens >= 1000
                ? `${(totalTodayTokens / 1000).toFixed(1)}k`
                : `${totalTodayTokens}`}
          </span>
          {' '}token
        </span>
      </div>
    </Popover>
  );
});

export default TokenUsagePanel;
