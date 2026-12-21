/**
 * BrowserExtensionsSection.tsx — 设置页「浏览器扩展」管理区
 *
 * 放在「浏览数据」旁边（通用分区）。三条安装路共用一条流程：
 *   精选清单 previewStore / 粘贴商店链接 previewLink / 本地文件 previewLocal
 *   → 权限确认弹窗 → confirmInstall（取消走 cancelPreview）。
 *
 * 网页版没有桌面桥：入口照常显示，明说「扩展只在桌面版可用」，不静默消失。
 * 装失败/跑不了明示 error，不假成功；列表变化靠 onChanged 刷新。
 */
import { useCallback, useEffect, useRef, useState, type ClipboardEvent } from 'react';
import { Alert, App, Button, Input, Modal, Space, Switch, Tag, Tooltip, Typography } from 'antd';
import {
  DeleteOutlined,
  FolderOpenOutlined,
  LinkOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
} from '@ant-design/icons';
import {
  bridgeErrorText,
  compatibilityLabel,
  extensionSourceLabel,
  isStoreExtensionLink,
  isUserCancelled,
  permissionDisplayText,
  readExtensionsBridge,
  type ExtensionRecord,
} from '@/components/browser/extensions/extensionBridge';
import { CURATED_EXTENSIONS, type CuratedExtension } from '@/components/browser/extensions/curatedExtensions';
import {
  ExtensionIcon,
  ExtensionInstallConfirm,
} from '@/components/browser/extensions/ExtensionInstallConfirm';

const { Text } = Typography;

type PreviewRun = () => Promise<
  { ok: true; token: string; preview: ExtensionRecord } | { ok: false; error: string }
>;

interface PendingInstall {
  token: string;
  preview: ExtensionRecord;
  /** 原安装路，确认失败后靠它重新下载预览再重试（旧 token 已作废） */
  key: string;
  run: PreviewRun;
}

export function BrowserExtensionsSection() {
  const { message, modal } = App.useApp();
  // 桥在挂载时读一次即可：桌面壳注入发生在页面加载前，不会中途出现/消失
  const [bridge] = useState(() => readExtensionsBridge());
  const [extensions, setExtensions] = useState<ExtensionRecord[]>([]);
  const [loading, setLoading] = useState(() => bridge !== null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [previewingKey, setPreviewingKey] = useState<string | null>(null);
  const [pending, setPending] = useState<PendingInstall | null>(null);
  const [installing, setInstalling] = useState(false);
  const [installError, setInstallError] = useState<string | null>(null);
  const [linkUrl, setLinkUrl] = useState('');
  const [permissionsOf, setPermissionsOf] = useState<ExtensionRecord | null>(null);
  const [optionsBusyId, setOptionsBusyId] = useState<string | null>(null);
  /** 预览（下载）失败的常驻提示 + 重试入口，不靠一闪而过的 toast */
  const [previewFailure, setPreviewFailure] = useState<{ text: string; retry: () => void } | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    if (!bridge) return;
    setLoading(true);
    try {
      const result = await bridge.list();
      if (!mountedRef.current) return;
      if (result.ok) {
        setExtensions(result.extensions ?? []);
        setLoadError(null);
      } else {
        setLoadError(bridgeErrorText(result, '读不到已装扩展列表'));
      }
    } catch (e) {
      if (mountedRef.current) setLoadError(bridgeErrorText(e, '读不到已装扩展列表'));
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, [bridge]);

  useEffect(() => {
    if (!bridge) return;
    void load();
    let off: (() => void) | void;
    try {
      off = bridge.onChanged(() => {
        void load();
      });
    } catch (e) {
      off = undefined;
      setLoadError(`扩展变化通知没接上，装完可能要手动刷新这一页：${bridgeErrorText(e)}`);
    }
    return () => {
      if (typeof off === 'function') off();
    };
  }, [bridge, load]);

  /** 三条安装路的共同入口：拿到 preview 就弹权限确认，拿不到就明示原因 */
  const startPreview = useCallback(
    async (key: string, run: PreviewRun) => {
      if (!bridge || previewingKey) return;
      setPreviewingKey(key);
      setPreviewFailure(null);
      try {
        const result = await run();
        if (!mountedRef.current) return;
        if (result.ok) {
          setInstallError(null);
          setPending({ token: result.token, preview: result.preview, key, run });
        } else {
          const text = bridgeErrorText(result, '拿不到这个扩展的信息，装不了');
          if (isUserCancelled(text)) message.info('已取消');
          else setPreviewFailure({ text, retry: () => void startPreviewRef.current(key, run) });
        }
      } catch (e) {
        if (mountedRef.current) {
          setPreviewFailure({
            text: bridgeErrorText(e, '拿不到这个扩展的信息，装不了'),
            retry: () => void startPreviewRef.current(key, run),
          });
        }
      } finally {
        if (mountedRef.current) setPreviewingKey(null);
      }
    },
    [bridge, message, previewingKey],
  );
  const startPreviewRef = useRef(startPreview);
  startPreviewRef.current = startPreview;

  const confirmInstall = useCallback(async () => {
    if (!bridge || !pending || installing) return;
    setInstalling(true);
    setInstallError(null);
    try {
      const result = await bridge.confirmInstall(pending.token);
      if (!mountedRef.current) return;
      if (result.ok) {
        message.success(`已安装「${pending.preview.name}」`);
        if (pending.key === 'link') setLinkUrl('');
        setPending(null);
        void load();
      } else {
        // 失败留在弹窗里明示，不关窗、不假成功；用户可重试或取消
        setInstallError(bridgeErrorText(result, '安装失败'));
      }
    } catch (e) {
      if (mountedRef.current) setInstallError(bridgeErrorText(e, '安装失败'));
    } finally {
      if (mountedRef.current) setInstalling(false);
    }
  }, [bridge, installing, load, message, pending]);

  const cancelInstall = useCallback(async () => {
    if (!bridge || !pending || installing) return;
    const { token } = pending;
    setPending(null);
    setInstallError(null);
    try {
      const result = await bridge.cancelPreview(token);
      if (!result.ok) message.warning(`取消时出了点问题：${bridgeErrorText(result)}`);
    } catch (e) {
      message.warning(`取消时出了点问题：${bridgeErrorText(e)}`);
    }
  }, [bridge, installing, message, pending]);

  /** 确认安装失败后重试：旧 token 已作废，先取消它再重新下载预览、重新弹权限确认 */
  const retryInstall = useCallback(async () => {
    if (!bridge || !pending || installing) return;
    const { token, key, run } = pending;
    setPending(null);
    setInstallError(null);
    try {
      await bridge.cancelPreview(token);
    } catch {
      // 旧预览清不掉不挡重试，桌面壳会过期清理
    }
    void startPreview(key, run);
  }, [bridge, installing, pending, startPreview]);

  const toggleEnabled = useCallback(
    async (record: ExtensionRecord, enabled: boolean) => {
      if (!bridge) return;
      setBusyId(record.id);
      try {
        const result = await bridge.setEnabled(record.id, enabled);
        if (!mountedRef.current) return;
        if (result.ok) {
          setExtensions((prev) => prev.map((e) => (e.id === record.id ? { ...e, enabled } : e)));
          message.success(enabled ? `已启用「${record.name}」` : `已停用「${record.name}」`);
        } else {
          message.error(`${enabled ? '启用' : '停用'}失败：${bridgeErrorText(result)}`);
          void load();
        }
      } catch (e) {
        if (mountedRef.current) {
          message.error(`${enabled ? '启用' : '停用'}失败：${bridgeErrorText(e)}`);
          void load();
        }
      } finally {
        if (mountedRef.current) setBusyId(null);
      }
    },
    [bridge, load, message],
  );

  const removeExtension = useCallback(
    (record: ExtensionRecord) => {
      if (!bridge) return;
      modal.confirm({
        title: `删除「${record.name}」？`,
        content: '删掉后它在内置浏览器里立刻失效，它自己存的数据也会一起清掉。想再用要重新安装。',
        okText: '删除',
        cancelText: '取消',
        okButtonProps: { danger: true },
        onOk: async () => {
          const result = await bridge.remove(record.id).catch((e: unknown) => ({
            ok: false as const,
            error: bridgeErrorText(e),
          }));
          if (result.ok) {
            message.success(`已删除「${record.name}」`);
            void load();
          } else {
            message.error(`删除失败：${bridgeErrorText(result)}`);
            void load();
          }
        },
      });
    },
    [bridge, load, message, modal],
  );

  const openOptions = useCallback(
    async (record: ExtensionRecord) => {
      if (!bridge || optionsBusyId) return;
      setOptionsBusyId(record.id);
      try {
        const result = await bridge.openOptions(record.id);
        if (!mountedRef.current) return;
        if (result.ok) message.success(`已打开「${record.name}」的设置页`);
        else message.error(`打不开它的设置页：${bridgeErrorText(result)}`);
      } catch (e) {
        if (mountedRef.current) message.error(`打不开它的设置页：${bridgeErrorText(e)}`);
      } finally {
        if (mountedRef.current) setOptionsBusyId(null);
      }
    },
    [bridge, message, optionsBusyId],
  );

  const installCurated = useCallback(
    (item: CuratedExtension) => {
      if (!bridge || !item.id) return;
      void startPreview(`curated:${item.store}:${item.id}`, () =>
        bridge.previewStore({ store: item.store, id: item.id }),
      );
    },
    [bridge, startPreview],
  );

  const installFromLink = useCallback(() => {
    if (!bridge) return;
    const url = linkUrl.trim();
    if (!url) {
      message.warning('先粘贴 Chrome 或 Edge 商店的扩展详情页链接');
      return;
    }
    void startPreview('link', () => bridge.previewLink(url));
  }, [bridge, linkUrl, message, startPreview]);

  /** 粘贴商店链接一步到位：认出是商店详情页链接就自动下载并弹权限确认，不用再点按钮 */
  const onPasteLink = useCallback(
    (e: ClipboardEvent<HTMLInputElement>) => {
      if (!bridge || previewingKey) return;
      const text = e.clipboardData.getData('text').trim();
      if (!isStoreExtensionLink(text)) return;
      e.preventDefault();
      setLinkUrl(text);
      void startPreview('link', () => bridge.previewLink(text));
    },
    [bridge, previewingKey, startPreview],
  );

  const installLocal = useCallback(() => {
    if (!bridge) return;
    void startPreview('local', () => bridge.previewLocal());
  }, [bridge, startPreview]);


  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }} data-testid="browser-extensions-section">
      <Text style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
        给内置浏览器装翻译、阅读模式、网页剪藏、视频倍速这类扩展。梨白只支持扩展的一部分能力：
        改网页内容的（翻译、阅读、剪藏、倍速）大多能用；右键菜单、系统通知、键盘快捷键在梨白里不生效，
        密码管理器这类靠系统级能力的扩展大概率跑不全；去广告的规则引擎后续再补，现在装去广告扩展效果有限。
        装之前会把权限说清楚，你确认了才装。
      </Text>

      {!bridge && (
        <Alert
          type="info"
          showIcon
          data-testid="extensions-desktop-only"
          title="扩展只在桌面版可用"
          description="你现在是在系统浏览器里打开梨白（网页版），这里装不了扩展。打开梨白桌面版，再到设置里这一区安装。"
        />
      )}

      {previewingKey && (
        <Alert
          type="info"
          showIcon
          data-testid="extension-previewing"
          title="正在下载扩展并检查它要的权限，稍等一下，马上弹确认框…"
        />
      )}
      {previewFailure && (
        <Alert
          type="error"
          showIcon
          closable
          onClose={() => setPreviewFailure(null)}
          data-testid="extension-preview-failure"
          title={`装不了：${previewFailure.text}`}
          action={
            <Button size="small" onClick={previewFailure.retry}>
              重试
            </Button>
          }
        />
      )}

      {/* 已装列表 */}
      <div>
        <Text strong style={{ fontSize: 13 }}>已安装</Text>
        {bridge && loadError && (
          <Alert
            type="error"
            showIcon
            style={{ marginTop: 8 }}
            title={`读不到已装扩展：${loadError}`}
            description={extensions.length > 0 ? '下面是上次读到的列表，可能已经过期。' : undefined}
            action={<Button size="small" onClick={() => void load()}>重试</Button>}
          />
        )}
        {bridge && !loadError && extensions.length === 0 && (
          <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 6 }}>
            {loading ? '正在读取…' : '还没有装任何扩展，从下面精选清单里挑一个，或粘贴商店链接安装。'}
          </Text>
        )}
        {extensions.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', marginTop: 4 }}>
            {extensions.map((record) => {
              const level = record.compatibility?.level ?? 'ok';
              return (
                <div
                  key={record.id}
                  data-testid={`installed-extension-${record.id}`}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                    flexWrap: 'wrap',
                    padding: '10px 0',
                    borderBottom: '1px solid var(--ds-separator)',
                  }}
                >
                  <ExtensionIcon record={record} />
                  <div style={{ flex: '1 1 220px', minWidth: 0 }}>
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                      <Text strong style={{ fontSize: 13 }}>{record.name}</Text>
                      {record.version && <Text type="secondary" style={{ fontSize: 12 }}>v{record.version}</Text>}
                      <Tag>{extensionSourceLabel(record.source)}</Tag>
                      {level !== 'ok' && (
                        <Tag color={level === 'unsupported' ? 'error' : 'warning'}>
                          {compatibilityLabel(level)}
                        </Tag>
                      )}
                      {!record.enabled && <Tag>已停用</Tag>}
                      {record.loadError && <Tag color="error">加载失败，没跑起来</Tag>}
                    </div>
                    {record.description && (
                      <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 2 }}>
                        {record.description}
                      </Text>
                    )}
                    {record.loadError && (
                      <Text type="danger" style={{ fontSize: 12, display: 'block', marginTop: 2 }}>
                        加载失败：{bridgeErrorText(record.loadError)}。可以先停用再启用试试，还不行就删除重装。
                      </Text>
                    )}
                    {level !== 'ok' && (record.compatibility?.reasons?.length ?? 0) > 0 && (
                      <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 2 }}>
                        {record.compatibility.reasons.join('；')}
                      </Text>
                    )}
                  </div>
                  <Space size={4} wrap>
                    <Tooltip title="查看它拿到的权限">
                      <Button
                        size="small"
                        type="text"
                        icon={<SafetyCertificateOutlined />}
                        aria-label={`查看「${record.name}」的权限`}
                        onClick={() => setPermissionsOf(record)}
                      >
                        权限
                      </Button>
                    </Tooltip>
                    {record.hasOptions && (
                      <Button
                        size="small"
                        type="text"
                        icon={<SettingOutlined />}
                        loading={optionsBusyId === record.id}
                        disabled={optionsBusyId !== null && optionsBusyId !== record.id}
                        aria-label={`打开「${record.name}」的设置页`}
                        onClick={() => void openOptions(record)}
                      >
                        设置
                      </Button>
                    )}
                    <Switch
                      size="small"
                      checked={record.enabled}
                      loading={busyId === record.id}
                      disabled={busyId !== null && busyId !== record.id}
                      aria-label={`${record.enabled ? '停用' : '启用'}「${record.name}」`}
                      onChange={(checked) => void toggleEnabled(record, checked)}
                    />
                    <Tooltip title="删除这个扩展">
                      <Button
                        size="small"
                        type="text"
                        danger
                        icon={<DeleteOutlined />}
                        aria-label={`删除「${record.name}」`}
                        onClick={() => removeExtension(record)}
                      />
                    </Tooltip>
                  </Space>
                </div>
              );
            })}
          </div>
        )}
        <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 8 }}>
          提醒：扩展和你的登录状态在同一处，有网页权限的扩展能看到它被授权网站上登录后的页面。
          只装信得过的；不用的及时停用或删除。
        </Text>
      </div>

      {/* 精选商店 */}
      <div>
        <Text strong style={{ fontSize: 13 }}>精选扩展</Text>
        <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 2 }}>
          写作常用的几类。点安装会先弹权限确认，确认了才装。
        </Text>
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))',
            gap: 10,
            marginTop: 10,
          }}
        >
          {CURATED_EXTENSIONS.map((item) => {
            const installedRecord = item.id ? extensions.find((e) => e.id === item.id) : undefined;
            const installed = Boolean(installedRecord);
            const key = `curated:${item.store}:${item.id || item.name}`;
            return (
              <div
                key={`${item.store}:${item.name}`}
                data-testid={`curated-extension-${item.name}`}
                style={{
                  border: '1px solid var(--ds-border)',
                  borderRadius: 8,
                  padding: 12,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                  background: 'var(--ds-surface)',
                }}
              >
                <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                  <Text strong style={{ fontSize: 13 }}>{item.name}</Text>
                  <Tag>{item.category}</Tag>
                  <Tag>{item.store === 'chrome' ? 'Chrome 商店' : 'Edge 商店'}</Tag>
                  {item.idTodo && <Tag color="warning">编号待核</Tag>}
                </div>
                <Text style={{ fontSize: 12 }}>{item.description}</Text>
                <Text type="secondary" style={{ fontSize: 12 }}>{item.note}</Text>
                <div style={{ marginTop: 'auto', paddingTop: 4 }}>
                  {installed ? (
                    <Button size="small" disabled>
                      {installedRecord?.loadError
                        ? '已安装（加载失败）'
                        : installedRecord && !installedRecord.enabled
                          ? '已安装（已停用）'
                          : '已安装'}
                    </Button>
                  ) : item.idTodo || !item.id ? (
                    <Tooltip title="商店编号还没核实，先用下方粘贴链接的方式安装">
                      <Button size="small" disabled>编号待核，暂不能一键装</Button>
                    </Tooltip>
                  ) : (
                    <Button
                      size="small"
                      type="primary"
                      disabled={!bridge || (previewingKey !== null && previewingKey !== key)}
                      loading={previewingKey === key}
                      aria-label={`安装「${item.name}」`}
                      onClick={() => installCurated(item)}
                    >
                      安装
                    </Button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* 粘贴链接 + 本地文件 */}
      <div>
        <Text strong style={{ fontSize: 13 }}>其他安装方式</Text>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 8, alignItems: 'center' }}>
          <Input
            value={linkUrl}
            onChange={(e) => setLinkUrl(e.target.value)}
            onPaste={onPasteLink}
            onPressEnter={installFromLink}
            placeholder="粘贴 Chrome / Edge 商店链接，粘贴后自动识别安装"
            aria-label="商店扩展链接"
            data-testid="extension-link-input"
            disabled={!bridge || previewingKey !== null}
            style={{ flex: '1 1 320px', minWidth: 0 }}
          />
          <Button
            icon={<LinkOutlined />}
            disabled={!bridge || (previewingKey !== null && previewingKey !== 'link')}
            loading={previewingKey === 'link'}
            onClick={installFromLink}
          >
            从链接安装
          </Button>
          <Button
            icon={<FolderOpenOutlined />}
            disabled={!bridge || (previewingKey !== null && previewingKey !== 'local')}
            loading={previewingKey === 'local'}
            onClick={installLocal}
          >
            本地安装（.crx / .zip / 文件夹）
          </Button>
        </div>
        <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 6 }}>
          粘贴商店链接后会自动下载并弹权限确认，你确认了才装。本地文件来源不明，风险自担，只装信得过的人给的包。
        </Text>
      </div>

      <ExtensionInstallConfirm
        preview={pending?.preview ?? null}
        installing={installing}
        errorText={installError}
        onConfirm={() => void confirmInstall()}
        onCancel={() => void cancelInstall()}
        onRetry={() => void retryInstall()}
      />

      <Modal
        open={permissionsOf !== null}
        title={permissionsOf ? `「${permissionsOf.name}」的权限` : '扩展权限'}
        footer={<Button onClick={() => setPermissionsOf(null)}>知道了</Button>}
        onCancel={() => setPermissionsOf(null)}
        destroyOnHidden
      >
        {permissionsOf &&
          (permissionsOf.permissions.length === 0 ? (
            <Text type="secondary" style={{ fontSize: 12 }}>没有声明特殊权限。</Text>
          ) : (
            <ul style={{ margin: 0, paddingLeft: 18, display: 'flex', flexDirection: 'column', gap: 4 }}>
              {permissionsOf.permissions.map((perm, i) => (
                <li key={`${i}-${perm.raw}`} style={{ fontSize: 13 }}>
                  {permissionDisplayText(perm)}
                  <Text type="secondary" style={{ fontSize: 11, marginLeft: 6 }}>({perm.raw})</Text>
                </li>
              ))}
            </ul>
          ))}
      </Modal>
    </Space>
  );
}

export default BrowserExtensionsSection;
