/**
 * 技能与提示词设置 —— 全站唯一入口按钮（2026-10-25 T-014 收敛；T-223 再收敛）
 *
 * 规则（见 docs/改造执行方案.md D-17 与 §26.3，T-223 全仓排查）：
 * - 全站只有这一个组件可以进入技能设置，禁止各页自绘齿轮/下拉；
 * - 打开方式只有一种：openSkillPanel() 事件 → 全局面板 Host，不跳页；
 * - 名字只有一种：plainCopy.SKILL_SETTINGS（「技能与提示词设置」）；
 * - 一个页面只挂一处：默认 MainLayout 顶栏右端由 SkillEntryGlobal 渲染；
 *   扫榜面（/market、/ranking，2026-12-19 顶栏清理）改挂页内工具栏，
 *   壳对扫榜面不再挂全局入口——仍是一页一处，不许两处同挂（T-223 用户投诉）。
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Badge, Button, Dropdown, Spin, Tooltip } from 'antd';
import { SettingOutlined } from '@ant-design/icons';
import { skillApi, type SkillUsageEntry } from '@/api/skill';
import { SKILL_SETTINGS, SKILL_SETTINGS_DEFAULT_ALL } from '@/design-system/copy/plainCopy';
import { openSkillPanel } from './skillPanelEvents';

/** 位置变体：决定按钮形态；不改变"一页一处"的规则 */
export type SkillSettingVariant = 'header' | 'composer' | 'block';

export interface SkillSettingButtonProps {
  /** 功能 key（与后端 SKILL_USAGE_MAP 的 key 一致）；传数组时合并为同一入口 */
  featureKey: string | string[];
  /** 位置变体，默认 header */
  variant?: SkillSettingVariant;
  /** 覆盖提示前缀（默认取全站唯一名字）；不要传第二个叫法 */
  tooltip?: string;
  size?: 'small' | 'middle';
  style?: React.CSSProperties;
}

/** 全站唯一的入口名，直接来自文案源，禁止在本文件另写一份 */
const BASE_LABEL = SKILL_SETTINGS;

const SkillSettingButton: React.FC<SkillSettingButtonProps> = ({
  featureKey,
  variant = 'header',
  tooltip = BASE_LABEL,
  size = 'small',
  style,
}) => {
  const [entries, setEntries] = useState<SkillUsageEntry[] | null>(null);
  const [activeIds, setActiveIds] = useState<string[] | null>(null);
  const [configured, setConfigured] = useState<boolean>(true);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let alive = true;
    (async () => {
      setLoading(true);
      const [usageRes, activeRes] = await Promise.allSettled([skillApi.usage(), skillApi.getActive()]);
      if (!alive) return;
      if (usageRes.status === 'fulfilled') {
        const r: any = usageRes.value;
        setEntries(r?.code === 0 ? (r.data.usage ?? []) : []);
      } else {
        setEntries([]);
      }
      if (activeRes.status === 'fulfilled') {
        const r: any = activeRes.value;
        setActiveIds(r?.code === 0 ? (r.data.active_skill_ids ?? []) : []);
        setConfigured(r?.code === 0 ? r.data.is_configured !== false : true);
      } else {
        setActiveIds([]);
      }
      setLoading(false);
    })();
    return () => { alive = false; };
  }, []);

  /** 合并本页涉及的所有 key（去重后的技能，按 key 顺序） */
  const matched = useMemo(() => {
    const keys = Array.isArray(featureKey) ? featureKey : [featureKey];
    const list = entries ?? [];
    return keys
      .map((k) => list.find((e) => e.key === k))
      .filter((e): e is SkillUsageEntry => Boolean(e));
  }, [entries, featureKey]);

  /** 去重后的技能清单（同一技能可能被多个 key 引用） */
  const skills = useMemo(() => {
    const seen = new Set<string>();
    const out: SkillUsageEntry['skills'] = [];
    for (const e of matched) {
      for (const sk of e.skills) {
        if (seen.has(sk.id)) continue;
        seen.add(sk.id);
        out.push(sk);
      }
    }
    return out;
  }, [matched]);

  const total = skills.length;
  const enabled = useMemo(() => {
    if (total === 0 || activeIds === null) return 0;
    if (!configured) return total; // 未配置时后端按默认全开
    const set = new Set(activeIds);
    return skills.filter((sk) => set.has(sk.id)).length;
  }, [skills, activeIds, configured, total]);

  /** 统一生成的提示文案：调用方不得自行拼接 */
  const title = useMemo(() => {
    if (total === 0) return tooltip;
    if (!configured) return `${tooltip} · ${SKILL_SETTINGS_DEFAULT_ALL}`;
    return `${tooltip} · 已启用 ${enabled}/${total}`;
  }, [tooltip, total, configured, enabled]);

  /** 唯一打开方式：发事件给全局面板 Host（不跳页，不存在第二套机制） */
  const openPanel = useCallback((skillId?: string) => {
    const ids = skillId ? [skillId] : (skills.length > 0 ? skills.map((sk) => sk.id) : undefined);
    openSkillPanel(ids, skillId, tooltip);
  }, [skills, tooltip]);

  const icon = loading ? <Spin size="small" /> : <SettingOutlined />;

  const renderButton = () => {
    if (variant === 'block') {
      return (
        <Button size={size} icon={icon} style={style} aria-label={title} data-skill-entry="1">
          {SKILL_SETTINGS}
        </Button>
      );
    }
    if (variant === 'composer') {
      return (
        <Badge count={enabled} size="small" offset={[-2, 2]} style={{ boxShadow: 'none' }}>
          <Button
            size={size}
            shape="circle"
            icon={icon}
            style={style}
            aria-label={title}
            data-skill-entry="1"
          />
        </Badge>
      );
    }
    /* C-11：header 形态带文字——孤零零一个齿轮与全局设置撞脸；
       文字用全站唯一名字 SKILL_SETTINGS，不再另起叫法。 */
    return (
      <Button
        size={size}
        type="text"
        icon={icon}
        /* 边角批1 第17项：顶栏窄宽时按钮整字保留，让标签条/面包屑先收缩 */
        style={{ whiteSpace: 'nowrap', flexShrink: 0, ...style }}
        aria-label={title}
        data-skill-entry="1"
      >
        {SKILL_SETTINGS}
      </Button>
    );
  };

  // 该功能没有登记技能：仍然打开同一个面板（列表里是全部技能），不跳页
  if (total === 0) {
    return (
      <Tooltip title={title}>
        <span onClick={() => openPanel()} style={{ display: 'inline-flex' }}>{renderButton()}</span>
      </Tooltip>
    );
  }

  // 单技能：直接打开该技能，不打断用户
  if (total === 1) {
    return (
      <Tooltip title={`${title}：${skills[0].display_name}`}>
        <span onClick={() => openPanel(skills[0].id)} style={{ display: 'inline-flex' }}>{renderButton()}</span>
      </Tooltip>
    );
  }

  // 多技能：下拉选择，仍然落在同一个面板里
  return (
    <Tooltip title={title}>
      <Dropdown
        trigger={['click']}
        menu={{
          items: skills.map((sk) => ({ key: sk.id, label: sk.display_name })),
          onClick: ({ key }) => openPanel(String(key)),
        }}
      >
        {renderButton()}
      </Dropdown>
    </Tooltip>
  );
};

export default SkillSettingButton;
