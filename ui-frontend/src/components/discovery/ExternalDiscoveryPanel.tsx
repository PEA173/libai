import { useState } from 'react';
import { Button, Card, Input, List, Space, Tag, Typography, message } from 'antd';
import client from '../../api/client';

const { Text } = Typography;

interface ExtItem {
  title: string;
  author?: string;
  year?: number;
  node?: string;
  source: string;
}

export function ExternalDiscoveryPanel() {
  const [q, setQ] = useState('');
  const [loading, setLoading] = useState(false);
  const [results, setResults] = useState<ExtItem[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sources] = useState<string[]>(['openlibrary']);

  const run = async () => {
    if (!q.trim()) {
      message.warning('请输入查询关键词');
      return;
    }
    setLoading(true);
    try {
      const res: any = await client.get('/discovery/external', { params: { q: q.trim(), sources: sources.join(','), count: 5 }, timeout: 15000 });
      const data = res?.data ?? res;
      setResults(data?.results ?? []);
      setErrors(data?.errors ?? {});
      if ((data?.results ?? []).length === 0) message.info('暂无结果（离线创作不受影响）');
    } catch (e: any) {
      const status = e?.response?.status;
      if (status === 429) message.warning('触发速率限制，请稍后重试');
      else message.warning('外部发现失败，已回退本地（离线可用）');
      setResults([]);
      setErrors({ _all: e?.message || 'failed' });
    } finally {
      setLoading(false);
    }
  };

  return (
    <Card title="外部实时发现（合规公开 API）" style={{ marginTop: 12 }} extra={<Tag>来源可追溯</Tag>}>
      <Space style={{ width: '100%' }}>
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="输入书名/关键词，如：三体" style={{ width: 260 }} onPressEnter={run} />
        <Button type="primary" loading={loading} onClick={run}>搜索</Button>
      </Space>
      {Object.keys(errors).length > 0 && (
        <div style={{ marginTop: 8 }}>
          {Object.entries(errors).map(([k, v]) => <Tag key={k} color="orange">{k}: {String(v).slice(0, 60)}</Tag>)}
        </div>
      )}
      <List
        style={{ marginTop: 8 }}
        dataSource={results}
        locale={{ emptyText: '无结果' }}
        renderItem={(it) => (
          <List.Item>
            <Space direction="vertical" size={2}>
              <Text strong>{it.title || '(无标题)'}</Text>
              <Space size={6}>
                <Tag color="blue">{it.source}</Tag>
                {it.author && <Text type="secondary" style={{ fontSize: 12 }}>{it.author}</Text>}
                {it.year && <Text type="secondary" style={{ fontSize: 12 }}>{it.year}</Text>}
                {it.node && <Text type="secondary" style={{ fontSize: 12 }}>{it.node}</Text>}
              </Space>
            </Space>
          </List.Item>
        )}
      />
      <Text type="secondary" style={{ fontSize: 11 }}>仅聚合 Open Library / V2EX 公开 API，不做盗版爬取；失败不阻塞本地创作。</Text>
    </Card>
  );
}
