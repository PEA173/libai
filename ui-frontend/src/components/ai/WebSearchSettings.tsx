/**
 * 联网检索设置（设置页区块）：只保留三项 —— 开关 / 搜索引擎 / 结果条数上限。
 *
 * 口径（用户裁定 T-162）：检索走**本机浏览器**打开的结果页，所以这里没有
 * 「服务地址」「密钥」这类要用户去申请搜索服务的东西，也不放任何厂商文档外链。
 * 文案中性：不解释实现、不出现内部码。
 */
import { useCallback, useEffect, useState } from 'react';
import { App, InputNumber, Select, Space, Switch, Typography } from 'antd';
import client from '@/api/client';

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
  const [loadFailed, setLoadFailed] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = (await client.get('/settings/web-search')) as ApiShape;
      const data = res?.data;
      if (res?.success === false || !data || typeof data !== 'object') {
        setLoadFailed(true);
        return;
      }
      setLoadFailed(false);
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
      console.warn('[WebSearchSettings] 读取联网检索设置失败', err);
      setLoadFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  /* 即时保存（B09）：改哪项存哪项，与设置页其它项一致，不再手点保存 */
  const save = useCallback(async (next: WebSearchSettingsValue) => {
    const prev = value;
    setValue(next);
    setSaving(true);
    try {
      const res: any = await client.post('/settings/web-search', {
        enabled: next.enabled,
        engine: next.engine,
        max_results: next.maxResults,
      });
      if (res?.success === false) throw new Error(res?.msg || '保存失败');
      setLoadFailed(false);
    } catch (err) {
      console.warn('[WebSearchSettings] 保存联网检索设置失败', err);
      setValue(prev); // 没存上就回滚，不让开关停在假状态
      message.error('保存失败，已恢复原来的设置，请稍后再试');
    } finally {
      setSaving(false);
    }
  }, [message, value]);

  return (
    <Space orientation="vertical" size={12} style={{ width: '100%' }} data-testid="web-search-settings">
      <Space size={12} align="center">
        <Switch
          checked={value.enabled}
          onChange={(checked) => void save({ ...value, enabled: checked })}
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
          onChange={(engine) => void save({ ...value, engine })}
          aria-label="搜索引擎"
        />
        <Text>结果条数上限</Text>
        <InputNumber
          min={MAX_RESULTS_MIN}
          max={MAX_RESULTS_MAX}
          value={value.maxResults}
          onChange={(next) => {
            if (typeof next === 'number') void save({ ...value, maxResults: next });
          }}
          aria-label="结果条数上限"
        />
      </Space>

      <Text type="secondary" style={{ fontSize: 12 }}>
        {loadFailed ? '联网检索设置没读到，下面显示的是默认值，不作数；改任意一项会重新保存。' : saving ? '正在保存…' : '修改后自动保存。'}查询时会在你这台电脑上打开搜索页并把结果读回来，不需要额外申请任何账号。
      </Text>

    </Space>
  );
}

export default WebSearchSettings;
