/**
 * IncubationHeader - 孵化工作区在壳第二条行左端的「身份段」
 *
 * 「← 返回书架 │ 《书名》 频道·分类 ●状态」
 * 只管一件事：说清楚这是哪个项目。动作不在这——它们走壳的右侧工具槽
 * （ToolbarActions → .ds-toolbar-host），与书架页同一套壳语义。
 */
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import React from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Button, Typography, Divider, Tooltip, Tag, Popover, Radio, Select } from 'antd';
import { ArrowLeftOutlined, AimOutlined, FileTextOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import { channelName, categoriesOfChannel, CREATION_CHANNELS, type ChannelKey } from '@/constants/creationLexicon';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import { readInsightSource } from '@/utils/insightSource';
import InsightReportDrawer from './InsightReportDrawer';
import ProjectStatusBadge from './ProjectStatusBadge';
import { projectDisplayName } from './projectDelete';

const { Text } = Typography;

interface IncubationHeaderProps {
  project: IncubationProject;
  isDark: boolean;
}

export const IncubationHeader: React.FC<IncubationHeaderProps> = ({ project, isDark: _isDark }) => {
  const navigate = useNavigate();
  const location = useLocation();
  const navState = (location.state || {}) as { returnTo?: string; returnLabel?: string };
  // location.state 只活一次导航：在标签页之间来回切之后会丢。
  // 来源页与文案同时记在项目标签上，这里做兜底，避免「返回 AI 解读」退化成「返回书架」。
  const tabs = useEditorTabsStore((s) => s.tabs);
  const ownTab = tabs.find(
    (t) => t.kind === 'project' && location.pathname.startsWith(`/incubate/${t.id}/`),
  );
  const backTarget = navState.returnTo || ownTab?.returnTo || '/';
  const backLabel = navState.returnLabel || ownTab?.returnLabel || '返回书架';
  const updateProject = useIncubationStore((s) => s.updateProject);
  // 解读来源项目：任意阶段都能直接打开报告，不用切回「AI 解读」标签页
  const insight = readInsightSource(project);
  const [reportOpen, setReportOpen] = React.useState(false);
  const bpChannel = (project.blueprint?.channel || '') as ChannelKey | '';
  const bpCategory = project.blueprint?.category || '';
  const posLabel =
    project.blueprint?.genre ||
    (bpChannel && bpCategory ? `${channelName(bpChannel)}-${bpCategory}` : '设定孵化定位');

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 12,
        // 这条内容现在住在壳的编辑区第二行里（那条行高 32px、左右内边距由行给），
        // 自己再铺 8px 上下内边距会撑破行高被裁掉，背景也会在行里留出色块边界。
        padding: 0,
        flex: 1,
        minWidth: 0,
        flexWrap: 'nowrap',
        overflow: 'hidden',
      }}
    >
      {/* size=small 不是审美选择，是必须的：这一行只有 32px，
          antd 默认尺寸（含边框）是 34px，会把按钮上下各裁掉一点。
          同排其余按钮本来就是 28px。 */}
      <Button
        type="text"
        size="small"
        icon={<ArrowLeftOutlined />}
        onClick={() => navigate(backTarget)}
        aria-label={backLabel}
        style={{ color: 'var(--ds-text-tertiary)', flexShrink: 0 }}
      >
        {backLabel}
      </Button>

      <Divider type="vertical" style={{ height: 20, flexShrink: 0 }} />

      {insight.sourced && (
        <Tooltip title="查看本项目的多榜 AI 解读报告（不用切换标签页）">
          <Button
            type="text"
            size="small"
            icon={<FileTextOutlined />}
            onClick={() => setReportOpen(true)}
            style={{ color: 'var(--ds-text-tertiary)', flexShrink: 0 }}
          >
            查看解读报告
          </Button>
        </Tooltip>
      )}

      {/* 蓝图行已删除（用户要求）：书名/简介/类型融入顶栏——
          书名与简介阶段保存后顶栏自动显示创作的书名；悬停书名看简介；类型总览跟在书名后。
          让位顺序（实测这一行在 1280 视口下只剩 968px，动作段就要 555px）：
            动作段（不缩，见 .ds-toolbar-host）> 分类标签（flex-shrink:5，先消失）
            > 书名（flex-shrink:1，标签没了才开始省略，而不是被行右沿切半截）。
          刻意不给书名 flex-shrink:0：那样它在窄窗下会被左组的 overflow 直接切成
          「《测试书」（实测 980 视口）；省略号版「《测试…》」至少说清了自己在省略。
          按钮组一律不可缩——历史上被压扁过一次：文字竖排撑到 192px 高，
          变成透明层盖住标题栏拦截点击。 */}
      <Tooltip
        title={project.blueprint?.intro ? `简介：${project.blueprint.intro}` : undefined}
        placement="bottomLeft"
      >
        <Text
          strong
          style={{
            fontSize: 16,
            color: 'var(--ds-text-primary)',
            cursor: project.blueprint?.intro ? 'help' : 'default',
            maxWidth: 380,
            minWidth: 0,
            flexShrink: 1,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          《{projectDisplayName(project)}》
        </Text>
      </Tooltip>

      {/* 孵化定位快捷编辑气泡：全阶段顶栏随时可改频道与分类，与第一步「分类与标签」实时同步 */}
      <span className="ds-crumb-optional">
        <Popover
          trigger="click"
          placement="bottomLeft"
          title="孵化定位"
          content={
            <div style={{ width: 230, display: 'flex', flexDirection: 'column', gap: 10 }}>
              {project.blueprint?.story_length !== 'short' && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>频道</span>
                  <Radio.Group
                    size="small"
                    value={bpChannel || undefined}
                    onChange={(e) => {
                      const next = e.target.value as ChannelKey;
                      void updateProject(project.project_id, {
                        blueprint: {
                          ...project.blueprint,
                          channel: next,
                          category: '',
                          genre: '',
                        },
                      });
                    }}
                    options={CREATION_CHANNELS.map((c) => ({ label: c.name, value: c.id }))}
                    optionType="button"
                    buttonStyle="solid"
                  />
                </div>
              )}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                  {project.blueprint?.story_length === 'short'
                    ? '短篇题材'
                    : `分类${bpChannel ? ` · ${channelName(bpChannel)}` : ''}`}
                </span>
                <Select
                  size="small"
                  showSearch
                  filterOption={pinyinFilterOption}
                  placeholder={project.blueprint?.story_length === 'short' ? '选择短篇题材' : (bpChannel ? '选择分类' : '请先选择频道')}
                  value={bpCategory || undefined}
                  disabled={project.blueprint?.story_length !== 'short' && !bpChannel}
                  onChange={(v) => {
                    void updateProject(project.project_id, {
                      blueprint: {
                        ...project.blueprint,
                        category: v,
                        genre: project.blueprint?.story_length === 'short' ? `短篇-${v}` : `${channelName(bpChannel as ChannelKey)}-${v}`,
                      },
                    });
                  }}
                  options={categoriesOfChannel(
                    bpChannel as ChannelKey,
                    project.blueprint?.story_length === 'short' ? 'short' : 'long',
                  ).map((c) => ({ label: c, value: c }))}
                />
              </div>
            </div>
          }
        >
          <Tooltip title="点击修改孵化定位">
            <Tag
              color="geekblue"
              icon={<AimOutlined />}
              style={{
                margin: 0,
                fontSize: 11,
                cursor: 'pointer',
                minWidth: 0,
                flexShrink: 5,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {posLabel}
            </Tag>
          </Tooltip>
        </Popover>
      </span>

      <span className="ds-crumb-optional">
        <ProjectStatusBadge
          status={
            project.status === 'not_started' && project.current_stage !== 'source'
              ? 'in_progress'
              : project.status
          }
          completeStageDone={project.stage_progress?.complete === 'completed'}
        />
      </span>

      {insight.sourced && (
        <InsightReportDrawer
          open={reportOpen}
          onClose={() => setReportOpen(false)}
          report={insight.report}
          title={project.project_name || '多榜 AI 解读报告'}
          totalBooks={insight.totalBooks}
          boards={insight.boards}
        />
      )}
    </div>
  );
};

export default IncubationHeader;