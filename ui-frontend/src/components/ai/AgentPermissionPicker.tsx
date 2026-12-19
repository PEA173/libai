import React, { useState, useEffect, useRef, useCallback } from 'react';
import { App } from 'antd';
import client from '../../api/client';
import { DS_Z } from '../../design-system/tokens/layers';
import { placeHorizontally, placeVertically } from '../../design-system/overlays/placement';
import {
  EXTENSION_PERMISSION_HINT,
  PERMISSION_HINT,
  PERMISSION_SWITCH_FAILED,
  PERMISSION_TIER_DESCRIPTIONS,
  PERMISSION_TIER_LABELS,
  PERMISSION_PICKER_ORDER,
  PERMISSION_TITLE,
  permissionSwitched,
  normalizePermissionTier,
  type PermissionTier,
} from '../../design-system/copy/plainCopy';

/**
 * 放手程度选择器（新方案一）—— 能力默认全开（由系统强制保护层 + 工单确认兜底），
 * 顶栏只控制“干活前问不问”：
 *   full            直接干   能力全开自动执行，仅危险/系统级操作由安全保护层拦截确认（默认）
 *   workspace_write 先问我   写文件、跑命令或联网前先向你确认
 *
 * 「只看不改（read_only）」收进「设置 → 智能体安全与权限」作为刻意开启的只读锁；
 * 旧用户已选 auto/read_only 时原样回显当前状态，点选顶栏可随时切回两档。
 */
export type AgentPermissionMode = PermissionTier;

interface AgentPermissionPickerProps {
  isDark?: boolean;
  onModeChange?: (mode: PermissionTier) => void;
}

const API_PATH = '/agent/write-permission';
const SAVE_PATH = '/settings/ai-write-permission';

const PERMISSION_OPTIONS = PERMISSION_PICKER_ORDER.map((key) => ({
  key,
  label: PERMISSION_TIER_LABELS[key],
  desc: PERMISSION_TIER_DESCRIPTIONS[key],
}));

export const AgentPermissionPicker: React.FC<AgentPermissionPickerProps> = ({
  isDark: _isDark = false,
  onModeChange,
}) => {
  const { message: antdMessage } = App.useApp();
  // null = 还没读到真值（读取中/读取失败），绝不先假装「直接干」
  const [mode, setMode] = useState<PermissionTier | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  /**
   * 菜单相对触发容器的定位（T-210 缺陷④）。
   *
   * 旧实现写死 left:0 + width:178：触发按钮在窗口右缘时整块菜单（含底部说明文字）
   * 溢出视口被裁掉。这里在打开时按「锚点矩形 + 浮层尺寸 + 视口尺寸」算出落点，
   * 贴右就翻到左侧展开，四边都夹在视口内；视口很窄时按可用宽度收窄，不横向溢出。
   */
  const [menuBox, setMenuBox] = useState<{
    left: number;
    top: number;
    width: number;
    maxHeight: number;
    side: 'above' | 'below';
  } | null>(null);

  const measureMenu = useCallback(() => {
    const host = containerRef.current;
    if (!host || typeof window === 'undefined') return;
    const anchor = host.getBoundingClientRect();
    const viewport = { width: window.innerWidth, height: window.innerHeight };
    // 首帧还没有实测高度：给一个偏大的估计，宁可向上翻转早一点，也不让内容顶出视口
    const panelHeight = menuRef.current?.getBoundingClientRect().height || 260;
    const horizontal = placeHorizontally(anchor, 248, viewport, { preferredSide: 'right', margin: 8 });
    const vertical = placeVertically(anchor, panelHeight, viewport, { gap: 6, margin: 8 });
    setMenuBox({
      left: horizontal.left - anchor.left,
      top: vertical.top - anchor.top,
      width: horizontal.width,
      maxHeight: Math.max(120, viewport.height - 16),
      side: vertical.side,
    });
  }, []);

  // 初始化加载当前权限档（后端已把旧值迁移成四档，这里拿到的一定是四档）
  useEffect(() => {
    let mounted = true;
    const fetchPolicy = async () => {
      try {
        const resp: any = await client.get(API_PATH);
        const data = resp?.data?.data ?? resp?.data ?? resp ?? {};
        if (!mounted) return;
        const raw = String(data.mode || data.access_mode || data.accessMode || '');
        if (!raw) { setLoadFailed(true); return; }
        setLoadFailed(false);
        setMode(normalizePermissionTier(raw));
      } catch (err) {
        console.warn('[AgentPermissionPicker] 读取权限档失败:', err);
        if (mounted) setLoadFailed(true);
      }
    };
    fetchPolicy();
    const onPermissionChanged = (e: Event) => {
      const next = (e as CustomEvent<{ mode?: PermissionTier }>).detail?.mode;
      if (next && mounted) {
        setMode(normalizePermissionTier(next));
      } else if (mounted) {
        void fetchPolicy();
      }
    };
    window.addEventListener('agent-permission-changed', onPermissionChanged);
    return () => {
      mounted = false;
      window.removeEventListener('agent-permission-changed', onPermissionChanged);
    };
  }, []);

  // 点击外部自动关闭
  useEffect(() => {
    if (!open) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, [open]);

  useEffect(() => {
    if (!open) {
      setMenuBox(null);
      return;
    }
    measureMenu();
    const onChange = () => measureMenu();
    window.addEventListener('resize', onChange);
    // capture：面板/抽屉自己的滚动容器也要触发重算（浮层是 position:absolute，会跟着滚）
    window.addEventListener('scroll', onChange, true);
    return () => {
      window.removeEventListener('resize', onChange);
      window.removeEventListener('scroll', onChange, true);
    };
  }, [open, measureMenu]);

  // 首帧渲染出真实高度后再校一次（估计值与实测差一个档位时不让它顶出视口）
  useEffect(() => {
    if (!open || !menuRef.current) return;
    measureMenu();
  }, [open, measureMenu]);

  const submitMode = async (targetMode: PermissionTier) => {
    setLoading(true);
    try {
      await client.post(SAVE_PATH, { mode: targetMode });
      setMode(targetMode);
      onModeChange?.(targetMode);
      window.dispatchEvent(new CustomEvent('agent-permission-changed', { detail: { mode: targetMode } }));
      antdMessage.success(permissionSwitched(PERMISSION_TIER_LABELS[targetMode]));
      setOpen(false);
    } catch (err: any) {
      console.error('[AgentPermissionPicker] 切换权限失败:', err);
      antdMessage.error(PERMISSION_SWITCH_FAILED);
    } finally {
      setLoading(false);
    }
  };

  const handleSelectMode = (targetMode: PermissionTier) => {
    if (targetMode === mode) {
      setOpen(false);
      return;
    }
    void submitMode(targetMode);
  };

  const currentOption = mode
    ? {
        key: mode,
        label: PERMISSION_TIER_LABELS[mode],
        desc: PERMISSION_TIER_DESCRIPTIONS[mode],
      }
    : {
        key: 'full' as PermissionTier,
        label: loadFailed ? '读取失败' : '读取中…',
        desc: loadFailed ? '没读到当前放手程度，点选下方任意一档即可重新设定' : '正在读取当前放手程度',
      };
  // 当前是 auto/read_only 时菜单里也要有它自己的选中项，不能两档都无选中
  const menuOptions = mode && !PERMISSION_OPTIONS.some((o) => o.key === mode)
    ? [{ key: mode, label: PERMISSION_TIER_LABELS[mode] + '（当前）', desc: PERMISSION_TIER_DESCRIPTIONS[mode] }, ...PERMISSION_OPTIONS]
    : PERMISSION_OPTIONS;

  // 各档位主色：full 金黄警示 / auto 青绿 / workspace_write 默认 / read_only 灰
  const modeAccentColor = (optKey: PermissionTier): string | undefined => {
    if (optKey === 'full') return 'var(--ds-warning)';
    if (optKey === 'auto') return 'var(--ds-success)';
    return undefined;
  };

  const renderShieldIcon = (optKey: PermissionTier) => {
    const color = modeAccentColor(optKey);
    const common = {
      width: 13,
      height: 13,
      viewBox: '0 0 24 24',
      fill: 'none',
      stroke: 'currentColor',
      strokeWidth: 2,
      strokeLinecap: 'round' as const,
      strokeLinejoin: 'round' as const,
      style: color ? { color } : undefined,
    };
    if (optKey === 'full') {
      return (
        <svg {...common}>
          <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
          <line x1="12" y1="8" x2="12" y2="12" />
          <line x1="12" y1="16" x2="12.01" y2="16" />
        </svg>
      );
    }
    if (optKey === 'auto') {
      // 双勾盾牌：工作区内写操作自动放行
      return (
        <svg {...common}>
          <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
          <path d="M8.5 11.5l2.2 2.2 4.8-4.8" />
        </svg>
      );
    }
    if (optKey === 'workspace_write') {
      return (
        <svg {...common}>
          <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
          <path d="M9 12l2 2 4-4" />
        </svg>
      );
    }
    return (
      <svg {...common}>
        <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
        <circle cx="12" cy="12" r="3" />
      </svg>
    );
  };

  return (
    <div ref={containerRef} style={{ position: 'relative', display: 'inline-flex' }}>
      {/* 触发按钮：对齐 DeepSeek Harness [ 🛡️ 档位名 ˅ ] */}
      <button
        type="button"
        data-testid="permission-trigger"
        title={`${PERMISSION_TITLE}：${currentOption.label}（${PERMISSION_HINT}）`}
        aria-label={`${PERMISSION_TITLE}：${currentOption.label}`}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        disabled={loading}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 4,
          height: 28,
          padding: '0 var(--ds-space-2)',
          borderRadius: 'var(--ds-radius-pill)',
          background: open
            ? 'var(--ds-surface-elevated)'
            : 'var(--ds-surface-subtle)',
          border: '1px solid var(--ds-border)',
          color: (mode ? modeAccentColor(mode) : undefined) || 'var(--ds-text-secondary)',
          fontSize: 12,
          cursor: 'pointer',
          transition: 'all 0.15s ease',
          outline: 'none',
        }}
      >
        <span style={{ display: 'inline-flex', alignItems: 'center' }}>
          {renderShieldIcon(mode ?? 'workspace_write')}
        </span>
        <span data-testid="permission-current-label">{currentOption.label}</span>
        <svg
          width="9"
          height="9"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          style={{
            transform: open ? 'rotate(180deg)' : 'rotate(0deg)',
            transition: 'transform 0.15s ease',
            opacity: 0.7,
          }}
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>

      {/* 向上展开的权限菜单 */}
      {open && (
        <div
          role="menu"
          ref={menuRef}
          data-testid="permission-menu"
          data-placement-side={menuBox?.side ?? 'above'}
          style={{
            position: 'absolute',
            // 落点由 placeHorizontally/placeVertically 算好后写进来（贴右翻转、四边夹紧）；
            // 首帧还没测量时退回向上展开，避免闪一下再跳。
            left: menuBox?.left ?? 0,
            top: menuBox?.top ?? undefined,
            bottom: menuBox ? undefined : 'calc(100% + 6px)',
            width: menuBox?.width ?? 248,
            maxWidth: menuBox ? menuBox.width : undefined,
            maxHeight: menuBox?.maxHeight ?? undefined,
            overflowY: 'auto',
            background: 'var(--ds-surface-overlay)',
            border: '1px solid var(--ds-border)',
            borderRadius: 8,
            boxShadow: 'var(--ds-shadow-dropdown)',
            padding: 4,
            // 面板内下拉取 inPanel（1040）：高于宿主面板与 antd 弹层基准，抽屉里不被遮住
            zIndex: DS_Z.inPanel,
            display: 'flex',
            flexDirection: 'column',
            gap: 2,
          }}
        >
          {menuOptions.map((opt) => {
            const isSelected = opt.key === mode;
            return (
              <div
                key={opt.key}
                role="menuitemradio"
                aria-checked={isSelected}
                data-testid={`permission-tier-${opt.key}`}
                title={opt.desc}
                onClick={() => handleSelectMode(opt.key)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  padding: '7px 8px',
                  borderRadius: 6,
                  cursor: 'pointer',
                  fontSize: 12.5,
                  fontWeight: isSelected ? 600 : 450,
                  color: isSelected
                    ? 'var(--ds-text-primary)'
                    : 'var(--ds-text-secondary)',
                  background: isSelected
                    ? 'var(--ds-surface-selected)'
                    : 'transparent',
                  transition: 'background 0.12s ease',
                }}
                onMouseEnter={(e) => {
                  if (!isSelected) {
                    e.currentTarget.style.background = 'var(--ds-surface-subtle)';
                  }
                }}
                onMouseLeave={(e) => {
                  if (!isSelected) {
                    e.currentTarget.style.background = 'transparent';
                  }
                }}
              >
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: 7 }}>
                  <span style={{ display: 'inline-flex', alignItems: 'center', marginTop: 2 }}>
                    {renderShieldIcon(opt.key)}
                  </span>
                  <div>
                    <div>{opt.label}</div>
                    <div
                      style={{
                        fontSize: 11,
                        lineHeight: 1.55,
                        fontWeight: 400,
                        // 说明文字用令牌（暗色由令牌层自己翻转，不在这里写死颜色）
                        color: 'var(--ds-text-tertiary)',
                        overflowWrap: 'anywhere',
                      }}
                    >
                      {opt.desc}
                    </div>
                  </div>
                </div>
                {isSelected && (
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" style={{ color: 'var(--ds-primary)' }}>
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                )}
              </div>
            );
          })}
          {/* 电脑/浏览器操作说明：开关在「设置 → 智能体安全」，任何档位下执行均需逐次确认 */}
          <div
            style={{
              marginTop: 2,
              padding: '5px 8px',
              borderTop: '1px solid var(--ds-border)',
              fontSize: 10.5,
              lineHeight: 1.6,
              color: 'var(--ds-text-tertiary)',
              // 窄容器（右面板 420px）里也要整段可读：长句按词/按字换行，不横向溢出
              overflowWrap: 'anywhere',
              wordBreak: 'break-word',
            }}
          >
            {EXTENSION_PERMISSION_HINT}
          </div>
        </div>
      )}
    </div>
  );
};

export default AgentPermissionPicker;
