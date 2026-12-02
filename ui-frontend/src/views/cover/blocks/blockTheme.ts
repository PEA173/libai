/**
 * 右栏参数块的统一主题入参（T-274）
 *
 * 所有颜色都必须从这里的 token 走：verify_style.py 的硬编码颜色棘轮按文件计数，
 * 新文件里出现字面量色值即 FAIL，所以这里只传 var(--ds-*) 的值。
 */
export interface CoverBlockTheme {
  bg: string;
  panelBg: string;
  panelBorder: string;
  textPrimary: string;
  textSecondary: string;
  accent: string;
  /** 分组卡片底 */
  groupBg: string;
  /** 强调块（提示条 / 状态条）底 */
  softBg: string;
}
