/* ========================================
 * 全站浮层档位（z-index 的唯一来源）
 *
 * 仓库原规则写的是「FAB 1000 / Drawer 1001 / Modal 1002，悬浮面板 ≤1003，禁止 9999 等野值」。
 * 但那条规则**在 antd 之下不成立**——antd 自己的层级（源码 `_util/hooks/useZIndex.js`）是：
 *   zIndexPopupBase = 1000；容器每嵌套一层 +100，最多 10 层 → 容器上限 2000；
 *   message        = 1000 + 1000 + 10 = 2010
 *   notification   = 1000 + 1000 + 50 = 2050
 * 所以"要压住提示条的确认层"必须 > 2050。`GlobalAIAssistant` 里那两处 9998/9999 不是为了好看，
 * 是在没有档位表可引用的情况下够到了唯一能赢的值——**问题不是它压得太高，是没人把这个档位写下来**。
 *
 * 这里把档位写下来：需要盖住 antd 提示条的，用 `topmost`；其余一律留在 ≤1003 的原规则里。
 * 新增浮层请从这里取值，不要写数字（守卫测试会拒绝越界值与裸野值）。
 * ======================================== */

export const DS_Z = {
  /** 组件内部基础层叠（内容遮罩、选区高亮） */
  base: 1,
  /** 组件内部微层叠（拖拽手柄、折叠按钮、浮动指示器等自身容器内微控制） */
  control: 10,
  /** 吸顶工具栏、分段控制器等粘性定位 */
  sticky: 50,
  /** 页面/容器顶部横幅、标题栏 */
  topbar: 80,
  /**
   * AI 悬浮球（常驻入口）：必须低于一切遮罩/浮层档。
   * 它不是 HUD——弹窗/抽屉打开时它要被遮罩盖住（且组件侧主动隐藏让位，
   * 见 FloatingAssistantBall 的 covered 检测），不能与 fab 同档靠 DOM 次序
   * 跟遮罩抢层（2026-12-20 用户报熔炼选书弹窗打开时球仍压在遮罩上）。
   * 890 < CSS 侧 --ds-z-scrim(900)，自定义遮罩也盖得住它；
   * 仍高于 topbar(80)/sticky(50)，常态压页面内容与顶栏。
   */
  assistantBall: 890,
  /** 悬浮按钮 / 常驻 HUD（熔炼运行状态条、移动底栏等临时浮层，高于悬浮球） */
  fab: 1000,
  /** 抽屉（design-system Sheet 默认档） */
  drawer: 1001,
  /** 对话框（design-system Dialog 默认档） */
  modal: 1002,
  /** 面板内悬浮卡片（选区浮条、标签列表…）——仓库原规则的上限 */
  panel: 1003,
  /**
   * antd 弹层基准（`ConfigProvider.theme.token.zIndexPopupBase`）。
   *
   * antd 的 Modal / Drawer / Tooltip / Dropdown / Popover / message / notification
   * 全部由这个基准往上算：Modal wrap 与遮罩 = 基准本身，`.ant-modal` = 基准 + 10
   * （wrap 是层叠上下文，所以整棵弹窗树实际就压在这个基准上）。
   * 因此它必须整体高于本表上面的面板档（≤1003）——否则停靠的 AI 面板
   * （fixed + 1001）会盖住弹窗与它的遮罩：弹窗被切成「不随窗口自适应」的样子，
   * 遮罩也罩不住面板（2026-10-19 实机复现）。
   *
   * 上限由 antd 自己的算式决定：notification = 基准 + 1000 + 50，
   * 必须仍低于 `topmost`（2100），所以这里不能大于 1050。
   */
  antdPopupBase: 1010,
  /** 面板内部的下拉与其点击遮罩：必须高于面板本身，但仍在面板这个上下文里竞争 */
  inPanel: 1040,
  /** 输入框斜杠菜单一类的瞬时浮层 */
  slashMenu: 1100,
  /** 需要盖住 antd message/notification(2050) 的全屏确认：遮罩档 */
  topmostBackdrop: 2090,
  /** 同上，确认层本身 */
  topmost: 2100,
} as const;

/** 越界判定用：任何高于 topmost 的值都是野值（历史上是 9998/9999 藏 bug 的地方） */
export const DS_Z_MAX = DS_Z.topmost;
