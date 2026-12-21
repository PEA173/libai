import { useEffect, useState } from 'react';
import { Button, Card, List, Space, Tag, Typography, message } from 'antd';
import client from '../../api/client';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { loadBeautyFont, applyEditorFontFamily, beautyFontByFamily } from '../../utils/beautyFont';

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
  const [loadFailed, setLoadFailed] = useState(false);
  const setEditorFontFamily = useSettingsStore((s) => s.setEditorFontFamily);
  const editorFontFamily = useSettingsStore((s) => s.editorFontFamily);

  const load = async () => {
    try {
      const res: any = await client.get('/settings/fonts/list');
      const data = res?.data ?? res;
      const list = Array.isArray(data) ? data : data?.data ?? [];
      if (!Array.isArray(list)) throw new Error('字体列表形状不对');
      setLoadFailed(false);
      setFonts(list);
      // 已下载的真加载进 FontFace，预览与应用才不是系统字体冒充
      for (const f of list as BeautyFont[]) {
        if (f.installed) {
          const ok = await loadBeautyFont(f.id, f.family);
          if (ok && f.active) {
            applyEditorFontFamily(f.family);
            setEditorFontFamily(f.family);
          }
          if (!ok) {
            message.warning(`字体「${f.name}」文件损坏或未真下载，请重新下载`);
            // 坏字体若是当前 active：自动清除回退默认，不让正文继续用坏字体
            if (f.active) {
              applyEditorFontFamily('');
              setEditorFontFamily('');
              try { await client.post('/settings/fonts/reset', {}); } catch { /* 下次启动再清 */ }
            }
          }
        }
      }
    } catch {
      setLoadFailed(true); // 明示没读到，不拿空列表冒充没有字体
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
      // 先真加载再落后端 active，避免加载失败时后端已切换、界面却报「未应用」
      const loadedOk = await loadBeautyFont(f.id, f.family);
      if (!loadedOk) {
        message.error(`「${f.name}」加载失败，未应用（文件可能损坏，请重新下载）`);
        await load();
        return;
      }
      const res: any = await client.post('/settings/fonts/apply', { font_id: f.id });
      if (res?.code === 0) {
        setEditorFontFamily(f.family);
        applyEditorFontFamily(f.family);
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
      const res: any = await client.post('/settings/fonts/reset', {});
      if (res?.code !== undefined && res.code !== 0) throw new Error(res?.message || '恢复失败');
      setEditorFontFamily('');
      applyEditorFontFamily('');
      message.success('已恢复默认字体');
      await load();
    } catch {
      message.error('恢复失败');
    }
  };

  return (
    <Card style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
      <Space direction="vertical" style={{ width: '100%' }} size={12}>
        <Text type="secondary" style={{ fontSize: 12 }}>下载后可应用到编辑器；下载失败自动回退默认字体。当前字体：{beautyFontByFamily(editorFontFamily)?.name || (editorFontFamily ? `异常记录（${editorFontFamily}），打开编辑器外观 Aa 可恢复默认` : '默认')}</Text>
        {loadFailed && (
          <Space>
            <Text type="danger" style={{ fontSize: 12 }}>字体列表没读到，下面为空不等于没有字体。</Text>
            <Button size="small" onClick={() => void load()}>重试</Button>
          </Space>
        )}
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
                  <Text strong style={{ fontSize: 18, fontFamily: f.installed ? f.family : undefined }}>{f.name}</Text>
                  {f.installed && <Tag color="blue">已下载</Tag>}
                </Space>
                {f.installed ? (
                  <Text style={{ fontSize: 15, fontFamily: f.family, color: 'var(--ds-text-primary)' }}>山外青山楼外楼，西湖歌舞几时休。</Text>
                ) : (
                  <Text type="secondary" style={{ fontSize: 12 }}>下载后可预览并应用</Text>
                )}
              </Space>
            </List.Item>
          )}
        />
        {editorFontFamily ? (
          <Button size="small" onClick={handleReset}>恢复默认字体</Button>
        ) : null}
      </Space>
    </Card>
  );
}
