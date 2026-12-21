import React, { useState, useEffect, useMemo } from 'react';
import {
  Button,
  Tag,
  Space,
  Spin,
  Progress,
  Collapse,
  Alert,
  message,
} from 'antd';
import {
  EyeOutlined,
  ReloadOutlined,
  CheckCircleOutlined,
  WarningOutlined,
  SoundOutlined,
  OrderedListOutlined,
  ThunderboltOutlined,
  CompassOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';
import { client } from '@/api/client';
import {
  applySafeFixes,
  collectSafeFixKinds,
  getCategoryLabel,
  runOfficialHardChecks,
  type OfficialHardCheckCategory,
  type OfficialHardCheckFixKind,
  type OfficialHardCheckSeverity,
} from '@/utils/officialHardChecks';
import EditorBottomDock from './components/EditorBottomDock';

export interface MicroAestheticDrawerProps {
  open: boolean;
  onClose: () => void;
  chapterTitle?: string;
  chapterContent: string;
  novelId?: string;
  chapterNo?: number;
  onJumpToExcerpt?: (excerpt: string) => void;
  onApplyPatch?: (originalText: string, replacementText: string) => boolean | void;
  /** 整章正文替换通道（一键修正可自动处理项时使用，缺失则回退到 onApplyPatch） */
  onReplaceContent?: (nextText: string) => void;
}

/** 官方硬检测分组展示顺序：高敏阻断优先 */
const HARD_CHECK_CATEGORY_ORDER: readonly OfficialHardCheckCategory[] = [
  'sensitive',
  'official',
  'platform',
];

const SEVERITY_TAG_META: Record<
  OfficialHardCheckSeverity,
  { color: string; label: string }
> = {
  critical: { color: 'red', label: '阻断' },
  warning: { color: 'orange', label: '提醒' },
  info: { color: 'blue', label: '建议' },
};

export const MicroAestheticDrawer: React.FC<MicroAestheticDrawerProps> = ({
  open,
  onClose,
  chapterTitle,
  chapterContent,
  novelId,
  chapterNo,
  onJumpToExcerpt,
  onApplyPatch,
  onReplaceContent,
}) => {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<any>(null);

  const hardCheckReport = useMemo(
    () => runOfficialHardChecks(open ? chapterContent || '' : ''),
    [chapterContent, open],
  );

  const storageKey = `aesthetic_whitelist_${novelId || 'default'}`;
  const [whitelist, setWhitelist] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(storageKey);
      return raw ? JSON.parse(raw) : [];
    } catch (e) {
      console.warn('[MicroAestheticDrawer] 读取白名单缓存失败:', e);
      return [];
    }
  });

  const fetchAuditWithWhitelist = async (activeWhitelist?: string[]) => {
    if (!chapterContent || !chapterContent.trim()) {
      message.info('当前章节正文为空，请先编写或生成正文内容');
      return;
    }
    setLoading(true);
    const wl = activeWhitelist ?? whitelist;
    try {
      const res: any = await client.post('/guard/aesthetic/inspect', {
        text: chapterContent,
        chapter_no: chapterNo || 1,
        novel_id: novelId,
        whitelist_patterns: wl,
      });
      const payload = res?.data?.data ?? res?.data;
      if ((res?.code === 0 || res?.data?.code === 0) && payload) {
        setResult(payload);
      } else {
        message.error('文字美学审读未返回有效数据');
      }
    } catch (err) {
      console.error('[MicroAestheticDrawer] 审读请求失败:', err);
      message.error('审读请求失败，请稍后重试');
    } finally {
      setLoading(false);
    }
  };

  const handleAddWhitelist = (word: string) => {
    const clean = word.replace(/[「」]/g, '').trim();
    if (!clean || whitelist.includes(clean)) return;
    const next = [...whitelist, clean];
    setWhitelist(next);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
    } catch (e) {
      console.warn('[MicroAestheticDrawer] 写入白名单缓存失败:', e);
    }
    message.success(`已将「${clean}」加入免检白名单，不再作为 AI 味误报`);
    fetchAuditWithWhitelist(next);
  };

  const handleRemoveWhitelist = (word: string) => {
    const next = whitelist.filter((w) => w !== word);
    setWhitelist(next);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
    } catch (e) {
      console.warn('[MicroAestheticDrawer] 更新白名单缓存失败:', e);
    }
    message.info(`已移除免检词「${word}」`);
    fetchAuditWithWhitelist(next);
  };

  const fetchAudit = () => fetchAuditWithWhitelist(whitelist);

  useEffect(() => {
    if (open && chapterContent) {
      fetchAuditWithWhitelist(whitelist);
    }
  }, [open]);

  const handleEliminateLeadingWord = (leadingWord: string, previewText: string) => {
    if (!onApplyPatch) return;
    const cleanPattern = new RegExp(`^([“"‘\'（(\\[\\s]*)${leadingWord}[，,]?\\s*`);
    if (cleanPattern.test(previewText)) {
      const replaced = previewText.replace(cleanPattern, '$1');
      onApplyPatch(previewText, replaced);
      message.success(`已一键去除段首套话「${leadingWord}」`);
    } else {
      const replaced = previewText.replace(leadingWord, '');
      onApplyPatch(previewText, replaced);
      message.success(`已一键去除套话词「${leadingWord}」`);
    }
  };

  /** 确定性排版修正：只清符号/补引号/接断行/拆长段，绝不改写正文措辞 */
  const handleApplyHardFix = (kinds: OfficialHardCheckFixKind[]) => {
    if (!chapterContent || kinds.length === 0) return;
    const nextText = applySafeFixes(chapterContent, kinds);
    if (nextText === chapterContent) {
      message.info('未产生可自动修正的变化，请按证据手工处理');
      return;
    }
    if (onReplaceContent) {
      onReplaceContent(nextText);
    } else if (onApplyPatch) {
      onApplyPatch(chapterContent, nextText);
    } else {
      message.warning('当前编辑器未接入正文替换通道，请手工修改');
      return;
    }
    message.success(`已完成 ${kinds.length} 类排版修正，正文文字未做任何改写`);
  };

  // P0-3：无数据不评分——后端 aesthetic_score 可为 null，禁止 ?? 100 冒充满分。
  const score: number | null =
    typeof result?.aesthetic_score === 'number' ? result.aesthetic_score : null;
  const scoreStatus =
    score === null ? 'normal' : score >= 85 ? 'success' : score >= 70 ? 'normal' : 'exception';
  const dialogueUnscored = result?.dialogue_analysis?.data_status !== 'ok';

  return (
    <EditorBottomDock
      dockId="micro-aesthetic"
      title={
        <Space>
          <EyeOutlined style={{ color: 'var(--ds-primary)' }} />
          <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)' }}>
            句段节奏调优
          </span>
          <Tag color="cyan">去AI八股文</Tag>
        </Space>
      }
      extra={
        <Button
          type="primary"
          size="small"
          icon={<ReloadOutlined />}
          loading={loading}
          onClick={fetchAudit}
        >
          重新审读
        </Button>
      }
      open={open}
      onClose={onClose}
      defaultHeight={380}
      bodyPadding="16px 20px"
    >
      {loading ? (
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: '60vh' }}>
          <Spin size="large" />
          <div style={{ marginTop: 16, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
            正在深度扫描角色台词同质化、连续句式同构与段首机械复现...
          </div>
        </div>
      ) : !result ? (
        <div style={{ textAlign: 'center', marginTop: 40, color: 'var(--ds-text-secondary)' }}>
          暂无审读数据，请点击右上角「重新审读」
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {/* 综合健康得分卡片 */}
          <div
            style={{
              padding: '16px 20px',
              borderRadius: 8,
              backgroundColor: 'var(--ds-bg-elevated)',
              border: '1px solid var(--ds-border-subtle)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div>
              <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>
                章节：《{chapterTitle || '未命名章节'}》
              </div>
              <div style={{ fontSize: 18, fontWeight: 700, marginTop: 4, color: 'var(--ds-text-primary)' }}>
                {score === null ? '句段节奏：数据不足，不评分' : `句段节奏参考分：${score} / 100`}
              </div>
              <div style={{ fontSize: 12, marginTop: 4, color: 'var(--ds-text-tertiary)', lineHeight: 1.6 }}>
                {score === null
                  ? '正文太短且无可比对白，测不准就不给分；写长一些或有两位以上角色对白后再看。'
                  : dialogueUnscored
                  ? '对白维度数据不足未评分，此为句式/段首两维的部分分（封顶 89），不能据此判断性格反差。'
                  : score >= 85
                  ? '未检出明显同模/撞车（启发式结论，不等于文笔优秀）'
                  : score >= 70
                  ? '存在局部AI同模排比或段首连环撞车，建议微调'
                  : '检测到显著的AI说明书体八股文特征，需重点消融'}
                <br />
                口径：启发式分，只测对白同质/句式同构/段首复现；与本地文风体检、AI 审稿分不同维度，不可直接比较，非过签预测。
              </div>
            </div>
            {score !== null ? (
              <Progress
                type="circle"
                percent={score}
                size={76}
                status={scoreStatus}
                format={(p) => `${p}分`}
              />
            ) : (
              <Tag>不评分</Tag>
            )}
          </div>

          {/* 用户免检白名单条目 */}
          {whitelist.length > 0 && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                flexWrap: 'wrap',
                padding: '8px 12px',
                borderRadius: 6,
                backgroundColor: 'var(--ds-bg-layout)',
                border: '1px solid var(--ds-border-subtle)',
              }}
            >
              <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)', fontWeight: 600 }}>
                免检白名单 ({whitelist.length})：
              </span>
              {whitelist.map((w) => (
                <Tag key={w} closable onClose={() => handleRemoveWhitelist(w)}>
                  {w}
                </Tag>
              ))}
            </div>
          )}

          {/* 官方硬检测：16 条平台过签硬规则（本地毫秒级，0 模型调用） */}
          <div
            style={{
              padding: '12px 16px',
              borderRadius: 8,
              backgroundColor: 'var(--ds-bg-elevated)',
              border: `1px solid ${hardCheckReport.criticalCount > 0 ? 'var(--ds-error)' : 'var(--ds-border-subtle)'}`,
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 12,
                flexWrap: 'wrap',
              }}
            >
              <Space size={6} wrap>
                <SafetyCertificateOutlined
                  style={{
                    color: hardCheckReport.criticalCount > 0 ? 'var(--ds-error)' : 'var(--ds-success)',
                  }}
                />
                <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)' }}>官方硬检测</span>
                <Tag color={hardCheckReport.pass ? 'green' : 'red'}>
                  {hardCheckReport.pass ? '无阻断项' : '阻断导出'}
                </Tag>
                {hardCheckReport.criticalCount > 0 && (
                  <Tag color="red">阻断 {hardCheckReport.criticalCount}</Tag>
                )}
                {hardCheckReport.warningCount > 0 && (
                  <Tag color="orange">提醒 {hardCheckReport.warningCount}</Tag>
                )}
                {hardCheckReport.infoCount > 0 && (
                  <Tag color="blue">建议 {hardCheckReport.infoCount}</Tag>
                )}
              </Space>
              {hardCheckReport.fixableCount > 0 && (
                <Button
                  size="small"
                  type="primary"
                  icon={<ThunderboltOutlined />}
                  onClick={() => handleApplyHardFix(collectSafeFixKinds(hardCheckReport))}
                >
                  一键修正可自动处理项（{hardCheckReport.fixableCount}）
                </Button>
              )}
            </div>

            {hardCheckReport.totalCount === 0 ? (
              <div style={{ marginTop: 10, fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                16 条官方硬检测全部通过：无装饰符号、无伪精确量化、无清单体、无引号缺失，未触及暗审高敏词。
              </div>
            ) : (
              <div style={{ marginTop: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
                {HARD_CHECK_CATEGORY_ORDER.map((category) => {
                  const list = hardCheckReport.issues.filter((issue) => issue.category === category);
                  if (list.length === 0) return null;
                  return (
                    <div key={category}>
                      <div
                        style={{
                          fontSize: 12,
                          fontWeight: 600,
                          color: 'var(--ds-text-secondary)',
                          marginBottom: 6,
                        }}
                      >
                        {getCategoryLabel(category)}（{list.length}）
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                        {list.map((issue, idx) => {
                          const fixKind =
                            issue.fixable && issue.fix ? issue.fix : null;
                          return (
                            <div
                              key={`${issue.code}-${issue.paragraph}-${idx}`}
                              style={{
                                padding: '8px 10px',
                                borderRadius: 6,
                                backgroundColor: 'var(--ds-bg-layout)',
                                border: '1px solid var(--ds-border-subtle)',
                              }}
                            >
                              <div
                                style={{
                                  display: 'flex',
                                  alignItems: 'center',
                                  justifyContent: 'space-between',
                                  gap: 8,
                                  flexWrap: 'wrap',
                                }}
                              >
                                <Space size={4} wrap style={{ flex: 1, minWidth: 220 }}>
                                  <Tag color={SEVERITY_TAG_META[issue.severity].color}>
                                    {SEVERITY_TAG_META[issue.severity].label}
                                  </Tag>
                                  <Tag>P{issue.paragraph}</Tag>
                                  <span
                                    style={{
                                      fontSize: 12,
                                      fontWeight: 600,
                                      color: 'var(--ds-text-primary)',
                                    }}
                                  >
                                    {issue.title}
                                  </span>
                                  <span style={{ fontSize: 12, color: 'var(--ds-error)' }}>
                                    {issue.evidence}
                                  </span>
                                </Space>
                                <Space size={4}>
                                  {onJumpToExcerpt && (
                                    <Button
                                      size="small"
                                      icon={<CompassOutlined />}
                                      onClick={() => onJumpToExcerpt(issue.excerpt)}
                                    >
                                      定位
                                    </Button>
                                  )}
                                  {fixKind && (
                                    <Button
                                      size="small"
                                      type="primary"
                                      icon={<ThunderboltOutlined />}
                                      onClick={() => handleApplyHardFix([fixKind])}
                                    >
                                      一键修正此类
                                    </Button>
                                  )}
                                </Space>
                              </div>
                              <div
                                style={{
                                  marginTop: 4,
                                  fontSize: 12,
                                  color: 'var(--ds-text-secondary)',
                                }}
                              >
                                证据：{issue.excerpt}
                              </div>
                              <div
                                style={{
                                  marginTop: 2,
                                  fontSize: 12,
                                  color: 'var(--ds-text-tertiary)',
                                }}
                              >
                                {issue.suggestion}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* 发现警告统计 */}
          {result.warnings && result.warnings.length > 0 ? (
            <Alert
              type={score === null || score >= 70 ? 'warning' : 'error'}
              showIcon
              icon={<WarningOutlined />}
              description={
                <div>
                  <strong style={{ fontSize: 13 }}>发现 {result.warnings.length} 处微观文字美学优化点</strong>
                  <ul style={{ margin: '8px 0 0 0', paddingLeft: 20 }}>
                    {result.warnings.map((w: string, idx: number) => {
                      const match = w.match(/「(.*?)」/);
                      return (
                        <li key={idx} style={{ fontSize: 12, marginBottom: 6, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                          <span>{w}</span>
                          {match && match[1] && (
                            <Button
                              size="small"
                              type="link"
                              style={{ padding: '0 4px', height: 'auto', fontSize: 12 }}
                              onClick={() => handleAddWhitelist(match[1])}
                            >
                              免检「{match[1]}」
                            </Button>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                </div>
              }
            />
          ) : (
            <Alert
              type="success"
              showIcon
              icon={<CheckCircleOutlined />}
              description={
                <div>
                  <strong style={{ fontSize: 13 }}>未检测到微观美学缺陷</strong>
                  <div style={{ marginTop: 4, fontSize: 12 }}>
                    {dialogueUnscored
                      ? '句式/段首未检出问题；对白数据不足，该维未评分，不能据此判断性格反差。'
                      : '本章未发现对白千人一面、句式同构排比或段首撞车（启发式未检出，不等于行文质感优秀）。'}
                  </div>
                </div>
              }
            />
          )}

          {/* 核心建议 */}
          {result.actionable_suggestions && result.actionable_suggestions.length > 0 && (
            <div
              style={{
                padding: '12px 16px',
                borderRadius: 8,
                backgroundColor: 'var(--ds-bg-layout)',
                border: '1px solid var(--ds-border-subtle)',
              }}
            >
              <div style={{ fontSize: 13, fontWeight: 600, display: 'flex', alignItems: 'center', gap: 6, color: 'var(--ds-primary)' }}>
                <ThunderboltOutlined />
                去AI腔消融落地建议
              </div>
              <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
                {result.actionable_suggestions.map((sug: string, idx: number) => (
                  <div key={idx} style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.5 }}>
                    • {sug}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 折叠详情：三大专项审读 */}
          <Collapse
            defaultActiveKey={['syntax', 'echo', 'dialogue']}
            style={{ backgroundColor: 'var(--ds-bg-elevated)', border: '1px solid var(--ds-border-subtle)' }}
            items={[
              {
                key: 'dialogue',
                label: (
                  <Space>
                    <SoundOutlined style={{ color: 'var(--ds-primary)' }} />
                    <span style={{ fontWeight: 600 }}>角色对白声音反差分析</span>
                    {dialogueUnscored ? (
                      <Tag>对白数据不足 · 不评分</Tag>
                    ) : (
                      <Tag color={result.dialogue_analysis?.warnings?.length > 0 ? 'orange' : 'green'}>
                        {result.dialogue_analysis?.warnings?.length > 0 ? '口吻偏向雷同' : '未检出口吻雷同'}
                      </Tag>
                    )}
                  </Space>
                ),
                children: (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                      抓取到有效说话人 {result.dialogue_analysis?.active_character_count || 0} 位，总对白 {result.dialogue_analysis?.dialogue_total || 0} 句。
                    </div>
                    {result.dialogue_analysis?.pair_comparisons?.length > 0 ? (
                      result.dialogue_analysis.pair_comparisons.map((pair: any, idx: number) => (
                        <div
                          key={idx}
                          style={{
                            padding: '8px 12px',
                            borderRadius: 6,
                            backgroundColor: 'var(--ds-bg-layout)',
                            border: '1px solid var(--ds-border-subtle)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                          }}
                        >
                          <div>
                            <span style={{ fontWeight: 600, fontSize: 13, color: 'var(--ds-text-primary)' }}>
                              「{pair.speaker_a}」 vs 「{pair.speaker_b}」
                            </span>
                            <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
                              {pair.is_homogenous ? '句长与语气词分布雷同，缺乏个性差异' : '句长与标点反差鲜明，性格辨识度好'}
                            </div>
                          </div>
                          <Tag color={pair.is_homogenous ? 'red' : 'green'}>
                            相似度 {pair.similarity_percentage}%
                          </Tag>
                        </div>
                      ))
                    ) : (
                      <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                        对白数据不足（需两位以上角色各至少 2 句可归属台词），本维不评分，不判断性格反差。
                      </div>
                    )}
                  </div>
                ),
              },
              {
                key: 'syntax',
                label: (
                  <Space>
                    <OrderedListOutlined style={{ color: 'var(--ds-primary)' }} />
                    <span style={{ fontWeight: 600 }}>连续句式同构排比检测</span>
                    <Tag color={result.syntax_analysis?.isomorphic_clusters?.length > 0 ? 'red' : 'green'}>
                      同构率 {result.syntax_analysis?.isomorphism_rate || 0}%
                    </Tag>
                  </Space>
                ),
                children: (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    {result.syntax_analysis?.isomorphic_clusters?.length > 0 ? (
                      result.syntax_analysis.isomorphic_clusters.map((c: any, idx: number) => (
                        <div
                          key={idx}
                          style={{
                            padding: '10px 12px',
                            borderRadius: 6,
                            backgroundColor: 'var(--ds-bg-layout)',
                            border: '1px solid var(--ds-border-subtle)',
                          }}
                        >
                          <div style={{ fontWeight: 600, fontSize: 12, color: 'var(--ds-error)' }}>
                            第 {c.start_para} 至 {c.end_para} 段句式同模（连续 {c.clause_pattern} 分句排比）
                          </div>
                          <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 4 }}>
                            {c.paragraphs.map((p: any) => (
                              <div
                                key={p.para}
                                style={{
                                  display: 'flex',
                                  justifyContent: 'space-between',
                                  alignItems: 'center',
                                  padding: '4px 6px',
                                  borderLeft: '2px solid var(--ds-border-subtle)',
                                  background: 'var(--ds-bg-container)',
                                  borderRadius: 4,
                                }}
                              >
                                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', flex: 1, paddingRight: 8 }}>
                                  <span style={{ color: 'var(--ds-primary)', fontWeight: 600 }}>P{p.para}: </span>
                                  {p.preview}
                                </div>
                                {onJumpToExcerpt && (
                                  <Button
                                    size="small"
                                    icon={<CompassOutlined />}
                                    onClick={() => onJumpToExcerpt(p.preview)}
                                  >
                                    定位
                                  </Button>
                                )}
                              </div>
                            ))}
                          </div>
                        </div>
                      ))
                    ) : (
                      <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                        未发现连续 3 段句法同模排比，长短句韵律交错自然。
                      </div>
                    )}
                  </div>
                ),
              },
              {
                key: 'echo',
                label: (
                  <Space>
                    <EyeOutlined style={{ color: 'var(--ds-primary)' }} />
                    <span style={{ fontWeight: 600 }}>段首连环撞车与套话统计</span>
                    <Tag color={result.leading_echo_analysis?.leading_echo_clusters?.length > 0 ? 'volcano' : 'green'}>
                      撞车群组 {result.leading_echo_analysis?.leading_echo_clusters?.length || 0}
                    </Tag>
                  </Space>
                ),
                children: (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    {result.leading_echo_analysis?.leading_echo_clusters?.map((group: any, idx: number) => (
                      <div
                        key={idx}
                        style={{
                          padding: '10px 12px',
                          borderRadius: 6,
                          backgroundColor: 'var(--ds-bg-layout)',
                          border: '1px solid var(--ds-border-subtle)',
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <div style={{ fontWeight: 600, fontSize: 12, color: 'var(--ds-warning)' }}>
                            连续 {group.repeat_count} 段以「{group.prefix}...」起笔 (第 {group.paras.join(', ')} 段)
                          </div>
                          <Button
                            size="small"
                            type="link"
                            style={{ fontSize: 11, padding: 0, height: 'auto' }}
                            onClick={() => handleAddWhitelist(group.prefix)}
                          >
                            免检「{group.prefix}」
                          </Button>
                        </div>
                        <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 4 }}>
                          {group.details.map((d: any) => (
                            <div
                              key={d.para}
                              style={{
                                display: 'flex',
                                justifyContent: 'space-between',
                                alignItems: 'center',
                                padding: '4px 6px',
                                borderLeft: '2px solid var(--ds-border-subtle)',
                                background: 'var(--ds-bg-container)',
                                borderRadius: 4,
                              }}
                            >
                              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', flex: 1, paddingRight: 8 }}>
                                <span style={{ color: 'var(--ds-primary)', fontWeight: 600 }}>P{d.para}: </span>
                                {d.preview}
                              </div>
                              <Space size={4}>
                                {onJumpToExcerpt && (
                                  <Button
                                    size="small"
                                    icon={<CompassOutlined />}
                                    onClick={() => onJumpToExcerpt(d.preview)}
                                  >
                                    定位
                                  </Button>
                                )}
                                {onApplyPatch && (
                                  <Button
                                    size="small"
                                    type="primary"
                                    icon={<ThunderboltOutlined />}
                                    onClick={() => handleEliminateLeadingWord(group.prefix, d.preview)}
                                  >
                                    一键去套话
                                  </Button>
                                )}
                              </Space>
                            </div>
                          ))}
                        </div>
                      </div>
                    ))}
                    {Object.keys(result.leading_echo_analysis?.abnormal_freq_openers || {}).length > 0 && (
                      <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 4 }}>
                        高频套话起首汇总：
                        {Object.entries(result.leading_echo_analysis.abnormal_freq_openers).map(([w, cnt]: any) => (
                          <Tag key={w} color="default" style={{ marginLeft: 6 }}>
                            {w}: {cnt}次
                          </Tag>
                        ))}
                      </div>
                    )}
                  </div>
                ),
              },
            ]}
          />
        </div>
      )}
    </EditorBottomDock>
  );
};
