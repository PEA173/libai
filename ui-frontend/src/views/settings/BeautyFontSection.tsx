import { useEffect, useState } from 'react';
import { Button, Card, List, Space, Tag, Typography, message } from 'antd';
import client from '../../api/client';
import { useSettingsStore } from '../../stores/useSettingsStore';

const { Text } = Typography;

interface BeautyFont {
  id: string;
  name: string;
  license: string;
  source: string;
  family: string;
  installed: boolean;
  active: boolean;
}

export function BeautyFontSection() {
  const [fonts, setFonts] = useState<BeautyFont[]>([]);
  const [loading, setLoading] = useState(false);
  const setEditorFontFamily = useSettingsStore((s) => s.setEditorFontFamily);
  const editorFontFamily = useSettingsStore((s) => s.editorFontFamily);

  const load = async () => {
    try {
      const res: any = await client.get('/settings/fonts/list');
      const data = res?.data ?? res;
      const list = Array.isArray(data) ? data : data?.data ?? [];
      setFonts(list);
    } catch {
      // 静默，编辑器不受阻塞
    }
  };

  useEffect(() => { load(); }, []);

  const handleDownload = async (id: string) => {
    setLoading(true);
    try {
      const res: any = await client.post('/settings/fonts/download', { font_id: id });
      if (res?.code === 0) {
        message.success('下载成功');
        await load();
      } else {
        message.warning(res?.message || '下载失败，已回退默认字体');
      }
    } catch (e: any) {
      message.warning('网络失败，已回退默认字体');
    } finally {
      setLoading(false);
    }
  };

  const handleApply = async (f: BeautyFont) => {
    try {
      const res: any = await client.post('/settings/fonts/apply', { font_id: f.id });
      if (res?.code === 0) {
        setEditorFontFamily(f.family);
        message.success(`已应用 ${f.name}`);
        await load();
      } else {
        message.warning(res?.message || '应用失败');
      }
    } catch {
      message.error('应用失败');
    }
  };

  const handleReset = async () => {
    try {
      await client.post('/settings/fonts/reset', {});
      setEditorFontFamily('');
      message.success('已恢复默认字体');
      await load();
    } catch {
      message.error('恢复失败');
    }
  };

  return (
    <Card style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
      <Space direction="vertical" style={{ width: '100%' }} size={12}>
        <Text style={{ color: 'var(--ds-text-primary)', fontWeight: 600 }}>美观字体（OFL 开源一键应用）</Text>
        <Text type="secondary" style={{ fontSize: 12 }}>仅收录可确认授权的开源字体；下载失败自动回退，不影响正文与 PUA 能力。当前编辑器字体：{editorFontFamily || '默认'}</Text>
        <List
          dataSource={fonts}
          renderItem={(f) => (
            <List.Item
              actions={[
                !f.installed ? <Button key="dl" size="small" loading={loading} onClick={() => handleDownload(f.id)}>下载</Button>
                  : !f.active ? <Button key="ap" size="small" type="primary" onClick={() => handleApply(f)}>应用</Button>
                    : <Tag key="on" color="green">使用中</Tag>,
              ]}
            >
              <Space direction="vertical" size={2}>
                <Space>
                  <Text strong style={{ fontFamily: f.installed ? f.family : undefined }}>{f.name}</Text>
                  <Tag>{f.license}</Tag>
                  {f.installed && <Tag color="blue">已缓存</Tag>}
                </Space>
                <Text type="secondary" style={{ fontSize: 11 }}>来源：{f.source}</Text>
              </Space>
            </List.Item>
          )}
        />
        <Button size="small" onClick={handleReset}>恢复默认字体</Button>
      </Space>
    </Card>
  );
}
