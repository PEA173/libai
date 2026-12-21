/**
 * ProjectActionMenu - 孵化项目卡片右上角 ⋯ 菜单
 *
 * 菜单项：
 *   - 继续 / 打开（label 随状态变化，见 RESUME_LABELS）
 *   - 重命名
 *   - 复制孵化项目
 *   - 归档 / 取消归档
 *   - 删除
 *
 * 已完成·已关联正式作品的项目额外提供「打开正式作品」「查看孵化资料」。
 * 未关联的项目提供「转为正式作品」——孵化→作品这条出口原本只埋在工作区「完成」阶段
 * 的最底部，用户要走完八个阶段才看得见；现在提到卡片菜单上，任何进度都能看到它
 * 并知道还差什么（点击只负责把人带到出口，不绕过工作区那三道质量门）。
 * onChange 未指定时菜单项只读取，操作由父组件回调完成。
 */
import React, { useMemo } from 'react';
import { Dropdown, Button, App } from 'antd';
import type { MenuProps } from 'antd';
import {
  MoreOutlined,
  PlayCircleOutlined,
  EditOutlined,
  CopyOutlined,
  FolderViewOutlined,
  FolderOpenOutlined,
  DeleteOutlined,
  BookOutlined,
  FileTextOutlined,
  RocketOutlined,
} from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import type { IncubationProject } from '@/types/incubation';
import { checkIncubationCompleteness } from '@/utils/incubationCheck';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { confirmDestructive } from '@/design-system/confirmDestructive';
import { projectDeleteSpec } from './projectDelete';

interface ProjectActionMenuProps {
  project: IncubationProject;
  isDark: boolean;
  /** workspace=顶栏菜单（不重复继续/查看资料/转书死入口）；card=书架卡片 */
  variant?: 'card' | 'workspace';
  onResume: () => void;
  onOpenNovel: () => void;
  onViewMaterial: () => void;
  onRename: () => void;
  onDuplicate: () => void;
  onToggleArchive: () => void;
  onDelete: () => void;
}

/** 「继续/打开」label 随状态变化 */
function resumeLabel(project: IncubationProject): string {
  switch (project.status) {
    case 'not_started':
      return '开始孵化';
    case 'in_progress':
      return '继续孵化';
    case 'completed_pending':
      return '打开孵化结果';
    case 'completed_linked':
      return '查看孵化资料';
    default:
      return '打开';
  }
}

export const ProjectActionMenu: React.FC<ProjectActionMenuProps> = ({
  project,
  isDark: _isDark,
  variant = 'card',
  onResume,
  onOpenNovel,
  onViewMaterial,
  onRename,
  onDuplicate,
  onToggleArchive,
  onDelete,
}) => {
  /**
   * 删除不可逆，必须先确认。此前菜单项直接执行 onDelete，「不可恢复」只是灰色小字里
   * 的一句提示——已有一个孵化项目（13 张来源卡 / 393,990 字节）就是这么没的。
   * 本菜单覆盖书架卡片与工作区顶栏两个入口；第三个入口（侧栏行的 ✕）走
   * projectDeleteSpec 的同一份 spec，所以三处看到的身份与代价是同一句话。
   */
  const navigate = useNavigate();
  const { modal } = App.useApp();
  const updateProject = useIncubationStore((s) => s.updateProject);
  /** 第一道门（机械完整性）纯函数，菜单里就能算，用来告诉用户还差什么 */
  const report = useMemo(() => checkIncubationCompleteness(project), [project]);

  /**
   * 转为正式作品：只负责把人带到孵化工作区的「完成」阶段，真正创建由那里的按钮执行。
   * 刻意不在这里直接调 from-incubation：菜单拿不到 AI 质量检查（第二道门）的结果，
   * 在这里直接创建就等于绕过工作区的门，把半成品写进正式作品库。
   */
  const goToCreateNovel = () => {
    void updateProject(project.project_id, { current_stage: 'complete' });
    navigate(`/incubate/${project.project_id}/workspace`);
  };

  /**
   * 删除确认（spec 与侧栏 ✕ 同一份，见 projectDelete.ts）：
   * 书名优先的身份 + 真实计数的代价 + 默认焦点在「取消」。
   */
  const confirmDelete = () =>
    confirmDestructive(modal.confirm, projectDeleteSpec(project, () => onDelete()));

  const items: MenuProps['items'] = [];

  // antd Dropdown 菜单在 React portal 中渲染，菜单项的合成点击事件会沿 React 组件树冒泡回
  // IncubationCard 的 Card onClick，进而触发 onOpen → navigate（用户感知：删除/重命名等动作后页面跳转）。
  // 这里给每个菜单项 onClick 显式 stopPropagation 截断冒泡，保证只执行菜单动作本身。
  const stop = (fn: () => void) => (info: { domEvent?: { stopPropagation?: () => void } }) => {
    info?.domEvent?.stopPropagation?.();
    fn();
  };

  // 菜单项两行式 label：主标题 + 灰色小字功能说明（用户要求给每个功能加注释）
  const withDesc = (title: string, desc: string): React.ReactNode => (
    <div style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.35, padding: '2px 0' }}>
      <span>{title}</span>
      <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', fontWeight: 400 }}>{desc}</span>
    </div>
  );

  const isShort = project.blueprint?.story_length === 'short';
  // 已完成且已关联正式作品：主入口变为「打开正式作品」
  if (variant === 'workspace') {
    if (project.status === 'completed_linked' && project.linked_novel_id) {
      items.push({
        key: 'open-novel',
        label: withDesc('打开正式作品', '打开该孵化项目已关联的正式小说编辑页'),
        icon: <BookOutlined />,
        onClick: stop(onOpenNovel),
      });
    }
  } else if (project.status === 'completed_linked') {
    items.push({
      key: 'open-novel',
      label: withDesc('打开正式作品', '打开该孵化项目已关联的正式小说编辑页'),
      icon: <BookOutlined />,
      onClick: stop(onOpenNovel),
    });
    items.push({
      key: 'view-material',
      label: withDesc(resumeLabel(project), '进入孵化工作区，从当前阶段继续创作'),
      icon: <FileTextOutlined />,
      onClick: stop(onViewMaterial),
    });
  } else {
    items.push({
      key: 'resume',
      label: resumeLabel(project),
      icon: <PlayCircleOutlined />,
      onClick: stop(onResume),
    });
    // 出口常驻而不是走完六步才出现：不管进度如何都看得见「转为正式作品」，
    // 没达标时把缺口直接写在说明行里，用户不用猜为什么点不动
    const blockingCount = report.blocking.length;
    const convertDesc = blockingCount
      ? `还差 ${blockingCount} 项：${report.blocking
          .slice(0, 2)
          .map((b) => b.module)
          .join('、')}${blockingCount > 2 ? ' 等' : ''}`
      : '孵化成果写入正式作品（人物/世界观/大纲/创作规范）并创建空白第一章';
    if (!isShort) {
      items.push({
        key: 'to-novel',
        label: withDesc('转为正式作品', convertDesc),
        icon: <RocketOutlined />,
        onClick: stop(goToCreateNovel),
      });
    } else {
      items.push({
        key: 'to-short-draft',
        label: withDesc('去写完整短篇成稿', blockingCount ? `还差 ${blockingCount} 项检查，先补齐再生成成稿` : '在工作区内生成、修改与导出完整短篇'),
        icon: <RocketOutlined />,
        onClick: stop(goToCreateNovel),
      });
    }
  }

  items.push(
    { type: 'divider' },
    { key: 'rename', label: withDesc('重命名', '修改这个孵化项目的名称'), icon: <EditOutlined />, onClick: stop(onRename) },
    { key: 'duplicate', label: withDesc('复制孵化项目', '创建一份内容完全相同的副本，原项目保留不动'), icon: <CopyOutlined />, onClick: stop(onDuplicate) },
    {
      key: 'archive',
      label: withDesc(project.archived ? '取消归档' : '归档', project.archived ? '恢复到书架正常列表' : '收进书架「已归档」分组，不删除内容，可随时恢复'),
      icon: project.archived ? <FolderOpenOutlined /> : <FolderViewOutlined />,
      onClick: stop(onToggleArchive),
    },
    { type: 'divider' },
    {
      key: 'delete',
      label: withDesc('删除', '彻底删除该项目及其全部内容，不可恢复，请谨慎操作'),
      icon: <DeleteOutlined />,
      danger: true,
      // 不可逆动作不能一次点击就生效：此前菜单项直接执行 onDelete，「不可恢复」只是
      // 写在灰字里的一句提示。已有一个孵化项目（13 张来源卡 / 393,990 字节）因此被误删。
      onClick: stop(confirmDelete),
    },
  );

  return (
    <Dropdown menu={{ items }} trigger={['click']} placement="bottomRight">
      <Button
        type="text"
        size="small"
        icon={<MoreOutlined />}
        onClick={(e) => e.stopPropagation()}
        /* T-213：纯图标控件必须有可读名 —— 悬停提示与无障碍名一起给，且说清里面有什么。 */
        title="更多操作：重命名 / 复制 / 归档 / 转为正式作品 / 删除"
        aria-label="更多操作：重命名 / 复制 / 归档 / 转为正式作品 / 删除"
        style={{ color: 'var(--ds-text-secondary)', fontSize: 16, width: 32, height: 32, border: '1px solid var(--ds-border)', background: 'var(--ds-surface-secondary)', borderRadius: 8 }}
      />
    </Dropdown>
  );
};

export default ProjectActionMenu;