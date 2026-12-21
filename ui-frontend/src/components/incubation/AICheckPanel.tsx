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
import { aiGateStateOf, incubationContentFingerprint } from '@/utils/incubationGate';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

export type AiCheckUiState = 'idle' | 'pending' | 'passed' | 'failed' | 'unavailable';

interface AICheckPanelProps {
  project: IncubationProject;
  isDark: boolean;
  /** 检查状态上报（页面用于合并质量门：机械 + AI + 用户确认） */
  onStateChange?: (s: AiCheckUiState) => void;
  /** 结论落盘通道（ai_content.quality_gate，带指纹） */
  autoSave?: ReturnType<typeof useAutoSaveIncubation>;
}

export const AICheckPanel: React.FC<AICheckPanelProps> = ({ project, isDark: _isDark, onStateChange, autoSave }) => {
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

  // 直接刷新落在完成步时没人加载过卡池（loadAll 原本只由分类阶段的卡池面板触发），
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
    const persisted = (project.ai_content as Record<string, any> | undefined)?.quality_gate;
    if (persisted && typeof persisted === 'object') {
      setChecks(Array.isArray(persisted.checks) ? persisted.checks : []);
      setSummary(String(persisted.summary ?? ''));
      setCheckedAt(String(persisted.checked_at ?? ''));
      const gateState = aiGateStateOf(project);
      report(gateState === 'stale' ? 'idle' : gateState);
      return;
    }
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
  }, [poolLoaded, qualityRecords, project, report]);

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
      autoSave?.schedule(
        { ai_content: { quality_gate: { state: 'unavailable', fingerprint: incubationContentFingerprint(project), checked_at: new Date().toISOString() } } },
        { flush: true },
      );
      messageApi.warning('AI 质量检查失败（AI 服务不可用或超时），已跳过；可稍后重试');
      return;
    }
    if (res.degraded || res.passed === null || res.checks.length === 0) {
      // 解析失败/无检查项 = 无结论，按 unavailable 处理：不阻断建书，
      // 不落 failed 结论（此前当硬失败拦标记完成）
      report('unavailable');
      setChecks([]);
      setSummary(res.summary || '');
      autoSave?.schedule(
        { ai_content: { quality_gate: { state: 'unavailable', fingerprint: incubationContentFingerprint(project), checked_at: new Date().toISOString(), summary: res.summary } } },
        { flush: true },
      );
      messageApi.warning('AI 质检未得出结论（结果解析失败），已跳过不阻断；可重新检查');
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
    // 结论即时落盘（带内容指纹）：刷新恢复；改过内容指纹变，旧结论自动失效
    autoSave?.schedule(
      {
        ai_content: {
          quality_gate: {
            state: res.passed ? 'passed' : 'failed',
            fingerprint: incubationContentFingerprint(project),
            checked_at: at,
            summary: res.summary,
            checks: res.checks,
          },
        },
      },
      { flush: true },
    );
    messageApi.success(res.passed ? 'AI 质量检查通过' : 'AI 质量检查发现未通过项');
  }, [project, report, addQualityRecord, messageApi, autoSave]);

  const stateTag = (
    <Tag
      color={state === 'passed' ? 'green' : state === 'failed' ? 'red' : state === 'pending' ? 'blue' : 'default'}
      style={{ margin: 0, fontSize: 11 }}
    >
      {state === 'passed' ? '✓ AI 检查通过' : state === 'failed' ? '存在未通过项' : state === 'pending' ? '检查中…' : state === 'unavailable' ? '未评分 · AI 无结论（已跳过）' : '未执行'}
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
        检查维度：跨模块一致性 / 商业潜力 / 创新度 / 冲突检测。存在未通过项时门禁硬阻断：不能标记完成、创建正式作品或生成完整成稿，须按建议修改后重新检查。
        {checkedAt && (
          <span style={{ color: 'var(--ds-text-tertiary)' }}>
            {' '}上次检查 {checkedAt.replace('T', ' ').slice(0, 16)}
            {aiGateStateOf(project) === 'stale'
              ? '，内容已改动，旧结论已失效——请重新检查（失效结论不阻断也不冒充通过）。'
              : '，结论按当前内容判定。'}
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

      {state === 'unavailable' && (
        <Alert
          type="warning"
          showIcon
          style={{ marginTop: 8, borderRadius: 8, padding: '6px 12px', fontSize: 11.5 }}
          description={summary || '未评分：AI 质检未得出结论（结果解析失败或服务不可用），已跳过不阻断；这不等于检查通过，可重新检查。'}
        />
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
