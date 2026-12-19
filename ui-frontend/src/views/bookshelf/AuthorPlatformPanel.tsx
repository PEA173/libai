/**
 * 番茄小说作家平台面板
 *
 * 按照番茄作家平台官网排版：
 * - 左侧导航栏（工作台/作品管理/数据统计/收益分析/互动管理）
 * - 顶部用户信息（头像、笔名）
 * - 主内容区（工作台/作品管理/数据统计/收益分析/互动管理）
 */

import React, { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import { Card, Row, Col, Tag, Button, Space, Typography, Statistic, Spin, Alert, Empty, Tooltip, Avatar, List, Modal, message } from 'antd';
import {
  UserOutlined,
  BookOutlined,
  ReloadOutlined,
  LikeOutlined,
  DollarOutlined,
  LoginOutlined,
  CheckCircleOutlined,
  DashboardOutlined,
  BarChartOutlined,
  WalletOutlined,
  MessageOutlined,
  CalendarOutlined,
  EditOutlined,
  PlusOutlined,
  KeyOutlined,
} from '@ant-design/icons';
import {
  getAuthorUserInfo,
  getAuthorWorks,
  getAuthorDashboard,
  getAuthorIncome,
  getAuthorComments,
  getAuthorFans,
  getAuthorPraise,
  getMessageCount,
  getBookCommentCounts,
  clearAuthorCache,
  startBrowserLogin,
  getLoginStatus,
  cancelBrowserLogin,
} from '../../api/downloader';
import CookiePanel from '../../components/downloader/CookiePanel';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { openBrowserTabInApp } from '@/components/browser/shellNewTab';
import { bookCoverSrc } from '@/utils/cover';

const { Text } = Typography;

interface AuthorUserInfo {
  author_name: string;
  avatar_url: string;
  level: number;
  level_name?: string;
  real_name: string;
}

interface AuthorWork {
  work_id: string;
  title: string;
  cover_url?: string;
  score?: string;
  rank_desc?: string;
  status: string;
  word_count: number;
  read_count: number;
  fan_count: number;
  revenue: number;
  comment_count?: number;
  daily_date?: string;
  daily_read?: number;
  reading_count?: number;
  daily_total_income?: number;
  daily_read_income?: number;
  monthly_label?: string;
  monthly_fee?: number;
  monthly_fanqie_income?: number;
  total_fee?: number;
  income_available?: boolean;
}

interface AuthorDashboard {
  total_read: number;
  total_fan: number;
  total_revenue: number;
  today_read: number;
  today_revenue: number;
  word_count: number;
  creation_days: number;
  update_time: string;
}

interface IncomeData {
  total_income: number;
  contract_type: number;
  compensation_total: number;
  monthly_income: Array<{
    month: string;
    total: number;
    detail: {
      novel_app_fee: number;
      douyin_fee: number;
      buyout_fee: number;
    };
  }>;
}

interface MessageCount {
  comment_count: number;
  like_count: number;
  fans_count: number;
  other_count: number;
}

interface CommentData {
  post_id: string;
  content: string;
  user_name: string;
  create_time: string;
  like_count: number;
  reply_count: number;
}

interface FanData {
  user_id: string;
  user_name: string;
  avatar: string;
  fans_level: number;
  fans_name: string;
  follow_time: string;
}

interface PraiseData {
  user_name: string;
  content: string;
  gift_name: string;
  gift_count: number;
  create_time: string;
}

// 左侧导航菜单项
const MENU_ITEMS = [
  { key: 'workspace', icon: <DashboardOutlined />, label: '工作台' },
  { key: 'works', icon: <BookOutlined />, label: '作品管理' },
  { key: 'data', icon: <BarChartOutlined />, label: '数据统计' },
  { key: 'revenue', icon: <WalletOutlined />, label: '收益分析' },
  { key: 'interaction', icon: <MessageOutlined />, label: '互动管理' },
];

const AUTHOR_SNAPSHOT_KEY = 'fanqie_author_platform_snapshot_v1';

interface AuthorSnapshot {
  userInfo: AuthorUserInfo | null;
  works: AuthorWork[];
  dashboard: AuthorDashboard | null;
  income: IncomeData | null;
  messageCount: MessageCount | null;
  savedAt: number;
}

function readAuthorSnapshot(): AuthorSnapshot | null {
  try {
    const raw = localStorage.getItem(AUTHOR_SNAPSHOT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as AuthorSnapshot;
    if (parsed && parsed.userInfo?.author_name) return parsed;
  } catch {
    // 忽略损坏缓存
  }
  return null;
}

function writeAuthorSnapshot(snap: AuthorSnapshot) {
  try {
    localStorage.setItem(AUTHOR_SNAPSHOT_KEY, JSON.stringify(snap));
  } catch {
    // 忽略存储满
  }
}

const AuthorPlatformPanel: React.FC = () => {
  const { theme: currentTheme } = useSettingsStore();
  const isDark = currentTheme === 'dark';
  const initialSnap = useMemo(() => readAuthorSnapshot(), []);
  const [loading, setLoading] = useState(false);
  const [userInfo, setUserInfo] = useState<AuthorUserInfo | null>(initialSnap?.userInfo ?? null);
  const [works, setWorks] = useState<AuthorWork[]>(initialSnap?.works ?? []);
  const [dashboard, setDashboard] = useState<AuthorDashboard | null>(initialSnap?.dashboard ?? null);
  const [income, setIncome] = useState<IncomeData | null>(initialSnap?.income ?? null);
  const [messageCount, setMessageCount] = useState<MessageCount | null>(initialSnap?.messageCount ?? null);
  const [comments, setComments] = useState<CommentData[]>([]);
  const [fans, setFans] = useState<FanData[]>([]);
  const [praises, setPraises] = useState<PraiseData[]>([]);
  const [selectedBookId, setSelectedBookId] = useState<string>(initialSnap?.works?.[0]?.work_id ?? '');
  const [error, setError] = useState<string | null>(null);
  const [activeMenu, setActiveMenu] = useState('workspace');
  const [cookieModalOpen, setCookieModalOpen] = useState(false);

  // 登录状态
  const [loginStatus, setLoginStatus] = useState<'idle' | 'waiting' | 'success' | 'error' | 'cancelled'>('idle');
  const [loginMessage, setLoginMessage] = useState('');
  const loginPollingRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // 清除登录轮询
  const clearLoginPolling = useCallback(() => {
    if (loginPollingRef.current) {
      clearInterval(loginPollingRef.current);
      loginPollingRef.current = null;
    }
  }, []);

  // 组件卸载时清除轮询
  useEffect(() => {
    return () => clearLoginPolling();
  }, [clearLoginPolling]);

  // 如果已登录，重置登录状态
  useEffect(() => {
    if (userInfo?.author_name && loginStatus === 'waiting') {
      setLoginStatus('idle');
      clearLoginPolling();
    }
  }, [userInfo, loginStatus, clearLoginPolling]);

  // 获取所有数据
  const fetchAllData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [userRes, worksRes, dashRes, incomeRes, msgRes] = await Promise.allSettled([
        getAuthorUserInfo(),
        getAuthorWorks(),
        getAuthorDashboard(),
        getAuthorIncome(),
        getMessageCount(),
      ]);

      let nextUser: AuthorUserInfo | null = null;
      let nextWorks: AuthorWork[] | null = null;
      let nextDash: AuthorDashboard | null = null;
      let nextIncome: IncomeData | null = null;
      let nextMsg: MessageCount | null = null;

      if (userRes.status === 'fulfilled' && userRes.value.success) {
        const uv: any = userRes.value;
        nextUser = {
          author_name: uv.author_name || '',
          avatar_url: uv.avatar_url || '',
          level: Number(uv.level || 0),
          level_name: uv.level_name || '',
          real_name: uv.real_name || '',
        };
        setUserInfo(nextUser);
      } else if (
        userRes.status === 'fulfilled' &&
        !userRes.value.success &&
        /未登录|已过期/.test(String((userRes.value as any).message || ''))
      ) {
        try { localStorage.removeItem(AUTHOR_SNAPSHOT_KEY); } catch { /* ignore */ }
        setUserInfo(null);
      }

      if (worksRes.status === 'fulfilled' && worksRes.value.success) {
        const worksData = worksRes.value.works || [];
        nextWorks = worksData;
        setWorks(worksData);
        if (worksData.length > 0) {
          setSelectedBookId((prev) => prev || worksData[0].work_id);
        }
      }

      if (dashRes.status === 'fulfilled' && dashRes.value.success) {
        nextDash = {
          total_read: dashRes.value.total_read || 0,
          total_fan: dashRes.value.total_fan || 0,
          total_revenue: dashRes.value.total_revenue || 0,
          today_read: dashRes.value.today_read || 0,
          today_revenue: dashRes.value.today_revenue || 0,
          word_count: dashRes.value.word_count || 0,
          creation_days: dashRes.value.creation_days || 0,
          update_time: dashRes.value.update_time || '',
        };
        setDashboard(nextDash);
      }

      if (incomeRes.status === 'fulfilled' && incomeRes.value.success) {
        nextIncome = {
          total_income: incomeRes.value.total_income || 0,
          contract_type: incomeRes.value.contract_type || 0,
          compensation_total: incomeRes.value.compensation_total || 0,
          monthly_income: incomeRes.value.monthly_income || [],
        };
        setIncome(nextIncome);
      }

      if (msgRes.status === 'fulfilled' && msgRes.value.success) {
        nextMsg = {
          comment_count: msgRes.value.comment_count || 0,
          like_count: msgRes.value.like_count || 0,
          fans_count: msgRes.value.fans_count || 0,
          other_count: msgRes.value.other_count || 0,
        };
        setMessageCount(nextMsg);
      }

      if (nextUser?.author_name) {
        const prevSnap = readAuthorSnapshot();
        writeAuthorSnapshot({
          userInfo: nextUser,
          works: nextWorks ?? prevSnap?.works ?? [],
          dashboard: nextDash ?? prevSnap?.dashboard ?? null,
          income: nextIncome ?? prevSnap?.income ?? null,
          messageCount: nextMsg ?? prevSnap?.messageCount ?? null,
          savedAt: Date.now(),
        });
      }

      // 只在有非登录相关的错误时显示错误
      const errors = [userRes, worksRes, dashRes, incomeRes, msgRes]
        .filter(r => r.status === 'rejected')
        .map(r => (r as PromiseRejectedResult).reason?.message || '未知错误');
      const networkKeywords = ['未登录', '登录已过期', '无法连接', '网络连接', '连接失败', '请求异常'];
      const realErrors = errors.filter(e => !networkKeywords.some(kw => e.includes(kw)));
      if (realErrors.length > 0) {
        setError(realErrors.join('; '));
      }
    } catch (err: any) {
      const networkKeywords = ['未登录', '登录已过期', '无法连接', '网络连接', '连接失败', '请求异常'];
      if (!networkKeywords.some(kw => err?.message?.includes(kw))) {
        setError(err?.message || '获取数据失败');
      }
    } finally {
      setLoading(false);
      // 异步加载评论数（不阻塞主界面）
      fetchCommentCounts();
    }
  }, []);

  // 异步获取评论数量
  const fetchCommentCounts = useCallback(async () => {
    try {
      const commentCountRes = await getBookCommentCounts();
      if (commentCountRes.success && commentCountRes.book_comments) {
        const commentMap = new Map(
          commentCountRes.book_comments.map(bc => [bc.book_id, bc.comment_count])
        );
        setWorks(prev => prev.map(w => ({
          ...w,
          comment_count: commentMap.get(w.work_id) || 0,
        })));
      }
    } catch {
      // 忽略评论数加载错误
    }
  }, []);

  // 启动登录
  const handleStartLogin = useCallback(async () => {
    try {
      setLoginStatus('waiting');
      setLoginMessage('正在启动浏览器，请在弹出的窗口中完成扫码登录...');
      await startBrowserLogin();

      clearLoginPolling();
      loginPollingRef.current = setInterval(async () => {
        try {
          const res: any = await getLoginStatus();
          // clientV1 拦截器已解包响应，res 直接就是 status 对象
          const status = res?.status || 'idle';
          const msg = res?.message || '';

          if (status === 'success') {
            setLoginStatus('success');
            setLoginMessage('登录成功！');
            clearLoginPolling();
            setTimeout(() => {
              fetchAllData();
              setLoginStatus('idle');
            }, 1500);
          } else if (status === 'error') {
            setLoginStatus('error');
            setLoginMessage(msg || '登录失败');
            clearLoginPolling();
          } else if (status === 'cancelled') {
            setLoginStatus('cancelled');
            setLoginMessage('登录已取消');
            clearLoginPolling();
          } else if (status === 'timeout') {
            setLoginStatus('error');
            setLoginMessage('登录超时，请重试');
            clearLoginPolling();
          }
          // waiting 状态继续轮询
        } catch {
          // 忽略轮询错误
        }
      }, 2000);
    } catch (err: any) {
      setLoginStatus('error');
      setLoginMessage(err?.message || '启动登录失败');
      clearLoginPolling();
    }
  }, [clearLoginPolling, fetchAllData]);

  // 取消登录
  const handleCancelLogin = useCallback(async () => {
    try {
      await cancelBrowserLogin();
      setLoginStatus('cancelled');
      setLoginMessage('登录已取消');
      clearLoginPolling();
    } catch {
      // 忽略取消错误
    }
  }, [clearLoginPolling]);

  // 刷新数据（清除缓存后重新获取）
  const handleRefresh = useCallback(async () => {
    setLoading(true);
    try {
      try { localStorage.removeItem(AUTHOR_SNAPSHOT_KEY); } catch { /* ignore */ }
      await clearAuthorCache();
      await fetchAllData();
    } catch {
      // 忽略错误
    } finally {
      setLoading(false);
    }
  }, [fetchAllData]);

  useEffect(() => {
    fetchAllData();
  }, [fetchAllData]);

  // 获取互动数据（评论、粉丝、打赏）
  const fetchInteractionData = useCallback(async (bookId: string) => {
    if (!bookId) return;
    try {
      const [commentsRes, fansRes, praiseRes] = await Promise.allSettled([
        getAuthorComments(bookId),
        getAuthorFans(bookId),
        getAuthorPraise(bookId),
      ]);

      if (commentsRes.status === 'fulfilled' && commentsRes.value.success) {
        setComments(commentsRes.value.comments || []);
      }
      if (fansRes.status === 'fulfilled' && fansRes.value.success) {
        setFans(fansRes.value.fans || []);
      }
      if (praiseRes.status === 'fulfilled' && praiseRes.value.success) {
        setPraises(praiseRes.value.praises || []);
      }
    } catch {
      // 忽略错误
    }
  }, []);

  // 当选中作品变化时获取互动数据
  useEffect(() => {
    if (selectedBookId && activeMenu === 'interaction') {
      fetchInteractionData(selectedBookId);
    }
  }, [selectedBookId, activeMenu, fetchInteractionData]);

  // 格式化数字
  const formatNumber = (num: number): string => {
    if (num >= 10000) return `${(num / 10000).toFixed(1)}万`;
    if (num >= 1000) return `${(num / 1000).toFixed(1)}k`;
    return num.toString();
  };

  // 解析评论内容（番茄评论是JSON格式）
  const parseCommentContent = (content: string): string => {
    if (!content) return '';
    try {
      // 尝试解析JSON
      const data = JSON.parse(content);
      // 提取skeleton.data中的文本
      const htmlContent = data?.skeleton?.data || '';
      // 去除HTML标签
      const text = htmlContent.replace(/<[^>]*>/g, '');
      return text || content;
    } catch {
      // 如果不是JSON，直接返回（可能已经是纯文本）
      return content;
    }
  };

  // 格式化时间戳
  const formatTimestamp = (timestamp: string | number): string => {
    const ts = typeof timestamp === 'string' ? parseInt(timestamp, 10) : timestamp;
    if (!ts || isNaN(ts)) return '';
    const date = new Date(ts * 1000);
    return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  };

  // 状态标签颜色
  const getStatusColor = (status: string): string => {
    const s = String(status).toLowerCase();
    if (s === '已完结' || s === '3' || s === 'complete') return 'green';
    if (s === '连载中' || s === '1' || s === 'serializing') return 'blue';
    if (s === '已停更' || s === '断更' || s === '2' || s === 'discontinued') return 'orange';
    if (s === '0' || s === 'draft' || s === '草稿') return 'default';
    return 'default';
  };

  // 状态文本
  const getStatusText = (status: string): string => {
    const s = String(status);
    // 数字状态码
    if (s === '0') return '草稿';
    if (s === '1') return '连载中';
    if (s === '2') return '已停更';
    if (s === '3') return '已完结';
    // 中文状态直接返回
    if (['连载中', '已停更', '已完结', '草稿', '断更'].includes(s)) return s;
    // 英文状态
    if (s.toLowerCase() === 'serializing') return '连载中';
    if (s.toLowerCase() === 'discontinued') return '已停更';
    if (s.toLowerCase() === 'complete') return '已完结';
    if (s.toLowerCase() === 'draft') return '草稿';
    // 未知状态显示原始值
    return s || '未知';
  };

  // 样式
  const sidebarStyle: React.CSSProperties = {
    width: 220,
    minHeight: '100%',
    background: isDark ? 'var(--ds-surface)' : 'var(--ds-canvas)',
    borderRight: `1px solid var(--ds-border)`,
    padding: '16px 0',
    flexShrink: 0,
  };

  const menuItemStyle = (isActive: boolean, disabled = false): React.CSSProperties => ({
    display: 'flex',
    alignItems: 'center',
    gap: 10,
    padding: '12px 24px',
    cursor: disabled ? 'not-allowed' : 'pointer',
    opacity: disabled ? 0.45 : 1,
    color: isActive ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
    background: isActive && !disabled ? 'var(--ds-surface-selected)' : 'transparent',
    borderRight: isActive && !disabled ? '3px solid var(--ds-accent)' : '3px solid transparent',
    transition: 'all 0.2s',
    fontWeight: isActive ? 600 : 400,
  });

  const contentStyle: React.CSSProperties = {
    flex: 1,
    padding: '0 24px',
    overflow: 'auto',
    minHeight: '100%',
  };

  // 渲染左侧导航
  const renderSidebar = () => (
    <div style={sidebarStyle}>
      {/* 用户信息区 */}
      <div style={{
        padding: '0 20px 20px',
        borderBottom: `1px solid var(--ds-border)`,
        marginBottom: 12,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12 }}>
          <Avatar
            size={48}
            src={userInfo?.avatar_url}
            icon={<UserOutlined />}
            style={{
              background: userInfo?.avatar_url ? 'transparent' : 'var(--ds-accent)',
              border: '2px solid var(--ds-accent)',
            }}
          />
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{
              fontWeight: 600,
              fontSize: 15,
              color: 'var(--ds-text-primary)',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}>
              {userInfo?.author_name || '未登录'}
            </div>
            <div style={{ fontSize: 12, color: userInfo?.author_name ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)', marginTop: 2, fontWeight: userInfo?.author_name ? 500 : 400 }}>
              {userInfo?.author_name
                ? (userInfo.level_name || (userInfo.level > 0 ? `Lv.${userInfo.level} 作家` : 'Lv.0 番茄作家'))
                : '点击登录'}
            </div>
          </div>
        </div>
      </div>

      {/* 导航菜单 */}
      <div>
        {MENU_ITEMS.map(item => {
          const isLogged = Boolean(userInfo?.author_name);
          return (
            <div
              key={item.key}
              style={menuItemStyle(activeMenu === item.key, !isLogged)}
              onClick={() => {
                if (!isLogged) {
                  message.info('请先完成番茄作家平台登录');
                  return;
                }
                setActiveMenu(item.key);
              }}
              onMouseEnter={(e) => {
                if (isLogged && activeMenu !== item.key) {
                  e.currentTarget.style.background = 'var(--ds-surface-hover)';
                }
              }}
              onMouseLeave={(e) => {
                if (isLogged && activeMenu !== item.key) {
                  e.currentTarget.style.background = 'transparent';
                }
              }}
            >
              {item.icon}
              <span>{item.label}</span>
            </div>
          );
        })}
      </div>

      {/* 底部管理与刷新 */}
      <div style={{ padding: '20px 20px 0', borderTop: `1px solid var(--ds-border)`, marginTop: 12 }}>
        <Button
          icon={<KeyOutlined />}
          onClick={() => setCookieModalOpen(true)}
          block
          size="small"
          style={{ borderRadius: 6, marginBottom: 8 }}
        >
          Cookie 管理
        </Button>
        <Button
          icon={<ReloadOutlined />}
          onClick={handleRefresh}
          loading={loading}
          block
          size="small"
          style={{ borderRadius: 6 }}
        >
          刷新数据（清除缓存）
        </Button>
      </div>
    </div>
  );

  // 精致书籍数据卡片（含封面、每日数据、每日收益、每月稿费、总稿费）
  const renderWorkBookCard = (work: AuthorWork) => {
    const fmtMoney = (v?: number) => Number(v || 0).toFixed(2);
    const readingNum = work.reading_count ?? work.read_count ?? 0;
    const dailyRead = work.daily_read ?? 0;
    const dailyDate = work.daily_date || '';
    const monthLabel = work.monthly_label || '';
    const totalFee = work.total_fee ?? work.revenue ?? 0;

    return (
      <div
        style={{
          border: '1px solid var(--ds-border)',
          borderRadius: 12,
          overflow: 'hidden',
          background: 'var(--ds-surface)',
          display: 'flex',
          flexDirection: 'column',
          height: '100%',
        }}
      >
        {/* 书籍头部横幅（封面 + 书名 + 状态 + 字数） */}
        <div
          style={{
            padding: 14,
            background: isDark ? 'linear-gradient(135deg, var(--ds-warning-soft) 0%, var(--ds-surface-selected) 100%)' : 'var(--ds-warning-soft)',
            borderBottom: '1px solid var(--ds-border)',
            display: 'flex',
            gap: 12,
            alignItems: 'center',
          }}
        >
          <div
            style={{
              position: 'relative',
              width: 56,
              height: 76,
              borderRadius: 6,
              overflow: 'hidden',
              flexShrink: 0,
              background: 'var(--ds-surface-hover)',
              border: '1px solid var(--ds-border)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <BookOutlined style={{ fontSize: 22, color: 'var(--ds-text-tertiary)' }} />
            {work.cover_url ? (
              <img
                key={work.cover_url}
                src={bookCoverSrc(work.cover_url)}
                alt={work.title}
                loading="lazy"
                referrerPolicy="no-referrer"
                style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }}
                onLoad={(e) => { (e.target as HTMLImageElement).style.display = ''; }}
                onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
              />
            ) : null}
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <Tooltip title={work.title}>
              <div
                style={{
                  fontWeight: 700,
                  fontSize: 14.5,
                  color: 'var(--ds-text-primary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                  marginBottom: 4,
                }}
              >
                {work.title}
              </div>
            </Tooltip>
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4 }}>
              {work.score ? `${work.score}分` : '暂无评分'} | {formatNumber(readingNum)}人在读
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <Tag color={getStatusColor(work.status)} style={{ margin: 0, fontSize: 11 }}>
                {getStatusText(work.status)}
              </Tag>
              <Text type="secondary" style={{ fontSize: 11.5 }}>
                {work.rank_desc || '暂未上榜'} · {formatNumber(work.word_count)}字
              </Text>
            </div>
          </div>
          <Button
            size="small"
            icon={<EditOutlined />}
            style={{ borderRadius: 6, flexShrink: 0 }}
            onClick={() => openBrowserTabInApp(`https://fanqienovel.com/main/writer/chapter-manage/${work.work_id}`)}
          >
            管理
          </Button>
        </div>

        {/* 2x2 数据面板：每日数据 / 每日收益 / 每月稿费 / 总稿费 */}
        <div style={{ padding: 12, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
          <div style={{ padding: '10px 12px', borderRadius: 8, background: 'var(--ds-canvas)', border: '1px solid var(--ds-border)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
              <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>每日数据</span>
              {dailyDate && <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{dailyDate}</span>}
            </div>
            <div style={{ display: 'flex', gap: 16 }}>
              <div>
                <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--ds-text-primary)' }}>{formatNumber(dailyRead)}</div>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>阅读人数</div>
              </div>
              <div>
                <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--ds-text-primary)' }}>{formatNumber(readingNum)}</div>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>在读人数</div>
              </div>
            </div>
          </div>

          <div style={{ padding: '10px 12px', borderRadius: 8, background: 'var(--ds-canvas)', border: '1px solid var(--ds-border)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
              <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>每日收益</span>
              {work.income_available === false ? (
                <a
                  onClick={() => openBrowserTabInApp('https://fanqienovel.com/main/writer/income-analysis')}
                  style={{ fontSize: 11, color: 'var(--ds-accent)' }}
                >
                  官网查看 ↗
                </a>
              ) : (
                dailyDate && <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{dailyDate}</span>
              )}
            </div>
            <div style={{ display: 'flex', gap: 16 }}>
              <div>
                <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--ds-warning)' }}>
                  {work.income_available === false ? '--' : fmtMoney(work.daily_total_income)}
                </div>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>总收益</div>
              </div>
              <div>
                <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                  {work.income_available === false ? '--' : fmtMoney(work.daily_read_income)}
                </div>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>阅读收益</div>
              </div>
            </div>
          </div>

          <div style={{ padding: '10px 12px', borderRadius: 8, background: 'var(--ds-canvas)', border: '1px solid var(--ds-border)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
              <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>每月稿费</span>
              <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{monthLabel || '暂无结算'}</span>
            </div>
            <div style={{ display: 'flex', gap: 16 }}>
              <div>
                <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--ds-accent)' }}>
                  {monthLabel ? fmtMoney(work.monthly_fee) : '--'}
                </div>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{monthLabel ? `${monthLabel}稿费` : '月度稿费'}</div>
              </div>
              <div>
                <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                  {monthLabel ? fmtMoney(work.monthly_fanqie_income) : '--'}
                </div>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{monthLabel ? `${monthLabel}番茄收益` : '番茄收益'}</div>
              </div>
            </div>
          </div>

          <div style={{ padding: '10px 12px', borderRadius: 8, background: 'var(--ds-canvas)', border: '1px solid var(--ds-border)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
              <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>总稿费</span>
              {work.income_available === false ? (
                <a
                  onClick={() => openBrowserTabInApp('https://fanqienovel.com/main/writer/income-analysis')}
                  style={{ fontSize: 11, color: 'var(--ds-accent)' }}
                >
                  官网收益页 ↗
                </a>
              ) : (
                <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>累计</span>
              )}
            </div>
            <div style={{ display: 'flex', gap: 16 }}>
              <div>
                <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--ds-success)' }}>
                  {work.income_available === false ? '--' : `¥${fmtMoney(totalFee)}`}
                </div>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>累计总稿费</div>
              </div>
              <div>
                <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--ds-text-primary)' }}>{work.comment_count ?? 0}</div>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>评论数</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  };

  // 渲染工作台内容
  const renderWorkspace = () => (
    <div>
      {/* 创作概览 */}
      <Card size="small" style={{ marginBottom: 16 }} styles={{ body: { padding: 16 } }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12 }}>
          <CalendarOutlined style={{ fontSize: 20, color: 'var(--ds-accent)' }} />
          <div>
            <div style={{ fontWeight: 600, fontSize: 14 }}>创作概览</div>
            <Text type="secondary" style={{ fontSize: 12 }}>坚持创作，记录每一天</Text>
          </div>
        </div>
        <Row gutter={[16, 12]}>
          <Col span={8}>
            <div style={{ textAlign: 'center', padding: '12px 0', background: 'var(--ds-surface-selected)', borderRadius: 8 }}>
              <div style={{ fontSize: 24, fontWeight: 700, color: 'var(--ds-accent)' }}>{dashboard?.creation_days ?? 0}</div>
              <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>创作天数</div>
            </div>
          </Col>
          <Col span={8}>
            <div style={{ textAlign: 'center', padding: '12px 0', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <div style={{ fontSize: 24, fontWeight: 700, color: 'var(--ds-success)' }}>{dashboard?.total_fan ?? 0}</div>
              <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>粉丝数</div>
            </div>
          </Col>
          <Col span={8}>
            <div style={{ textAlign: 'center', padding: '12px 0', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <div style={{ fontSize: 24, fontWeight: 700, color: 'var(--ds-warning)' }}>{formatNumber(dashboard?.word_count ?? 0)}</div>
              <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>累计字数</div>
            </div>
          </Col>
        </Row>
      </Card>

      {/* 我的作品概览（书籍卡片网格） */}
      <Card size="small" style={{ marginBottom: 16 }} styles={{ body: { padding: 16 } }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 }}>
          <Space>
            <BookOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
            <span style={{ fontWeight: 600 }}>我的作品</span>
            <Tag color="blue">{works.length} 部</Tag>
          </Space>
          <Button type="link" size="small" onClick={() => setActiveMenu('works')}>
            查看全部 →
          </Button>
        </div>
        {works.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无作品" style={{ padding: '20px 0' }} />
        ) : (
          <Row gutter={[14, 14]}>
            {works.map((work) => (
              <Col key={work.work_id} xs={24} xl={12}>
                {renderWorkBookCard(work)}
              </Col>
            ))}
          </Row>
        )}
      </Card>
    </div>
  );

  // 渲染作品管理
  const renderWorks = () => (
    <Card
      size="small"
      title={
        <Space>
          <BookOutlined style={{ color: 'var(--ds-accent)' }} />
          <span>作品管理</span>
          <Tag color="blue">{works.length} 部</Tag>
        </Space>
      }
      extra={
        <Button
          type="primary"
          icon={<PlusOutlined />}
          size="small"
          style={{ borderRadius: 6 }}
          onClick={() => openBrowserTabInApp('https://fanqienovel.com/main/writer/book-manage')}
        >
          创建新书
        </Button>
      }
      styles={{ body: { padding: 16 } }}
    >
      {works.length === 0 ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="暂无作品，点击上方按钮创建"
          style={{ padding: '40px 0' }}
        />
      ) : (
        <Row gutter={[14, 14]}>
          {works.map((work) => (
            <Col key={work.work_id} xs={24} xl={12}>
              {renderWorkBookCard(work)}
            </Col>
          ))}
        </Row>
      )}
    </Card>
  );

  // 渲染数据统计
  const renderDataStats = () => (
    <div>
      <Card size="small" style={{ marginBottom: 16 }} styles={{ body: { padding: 16 } }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 16 }}>
          <BarChartOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
          <span style={{ fontWeight: 600 }}>数据概览</span>
        </div>
        <Row gutter={[16, 16]}>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-selected)', borderRadius: 8 }}>
              <Statistic
                title="累计字数"
                value={dashboard ? formatNumber(dashboard.word_count) : '0'}
                prefix={<EditOutlined style={{ color: 'var(--ds-accent)' }} />}
                valueStyle={{ fontSize: 20, color: 'var(--ds-accent)' }}
              />
            </div>
          </Col>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <Statistic
                title="粉丝数"
                value={dashboard ? formatNumber(dashboard.total_fan) : '0'}
                prefix={<LikeOutlined style={{ color: 'var(--ds-success)' }} />}
                valueStyle={{ fontSize: 20, color: 'var(--ds-success)' }}
              />
            </div>
          </Col>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <Statistic
                title="创作天数"
                value={dashboard ? dashboard.creation_days : 0}
                prefix={<CalendarOutlined style={{ color: 'var(--ds-warning)' }} />}
                valueStyle={{ fontSize: 20, color: 'var(--ds-warning)' }}
              />
            </div>
          </Col>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <Statistic
                title="总收益"
                value={dashboard ? dashboard.total_revenue : 0}
                prefix={<DollarOutlined style={{ color: 'var(--ds-error)' }} />}
                suffix="元"
                valueStyle={{ fontSize: 20, color: 'var(--ds-error)' }}
              />
            </div>
          </Col>
        </Row>
      </Card>
    </div>
  );

  // 渲染收益分析
  const renderRevenue = () => (
    <div>
      <Card size="small" style={{ marginBottom: 16 }} styles={{ body: { padding: 16 } }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 16 }}>
          <WalletOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
          <span style={{ fontWeight: 600 }}>收益概览</span>
        </div>
        <Row gutter={[16, 16]}>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-selected)', borderRadius: 8 }}>
              <Statistic
                title="总收益"
                value={income?.total_income || 0}
                precision={2}
                prefix={<DollarOutlined style={{ color: 'var(--ds-accent)' }} />}
                suffix="元"
                valueStyle={{ fontSize: 20, color: 'var(--ds-accent)' }}
              />
            </div>
          </Col>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <Statistic
                title="合同类型"
                value={income?.contract_type === 1 ? '买断' : '分成'}
                prefix={<CheckCircleOutlined style={{ color: 'var(--ds-success)' }} />}
                valueStyle={{ fontSize: 20, color: 'var(--ds-success)' }}
              />
            </div>
          </Col>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <Statistic
                title="补偿收益"
                value={income?.compensation_total || 0}
                precision={2}
                prefix={<DollarOutlined style={{ color: 'var(--ds-warning)' }} />}
                suffix="元"
                valueStyle={{ fontSize: 20, color: 'var(--ds-warning)' }}
              />
            </div>
          </Col>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <Statistic
                title="本月收益"
                value={income?.monthly_income?.[0]?.total || 0}
                precision={2}
                prefix={<DollarOutlined style={{ color: 'var(--ds-error)' }} />}
                suffix="元"
                valueStyle={{ fontSize: 20, color: 'var(--ds-error)' }}
              />
            </div>
          </Col>
        </Row>
      </Card>

      <Card size="small" styles={{ body: { padding: 16 } }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
          <BarChartOutlined style={{ color: 'var(--ds-accent)' }} />
          <span style={{ fontWeight: 600 }}>月度收益明细</span>
        </div>
        {income?.monthly_income && income.monthly_income.length > 0 ? (
          <List
            size="small"
            dataSource={income.monthly_income.slice(0, 6)}
            renderItem={(item) => (
              <List.Item style={{ padding: '8px 0' }}>
                <List.Item.Meta
                  title={<Text strong style={{ fontSize: 13 }}>{item.month}</Text>}
                  description={
                    <Space size={16} style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                      <span>APP收益：{item.detail.novel_app_fee.toFixed(2)}元</span>
                      <span>抖音收益：{item.detail.douyin_fee.toFixed(2)}元</span>
                      <span>买断收益：{item.detail.buyout_fee.toFixed(2)}元</span>
                    </Space>
                  }
                />
                <Text strong style={{ color: 'var(--ds-accent)' }}>{item.total.toFixed(2)}元</Text>
              </List.Item>
            )}
          />
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无收益数据" />
        )}
      </Card>

      <div style={{ marginTop: 16, textAlign: 'center' }}>
        <a href="https://fanqienovel.com/main/writer/" target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>
          前往番茄作家平台查看详细收益 →
        </a>
      </div>
    </div>
  );

  // 渲染互动管理
  const renderInteraction = () => (
    <div>
      <Card size="small" style={{ marginBottom: 16 }} styles={{ body: { padding: 16 } }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 16 }}>
          <MessageOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
          <span style={{ fontWeight: 600 }}>消息统计</span>
        </div>
        <Row gutter={[16, 16]}>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-selected)', borderRadius: 8 }}>
              <Statistic
                title="评论"
                value={messageCount?.comment_count || 0}
                prefix={<MessageOutlined style={{ color: 'var(--ds-accent)' }} />}
                valueStyle={{ fontSize: 20, color: 'var(--ds-accent)' }}
              />
            </div>
          </Col>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <Statistic
                title="点赞"
                value={messageCount?.like_count || 0}
                prefix={<LikeOutlined style={{ color: 'var(--ds-success)' }} />}
                valueStyle={{ fontSize: 20, color: 'var(--ds-success)' }}
              />
            </div>
          </Col>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <Statistic
                title="新增粉丝"
                value={messageCount?.fans_count || 0}
                prefix={<UserOutlined style={{ color: 'var(--ds-warning)' }} />}
                valueStyle={{ fontSize: 20, color: 'var(--ds-warning)' }}
              />
            </div>
          </Col>
          <Col xs={12} sm={6}>
            <div style={{ padding: '16px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
              <Statistic
                title="其他消息"
                value={messageCount?.other_count || 0}
                prefix={<DashboardOutlined style={{ color: 'var(--ds-error)' }} />}
                valueStyle={{ fontSize: 20, color: 'var(--ds-error)' }}
              />
            </div>
          </Col>
        </Row>
      </Card>

      {selectedBookId && (
        <div>
          <div style={{ marginBottom: 12 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>选择作品查看互动详情：</Text>
            <select
              value={selectedBookId}
              onChange={(e) => setSelectedBookId(e.target.value)}
              style={{
                marginLeft: 8,
                padding: '4px 8px',
                borderRadius: 4,
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-surface)',
                color: 'var(--ds-text-primary)',
              }}
            >
              {works.map((w) => (
                <option key={w.work_id} value={w.work_id}>{w.title}</option>
              ))}
            </select>
          </div>

          <Row gutter={16}>
            <Col span={12}>
              <Card size="small" styles={{ body: { padding: 16 } }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
                  <MessageOutlined style={{ color: 'var(--ds-accent)' }} />
                  <span style={{ fontWeight: 600 }}>最新评论</span>
                </div>
                {comments.length > 0 ? (
                  <List
                    size="small"
                    dataSource={comments.slice(0, 5)}
                    renderItem={(item) => (
                      <List.Item style={{ padding: '8px 0' }}>
                        <List.Item.Meta
                          title={<Text style={{ fontSize: 12 }}>{item.user_name}</Text>}
                          description={
                            <div>
                              <Text style={{ fontSize: 12 }}>{parseCommentContent(item.content)}</Text>
                              <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 4 }}>
                                {formatTimestamp(item.create_time)} · {item.like_count}赞 · {item.reply_count}回复
                              </div>
                            </div>
                          }
                        />
                      </List.Item>
                    )}
                  />
                ) : (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无评论" />
                )}
              </Card>
            </Col>
            <Col span={12}>
              <Card size="small" styles={{ body: { padding: 16 } }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
                  <UserOutlined style={{ color: 'var(--ds-success)' }} />
                  <span style={{ fontWeight: 600 }}>最新粉丝</span>
                </div>
                {fans.length > 0 ? (
                  <List
                    size="small"
                    dataSource={fans.slice(0, 5)}
                    renderItem={(item) => (
                      <List.Item style={{ padding: '8px 0' }}>
                        <List.Item.Meta
                          avatar={<Avatar size="small" src={item.avatar} icon={<UserOutlined />} />}
                          title={<Text style={{ fontSize: 12 }}>{item.user_name}</Text>}
                          description={
                            <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                              <Tag color="blue" style={{ fontSize: 10 }}>{item.fans_name}</Tag>
                              <span style={{ marginLeft: 8 }}>{item.follow_time}</span>
                            </div>
                          }
                        />
                      </List.Item>
                    )}
                  />
                ) : (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无粉丝" />
                )}
              </Card>
            </Col>
          </Row>

          <Card size="small" style={{ marginTop: 16 }} styles={{ body: { padding: 16 } }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
              <DollarOutlined style={{ color: 'var(--ds-warning)' }} />
              <span style={{ fontWeight: 600 }}>打赏记录</span>
            </div>
            {praises.length > 0 ? (
              <List
                size="small"
                dataSource={praises.slice(0, 5)}
                renderItem={(item) => (
                  <List.Item style={{ padding: '8px 0' }}>
                    <List.Item.Meta
                      title={<Text style={{ fontSize: 12 }}>{item.user_name}</Text>}
                      description={
                        <div style={{ fontSize: 12 }}>
                          <span>赠送 <Tag color="gold" style={{ fontSize: 11 }}>{item.gift_name} x{item.gift_count}</Tag></span>
                          <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 4 }}>{item.create_time}</div>
                        </div>
                      }
                    />
                  </List.Item>
                )}
              />
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无打赏" />
            )}
          </Card>
        </div>
      )}

      <div style={{ marginTop: 16, textAlign: 'center' }}>
        <a href="https://fanqienovel.com/main/writer/" target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>
          前往番茄作家平台查看完整互动数据 →
        </a>
      </div>
    </div>
  );

  // 根据选中菜单渲染内容
  const renderContent = useMemo(() => {
    // 未登录时显示统一登录引导（防止切换到作品/收益等页面显示空数据引起误解）
    if (!userInfo?.author_name) {
      return (
        <Card size="small" styles={{ body: { padding: '48px 24px' } }}>
          <Empty
            image={<UserOutlined style={{ fontSize: 64, color: 'var(--ds-accent)' }} />}
            description={
              <div style={{ maxWidth: 480, margin: '0 auto', textAlign: 'center' }}>
                <div style={{ fontWeight: 600, fontSize: 16, marginBottom: 8, color: 'var(--ds-text-primary)' }}>
                  请先登录番茄作家平台
                </div>
                <Text type="secondary" style={{ fontSize: 13, display: 'block', lineHeight: 1.6 }}>
                  登录后可实时同步作家作品列表、章节字数、总阅读量、月度稿费与打赏收益明细、以及读者最新评论与互动。
                </Text>
                {loginStatus === 'waiting' && (
                  <div style={{ marginTop: 24, display: 'flex', justifyContent: 'center', alignItems: 'center', gap: 12 }}>
                    <Spin size="small" />
                    <Text style={{ fontSize: 13 }}>{loginMessage || '正在等待扫码登录...'}</Text>
                    <Button size="small" onClick={handleCancelLogin}>取消</Button>
                  </div>
                )}
                {loginStatus === 'success' && (
                  <div style={{ marginTop: 24, display: 'flex', justifyContent: 'center', alignItems: 'center', gap: 8 }}>
                    <CheckCircleOutlined style={{ color: 'var(--ds-success)' }} />
                    <Text type="success" style={{ fontSize: 13 }}>登录成功，正在同步数据...</Text>
                  </div>
                )}
                {(loginStatus === 'idle' || loginStatus === 'error' || loginStatus === 'cancelled') && (
                  <>
                    {loginStatus === 'error' && (
                      <div style={{ marginTop: 16 }}>
                        <Text type="warning" style={{ fontSize: 13 }}>
                          {loginMessage || '登录未完成，请重试'}
                        </Text>
                      </div>
                    )}
                    <div style={{ marginTop: 24, display: 'flex', justifyContent: 'center', gap: 12 }}>
                      <Button
                        type="primary"
                        icon={<LoginOutlined />}
                        onClick={handleStartLogin}
                        size="large"
                        style={{ borderRadius: 8 }}
                      >
                        {loginStatus === 'error' ? '重新扫码' : '扫码登录'}
                      </Button>
                      <Button
                        icon={<KeyOutlined />}
                        onClick={() => setCookieModalOpen(true)}
                        size="large"
                        style={{ borderRadius: 8 }}
                      >
                        手动粘贴 Cookie
                      </Button>
                    </div>
                  </>
                )}
                    <div style={{ marginTop: 14 }}>
                  <a href="https://fanqienovel.com/main/writer/" target="_blank" rel="noreferrer" style={{ fontSize: 12, color: 'var(--ds-accent)' }}>
                    前往番茄作家平台官网 →
                  </a>
                </div>
              </div>
            }
          />
        </Card>
      );
    }

    switch (activeMenu) {
      case 'workspace': return renderWorkspace();
      case 'works': return renderWorks();
      case 'data': return renderDataStats();
      case 'revenue': return renderRevenue();
      case 'interaction': return renderInteraction();
      default: return renderWorkspace();
    }
  }, [activeMenu, works, dashboard, income, messageCount, comments, fans, praises, selectedBookId, isDark, userInfo, loginStatus, loginMessage, handleStartLogin, handleCancelLogin]);

  return (
    <div style={{
      display: 'flex',
      height: '100%',
      minHeight: 500,
      background: 'var(--ds-canvas)',
      borderRadius: 8,
      overflow: 'hidden',
    }}>
      {Boolean(userInfo?.author_name) && renderSidebar()}
      <div style={contentStyle}>
        {error && userInfo?.author_name && (
          <Alert
            message="数据加载遇到问题"
            description={error}
            type="warning"
            showIcon
            closable
            style={{ margin: '16px 0' }}
            onClose={() => setError(null)}
          />
        )}
        <Spin spinning={loading}>
          <div style={{ padding: '16px 0' }}>
            {renderContent}
          </div>
        </Spin>
      </div>

      <Modal
        title="番茄会话授权与 Cookie 管理"
        open={cookieModalOpen}
        onCancel={() => setCookieModalOpen(false)}
        footer={null}
        width={540}
        destroyOnClose
      >
        <div style={{ marginBottom: 12, fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>
          粘贴浏览器 Cookie 以启用全本下载、字形解密与作家平台同步功能。在番茄小说网页版（或作家平台）登录后，按 F12 打开开发者工具控制台执行{' '}
          <Text code>copy(document.cookie)</Text> 即可复制。
        </div>
        <CookiePanel
          hideScanLogin
          onAuthSuccess={() => {
            void handleRefresh();
          }}
        />
      </Modal>
    </div>
  );
};

export default AuthorPlatformPanel;
