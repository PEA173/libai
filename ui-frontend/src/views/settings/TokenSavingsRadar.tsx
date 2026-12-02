// ui-frontend/src/views/settings/TokenSavingsRadar.tsx

import React, { useEffect, useState, useRef } from 'react';
import { usePageCapability } from '../../hooks/usePageCapability';
import { Card, Row, Col, Statistic, Progress, Spin, Alert, Typography, Space } from 'antd';
import { SafetyCertificateOutlined } from '@ant-design/icons';
import * as echarts from 'echarts';
import client from '../../api/client';
import { dsStatic } from '@/design-system/tokens';

const { Title } = Typography;

export const TokenSavingsRadar: React.FC = () => {
  const [stats, setStats] = useState<any>(null);
  const [loading, setLoading] = useState(true);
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
        }
      })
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
      legend: { data: ['本地推理 (零成本)', '云端 API 调用'], textStyle: { color: dsStatic['neutral-400'] } },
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
        { name: '本地推理 (零成本)', type: 'line', data: locals, smooth: true, itemStyle: { color: dsStatic['success-bright'] } },
        { name: '云端 API 调用', type: 'line', data: clouds, smooth: true, itemStyle: { color: dsStatic['brand-600'] } }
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

  if (loading || !stats) {
    return (
      <div style={{ textAlign: 'center', padding: '100px 0' }}>
        <Spin size="large" />
        <div style={{ marginTop: 14, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
          正在读取双轨计费与成本节约雷达数据...
        </div>
      </div>
    );
  }

  return (
    <div style={{ padding: '0 8px' }}>
      {/* 1. 物理成本节约横幅 */}
      <Alert
        message={<Title level={5} style={{ margin: 0 }}>物理成本大幅缩减中！</Title>}
        description={`恭喜！你在本地 Ollama 边车中累计运行了 ${(stats.summary.local_tokens / 10000).toFixed(1)} 万个 Local Tokens。这为你直接省下了 ${stats.summary.total_saved_usd} 美元（等效折合约 ￥${stats.summary.total_saved_cny} 元人民币）的云端调用成本！`}
        type="success"
        showIcon
        icon={<SafetyCertificateOutlined />}
        style={{ marginBottom: 24, borderRadius: '8px' }}
      />

      <Row gutter={[16, 16]}>
        {/* 数据面板卡 */}
        <Col span={8}>
          <Card style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
            <Statistic 
              title="已省人民币 (CNY Saved)" 
              value={stats.summary.total_saved_cny} 
              prefix="￥" 
              valueStyle={{ color: 'var(--ds-accent)', fontWeight: 700 }} 
            />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
            <Statistic 
              title="云端实际开销 (Cloud Cost)" 
              value={stats.summary.total_cloud_cost_usd} 
              prefix="$" 
              valueStyle={{ color: 'var(--ds-error)' }} 
            />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
            <Statistic 
              title="本地边车平均速度 (Inference Speed)" 
              value={stats.performance.avg_tps} 
              suffix="Token/s" 
              valueStyle={{ color: 'var(--ds-accent)' }} 
            />
          </Card>
        </Col>

        {/* 趋势图 */}
        <Col span={16}>
          <Card title="双轨用量 7 日趋势雷达" style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
            <div ref={chartRef} style={{ height: '300px' }} />
          </Card>
        </Col>

        {/* 本地边车性能指标 */}
        <Col span={8}>
          <Card title="本地边车物理体征" style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)', height: '100%' }}>
            <Space direction="vertical" style={{ width: '100%' }} size="middle">
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '12px', marginBottom: 4 }}>
                  <span>首次 Token 响应延迟 (TTFT)</span>
                  <strong>{stats.performance.avg_ttft_ms} ms</strong>
                </div>
                <Progress percent={Math.max(10, 100 - (stats.performance.avg_ttft_ms / 30))} showInfo={false} strokeColor="var(--ds-accent)" />
              </div>
              <div style={{ fontSize: '11px', color: 'var(--ds-text-secondary)' }}>
                *TTFT（Time To First Token）越低，代表本地模型冷启动越快，创作时几乎没有"思维断裂感"。
              </div>
            </Space>
          </Card>
        </Col>
      </Row>
    </div>
  );
};
