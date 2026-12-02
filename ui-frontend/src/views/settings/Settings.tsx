import { useState, useEffect, useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import { usePageCapability } from '../../hooks/usePageCapability';
import {
  Typography,
  Tooltip,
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
import {
  QuestionCircleOutlined,
  GlobalOutlined,
  PoweroffOutlined,
  BarChartOutlined,
} from '@ant-design/icons';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { TokenSavingsRadar } from './TokenSavingsRadar';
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
import ObsidianSettings from './ObsidianSettings';
import AboutAndUpdateSection from './AboutAndUpdateSection';
import { MCPSettingsSection } from './MCPSettingsSection';
import { PluginsSettingsSection } from '../plugins/Plugins';
import { AgentSecuritySettings } from './AgentSecuritySettings';
import { AssistantModeSettings } from './AssistantModeSettings';
import { MobileSyncSection } from './MobileSyncSection';
import { BrowserDataSection } from './BrowserDataSection';
import { SettingsTransferSection } from './SettingsTransferSection';
import { WorkspaceRootSection } from '../../components/settings/WorkspaceRootSection';
import { DownloadExportSettingsSection } from './DownloadExportSettingsSection';
import { WORKSPACE_SECTION_TITLE } from '../../design-system/copy/plainCopy';
import { normalizeSettingsTab } from './settingsNav';
import { Icon } from '../../design-system/icons';

const { Title, Text, Paragraph } = Typography;

/* ========== 主题感知样式函数 ========== */
function getStyles() {
  return {
    container: {
      padding: 24,
      minHeight: '100%',
      background: 'var(--ds-canvas-secondary)',
    },
    header: {
      marginBottom: 24,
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
      padding: '12px 0',
      borderBottom: '1px solid var(--ds-separator)',
    },
    settingLabel: {
      display: 'flex',
      alignItems: 'center',
      gap: 8,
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

export default function Settings() {
  const { theme: currentTheme, themeMode, uiDensity, worldBackdropEnabled } = useSettingsStore();
  const styles = getStyles();
  const [searchParams] = useSearchParams();
  /**
   * `?tab=` 是**唯一**的分区状态（T-368）：左栏分区导航与深链都写它，主区只读它。
   * 以前它还另存一份 useState、再拿 effect 往回同步——两份真源在「点左栏」和
   * 「浏览器后退」之间会错一拍（左栏高亮 B、主区还是 A）。
   *
   * 落在不存在的分区上时夹回 general（normalizeSettingsTab）。旧书签
   * /settings/health、/settings/obsidian 由 router 重定向带 ?tab= 进来，
   * 所以这两个 key 仍在 settingsNav 的清单里，不会静默落到 general。
   */
  const activeTab = normalizeSettingsTab(searchParams.get('tab'));

  const [autostartEnabled, setAutostartEnabled] = useState(false);
  const [autostartLoading, setAutostartLoading] = useState(false);
  const [autostartSupported, setAutostartSupported] = useState(true);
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
      if (data) {
        setAutostartEnabled(!!data.enabled);
        setAutostartSupported(data.supported !== false);
      }
    }).catch((err: unknown) => {
      console.warn('[Settings] 读取开机自启动状态失败:', err);
    });
  }, []);

  const handleToggleCloseToTray = useCallback(async (checked: boolean) => {
    const shellBridge = (window as any).__LIZUI_SHELL__;
    if (typeof shellBridge?.setCloseToTray !== 'function') return;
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

  const renderGeneral = () => (
    <div>
      <div style={styles.settingRow}>
        <div style={styles.settingLabel}>
          <PoweroffOutlined style={{ color: 'var(--ds-accent)' }} />
          <div>
            <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>开机自启动</Text>
            <Text type="secondary" style={{ fontSize: 12 }}>
              {autostartSupported
                ? '系统启动时自动打开软件主界面'
                : '当前系统不支持开机自启动'}
            </Text>
          </div>
        </div>
        {autostartSupported ? (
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
      {typeof (window as any).__LIZUI_SHELL__?.getCloseToTray === 'function' && (
        <>
          <Divider style={styles.divider} />
          <div style={styles.settingRow}>
            <div style={styles.settingLabel}>
              <PoweroffOutlined style={{ color: 'var(--ds-accent)' }} />
              <div>
                <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>后台运行（系统托盘）</Text>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  关闭窗口时退到电脑右下角系统托盘继续后台运行，点击托盘图标可随时唤回
                </Text>
              </div>
            </div>
            <Switch
              checked={closeToTray}
              onChange={handleToggleCloseToTray}
              aria-label="切换关闭窗口时后台运行"
            />
          </div>
        </>
      )}
      <Divider style={styles.divider} />
      <div style={styles.settingRow}>
        <div style={styles.settingLabel}>
          <GlobalOutlined style={{ color: 'var(--ds-accent)' }} />
          <div>
            <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>界面主题</Text>
            <Text type="secondary" style={{ fontSize: 12 }}>浅色 / 深色 / 跟随系统（全站即时生效）</Text>
          </div>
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
          <GlobalOutlined style={{ color: 'var(--ds-accent)' }} />
          <div>
            <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>界面密度</Text>
            <Text type="secondary" style={{ fontSize: 12 }}>紧凑 / 标准 / 宽松（调整全局控件与工作台间距）</Text>
          </div>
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
          <GlobalOutlined style={{ color: 'var(--ds-accent)' }} />
          <div>
            <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>作品封面氛围背景</Text>
            <Text type="secondary" style={{ fontSize: 12 }}>创作时在工作台边缘透出当前作品封面的极淡柔焦光晕（正文区保持实底护眼）</Text>
          </div>
        </div>
        <Switch
          checked={worldBackdropEnabled}
          onChange={(v) => useSettingsStore.getState().setWorldBackdropEnabled(v)}
          aria-label="作品封面氛围背景"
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
          <BarChartOutlined style={{ color: 'var(--ds-accent)' }} />
          <div>
            <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>自动分析阈值（章节数）</Text>
            <Text type="secondary" style={{ fontSize: 12, display: 'block' }}>
              创作作品总章节 ≤ 该阈值时，导入分析引擎后自动逐章分析（图谱/时间线等工具才能展示数据）
            </Text>
          </div>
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
          <GlobalOutlined style={{ color: 'var(--ds-accent)' }} />
          <div>
            <Text style={{ color: 'var(--ds-text-primary)', display: 'block' }}>允许云端模型自动分析</Text>
            <Text type="secondary" style={{ fontSize: 12, display: 'block' }}>
              关闭后自动分析仅在本地模型可用时触发（避免静默消耗云端 token 用量）；手动分析不受影响
            </Text>
          </div>
        </div>
        <Switch
          checked={autoAnalyzeCloud}
          onChange={(v) => useSettingsStore.getState().setAutoAnalyzeCloud(v)}
          aria-label="云端模型自动分析开关"
        />
      </div>
      <Divider style={styles.divider} />
      <div style={{ padding: '8px 0 4px' }}>
        <Text style={{ color: 'var(--ds-text-primary)', display: 'block', marginBottom: 8 }}>
          作品用途说明（导入时选择，中文标注）
        </Text>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'flex-start' }}>
          <Tag color="blue" style={{ marginRight: 0 }}>创作作品</Tag>
          <Text type="secondary" style={{ fontSize: 12, flex: 1, minWidth: 200 }}>我自己在写的小说：逐章创作，可自动分析；保存章节后增量分析最新章节</Text>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 8, alignItems: 'flex-start' }}>
          <Tag style={{ marginRight: 0 }}>参考作品</Tag>
          <Text type="secondary" style={{ fontSize: 12, flex: 1, minWidth: 200 }}>导入的大神作品：仅作检索/问答参考，永不自动分析、不消耗模型用量；深度分析需手动启动</Text>
        </div>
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
            <Col xs={24} xl={16} style={{ display: 'flex' }}>
              <Card
                size="small"
                style={{ ...styles.card, flex: 1, width: '100%' }}
                styles={{ body: { padding: 16 } }}
                title={<span style={{ fontSize: 13 }}>⚙️ 通用与分析策略</span>}
              >
                <div style={{ marginBottom: 20 }}>
                  <Text style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', display: 'block', marginBottom: 8 }}>通用</Text>
                  {renderGeneral()}
                </div>
                <div>
                  <Text style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', display: 'block', marginBottom: 8 }}>分析策略</Text>
                  {renderAnalysisStrategy()}
                </div>
              </Card>
            </Col>
            <Col xs={24} xl={8} style={{ display: 'flex' }}>
              <Card size="small" style={{ ...styles.card, flex: 1, width: '100%' }} styles={{ body: { padding: 16 } }} title={<span style={{ fontSize: 13 }}>🌐 数据源</span>}>
                {renderDataSource()}
              </Card>
            </Col>
          </Row>
          <div style={{ marginTop: 16 }}>
            <Card size="small" style={styles.card} styles={{ body: { padding: 16 } }} title={<span style={{ fontSize: 13 }}>📡 Token 雷达</span>}>
              <TokenSavingsRadar />
            </Card>
          </div>
          <div style={{ marginTop: 16 }}>
            <Card size="small" style={styles.card} styles={{ body: { padding: 16 } }} title={<span style={{ fontSize: 13 }}>🔎 联网检索</span>}>
              <WebSearchSettings />
            </Card>
          </div>
          <div style={{ marginTop: 16 }}>
            <Card size="small" style={styles.card} styles={{ body: { padding: 16 } }} title={<span style={{ fontSize: 13 }}>🧹 浏览数据</span>}>
              <BrowserDataSection />
            </Card>
          </div>
          {/* T-476 · D1-8：偏好只活在 localStorage 时换机就全丢，这里给一条落盘/搬家的路 */}
          <div style={{ marginTop: 16 }}>
            <Card size="small" style={styles.card} styles={{ body: { padding: 16 } }} title={<span style={{ fontSize: 13 }}>🔄 设置导出与导入</span>}>
              <SettingsTransferSection />
            </Card>
          </div>
        </>
      ),
    },
    {
      key: 'download_export',
      children: <DownloadExportSettingsSection />,
    },
    {
      key: 'assistant_mode',
      children: (
        <Card size="small" style={styles.card} styles={{ body: { padding: 16 } }} title={<span style={{ fontSize: 13 }}>🧭 助手模式</span>}>
          <AssistantModeSettings />
        </Card>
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
      key: 'mcp',
      children: <MCPSettingsSection />,
    },
    {
      key: 'plugins',
      children: <PluginsSettingsSection />,
    },
    {
      key: 'fonts',
      children: <BeautyFontSection />,
    },
    {
      // T-473：快捷键清单与改键（与本体 Ctrl+, 的分区同义）
      key: 'shortcuts',
      children: (
        <Card
          size="small"
          style={styles.card}
          styles={{ body: { padding: 16 } }}
          title={<span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 6 }}><Icon name="keyboard" size={14} />快捷键</span>}
        >
          <ShortcutsSection />
        </Card>
      ),
    },
    {
      key: 'health',
      children: <HealthDiagnostic embedded />,
    },
    {
      key: 'obsidian',
      children: <ObsidianSettings embedded />,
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

  return (
    <div style={styles.container}>
      <div style={styles.header}>
        <div style={styles.titleRow}>
          <Title level={4} style={{ margin: 0, color: 'var(--ds-text-primary)' }}>系统设置</Title>
          <Tooltip title="配置应用偏好、数据源与下载授权等全局设置">
            <QuestionCircleOutlined style={{ color: 'var(--ds-text-secondary)', cursor: 'pointer' }} />
          </Tooltip>
        </div>
        <Paragraph type="secondary" style={{ margin: '4px 0 0', fontSize: 13 }}>
          配置应用偏好、数据源与下载授权等全局设置
        </Paragraph>
      </div>

      <Card style={styles.card} styles={{ body: { padding: 24 } }}>
        {activeSection.children}
      </Card>
    </div>
  );
}
