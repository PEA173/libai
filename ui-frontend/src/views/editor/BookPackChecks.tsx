/**
 * BookPackChecks.tsx
 * 建书包结果的三组课堂检查渲染（番茄作家课堂接入 UI 尾巴）：
 * 包装检查 / 封面自查清单 / 验证期节点。
 * 后端字段：packaging_checks、cover_checklist、verification_milestone。
 * 无数据（undefined）不渲染对应组；包装无问题时简洁通过态。
 */
import { CheckCircleOutlined, ExclamationCircleOutlined } from '@ant-design/icons';

export interface PackagingIssue {
  level: string;
  rule: string;
  evidence: string;
  fix: string;
}

export interface VerificationMilestone {
  stage: string;
  message: string;
  next_words?: number | null;
  word_count?: number | null;
  gap_to_apply?: number | null;
  gap_to_auto?: number | null;
}

export interface BookPackChecksTheme {
  textPrimary: string;
  textSecondary: string;
  textTertiary: string;
  accent: string;
}

interface Props {
  packagingChecks?: PackagingIssue[] | null;
  coverChecklist?: string[] | null;
  verification?: VerificationMilestone | null;
  theme: BookPackChecksTheme;
  border: string;
}

const fmt = (n: number) => n.toLocaleString('zh-CN');

/** 规则名去掉内部证据等级标记，读起来是人话。 */
const cleanRule = (rule: string) => (rule || '').replace(/\s*\([A-Z]\)\s*$/, '').trim();

const levelLabel = (level: string) =>
  level === 'P0' ? '先改' : level === 'P1' ? '建议改' : '留意';

function SectionTitle({ children, theme }: { children: string; theme: BookPackChecksTheme }) {
  return (
    <div style={{ fontSize: 12, fontWeight: 600, color: theme.textPrimary, marginBottom: 6 }}>
      {children}
    </div>
  );
}

function verificationLines(v: VerificationMilestone): string[] {
  const wc = typeof v.word_count === 'number' ? v.word_count : null;
  const gapApply = typeof v.gap_to_apply === 'number' ? v.gap_to_apply : null;
  const gapAuto = typeof v.gap_to_auto === 'number' ? v.gap_to_auto : null;
  const daily = '申请前记得连 3 日日更 ≥4000 字，封面要用非模板的（含书名笔名、无遮挡）。';
  if (wc === null) {
    // 旧后端只有 message，原样显示并补日更提醒
    return [v.message, ...(v.stage === 'auto' ? [] : [daily])];
  }
  if (v.stage === 'auto') {
    return [`现在 ${fmt(wc)} 字，已过 15 万字，按课堂口径自动进入推荐验证期（平台规则可能调整，以后台为准）。`];
  }
  if (v.stage === 'apply') {
    return [
      `现在 ${fmt(wc)} 字，已过 8 万字，可以申请推荐验证期了。`,
      ...(gapAuto !== null && gapAuto > 0 ? [`距 15 万字自动进入还差 ${fmt(gapAuto)} 字。`] : []),
      daily,
    ];
  }
  return [
    `现在 ${fmt(wc)} 字${gapApply !== null ? `，还差 ${fmt(gapApply)} 字到 8 万字验证期申请节点` : ''}${gapAuto !== null ? `，距 15 万字自动进入还差 ${fmt(gapAuto)} 字` : ''}。`,
    daily,
  ];
}

export default function BookPackChecks({ packagingChecks, coverChecklist, verification, theme, border }: Props) {
  const hasPackaging = Array.isArray(packagingChecks);
  const coverItems = (coverChecklist ?? []).filter((s) => s && s.trim());
  if (!hasPackaging && coverItems.length === 0 && !verification) return null;

  const box: React.CSSProperties = {
    border: `1px solid ${border}`,
    borderRadius: 6,
    padding: '8px 10px',
    fontSize: 12,
    lineHeight: 1.7,
    color: theme.textSecondary,
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {hasPackaging && (
        <div>
          <SectionTitle theme={theme}>包装检查（书名 / 简介 / 标签）</SectionTitle>
          <div style={box}>
            {packagingChecks!.length === 0 ? (
              <span style={{ color: theme.textPrimary }}>
                <CheckCircleOutlined style={{ color: theme.accent, marginRight: 6 }} />
                没发现明显问题：书名长度、简介呼应和标签都过关。
              </span>
            ) : (
              packagingChecks!.map((it, i) => (
                <div key={i} style={{ marginBottom: i < packagingChecks!.length - 1 ? 6 : 0 }}>
                  <ExclamationCircleOutlined style={{ color: theme.accent, marginRight: 6 }} />
                  <span style={{ color: theme.textPrimary, fontWeight: 600 }}>
                    {levelLabel(it.level)} · {cleanRule(it.rule)}
                  </span>
                  {it.evidence ? <span>：{it.evidence}</span> : null}
                  {it.fix ? <div style={{ paddingLeft: 20 }}>建议：{it.fix}</div> : null}
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {coverItems.length > 0 && (
        <div>
          <SectionTitle theme={theme}>封面自查清单</SectionTitle>
          <div style={box}>
            {coverItems.map((item, i) => (
              <div key={i}>☐ {item}</div>
            ))}
            <div style={{ color: theme.textTertiary, fontSize: 11 }}>
              做封面时逐条对一遍，缩略图下读不出书名就放大书名、删元素。
            </div>
          </div>
        </div>
      )}

      {verification && (
        <div>
          <SectionTitle theme={theme}>验证期节点（番茄）</SectionTitle>
          <div style={box}>
            {verificationLines(verification).map((line, i) => (
              <div key={i}>{line}</div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
