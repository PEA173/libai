/**
 * AICheckPanel - 孵化完成质量门 · AI 检查（Phase 7）
 *
 * 挂在「孵化完成」阶段，承接机械检查之后的 AI 检查：
 * 跨模块一致性 / 商业潜力 / 创新度 / 冲突检测（后端 /incubate/quality-check）。
 * 状态（向上汇报给页面合并质量门）：
 * - idle：未执行（不阻断，提示建议先执行）；
 * - passed：AI 检查通过；
 * - failed：存在未通过项（阻断「标记孵化完成」）；
 * - unavailable：AI 服务不可用（不阻断，标记已跳过）。
 * 每次检查结果写入 QUALITY_RECORDS（质量检查记录表，可追溯）。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { App as AntdApp, Button, Tag, Alert } from 'antd';
import { RobotOutlined, CheckCircleFilled, CloseCircleFilled } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import { aiQualityCheck, type QualityCheckItem } from '@/api/incubate';
import { useCardPoolStore } from '@/stores/useCardPoolStore';

export type AiCheckUiState = 'idle' | 'pending' | 'passed' | 'failed' | 'unavailable';

interface AICheckPanelProps {
  project: IncubationProject;
  isDark: boolean;
  /** 检查状态上报（页面用于合并质量门：机械 + AI + 用户确认） */
  onStateChange?: (s: AiCheckUiState) => void;
}

export const AICheckPanel: React.FC<AICheckPanelProps> = ({ project, isDark: _isDark, onStateChange }) => {
  const { message: messageApi } = AntdApp.useApp();
  const [state, setState] = useState<AiCheckUiState>('idle');
  const [checking, setChecking] = useState(false);
  const [checks, setChecks] = useState<QualityCheckItem[]>([]);
  const [summary, setSummary] = useState('');
  const [checkedAt, setCheckedAt] = useState('');
  const addQualityRecord = useCardPoolStore((s) => s.addQualityRecord);
  const qualityRecords = useCardPoolStore((s) => s.qualityRecords);
  const poolLoaded = useCardPoolStore((s) => s.isLoaded);
  const loadPool = useCardPoolStore((s) => s.loadAll);
  const hydratedProjectIdRef = useRef<string | null>(null);

  // 直接刷新落在第 8 步时没人加载过卡池（loadAll 原本只由分类阶段的卡池面板触发），
  // 不补这一步，历史结论读不到，复原就是空的。
  useEffect(() => {
    if (!poolLoaded) void loadPool();
  }, [poolLoaded, loadPool]);

  const report = useCallback((s: AiCheckUiState) => {
    setState(s);
    onStateChange?.(s);
  }, [onStateChange]);

  /**
   * 上次 AI 检查的结论从 QUALITY_RECORDS 复原。
   * 不复原会出现：切个阶段再回来，面板写着「未执行」，而「标记孵化完成」仍被
   * 上一轮结论禁着（那份状态在父层）——用户面对的是一个没有任何解释的灰按钮。
   * 按 project_id 复原一次，切换项目时自动重新复原新项目的历史记录。
   */
  useEffect(() => {
    if (!poolLoaded) return;
    if (hydratedProjectIdRef.current === project.project_id) return;
    hydratedProjectIdRef.current = project.project_id;
    const last = qualityRecords
      .filter((r) => r.project_id === project.project_id && r.kind === 'ai')
      .sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0];
    if (!last) {
      setChecks([]);
      setSummary('');
      setCheckedAt('');
      report('idle');
      return;
    }
    setChecks(Array.isArray(last.checks) ? last.checks : []);
    setSummary(String(last.summary ?? ''));
    setCheckedAt(last.created_at);
    report(last.passed ? 'passed' : 'failed');
  }, [poolLoaded, qualityRecords, project.project_id, report]);

  const handleCheck = useCallback(async () => {
    setChecking(true);
    report('pending');
    const res = await aiQualityCheck(
      project.blueprint as unknown as Record<string, unknown>,
      project.stage_contents as unknown as Record<string, unknown>
    );
    setChecking(false);
    if (!res) {
      report('unavailable');
      messageApi.warning('AI 质量检查失败（AI 服务不可用或超时），已跳过；可稍后重试');
      return;
    }
    const at = new Date().toISOString();
    setChecks(res.checks);
    setSummary(res.summary);
    setCheckedAt(at);
    report(res.passed ? 'passed' : 'failed');
    void addQualityRecord({
      project_id: project.project_id,
      kind: 'ai',
      checks: res.checks,
      passed: res.passed,
      summary: res.summary,
    });
    messageApi.success(res.passed ? 'AI 质量检查通过' : 'AI 质量检查发现未通过项');
  }, [project, report, addQualityRecord, messageApi]);

  const stateTag = (
    <Tag
      color={state === 'passed' ? 'green' : state === 'failed' ? 'red' : state === 'pending' ? 'blue' : 'default'}
      style={{ margin: 0, fontSize: 11 }}
    >
      {state === 'passed' ? '✓ AI 检查通过' : state === 'failed' ? '存在未通过项' : state === 'pending' ? '检查中…' : state === 'unavailable' ? 'AI 不可用（已跳过）' : '未执行'}
    </Tag>
  );

  return (
    <div
      style={{
        borderRadius: 12,
        border: `1px solid ${
          state === 'passed'
            ? 'var(--ds-color-success-border)'
            : state === 'failed'
              ? 'var(--ds-color-error-border)'
              : 'var(--ds-border)'
        }`,
        background: 'var(--ds-surface)',
        padding: '14px 16px',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
        <RobotOutlined style={{ color: 'var(--ds-accent)' }} />
        <span style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--ds-text-primary)' }}>
          AI 质量检查
        </span>
        {stateTag}
        <span style={{ flex: 1 }} />
        <Button
          type="primary"
          size="small"
          icon={<RobotOutlined />}
          loading={checking}
          onClick={handleCheck}
          style={{ fontSize: 12 }}
        >
          {state === 'idle' || state === 'unavailable' ? '执行 AI 质量检查' : '重新检查'}
        </Button>
      </div>

      <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', marginBottom: 8 }}>
        检查维度：跨模块一致性 / 商业潜力 / 创新度 / 冲突检测。发现未通过项时给出修订建议，也可携带当前设定直接标记孵化完成或创建正式作品。
        {checkedAt && (
          <span style={{ color: 'var(--ds-text-tertiary)' }}>
            {' '}上次检查 {checkedAt.replace('T', ' ').slice(0, 16)}，结论按当时的内容判定——改过内容请重新检查。
          </span>
        )}
      </div>

      {checks.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {checks.map((c, i) => (
            <div
              key={i}
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: 8,
                fontSize: 12.5,
                color: 'var(--ds-text-primary)',
                background: 'var(--ds-surface-secondary)',
                borderRadius: 8,
                padding: '7px 10px',
              }}
            >
              {c.passed ? (
                <CheckCircleFilled style={{ color: 'var(--ds-success)', marginTop: 2 }} />
              ) : (
                <CloseCircleFilled style={{ color: 'var(--ds-error)', marginTop: 2 }} />
              )}
              <span style={{ flex: 1 }}>
                <b>{c.name}</b>
                {c.detail && <span style={{ display: 'block', fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 2 }}>{c.detail}</span>}
              </span>
            </div>
          ))}
          {summary && (
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>总评：{summary}</div>
          )}
        </div>
      )}

      {state === 'failed' && (
        <Alert
          type="warning"
          showIcon
          style={{ marginTop: 8, borderRadius: 8, padding: '6px 12px', fontSize: 11.5 }}
          description="存在未通过项：请先处理上方问题（可返回对应模块修改后重新检查），再标记孵化完成。"
        />
      )}
    </div>
  );
};

export default AICheckPanel;
