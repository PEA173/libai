/**
 * 下载设置（V31 TXT-only）
 *
 * 产品只保留 TXT 全本站下载通道：
 * - 同构 TXT 站点（速读谷模板）
 * - 直接 TXT 链接
 * 规则书源 / Rain API / Web 搜索 / 无头浏览器已从下载产品入口删除，
 * 不再提供自动下载或补缺入口。
 */
import React, { useCallback, useEffect, useState } from 'react';
import { App, Button, Divider, Input, List, Modal, Space, Spin, Switch, Tag, Tooltip, Typography } from 'antd';
import {
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import {
  listTxtSites,
  createTxtSite,
  updateTxtSite,
  deleteTxtSite,
  toggleTxtSite,
  checkTxtSite,
} from '../../api/downloader';

const { Text, Paragraph } = Typography;

interface TxtSite {
  id: string;
  name: string;
  base_url: string;
  enabled?: boolean;
  mode?: string;
  txt_url?: string;
  note?: string;
}

export const DownloadSettings: React.FC = () => {
  const { message, modal } = App.useApp();
  const [sites, setSites] = useState<TxtSite[]>([]);
  const [helpOpen, setHelpOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<TxtSite | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [name, setName] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [txtUrl, setTxtUrl] = useState('');
  const [saving, setSaving] = useState(false);
  const [checkingId, setCheckingId] = useState('');

  const normalize = (res: any): TxtSite[] => {
    const d = res?.data ?? res;
    return Array.isArray(d) ? d : [];
  };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res: any = await listTxtSites();
      setSites(normalize(res));
    } catch (e: any) {
      message.error(e?.message || 'TXT 站点加载失败');
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => { void load(); }, [load]);

  const openAdd = () => {
    setEditing(null);
    setName('');
    setBaseUrl('');
    setTxtUrl('');
    setModalOpen(true);
  };

  const openEdit = (site: TxtSite) => {
    setEditing(site);
    setName(site.name || '');
    setBaseUrl(site.base_url || '');
    setTxtUrl(site.txt_url || '');
    setModalOpen(true);
  };

  const save = async () => {
    if (!name.trim() || !baseUrl.trim()) {
      message.warning('站点名称和站点地址都必须填写');
      return;
    }
    setSaving(true);
    try {
      const payload = {
        name: name.trim(),
        base_url: baseUrl.trim(),
        // 编辑保留原启用状态，新增才默认启用；不能编辑一次就把停用的站点偷偷打开
        enabled: editing ? editing.enabled !== false : true,
        mode: txtUrl.trim() ? 'direct_txt' : 'shudugu',
        txt_url: txtUrl.trim(),
      };
      if (editing) await updateTxtSite(editing.id, payload);
      else await createTxtSite(payload);
      message.success(editing ? '站点已更新' : 'TXT 站点已添加');
      setModalOpen(false);
      await load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const check = async (site: TxtSite) => {
    setCheckingId(site.id);
    try {
      const res: any = await checkTxtSite(site.base_url);
      const d = res?.data ?? res;
      if (d?.ok) message.success(`${site.name} 可访问（${d.status_code}，${d.latency_ms}ms）`);
      else message.warning(`${site.name} 异常（${d?.status_code || 0}）`);
    } catch (e: any) {
      message.error(e?.message || '检测失败');
    } finally {
      setCheckingId('');
    }
  };

  const toggle = async (site: TxtSite, enabled: boolean) => {
    try {
      await toggleTxtSite(site.id, enabled);
      setSites(prev => prev.map(s => s.id === site.id ? { ...s, enabled } : s));
    } catch (e: any) {
      message.error(e?.message || '切换失败');
    }
  };

  const remove = (site: TxtSite) => {
    modal.confirm({
      title: `删除 TXT 站点「${site.name}」？`,
      content: '删除后不再参与下载与补缺，已下载的正文不受影响。',
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        await deleteTxtSite(site.id);
        message.success('已删除');
        await load();
      },
    });
  };

  return (
    <div>
      {/* P1-2：不再套内层卡——外层「数据源」分组卡就是这一组唯一的卡 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 8 }}>
        <Text style={{ color: 'var(--ds-text-primary)' }}>TXT 下载站点（{sites.length}）</Text>
        <Button type="primary" size="small" icon={<PlusOutlined />} onClick={openAdd}>
          新增 TXT 站点
        </Button>
      </div>
      <Spin spinning={loading}>
        {sites.length === 0 ? (
          <div style={{ padding: '24px 0', textAlign: 'center', color: 'var(--ds-text-tertiary)' }}>
            暂无 TXT 站点，点击右上角新增
          </div>
        ) : (
          <List
            dataSource={sites}
            renderItem={(site) => (
              <List.Item
                actions={[
                  <Tooltip key="check" title="检测站点首页">
                    <Button
                      type="text"
                      size="small"
                      icon={<ReloadOutlined spin={checkingId === site.id} />}
                      onClick={() => void check(site)}
                    />
                  </Tooltip>,
                  <Tooltip key="edit" title="替换地址/编辑">
                    <Button type="text" size="small" icon={<EditOutlined />} onClick={() => openEdit(site)} />
                  </Tooltip>,
                  <Switch
                    key="toggle"
                    size="small"
                    checked={site.enabled !== false}
                    onChange={(v) => void toggle(site, v)}
                  />,
                  <Button key="del" type="text" danger size="small" icon={<DeleteOutlined />} onClick={() => remove(site)} />,
                ]}
              >
                <List.Item.Meta
                  title={
                    <Space size={6}>
                      <Text strong>{site.name}</Text>
                      <Tag color={site.mode === 'direct_txt' ? 'purple' : 'blue'}>
                        {site.mode === 'direct_txt' ? '直接 TXT' : '同构站点'}
                      </Tag>
                    </Space>
                  }
                  description={
                    <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                      {site.base_url}
                      {site.txt_url ? ` · ${site.txt_url}` : ''}
                    </span>
                  }
                />
              </List.Item>
            )}
          />
        )}
        <Divider style={{ margin: '12px 0' }} />
        <button
          type="button"
          aria-expanded={helpOpen}
          onClick={() => setHelpOpen((v) => !v)}
          style={{
            border: 'none', background: 'transparent', padding: 0,
            color: 'var(--ds-accent)', fontSize: 12, cursor: 'pointer',
          }}
        >
          {helpOpen ? '收起下载说明' : '了解更多：下载说明'}
        </button>
        {helpOpen && (
        <Paragraph style={{ marginTop: 8, marginBottom: 0, color: 'var(--ds-text-tertiary)', fontSize: 11.5, lineHeight: 1.7 }}>
          下载只走 TXT 全本站：同构站点或直接 <Text code>.txt</Text> 链接。
          <br />
          站点没有收录或更新慢时，下载会在缺失章节处停止，并在下载管理提示“请补充 TXT 站点”。
          <br />
          新增一个包含缺失章节的站点后，再点「补全缺失章节」即可继续。
          <br />
          同构站点填站点首页；任意站点如果能拿到 .txt 直链，填到「直接 TXT 链接」。
          <br />
          站点换域名时直接编辑地址，不用删除重建。
        </Paragraph>
        )}
      </Spin>

      <Modal
        title={editing ? '编辑 TXT 站点' : '新增 TXT 站点'}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={() => void save()}
        confirmLoading={saving}
        okText="保存"
      >
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input placeholder="站点名称，例如：速读谷" value={name} onChange={(e) => setName(e.target.value)} />
          <Input placeholder="站点地址，例如：https://www.suduguu.com" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
          <Input placeholder="直接 TXT 下载链接（可选）" value={txtUrl} onChange={(e) => setTxtUrl(e.target.value)} />
          <Text type="secondary" style={{ fontSize: 11 }}>
            {txtUrl.trim()
              ? '将按直接 TXT 模式下载，并按章节标题切章、对齐。'
              : '将按速读谷同构站点解析（作者页/详情页/分段 TXT）。'}
          </Text>
        </Space>
      </Modal>
    </div>
  );
};
