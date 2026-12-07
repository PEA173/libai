import React from 'react';
import {
  fetchPreferenceStatus,
  confirmPreference,
  rejectPreference,
  revokePreference,
  fetchPreferenceControl,
  setPreferenceControl,
  fetchProactiveDecision,
  fetchTransparency,
  type PreferenceDisplayItem,
  type PreferenceAsk,
  type PreferenceUnderstanding,
} from '../api/ai';

/**
 * 偏好控制区（渲染于现有记忆 Drawer 内部，非独立页面/导航）。
 * 五类严格区分：任务约束不展示为偏好；候选仅“待确认”；
 * 推断明确标记；质量状态透明；所有操作复用后端守卫。
 */
interface Props {
  isDark: boolean;
  textSecondary: string;
}

const PreferenceControlSection: React.FC<Props> = ({ isDark: _isDark, textSecondary }) => {
  const [active, setActive] = React.useState<PreferenceDisplayItem[]>([]);
  const [candidates, setCandidates] = React.useState<PreferenceDisplayItem[]>([]);
  const [asks, setAsks] = React.useState<PreferenceAsk[]>([]);
  const [understanding, setUnderstanding] = React.useState<PreferenceUnderstanding[]>([]);
  const [showWhy, setShowWhy] = React.useState(false);
  const [loading, setLoading] = React.useState(false);
  const [proactiveOn, setProactiveOn] = React.useState(true);
  const [askOn, setAskOn] = React.useState(true);
  const [previewQuery, setPreviewQuery] = React.useState('');
  const [previewText, setPreviewText] = React.useState<string | null>(null);
  const [transparency, setTransparency] = React.useState<Array<{ preference: string; reason: string }>>([]);
  const [showTransparency, setShowTransparency] = React.useState(false);

  const refresh = React.useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchPreferenceStatus();
      if (data.success) {
        setActive(Array.isArray(data.active) ? data.active : []);
        setCandidates(Array.isArray(data.candidates) ? data.candidates : []);
        setAsks(Array.isArray(data.asks) ? data.asks : []);
        setUnderstanding(Array.isArray(data.understanding) ? data.understanding : []);
      }
      const ctrl = await fetchPreferenceControl();
      if (ctrl.success && ctrl.control) {
        setProactiveOn(ctrl.control.proactive_enabled !== false);
        setAskOn(ctrl.control.ask_enabled !== false);
      }
    } catch {
      // 保持现有列表，不阻断助手主流程
    } finally {
      setLoading(false);
    }
  }, []);

  const toggleProactive = React.useCallback(async () => {
    // 服务端优先：先等服务端确认再更新展示，失败则保持旧状态并刷新为服务端真实值
    try {
      const res = await setPreferenceControl({ proactive_enabled: !proactiveOn });
      if (res.success && res.control) {
        setProactiveOn(res.control.proactive_enabled !== false);
        setAskOn(res.control.ask_enabled !== false);
      } else {
        await refresh();
      }
    } catch {
      await refresh();
    }
    await refresh();
  }, [proactiveOn, refresh]);

  const toggleAsk = React.useCallback(async () => {
    try {
      const res = await setPreferenceControl({ ask_enabled: !askOn });
      if (res.success && res.control) {
        setAskOn(res.control.ask_enabled !== false);
        setProactiveOn(res.control.proactive_enabled !== false);
      } else {
        await refresh();
      }
    } catch {
      await refresh();
    }
    await refresh();
  }, [askOn, refresh]);

  const runPreview = React.useCallback(async () => {
    if (!previewQuery.trim()) {
      setPreviewText(null);
      setTransparency([]);
      return;
    }
    try {
      const res = await fetchProactiveDecision({ query: previewQuery.trim() });
      if (!res.success) {
        setPreviewText('匹配预览失败');
        return;
      }
      const autoApplied = Array.isArray(res.auto_applied) ? res.auto_applied : [];
      const applied = autoApplied.map((a) => `已使用你的长期偏好：${a.key}=${a.value}`).join('；');
      setPreviewText(applied || '本次问题未匹配长期偏好，未套用');
      const tr = await fetchTransparency(previewQuery.trim());
      if (tr.success) setTransparency(Array.isArray(tr.not_applied) ? tr.not_applied : []);
    } catch {
      setPreviewText('匹配预览失败');
    }
  }, [previewQuery]);

  React.useEffect(() => {
    void refresh();
  }, [refresh]);

  const act = React.useCallback(async (fn: () => Promise<{ success: boolean }>) => {
    try {
      await fn();
    } catch {
      // 静默失败，由刷新保证状态真实
    } finally {
      await refresh();
    }
  }, [refresh]);

  const cardStyle: React.CSSProperties = {
    padding: '10px 12px', marginBottom: 8, borderRadius: 8,
    background: 'var(--ds-surface-subtle)',
    border: '1px solid var(--ds-border-default)',
  };
  const btnStyle: React.CSSProperties = {
    fontSize: 11, background: 'none', border: '1px solid var(--ds-border-default)',
    borderRadius: 4, cursor: 'pointer', padding: '2px 8px', marginLeft: 6,
  };

  return (
    <div style={{ marginBottom: 12 }} data-testid="pref-control-section">
      <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 8 }}>🎯 偏好控制</div>
      <div style={{ display: 'flex', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
        <button
          data-testid="pref-proactive-toggle"
          style={{ ...btnStyle, marginLeft: 0, color: proactiveOn ? 'var(--ds-status-success-fg)' : textSecondary, borderColor: proactiveOn ? 'var(--ds-status-success-border)' : 'var(--ds-border-default)' }}
          onClick={() => void toggleProactive()}
        >主动个性化：{proactiveOn ? '开' : '关'}</button>
        <button
          data-testid="pref-toggle-ask"
          style={{ ...btnStyle, color: askOn ? 'var(--ds-status-success-fg)' : textSecondary, borderColor: askOn ? 'var(--ds-status-success-border)' : 'var(--ds-border-default)' }}
          onClick={() => void toggleAsk()}
        >主动询问：{askOn ? '开' : '关'}</button>
      </div>
      {!proactiveOn && (
        <div style={{ fontSize: 11, color: textSecondary, marginBottom: 8 }}>主动个性化已关闭：不自动应用、不主动询问，已有记忆保留</div>
      )}
      <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
        <input
          value={previewQuery}
          onChange={(e) => setPreviewQuery(e.target.value)}
          placeholder="输入问题，预览偏好匹配"
          style={{ flex: 1, fontSize: 12, padding: '4px 8px', borderRadius: 4, border: '1px solid var(--ds-border-default)' }}
        />
        <button style={{ ...btnStyle, marginLeft: 0 }} onClick={() => void runPreview()}>预览</button>
      </div>
      {previewText !== null && (
        <div style={{ fontSize: 11, color: textSecondary, marginBottom: 4 }}>{previewText}</div>
      )}
      {transparency.length > 0 && (
        <div style={{ marginBottom: 8 }}>
          <button
            style={{ ...btnStyle, marginLeft: 0, color: textSecondary }}
            onClick={() => setShowTransparency((v) => !v)}
          >{showTransparency ? '收起未应用原因' : '查看未应用原因'}</button>
          {showTransparency && transparency.map((t, idx) => (
            <div key={`tr-${idx}`} style={{ fontSize: 11, color: textSecondary, marginTop: 4 }}>
              {t.preference}：{t.reason}
            </div>
          ))}
        </div>
      )}
      {loading && active.length === 0 && candidates.length === 0 && asks.length === 0 ? (
        <div style={{ fontSize: 12, color: textSecondary }}>加载偏好状态…</div>
      ) : (
        <>
          {active.map((p) => (
            <div key={`active-${p.key}-${p.value}`} style={cardStyle} data-testid={`pref-active-${p.key}-${p.value}`}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 12, fontWeight: 600 }}>✅ {p.display}：{p.key}={p.value}</span>
                <button
                  data-testid={`pref-revoke-${p.key}-${p.value}`}
                  style={{ ...btnStyle, color: 'var(--ds-status-error-fg)', borderColor: 'var(--ds-status-error-border)' }}
                  onClick={() => void act(() => revokePreference(p.key, p.value))}
                >撤销</button>
              </div>
              {p.quality && (
                <div style={{ fontSize: 11, color: textSecondary, marginTop: 4 }}>质量：{p.quality}</div>
              )}
            </div>
          ))}
          {candidates.map((c) => (
            <div key={`cand-${c.key}-${c.value}`} style={cardStyle} data-testid={`pref-candidate-${c.key}-${c.value}`}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 12, fontWeight: 600 }}>⏳ {c.display}：{c.key}={c.value}</span>
                <span>
                  <button
                    data-testid={`pref-confirm-${c.key}-${c.value}`}
                    style={{ ...btnStyle, color: 'var(--ds-status-success-fg)', borderColor: 'var(--ds-status-success-border)' }}
                    onClick={() => void act(() => confirmPreference(c.key, c.value))}
                  >确认</button>
                  <button
                    data-testid={`pref-reject-${c.key}-${c.value}`}
                    style={{ ...btnStyle, color: textSecondary }}
                    onClick={() => void act(() => rejectPreference(c.key, c.value))}
                  >拒绝</button>
                </span>
              </div>
              {c.reason && (
                <div style={{ fontSize: 11, color: textSecondary, marginTop: 4 }}>{c.reason}</div>
              )}
            </div>
          ))}
          {asks.map((a) => (
            <div key={`ask-${a.key}-${a.value}`} style={{ ...cardStyle, borderColor: 'var(--ds-status-warning-border)' }} data-testid={`pref-ask-card-${a.key}-${a.value}`}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 12, fontWeight: 600 }}>❓ {a.message}：{a.key}={a.value}</span>
                <span>
                  <button
                    data-testid={`pref-ask-confirm-${a.key}-${a.value}`}
                    style={{ ...btnStyle, color: 'var(--ds-status-success-fg)', borderColor: 'var(--ds-status-success-border)' }}
                    onClick={() => void act(() => confirmPreference(a.key, a.value))}
                  >确认</button>
                  <button
                    data-testid={`pref-ask-reject-${a.key}-${a.value}`}
                    style={{ ...btnStyle, color: textSecondary }}
                    onClick={() => void act(() => rejectPreference(a.key, a.value))}
                  >拒绝</button>
                </span>
              </div>
            </div>
          ))}
          {understanding.length > 0 && (
            <div style={{ marginTop: 4 }}>
              <button
                style={{ ...btnStyle, marginLeft: 0, color: textSecondary }}
                onClick={() => setShowWhy((v) => !v)}
              >{showWhy ? '收起' : '为什么这样理解我'}</button>
              {showWhy && understanding.map((u, idx) => (
                <div key={`why-${idx}`} style={{ fontSize: 11, color: textSecondary, marginTop: 4 }}>
                  [{u.label}] {u.text}
                </div>
              ))}
            </div>
          )}
          {active.length === 0 && candidates.length === 0 && asks.length === 0 && (
            <div style={{ fontSize: 12, color: textSecondary }}>暂无长期偏好与待确认候选</div>
          )}
        </>
      )}
    </div>
  );
};

export default PreferenceControlSection;
