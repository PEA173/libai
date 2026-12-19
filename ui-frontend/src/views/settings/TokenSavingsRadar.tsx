// ui-frontend/src/views/settings/TokenSavingsRadar.tsx

import React, { useEffect, useState, useRef } from 'react';
import { usePageCapability } from '../../hooks/usePageCapability';
import { Card, Row, Col, Statistic, Progress, Spin, Space } from 'antd';
import * as echarts from 'echarts';
import client from '../../api/client';
import { dsStatic } from '@/design-system/tokens';

export const TokenSavingsRadar: React.FC = () => {
  const [stats, setStats] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const chartRef = useRef<HTMLDivElement>(null);
  const chartInstanceRef = useRef<echarts.ECharts | null>(null);

  usePageCapability('/settings/token-savings', 'TokenSavingsRadar', 'settings', [
    { id: 'token_savings.view', description: '查看Token节省数据', type: 'query', permission: 'auto' },
    { id: 'token_savings.view_stats', description: '查看统计', type: 'query', permission: 'auto' },
  ], () => [
    { name: 'loading', type: 'boolean', description: '是否加载中', value: loading },
    { name: 'stats', type: 'object', description: 'Token节省统计', value: stats },
  ]);

  useEffect(() => {
    client.get('/token/summary')
      .then((res: any) => {
        if (res.success) {
          setStats(res);
        } else {
          setLoadFailed(true);
        }
      })
      .catch(() => setLoadFailed(true))
      .finally(() => setLoading(false));
  }, []);

  // 渲染 ECharts 图表
  useEffect(() => {
    if (!stats || !chartRef.current) return;

    // 销毁旧实例
    if (chartInstanceRef.current) {
      chartInstanceRef.current.dispose();
    }

    const chart = echarts.init(chartRef.current);
    chartInstanceRef.current = chart;

    const dates = stats.trend_data?.map((d: any) => d.date) || [];
    const locals = stats.trend_data?.map((d: any) => d.local) || [];
    const clouds = stats.trend_data?.map((d: any) => d.cloud) || [];

    // Token 数中文可读格式：≥1万 显示「x.x万」，其余千分位（2026-09-30 补单位：
    // 裸数字既看不出是 Token 还是次数，跨数量级时 1,000,000 这种轴标也没法读）
    const fmtToken = (v: unknown) => {
      const n = Number(v) || 0;
      return n >= 10000 ? `${(n / 10000).toFixed(1).replace(/\.0$/, '')}万` : n.toLocaleString('zh-CN');
    };

    chart.setOption({
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        valueFormatter: (v: unknown) => `${fmtToken(v)} tkn`,
      },
      legend: { data: ['本地模型', '云端模型'], textStyle: { color: dsStatic['neutral-400'] } },
      xAxis: { type: 'category', data: dates, axisLine: { lineStyle: { color: dsStatic['neutral-700'] } } },
      yAxis: {
        type: 'value',
        name: 'Token 用量',
        nameTextStyle: { color: dsStatic['neutral-400'], padding: [0, 0, 0, -24] },
        axisLabel: { formatter: (v: number) => fmtToken(v) },
        axisLine: { lineStyle: { color: dsStatic['neutral-700'] } },
        splitLine: { lineStyle: { color: dsStatic['alpha-white-15'] } },
      },
      series: [
        { name: '本地模型', type: 'line', data: locals, smooth: true, itemStyle: { color: dsStatic['success-bright'] } },
        { name: '云端模型', type: 'line', data: clouds, smooth: true, itemStyle: { color: dsStatic['brand-600'] } }
      ]
    });

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);

    return () => {
      window.removeEventListener('resize', handleResize);
      chart.dispose();
      chartInstanceRef.current = null;
    };
  }, [stats]);

  if (!loading && loadFailed) {
    return (
      <div style={{ textAlign: 'center', padding: '100px 0', color: 'var(--ds-text-secondary)', fontSize: 13 }}>
        用量读取失败，请稍后刷新重试。
      </div>
    );
  }

  if (loading || !stats) {
    return (
      <div style={{ textAlign: 'center', padding: '100px 0' }}>
        <Spin size="large" />
        <div style={{ marginTop: 14, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
          正在读取用量…
        </div>
      </div>
    );
  }

  return (
    <div style={{ padding: '0 8px' }}>
      {/* 1. 物理成本节约横幅 */}
      <div style={{ marginBottom: 16, fontSize: 13, color: 'var(--ds-text-secondary)' }}>
        本地模型累计用量 {(stats.summary.local_tokens / 10000).toFixed(1)} 万 Token，约省 ￥{stats.summary.total_saved_cny} 云端费用。
      </div>

      <Row gutter={[16, 16]}>
        {/* 数据面板卡 */}
        <Col span={8}>
          <Card style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
            <Statistic 
              title="约省费用" 
              value={stats.summary.total_saved_cny} 
              prefix="￥" 
              valueStyle={{ color: 'var(--ds-accent)', fontWeight: 700 }} 
            />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
            <Statistic 
              title="云端开销（美元）" 
              value={stats.summary.total_cloud_cost_usd} 
              prefix="$" 
              valueStyle={{ color: 'var(--ds-error)' }} 
            />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
            <Statistic 
              title="本地模型平均速度" 
              value={stats.performance.avg_tps} 
              suffix="token/秒" 
              valueStyle={{ color: 'var(--ds-accent)' }} 
            />
          </Card>
        </Col>

        {/* 趋势图 */}
        <Col span={16}>
          <Card title="近 7 日用量" style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
            <div ref={chartRef} style={{ height: '300px' }} />
          </Card>
        </Col>

        {/* 本地边车性能指标 */}
        <Col span={8}>
          <Card title="本地模型响应" style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)', height: '100%' }}>
            <Space direction="vertical" style={{ width: '100%' }} size="middle">
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '12px', marginBottom: 4 }}>
                  <span>首字响应时间</span>
                  <strong>{stats.performance.avg_ttft_ms ? `${stats.performance.avg_ttft_ms} ms` : '暂无数据'}</strong>
                </div>
                {stats.performance.avg_ttft_ms ? (
                  <Progress percent={Math.max(10, 100 - (stats.performance.avg_ttft_ms / 30))} showInfo={false} strokeColor="var(--ds-accent)" />
                ) : null}
              </div>
              <div style={{ fontSize: '11px', color: 'var(--ds-text-secondary)' }}>
                数值越低，本地模型开口越快。
              </div>
            </Space>
          </Card>
        </Col>
      </Row>
    </div>
  );
};
