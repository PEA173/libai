/**
 * ExtensionInstallConfirm.tsx — 安装前权限确认弹窗
 *
 * 扩展和登录状态住在同一处：有网页权限的扩展能读它被授权网站的页面，
 * 等于能看到登录后的内容。所以装之前必须把权限逐条说成人话，
 * 兼容性打折/跑不了明示原因，本地文件额外提醒来源不明。
 * 用户点确认才调 confirmInstall，取消走 cancelPreview（由调用方执行）。
 */
import { useEffect, useState } from 'react';
import { Alert, Button, Modal, Tag, Typography } from 'antd';
import {
  compatibilityLabel,
  extensionSourceLabel,
  permissionDisplayText,
  type ExtensionRecord,
} from './extensionBridge';

const { Text } = Typography;

export interface ExtensionInstallConfirmProps {
  preview: ExtensionRecord | null;
  installing?: boolean;
  /** 确认安装失败时留在弹窗里明示，不关窗假装没事 */
  errorText?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
  /** 安装失败后重新走一遍下载+预览再装（旧预览 token 已作废，不能拿它重试） */
  onRetry?: () => void;
}

export function ExtensionIcon({ record, size = 32 }: { record: ExtensionRecord; size?: number }) {
  const [iconBroken, setIconBroken] = useState(false);
  useEffect(() => {
    setIconBroken(false);
  }, [record.iconDataUrl]);
  if (record.iconDataUrl && !iconBroken) {
    return (
      <img
        src={record.iconDataUrl}
        alt=""
        width={size}
        height={size}
        onError={() => setIconBroken(true)}
        style={{ borderRadius: 6, flexShrink: 0, objectFit: 'contain' }}
      />
    );
  }
  return (
    <span
      aria-hidden
      style={{
        width: size,
        height: size,
        borderRadius: 6,
        flexShrink: 0,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'var(--ds-canvas-secondary)',
        border: '1px solid var(--ds-border)',
        color: 'var(--ds-text-secondary)',
        fontSize: Math.max(12, Math.round(size * 0.45)),
        fontWeight: 600,
      }}
    >
      {(record.name || '?').trim().charAt(0) || '?'}
    </span>
  );
}

export function ExtensionInstallConfirm({
  preview,
  installing = false,
  errorText,
  onConfirm,
  onCancel,
  onRetry,
}: ExtensionInstallConfirmProps) {
  const level = preview?.compatibility?.level ?? 'ok';
  const reasons = preview?.compatibility?.reasons ?? [];
  const permissions = preview?.permissions ?? [];

  return (
    <Modal
      open={preview !== null}
      title={preview ? `安装「${preview.name}」？` : '安装扩展'}
      okText={level === 'unsupported' ? '在梨白里装不了' : errorText ? '再试一次' : '确认安装'}
      cancelText={level === 'unsupported' ? '知道了' : '取消'}
      confirmLoading={installing}
      okButtonProps={{ danger: level === 'unsupported', disabled: level === 'unsupported' || installing }}
      cancelButtonProps={{ disabled: installing }}
      closable={!installing}
      onOk={errorText && onRetry ? onRetry : onConfirm}
      onCancel={onCancel}
      maskClosable={!installing}
      destroyOnHidden
      data-testid="extension-install-confirm"
    >
      {preview && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
            <ExtensionIcon record={preview} size={40} />
            <div style={{ minWidth: 0 }}>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                <Text strong>{preview.name}</Text>
                {preview.version && <Text type="secondary" style={{ fontSize: 12 }}>v{preview.version}</Text>}
                <Tag>{extensionSourceLabel(preview.source)}</Tag>
              </div>
              {preview.description && (
                <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 2 }}>
                  {preview.description}
                </Text>
              )}
            </div>
          </div>

          {preview.source === 'local' && (
            <Alert
              type="warning"
              showIcon
              title="这是本地文件安装"
              description="来源不明，风险自担。只装你信得过的人给的包；装上后它能读下面这些权限范围内的网页内容。"
            />
          )}

          {level !== 'ok' && (
            <Alert
              type={level === 'unsupported' ? 'error' : 'warning'}
              showIcon
              title={compatibilityLabel(level)}
              description={
                reasons.length > 0 ? (
                  <ul style={{ margin: 0, paddingLeft: 18 }}>
                    {reasons.map((reason, i) => (
                      <li key={`${i}-${reason}`}>{reason}</li>
                    ))}
                  </ul>
                ) : (
                  '梨白只支持扩展的一部分能力，这个扩展有些功能可能用不了。'
                )
              }
            />
          )}

          <div>
            <Text strong style={{ fontSize: 13 }}>它会拿到这些权限</Text>
            {permissions.length === 0 ? (
              <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 4 }}>
                没有声明特殊权限。
              </Text>
            ) : (
              <ul
                data-testid="extension-permissions"
                style={{ margin: '6px 0 0', paddingLeft: 18, display: 'flex', flexDirection: 'column', gap: 4 }}
              >
                {permissions.map((perm, i) => (
                  <li key={`${i}-${perm.raw}`} style={{ fontSize: 13 }}>
                    {permissionDisplayText(perm)}
                    <Text type="secondary" style={{ fontSize: 11, marginLeft: 6 }}>({perm.raw})</Text>
                  </li>
                ))}
              </ul>
            )}
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 8 }}>
              扩展和你的登录状态在同一处：有网页权限的扩展能看到它被授权网站上登录后的页面。不放心就取消，不要装。
            </Text>
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 4 }}>
              先说清：右键菜单、系统通知、键盘快捷键在梨白里不生效；密码管理器这类靠系统级能力的扩展大概率跑不全；
              去广告的规则引擎后续再补，现在装去广告扩展效果有限。
            </Text>
          </div>

          {errorText && (
            <Alert
              type="error"
              showIcon
              title={`安装失败：${errorText}`}
              description="没有装上。可以重新下载再试一次，或取消。"
              action={
                onRetry ? (
                  <Button size="small" onClick={onRetry} disabled={installing}>
                    重新下载并重试
                  </Button>
                ) : undefined
              }
            />
          )}
        </div>
      )}
    </Modal>
  );
}

export default ExtensionInstallConfirm;
