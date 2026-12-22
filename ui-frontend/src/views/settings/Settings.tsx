import { useState, useEffect, useCallback } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { usePageCapability } from '../../hooks/usePageCapability';
import { useScreenRegistration } from '../../stores/useScreenRegistryStore';
import {
  Typography,
  Card,
  Switch,
  Tag,
  Divider,
  Segmented,
  InputNumber,
  message,
  Row,
  Col,
} from 'antd';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { WebSearchSettings } from '@/components/ai/WebSearchSettings';
import client from '../../api/client';
import { DownloadSettings } from './DownloadSettings';
import { BeautyFontSection } from './BeautyFontSection';
import { ShortcutsSection } from './ShortcutsSection';
/* 健康诊断与 Obsidian 知识库归位为本页标签（2026-09-29）。
   它们曾被拆成 /settings/health、/settings/obsidian 两条独立路由，
   于是同一个功能有两个落点、侧栏还各占一行，用户分不清自己在哪。
   VS Code 的语义是「设置是一个视图，里面分区」，不是「每个设置项一条路由」。 */
import HealthDiagnostic from './HealthDiagnostic';
import AboutAndUpdateSection from './AboutAndUpdateSection';
import { MCPSettingsSection } from './MCPSettingsSection';
import { AgentSecuritySettings } from './AgentSecuritySettings';
import ArisSettingsSection from './ArisSettingsSection';
import { MobileSyncSection } from './MobileSyncSection';
import { BrowserDataSection } from './BrowserDataSection';
import { BrowserExtensionsSection } from './BrowserExtensionsSection';
import { SettingsTransferSection } from './SettingsTransferSection';
import { WorkspaceRootSection } from '../../components/settings/WorkspaceRootSection';
import { DownloadExportSettingsSection } from './DownloadExportSettingsSection';
import { WORKSPACE_SECTION_TITLE } from '../../design-system/copy/plainCopy';
import {
  LEGACY_ARIS_TAB_MAP,
  SETTINGS_SECTIONS,
  normalizeSettingsTab,
  settingsSectionLabel,
} from './settingsNav';
import { SETTINGS_NAV_GROUPS } from './settingsNavGroups';
import { navigationItems } from '../../navigation/navigationRegistry';
import { navIconName } from '../../design-system/navigation/navIcons';
import { Icon } from '../../design-system/icons';

const { Title, Text } = Typography;

/* ========== 主题感知样式函数 ========== */
function getStyles() {
  return {
    container: {
      padding: 24,
      /* 独立滚动窗格（2026-12-20 用户截图）：整页定高，左栏与主区各自滚动，
         主区上下滑时左栏纹丝不动。此前左栏 sticky 吸顶，吸住前会先随主区
         滑一段（页头高度），看起来就是「左侧栏跟着滑动」。 */
      height: '100%',
      minHeight: 0,
      display: 'flex',
      flexDirection: 'column' as const,
      overflow: 'hidden',
      background: 'var(--ds-canvas-secondary)',
      /* 全宽（2026-12-19 用户红圈留白）：不设内容列上限，左右只留 padding */
      width: '100%',
      boxSizing: 'border-box' as const,
    },
    header: {
      marginBottom: 16,
      flexShrink: 0,
    },
    titleRow: {
      display: 'flex',
      alignItems: 'center',
      gap: 8,
    },
    card: {
      background: 'var(--ds-surface)',
      border: '1px solid var(--ds-border)',
      borderRadius: 8,
    },
    settingRow: {
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'space-between',
      flexWrap: 'wrap' as const,
      gap: '6px 16px',
      padding: '12px 0',
      borderBottom: '1px solid var(--ds-separator)',
    },
    settingLabel: {
      flex: '1 1 220px',
      minWidth: 0,
    },
    divider: {
      margin: '4px 0',
      borderColor: 'var(--ds-border)',
    },
    sectionTitle: {
      color: 'var(--ds-text-primary)',
      margin: '0 0 12px',
      display: 'flex',
      alignItems: 'center',
      gap: 6,
    },
  };
}

/* 三档的展示顺序与取值：值就是持久化的 themeMode（见 stores/useSettingsStore.ts）。 */
const THEME_MODE_OPTIONS = [
  { label: '跟随系统', value: 'system' },
  { label: '浅色', value: 'light' },
  { label: '深色', value: 'dark' },
];

const UI_DENSITY_OPTIONS = [
  { label: '紧凑', value: 'compact' },
  { label: '标准', value: 'comfortable' },
  { label: '宽松', value: 'relaxed' },
];

/* 说明常显全文（B12）：不再截半句 + 「了解更多」绕弯。 */
function SettingDesc({ text }: { text: string }) {
  return (
    <Text type="secondary" style={{ fontSize: 12, display: 'block' }}>{text}</Text>
  );
}

export default function Settings() {
  const { theme: currentTheme, themeMode, uiDensity, worldBackdropEnabled } = useSettingsStore();
  const styles = getStyles();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  /**
   * `?tab=` 是**唯一**的分区状态（T-368）：左栏分区导航与深链都写它，主区只读它。
   * 以前它还另存一份 useState、再拿 effect 往回同步——两份真源在「点左栏」和
   * 「浏览器后退」之间会错一拍（左栏高亮 B、主区还是 A）。
   *
   * 落在不存在的分区上时夹回 general（normalizeSettingsTab）。旧书签
   * /settings/health、/settings/obsidian 由 router 重定向带 ?tab= 进来，
   * 所以这两个 key 仍在 settingsNav 的清单里，不会静默落到 general。
   */
  const rawTab = searchParams.get('tab');
  const activeTab = normalizeSettingsTab(rawTab);
  // 旧深链 tab=models（命令面板曾误指）：模型配置是独立页，不许静默落通用
  useEffect(() => {
    if (rawTab === 'models') navigate('/ai/models', { replace: true });
    // 插件单一入口：旧深链 ?tab=plugins 跳独立插件页，不在设置里重复挂载
    if (rawTab === 'plugins') navigate('/plugins', { replace: true });
  }, [rawTab, navigate]);
  // F1/旧深链 tab=shortcuts|fonts 落通用页后滚到对应卡，不停在页顶让人自己找
  // tab=extensions 同理：浏览器工具栏的扩展管理入口直达扩展区
  useEffect(() => {
    if (rawTab !== 'shortcuts' && rawTab !== 'fonts' && rawTab !== 'extensions') return;
    const id =
      rawTab === 'shortcuts'
        ? 'settings-shortcuts'
        : rawTab === 'fonts'
          ? 'settings-fonts'
          : 'settings-extensions';
    const t = window.setTimeout(() => {
      document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 60);
    return () => window.clearTimeout(t);
  }, [rawTab]);
  /* 旧 Aris 五分区/Obsidian 深链 → 合并页对应内页签 */
  const legacyArisSubTab = rawTab ? LEGACY_ARIS_TAB_MAP[rawTab] : undefined;

  const [autostartEnabled, setAutostartEnabled] = useState(false);
  const [autostartLoading, setAutostartLoading] = useState(false);
  const [autostartSupported, setAutostartSupported] = useState(true);
  const [autostartLoadFailed, setAutostartLoadFailed] = useState(false);
  const [closeToTray, setCloseToTray] = useState(true);

  useEffect(() => {
    const shellBridge = (window as any).__LIZUI_SHELL__;
    if (typeof shellBridge?.getCloseToTray === 'function') {
      void shellBridge
        .getCloseToTray()
        .then((res: any) => {
          if (typeof res?.enabled === 'boolean') setCloseToTray(res.enabled);
        })
        .catch((err: unknown) => {
          console.warn('[Settings] 读取后台托盘偏好失败:', err);
        });
    }
    client.get('/settings/autostart').then((res: any) => {
      const data = res?.data ?? res;
      if (data && typeof data.enabled === 'boolean') {
        setAutostartEnabled(!!data.enabled);
        setAutostartSupported(data.supported !== false);
        setAutostartLoadFailed(false);
      } else {
        setAutostartLoadFailed(true);
      }
    }).catch((err: unknown) => {
      console.warn('[Settings] 读取开机自启动状态失败:', err);
      setAutostartLoadFailed(true);
    });
  }, []);

  const handleToggleCloseToTray = useCallback(async (checked: boolean) => {
    const shellBridge = (window as any).__LIZUI_SHELL__;
    if (typeof shellBridge?.setCloseToTray !== 'function') {
      message.warning('后台运行只在梨白桌面版可用，网页版改不了');
      return;
    }
    try {
      const res = await shellBridge.setCloseToTray(checked);
      setCloseToTray(Boolean(res?.enabled ?? checked));
      message.success(checked ? '已开启关闭窗口时后台运行（系统托盘）' : '已关闭后台托盘，关闭窗口将直接退出软件');
    } catch (err) {
      console.warn('[Settings] 更新后台托盘偏好失败:', err);
      message.error('设置失败，请稍后再试');
    }
  }, []);

  const handleToggleAutostart = useCallback(async (checked: boolean) => {
    setAutostartLoading(true);
    try {
      const res: any = await client.post('/settings/autostart', { enabled: checked });
      const data = res?.data ?? res;
      if (data?.success) {
        setAutostartEnabled(!!data.enabled);
        message.success(checked ? '已开启开机自启动' : '已关闭开机自启动');
      } else {
        message.error(data?.msg || data?.message || '操作失败');
      }
    } catch (err: any) {
      message.error(`操作失败: ${err?.response?.data?.detail || err?.message || '未知错误'}`);
    } finally {
      setAutostartLoading(false);
    }
  }, []);

  usePageCapability('/settings', 'Settings', 'settings', [
    { id: 'settings.view', description: '查看系统设置', type: 'query', permission: 'auto' },
    { id: 'settings.modify', description: '修改设置', type: 'mutation', permission: 'confirm' },
    { id: 'settings.switch_theme', description: '切换主题', type: 'ui_control', permission: 'auto' },
    { id: 'settings.save', description: '保存设置', type: 'mutation', permission: 'confirm' },
  ], () => [
    { name: 'theme', type: 'string', description: '当前主题', value: currentTheme },
    { name: 'autostart', type: 'boolean', description: '开机自启动', value: autostartEnabled },
  ]);

  const { autoAnalyzeUpTo, autoAnalyzeCloud } = useSettingsStore();

  /* 控件规则（P1-2 / §2 第 4 条）：多选一用分段（主题/密度），二值即时生效用开关
     （自启动/托盘/氛围背景/云端分析），数值用数字输入——本页不混用胶囊当开关。 */
  const renderGeneral = () => (
    <div>
      <div style={styles.settingRow}>
        <div style={styles.settingLabel}>
          <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>开机自启动</Text>
          <SettingDesc text={autostartLoadFailed ? '开机自启动状态没读到，下方开关不作数，请刷新页面重试' : autostartSupported ? '系统启动时自动打开软件主界面' : '当前系统不支持开机自启动'} />
        </div>
        {autostartLoadFailed ? (
          <Tag color="error">没读到</Tag>
        ) : autostartSupported ? (
          <Switch
            checked={autostartEnabled}
            onChange={handleToggleAutostart}
            loading={autostartLoading}
            aria-label="切换开机自启动"
          />
        ) : (
          <Tag color="default">不支持</Tag>
        )}
      </div>
      <>
        <Divider style={styles.divider} />
        <div style={styles.settingRow}>
          <div style={styles.settingLabel}>
            <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>后台运行（系统托盘）</Text>
            <SettingDesc text={typeof (window as any).__LIZUI_SHELL__?.getCloseToTray === 'function'
              ? '关闭窗口时退到电脑右下角系统托盘继续后台运行，点击托盘图标可随时唤回'
              : '只在梨白桌面版可用：你现在是网页版，这里改不了；打开桌面版再到这一项设置'} />
          </div>
          {typeof (window as any).__LIZUI_SHELL__?.getCloseToTray === 'function' ? (
            <Switch
              checked={closeToTray}
              onChange={handleToggleCloseToTray}
              aria-label="切换关闭窗口时后台运行"
            />
          ) : (
            <Tag color="default">桌面版可用</Tag>
          )}
        </div>
      </>
      <Divider style={styles.divider} />
      <div style={styles.settingRow}>
        <div style={styles.settingLabel}>
          <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>界面主题</Text>
          <SettingDesc text="浅色 / 深色 / 跟随系统（全站即时生效）" />
        </div>
        {/* T-469：三档（浅色 / 深色 / 跟随系统），默认跟随系统。
            选「跟随系统」后系统切换即时生效（不需要刷新）；选浅/深则是显式选择，不被系统覆盖。 */}
        <Segmented
          value={themeMode}
          onChange={(v) => useSettingsStore.getState().setThemeMode(v as 'light' | 'dark' | 'system')}
          options={THEME_MODE_OPTIONS}
          aria-label="界面主题"
        />
      </div>
      <Divider style={styles.divider} />
      <div style={styles.settingRow}>
        <div style={styles.settingLabel}>
          <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>界面密度</Text>
          <SettingDesc text="紧凑 / 标准 / 宽松（调整全局控件与工作台间距）" />
        </div>
        <Segmented
          value={uiDensity}
          onChange={(v) => useSettingsStore.getState().setUiDensity(v as 'compact' | 'comfortable' | 'relaxed')}
          options={UI_DENSITY_OPTIONS}
          aria-label="界面密度"
        />
      </div>
      <Divider style={styles.divider} />
      <div style={styles.settingRow}>
        <div style={styles.settingLabel}>
          <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>编辑器氛围背景</Text>
          <SettingDesc text="创作时在编辑器边缘透出封面柔焦或内置渐变（无封面也能用，外观 Aa 可调来源与强度；正文纸面保持实底护眼）" />
        </div>
        <Switch
          checked={worldBackdropEnabled}
          onChange={(v) => useSettingsStore.getState().setWorldBackdropEnabled(v)}
          aria-label="编辑器氛围背景"
        />
      </div>
      <Divider style={styles.divider} />
      {/* 工作区目录（T-362）：用户预期在「通用」里看到它。
          原先它只出现在「智能体安全与权限」标签内，等于找不到；两处现在共用同一个组件。 */}
      <div style={{ padding: '8px 0 4px' }}>
        <WorkspaceRootSection title={WORKSPACE_SECTION_TITLE} />
      </div>
    </div>
  );

  const renderAnalysisStrategy = () => (
    <div>
      <div style={styles.settingRow}>
        <div style={styles.settingLabel}>
          <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>自动分析阈值（章节数）</Text>
          <SettingDesc text="创作作品总章节 ≤ 该阈值时，导入分析引擎后自动逐章分析（图谱/时间线等工具才能展示数据）" />
        </div>
        <InputNumber
          min={1}
          max={999}
          value={autoAnalyzeUpTo}
          onChange={(v) => useSettingsStore.getState().setAutoAnalyzeUpTo(Number(v ?? 50))}
          style={{ width: 100 }}
          aria-label="自动分析阈值"
        />
      </div>
      <Divider style={styles.divider} />
      <div style={styles.settingRow}>
        <div style={styles.settingLabel}>
          <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>允许云端模型自动分析</Text>
          <SettingDesc text="关闭后自动分析仅在本地模型可用时触发（避免静默消耗云端 token 用量）；手动分析不受影响" />
        </div>
        <Switch
          checked={autoAnalyzeCloud}
          onChange={(v) => useSettingsStore.getState().setAutoAnalyzeCloud(v)}
          aria-label="云端模型自动分析开关"
        />
      </div>
    </div>
  );

  const renderDataSource = () => (
    <div>
      <DownloadSettings />
    </div>
  );

  const tabItems = [
    {
      key: 'general',
      children: (
        // V26.8.3: 「通用」与「分析策略」合并为一个面板（用户要求）；数据源独立
        <>
          <Row gutter={[16, 16]} align="stretch">
            <Col xs={24} style={{ display: 'flex' }}>
              <Card
                size="small"
                style={{ ...styles.card, flex: 1, width: '100%' }}
                styles={{ body: { padding: 16 } }}
                title={<span style={{ fontSize: 13 }}>通用与分析策略</span>}
              >
                <div style={{ marginBottom: 20 }}>
                  {renderGeneral()}
                </div>
                <div>
                  <Text style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', display: 'block', marginBottom: 8 }}>分析策略</Text>
                  {renderAnalysisStrategy()}
                </div>
              </Card>
            </Col>
          </Row>
          {/* 批4A：用量大盘只在「模型配置」页一处，通用页不再留跳转卡（重复入口） */}
          <div style={{ marginTop: 16 }}>
            <Card size="small" style={styles.card} styles={{ body: { padding: 16 } }} title={<span style={{ fontSize: 13 }}>联网检索</span>}>
              <WebSearchSettings />
            </Card>
          </div>
          <div style={{ marginTop: 16 }}>
            <details>
              <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', padding: '4px 0' }}>浏览数据（低频，点开设置）</summary>
              <div style={{ marginTop: 12 }}><BrowserDataSection /></div>
            </details>
          </div>
          {/* 浏览器扩展：紧挨浏览数据（同属内置浏览器）；工具栏入口 ?tab=extensions 直达并展开 */}
          <div style={{ marginTop: 16 }} id="settings-extensions">
            <details open={typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('tab') === 'extensions'}>
              <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', padding: '4px 0' }}>浏览器扩展（翻译 / 阅读模式 / 网页剪藏）</summary>
              <div style={{ marginTop: 12 }}><BrowserExtensionsSection /></div>
            </details>
          </div>
          {/* T-476 · D1-8：偏好只活在 localStorage 时换机就全丢，这里给一条落盘/搬家的路 */}
          <div style={{ marginTop: 16 }}>
            <details>
              <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', padding: '4px 0' }}>设置导出与导入（低频，点开设置）</summary>
              <div style={{ marginTop: 12 }}><SettingsTransferSection /></div>
            </details>
          </div>
          {/* 小分区并入通用（B64）：字体/快捷键不再各占一分区，旧 ?tab=fonts|shortcuts 重定向到本页 */}
          <div style={{ marginTop: 16 }} id="settings-fonts">
            <details open={typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('tab') === 'fonts'}>
              <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', padding: '4px 0' }}>字体（低频，点开设置）</summary>
              <div style={{ marginTop: 12 }}><BeautyFontSection /></div>
            </details>
          </div>
          <div style={{ marginTop: 16 }} id="settings-shortcuts">
            <details open={typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('tab') === 'shortcuts'}>
              <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', padding: '4px 0' }}>快捷键（低频，点开设置）</summary>
              <div style={{ marginTop: 12 }}><ShortcutsSection /></div>
            </details>
          </div>
        </>
      ),
    },
    {
      key: 'download_export',
      children: (
        <>
          <DownloadExportSettingsSection />
          <div style={{ marginTop: 16 }}>
            <Card size="small" style={styles.card} styles={{ body: { padding: 16 } }} title={<span style={{ fontSize: 13 }}>下载站点</span>}>
              {renderDataSource()}
            </Card>
          </div>
        </>
      ),
    },
    {
      key: 'mobile',
      children: <MobileSyncSection />,
    },
    {
      key: 'agent_security',
      children: <AgentSecuritySettings />,
    },
    {
      // 批3 Aris 合并：五分区+Obsidian → 单页内页签
      key: 'aris',
      children: <ArisSettingsSection initialSubTab={legacyArisSubTab} />,
    },
    {
      key: 'mcp',
      children: <MCPSettingsSection />,
    },
    {
      key: 'health',
      children: <HealthDiagnostic embedded />,
    },
    {
      key: 'about',
      children: <AboutAndUpdateSection />,
    },
  ];

  /* 主区只渲染当前分区（T-368）：顶部那排横向 tab 撤掉了，分区导航搬到左栏——
     两套导航并存时「我在哪」有两个答案，而且横向 tab 一多就被挤成省略号。
     activeSection 兜底到第一个：activeTab 已由 normalizeSettingsTab 夹过，
     这里的兜底只为防「清单删了一项、深链还留着老 key」。 */
  const activeSection = tabItems.find((t) => t.key === activeTab) ?? tabItems[0];

  const sectionLabel = settingsSectionLabel(activeTab);
  // Aris 画面登记：在设置哪个分区
  useScreenRegistration('settings-section', { label: '设置分区', detail: sectionLabel });
  return (
    <div style={styles.container}>
      {/* 页头（P1-1）：标题是当前分区名，「系统设置」降为面包屑，不再 17 页同名 */}
      <div style={styles.header}>
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginBottom: 4 }}>
          系统设置{activeTab !== 'general' ? ` / ${sectionLabel}` : ''}
        </div>
        <div style={styles.titleRow}>
          <Title level={4} style={{ margin: 0, color: 'var(--ds-text-primary)' }}>{sectionLabel}</Title>
        </div>
      </div>

      {/* 批3：分区导航迁入设置页内左列（左栏纯导航后上下文区取消）；
          分组与分区清单仍是 settingsNavGroups/settingsNav 唯一真源。 */}
      <div style={{ display: 'flex', gap: 20, alignItems: 'stretch', flex: 1, minHeight: 0 }}>
        <nav
          aria-label="设置导航"
          data-nav="settings-sections"
          style={{
            width: 208, flexShrink: 0, minHeight: 0,
            display: 'flex', flexDirection: 'column', gap: 2,
            overflowY: 'auto', scrollbarGutter: 'stable',
          }}
        >
          {SETTINGS_NAV_GROUPS.map((group) => {
            const sections = SETTINGS_SECTIONS.filter((sec) => group.sections.includes(sec.key));
            /* 2026-12-22 用户报「插件管理在系统设置中找不到」：页内导航此前只列分区、
               不列页面，插件管理/模型配置/技能管理/历史对话全不在设置里。
               页面行补进来（系统设置本身=通用分区、远程访问已有分区行，不重复）。 */
            const pages = group.pages
              .filter((id) => id !== 'settings' && id !== 'mobile-sync')
              .map((id) => navigationItems.find((n) => n.id === id))
              .filter((n): n is NonNullable<typeof n> => !!n?.path);
            if (sections.length === 0 && pages.length === 0) return null;
            return (
              <div key={group.id} style={{ marginBottom: 8 }}>
                <div style={{
                  padding: '6px 10px 3px', fontSize: 11, fontWeight: 600,
                  letterSpacing: '0.06em', color: 'var(--ds-text-tertiary)',
                }}>{group.label}</div>
                {pages.map((page) => (
                  <button
                    key={page.id}
                    type="button"
                    data-settings-page={page.id}
                    onClick={() => navigate(page.path!)}
                    style={{
                      display: 'flex', alignItems: 'center', gap: 8, width: '100%',
                      minHeight: 32, padding: '4px 10px', border: '1px solid transparent',
                      borderRadius: 'var(--ds-radius-control)', cursor: 'pointer',
                      background: 'transparent',
                      color: 'var(--ds-text-secondary)',
                      fontSize: 13, fontWeight: 500, textAlign: 'left',
                    }}
                  >
                    <Icon name={navIconName(page.id)} size={15} tone="tertiary" />
                    {page.title}
                  </button>
                ))}
                {sections.map((sec) => {
                  const active = sec.key === activeTab;
                  return (
                    <button
                      key={sec.key}
                      type="button"
                      data-settings-section={sec.key}
                      aria-current={active ? 'page' : undefined}
                      onClick={() => navigate(`/settings?tab=${sec.key}`)}
                      style={{
                        display: 'flex', alignItems: 'center', gap: 8, width: '100%',
                        minHeight: 32, padding: '4px 10px', border: '1px solid transparent',
                        borderRadius: 'var(--ds-radius-control)', cursor: 'pointer',
                        background: active ? 'var(--ds-accent-soft)' : 'transparent',
                        color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
                        fontSize: 13, fontWeight: active ? 600 : 500, textAlign: 'left',
                      }}
                    >
                      <Icon name={sec.icon} size={15} tone={active ? 'accent' : 'tertiary'} />
                      {sec.label}
                    </button>
                  );
                })}
              </div>
            );
          })}
        </nav>
        <div
          data-settings-content
          style={{ flex: 1, minWidth: 0, minHeight: 0, overflowY: 'auto', scrollbarGutter: 'stable' }}
        >
          {activeSection.children}
        </div>
      </div>
    </div>
  );
}
