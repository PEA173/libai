/**
 * ImportAutoCompleteModal.tsx — 一键从正文补全（导入书设定库自动补全，单一入口弹窗）。
 *
 * 三步：本地零 token 粗扫（候选人名/地名 + 精抽预算）→ 作者勾选同意把抽样正文
 * 节选送模型（正文不自动进模型，未勾选按钮禁用、后端同样拒绝）→ 模型分段精抽
 * 预览（不落库）→ 逐项勾选确认后单事务入库，回报完整度前后对比。
 * 失败/部分失败明示，不假成功；取消精抽只是断开等待，后台可能跑完但不会入库。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, Checkbox, Modal, Spin, Tag, Typography } from 'antd';
import { novelApi } from '@/api/novel';

const { Text } = Typography;

type Phase = 'coarse' | 'consent' | 'extracting' | 'preview' | 'applying' | 'done' | 'error';

const GROUPS: Array<{ key: string; label: string; title: (it: any) => string; sub?: (it: any) => string }> = [
  { key: 'characters', label: '人物', title: (it) => it.name, sub: (it) => [it.identity, it.faction, it.personality].filter(Boolean).join(' · ') },
  { key: 'relationships', label: '人物关系', title: (it) => `${it.source} —${it.relation_type || '关联'}→ ${it.target}`, sub: (it) => it.description || '' },
  { key: 'locations', label: '地点', title: (it) => it.name, sub: (it) => it.description || '' },
  { key: 'events', label: '时间线事件', title: (it) => it.title, sub: (it) => [it.time_label, it.description].filter(Boolean).join(' · ') },
  { key: 'foreshadowings', label: '伏笔', title: (it) => it.title, sub: (it) => it.description || '' },
  { key: 'world_settings', label: '世界观设定', title: (it) => it.name, sub: (it) => it.description || it.content || '' },
];

export interface ImportAutoCompleteModalProps {
  novelId: string;
  open: boolean;
  onClose: () => void;
  /** 入库成功后通知外层刷新完整度/资料树 */
  onApplied: () => void;
}

export default function ImportAutoCompleteModal({ novelId, open, onClose, onApplied }: ImportAutoCompleteModalProps) {
  const [phase, setPhase] = useState<Phase>('coarse');
  const [coarse, setCoarse] = useState<any>(null);
  const [deep, setDeep] = useState<any>(null);
  const [applied, setApplied] = useState<any>(null);
  const [error, setError] = useState<string>('');
  const [consent, setConsent] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [selected, setSelected] = useState<Record<string, Set<number>>>({});
  const abortRef = useRef<AbortController | null>(null);
  const runRef = useRef(0);

  const startCoarse = useCallback(async () => {
    const run = ++runRef.current;
    setPhase('coarse'); setError(''); setConsent(false); setDeep(null); setApplied(null);
    try {
      const data = await novelApi.autoCompleteCoarseScan(String(novelId));
      if (runRef.current !== run) return;
      setCoarse(data);
      setPhase('consent');
    } catch (e: any) {
      if (runRef.current !== run) return;
      setError(e?.response?.data?.detail || e?.message || '本地粗扫失败');
      setPhase('error');
    }
  }, [novelId]);

  useEffect(() => {
    if (open) void startCoarse();
    return () => { runRef.current += 1; abortRef.current?.abort(); };
  }, [open, startCoarse]);

  useEffect(() => {
    if (phase !== 'extracting') return;
    setElapsed(0);
    const t = setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, [phase]);

  const startDeep = async () => {
    if (!consent) return;
    const run = runRef.current;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setPhase('extracting'); setError('');
    try {
      const data = await novelApi.autoCompleteDeepExtract(String(novelId), {
        confirmSendText: true,
        signal: ctrl.signal,
      } as any);
      if (runRef.current !== run) return;
      if (!data?.success) {
        setError(data?.error || '深度精抽未成功');
        setDeep(data);
        setPhase('error');
        return;
      }
      setDeep(data);
      const sel: Record<string, Set<number>> = {};
      for (const g of GROUPS) {
        sel[g.key] = new Set((data.preview?.[g.key] || []).map((_: any, i: number) => i));
      }
      setSelected(sel);
      setPhase('preview');
    } catch (e: any) {
      if (runRef.current !== run) return;
      if (e?.name === 'CanceledError' || e?.code === 'ERR_CANCELED') {
        setError('已取消等待。后台抽取可能仍会跑完，但结果不会入库；需要时重新开始即可。');
        setPhase('error');
        return;
      }
      setError(e?.response?.data?.detail || e?.message || '深度精抽失败');
      setPhase('error');
    }
  };

  const apply = async () => {
    if (!deep?.preview_id) return;
    setPhase('applying'); setError('');
    try {
      const selections: Record<string, number[]> = {};
      for (const g of GROUPS) selections[g.key] = Array.from(selected[g.key] || []);
      const data = await novelApi.autoCompleteApply(String(novelId), {
        previewId: deep.preview_id,
        selections,
      });
      setApplied(data);
      setPhase('done');
      onApplied();
      window.dispatchEvent(new CustomEvent('novel-entities-changed', { detail: { novelId } }));
    } catch (e: any) {
      setError(e?.response?.data?.detail || e?.message || '入库失败');
      setPhase('error');
    }
  };

  const toggle = (key: string, idx: number, checked: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev[key] || []);
      if (checked) next.add(idx); else next.delete(idx);
      return { ...prev, [key]: next };
    });
  };

  const est = coarse?.deep_extract_estimate;
  const totalSelected = GROUPS.reduce((n, g) => n + (selected[g.key]?.size || 0), 0);

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title="一键从正文补全设定"
      width={720}
      destroyOnHidden
      footer={
        phase === 'consent' ? (
          <>
            <Button onClick={onClose}>先不补</Button>
            <Button type="primary" disabled={!consent} data-testid="auto-complete-start-deep" onClick={() => void startDeep()}>
              同意并开始精抽
            </Button>
          </>
        ) : phase === 'extracting' ? (
          <Button danger data-testid="auto-complete-cancel" onClick={() => abortRef.current?.abort()}>
            取消等待
          </Button>
        ) : phase === 'preview' ? (
          <>
            <Button onClick={onClose}>先不入库</Button>
            <Button type="primary" disabled={totalSelected === 0} data-testid="auto-complete-apply" onClick={() => void apply()}>
              确认入库所选 {totalSelected} 项
            </Button>
          </>
        ) : phase === 'error' ? (
          <>
            <Button onClick={onClose}>关闭</Button>
            <Button type="primary" onClick={() => void startCoarse()}>重新开始</Button>
          </>
        ) : (
          <Button type="primary" onClick={onClose} disabled={phase === 'coarse' || phase === 'applying'}>
            {phase === 'done' ? '完成' : '关闭'}
          </Button>
        )
      }
    >
      {phase === 'coarse' && (
        <div style={{ textAlign: 'center', padding: 24 }}>
          <Spin description="本地粗扫全书中（不调模型、零 token）…" />
        </div>
      )}

      {phase === 'consent' && coarse && (
        <div data-testid="auto-complete-consent">
          <Text style={{ display: 'block', marginBottom: 8 }}>
            已粗扫 {coarse.chapters_scanned} 章（约 {Math.round((coarse.total_chars || 0) / 10000)} 万字）：
            候选人物 {coarse.characters?.length || 0} 名、候选地点 {coarse.locations?.length || 0} 个，
            其中已在设定库的会标注、入库时不重复建。
          </Text>
          {est && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 10 }}
              message={`深度精抽预计：抽样 ${est.sampled_chapter_count}/${est.total_chapters} 章、分 ${est.segment_count} 段，预计消耗约 ${est.estimated_total_tokens?.toLocaleString()} token（输入约 ${est.estimated_input_tokens?.toLocaleString()}）。实际消耗以跑完回报为准。`}
            />
          )}
          <Checkbox
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
            data-testid="auto-complete-consent-checkbox"
          >
            我同意把抽样章节的正文节选发送给当前配置的模型做设定精抽（只这一次；正文默认不会自动进模型）
          </Checkbox>
          <Text type="secondary" style={{ display: 'block', marginTop: 8, fontSize: 12 }}>
            精抽结果先出预览、逐项勾选确认才入库，不会直接改你的设定库，更不会改正文。
          </Text>
        </div>
      )}

      {phase === 'extracting' && (
        <div style={{ textAlign: 'center', padding: 24 }} data-testid="auto-complete-extracting">
          <Spin description={`模型分段精抽中…已等 ${elapsed} 秒`} />
          <Text type="secondary" style={{ display: 'block', marginTop: 10, fontSize: 12 }}>
            全书分段抽取通常要几分钟。取消只是断开等待，后台可能跑完但不会入库。
          </Text>
        </div>
      )}

      {phase === 'preview' && deep && (
        <div data-testid="auto-complete-preview" style={{ maxHeight: '55vh', overflow: 'auto' }}>
          {deep.warning && <Alert type="warning" showIcon message={deep.warning} style={{ marginBottom: 10 }} />}
          <Text style={{ display: 'block', marginBottom: 8 }}>
            精抽完成（{deep.segments_succeeded}/{deep.segments_total} 段成功，
            实际消耗约 {deep.token_usage?.total_tokens?.toLocaleString()} token
            {deep.token_usage?.estimated ? '，含估算' : ''}）。勾选要入库的项，已在库里的入库时会合并补全、不重复建：
          </Text>
          {GROUPS.map((g) => {
            const items: any[] = deep.preview?.[g.key] || [];
            if (!items.length) return null;
            return (
              <div key={g.key} style={{ marginBottom: 12 }}>
                <Text strong>
                  {g.label}（{items.length}）
                </Text>
                <Button
                  size="small"
                  type="link"
                  onClick={() => setSelected((p) => ({ ...p, [g.key]: new Set(items.map((_, i) => i)) }))}
                >
                  全选
                </Button>
                <Button size="small" type="link" onClick={() => setSelected((p) => ({ ...p, [g.key]: new Set() }))}>
                  全不选
                </Button>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 4 }}>
                  {items.map((it, i) => (
                    <Checkbox
                      key={i}
                      checked={selected[g.key]?.has(i) || false}
                      onChange={(e) => toggle(g.key, i, e.target.checked)}
                    >
                      <Text>{g.title(it)}</Text>
                      {it.already_exists && <Tag style={{ marginLeft: 6 }}>已在库·补全</Tag>}
                      {g.sub?.(it) && (
                        <Text type="secondary" style={{ fontSize: 12 }}> — {g.sub(it)}</Text>
                      )}
                    </Checkbox>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {phase === 'applying' && (
        <div style={{ textAlign: 'center', padding: 24 }}>
          <Spin description="入库中…" />
        </div>
      )}

      {phase === 'done' && applied && (
        <div data-testid="auto-complete-done">
          <Alert
            type="success"
            showIcon
            message={`补全完成：设定库完整度 ${applied.completeness_before?.overall_score ?? applied.completeness_before?.overallScore ?? '?'}% → ${applied.completeness_after?.overall_score ?? applied.completeness_after?.overallScore ?? '?'}%`}
            description={
              `新增人物 ${applied.applied?.characters_inserted ?? 0}、补全人物 ${applied.applied?.characters_enriched ?? 0}、` +
              `关系 ${applied.applied?.relationships_inserted ?? 0}、地点 ${applied.applied?.locations_inserted ?? 0}、` +
              `事件 ${applied.applied?.events_inserted ?? 0}、伏笔 ${applied.applied?.foreshadowings_inserted ?? 0}、` +
              `世界观 ${applied.applied?.world_settings_inserted ?? 0}；跳过重复 ${applied.applied?.skipped_duplicates ?? 0}。正文未改动。`
            }
          />
        </div>
      )}

      {phase === 'error' && (
        <Alert type="error" showIcon data-testid="auto-complete-error" message="补全没跑成（没有假装成功）" description={error} />
      )}
    </Modal>
  );
}
