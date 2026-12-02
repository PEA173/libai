/**
 * 联网检索设置（设置页区块）：只保留三项 —— 开关 / 搜索引擎 / 结果条数上限。
 *
 * 口径（用户裁定 T-162）：检索走**本机浏览器**打开的结果页，所以这里没有
 * 「服务地址」「密钥」这类要用户去申请搜索服务的东西，也不放任何厂商文档外链。
 * 文案中性：不解释实现、不出现内部码。
 */
import { useCallback, useEffect, useState } from 'react';
import { App, Button, Divider, InputNumber, Select, Space, Switch, Typography } from 'antd';
import client from '@/api/client';
// T-449：对话连接方式（自动 / 标准 / 备用通道）——设置页这一块顺带承载它，
// 因为设置页的卡片结构不在本任务可改范围内（views/** 禁止改），而这是最接近「设置项」的落点。
import { ChatTransportSettings } from './ChatTransportSettings';

const { Text } = Typography;

/** 三个引擎 = 本机浏览器打开哪一个结果页（用户看得懂的叫法） */
export const ENGINE_OPTIONS = [
  { value: 'bing', label: '必应' },
  { value: 'baidu', label: '百度' },
  { value: 'google', label: '谷歌' },
];

export const MAX_RESULTS_MIN = 1;
export const MAX_RESULTS_MAX = 20;

export interface WebSearchSettingsValue {
  enabled: boolean;
  engine: string;
  maxResults: number;
}

const DEFAULTS: WebSearchSettingsValue = { enabled: true, engine: 'bing', maxResults: 5 };

interface ApiShape {
  success?: boolean;
  data?: { enabled?: boolean; engine?: string; max_results?: number };
}

export function WebSearchSettings() {
  const { message } = App.useApp();
  const [value, setValue] = useState<WebSearchSettingsValue>(DEFAULTS);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = (await client.get('/settings/web-search')) as ApiShape;
      const data = res?.data;
      if (data && typeof data === 'object') {
        setValue({
          enabled: data.enabled !== false,
          engine: ENGINE_OPTIONS.some((o) => o.value === data.engine) ? String(data.engine) : DEFAULTS.engine,
          maxResults:
            typeof data.max_results === 'number' && data.max_results >= MAX_RESULTS_MIN && data.max_results <= MAX_RESULTS_MAX
              ? data.max_results
              : DEFAULTS.maxResults,
        });
      }
    } catch (err) {
      console.warn('[WebSearchSettings] 读取联网检索设置失败，用默认值', err);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const save = useCallback(async () => {
    setSaving(true);
    try {
      await client.post('/settings/web-search', {
        enabled: value.enabled,
        engine: value.engine,
        max_results: value.maxResults,
      });
      message.success('已保存');
    } catch (err) {
      console.warn('[WebSearchSettings] 保存联网检索设置失败', err);
      message.error('保存失败，请稍后再试');
    } finally {
      setSaving(false);
    }
  }, [message, value]);

  return (
    <Space orientation="vertical" size={12} style={{ width: '100%' }} data-testid="web-search-settings">
      <Space size={12} align="center">
        <Switch
          checked={value.enabled}
          onChange={(checked) => setValue((v) => ({ ...v, enabled: checked }))}
          aria-label="联网检索开关"
        />
        <Text>允许 AI 联网查资料</Text>
      </Space>

      <Space size={12} align="center">
        <Text>用哪个搜索</Text>
        <Select
          value={value.engine}
          options={ENGINE_OPTIONS}
          style={{ width: 140 }}
          onChange={(engine) => setValue((v) => ({ ...v, engine }))}
          aria-label="搜索引擎"
        />
        <Text>结果条数上限</Text>
        <InputNumber
          min={MAX_RESULTS_MIN}
          max={MAX_RESULTS_MAX}
          value={value.maxResults}
          onChange={(next) =>
            setValue((v) => ({
              ...v,
              maxResults: typeof next === 'number' ? next : v.maxResults,
            }))
          }
          aria-label="结果条数上限"
        />
      </Space>

      <Space size={8}>
        <Button type="primary" size="small" loading={saving} onClick={() => void save()}>
          保存
        </Button>
        <Text type="secondary" style={{ fontSize: 12 }}>
          查询时会在你这台电脑上打开搜索页并把结果读回来，不需要额外申请任何账号。
        </Text>
      </Space>

      <Divider style={{ margin: '4px 0' }} />
      <ChatTransportSettings />
    </Space>
  );
}

export default WebSearchSettings;
