/**
 * T-211：小白看得懂的界面用词（唯一文案源）
 *
 * 用户原话：「站在用户的角度去找，尤其是小白用户」。
 * 本文件只放**换了叫法**的那几个词，其余文案仍在各自组件里；
 * 集中在此是为了让 components/__tests__/plainCopy.termGuard.test.tsx 能逐字锁住。
 * 只改称呼，不改任何行为与数据流。
 */

/* ── 1. 创作评审团已下线（2026-12-20 菜单合并线B），相关文案常量删除 ── */

/* ── 2. 孵化页顶栏：原「方法论」 ──────────────────────────────── */

/* ── 3. 原「质量报告」 ───────────────────────────────────────── */
export const QUALITY_CHECK = '质量检查';
export const MEME_FREQUENCY_SETTINGS = '梗建议频率设置';
export const QUALITY_CHECK_TITLE = '作品孵化质量检查';
export const QUALITY_CHECK_HINT =
  '点它会检查：每个阶段的必填项是否填全、设定之间是否互相矛盾；不通过会逐条列出是哪一项。';

/* ── 4. 每个 AI 面板的档位行：原「推理: 默认（不指定）」 ────────── */
export const THINKING_STRENGTH = '思考强度';
export const THINKING_DEFAULT_LABEL = '默认';

/* ── 4b. 思考强度：自动（T-235，判定服务）─────────────────────────
 * 用词纪律：只说"思考强度/自动/低/高/极高"，不出现 档位、Auto、tier、low、high、max。
 * 与"权限"（仅可查看/工作区内修改/完全权限）是两个不同的轴，两边文案不共用词。
 */
export const THINKING_AUTO = '自动';
/** 该模型不支持调思考强度：不提供「自动」，并给一行中性原因 */
export const AUTO_THINKING_UNSUPPORTED = '该模型不支持思考强度调节';
/** 该模型只有一个思考强度：自动 = 固定它 */
export const AUTO_THINKING_SINGLE_LEVEL = '该模型只有一个思考强度，自动按它发送';
/** T-343：并进模型下拉的第二段里，强度胶囊的悬停说明（人话，不出现档位/Auto/tier/英文枚举） */
export const THINKING_HINT_AUTO =
  '自动：按下面的规则当场判定，简单问题更快、难题想更久';
export const THINKING_HINT_LEVEL =
  '想让它多想一会儿就选高一些：更细，也更慢';
/** 关闭思考（只有声明过强度的模型才给这一项） */
export const THINKING_OFF_LABEL = '关闭';

/* ── 4c. 「自动」的界限：判据表 + 本次判定结果（T-355）───────────────
 * 用户原话：「四档思考强度，『自动』必须界限」。
 * 「自动」不靠猜：五条判据按优先级排成一张表（与 lib/autoThinking.ts 的
 * AUTO_THINKING_RULES 一一对应，数组顺序即优先级），界面上把「本次」的结论和「为什么」摊开。
 * 文案纪律：不出现档位、Auto、tier、low/high/max；「权限」「思考强度」两个轴不共用词。
 */
/** 收起态：这一次判定为要想 */
export const THINKING_AUTO_THINK = THINKING_AUTO + '（深度思考）';
/** 收起态：这一次判定为不用想（判不出来时也是这一句，见 AUTO_RULE_NO_SIGNAL） */
export const THINKING_AUTO_FAST = THINKING_AUTO + '（快速作答）';
/** 弹层里「为什么」这一行的前缀 */
export const AUTO_WHY_PREFIX = '判定依据：';
/** 判据表标题（弹层里把界限摊开） */
export const AUTO_RULE_TABLE_TITLE = '判定规则：优先匹配满足的第一条规则';
/** 五条判据（顺序 = 优先级：先看会话上下文，再看消息本身，最后兜底） */
export const AUTO_RULE_RETRY = '上一轮被说不对、或这条是在让它重来';
export const AUTO_RULE_MULTI_STEP = '这个会话已经用过工具，属于多步任务';
export const AUTO_RULE_ANALYTICAL = '消息里有分析类词，或者消息够长（80 字以上）';
export const AUTO_RULE_SHORT_SIMPLE = '消息很短（20 字以内），也没有分析类词';
export const AUTO_RULE_NO_SIGNAL = '常规对话（默认快速响应）';
/** 还没有发过消息：把「下一条会现场判」说清楚，不留空 */
export const AUTO_VERDICT_NONE = '根据输入的任务复杂度自动调配';
/** 判据表里对「想 / 不想」两列的白话说明 */
export const AUTO_THINK_ON_HINT = '先展开推演再作答，更全面详尽';
export const AUTO_THINK_OFF_HINT = '直接作答，快速响应';
/**
 * 诚实口径：
 * 该模型支持深度思考开启与关闭；可根据任务需要进行调节。
 */
export const THINKING_MODEL_TRUTH =
  '该模型支持深度思考开启与关闭；可根据任务需要进行调节';

/* ── 4d. 按模型分流：每个模型先测一次，按结论显示几档（T-358）───────────────
 * 用户原话（三选一选 C）：「按模型分流（每个模型先跑一次探针再决定显示几档）」。
 * 文案纪律同 4c：只说「深度思考 / 快速作答 / 低中高 / 检测」，不出现 reasoning_tokens、
 * verdict、binary、multi 这类内部说法；失败一律「请稍后再试」级别的人话。
 */
/** 只支持两档的模型：唯一那一档写「深度思考」 */
export const THINKING_THINK_LABEL = '深度思考';
export const THINKING_THINK_HINT = '开启深度思考，先理清逻辑再作答';
/** 检测入口（未探过）/ 重测入口（结论过期） */
export const EFFORT_PROBE_BUTTON = '检测该模型';
export const EFFORT_PROBE_BUTTON_AGAIN = '重新检测';
/** 检测进行中的一行（不弹窗，不打断打字） */
export const EFFORT_PROBE_RUNNING = '正在检测这个模型能不能分更多档…';
/** 未检测时的提示行（与按钮配套） */
export const EFFORT_PROBE_UNDETECTED = '尚未检测，可点「检测该模型」';
/** 三种结论的人话 */
export const EFFORT_PROBE_MULTI_CONCLUSION = '支持多档思考强度调节';
export const EFFORT_PROBE_BINARY_CONCLUSION = '支持深度思考开关';
export const EFFORT_PROBE_TIMEOUT_CONCLUSION = '使用默认思考强度配置';
/** 检测失败（中性，不出现内部错误码） */
export const EFFORT_PROBE_FAILED = '这次没能测出来，请稍后再试';
/** 旧选择被按模型能力收敛后的留痕（不静默改用户设置） */
export const EFFORT_PROBE_ADJUSTED = '已按本模型能力调整';

/* ── 4e. 说明区的收起 / 展开（T-366）───────────────────────────────
 * 用户原话：「给下面的注释添加收起和展开」——「两档结论」之后那一整段说明把下拉撑得太长。
 * 收起态只留一行摘要（为什么：… / 两档口径），完整说明（怎么判 + 判据 + 两档含义）按需展开，
 * 展开状态记在本机（下次打开保持）。
 */
export const EFFORT_EXPLAIN_EXPAND = '展开说明';
export const EFFORT_EXPLAIN_COLLAPSE = '收起说明';

/* ── 5. 电脑/浏览器操作的能力说明：对话内按需询问，允许后自动开启 ──────── */
export const EXTENSION_PERMISSION_HINT =
  '需要操作电脑、浏览器或启动应用时，AI 会在对话中先询问你，允许后自动开启';

/* ── 7. 状态栏：本地模型真状态五态，不用含糊的「已就绪」 ──
   真源是后端 health_state 的 model_label；下面只是旧后端/探针回退措辞。
   READY 只许在真有模型驻留运行时用，引擎空转不算。 */
export const LOCAL_MODEL_READY = '本地模型（运行中）';
export const LOCAL_MODEL_STARTING = '本地模型加载中…';
export const LOCAL_MODEL_OFFLINE = '本地模型：引擎未启动';
export const LOCAL_MODEL_NONE = '未安装本地模型';
export const LOCAL_MODEL_NOT_LOADED = '已安装未加载（调用时自动载入）';
export const LOCAL_MODEL_CHECKING = '本地模型：检测中…';

/* ── 8. 上下文计量：原「上下文 0% (2k/1M)」 ──────────────────── */
export const CONTEXT_USAGE_HINT = '这是 AI 一次能记住多少：数字越接近上限，越早的对话越容易被挤掉。';

/* ── 9. 上下文窗口口径（T-214）：上限跟着当前模型走，未知就说未知 ── */
/** 没识别到模型窗口时的读数（不出现任何上限数字/百分比） */
export const CONTEXT_WINDOW_UNKNOWN_LABEL = '上下文用量：未知（未识别到模型窗口）';
/** 未知态悬浮说明：为什么没有百分比 */
export const CONTEXT_WINDOW_UNKNOWN_NOTE =
  '这个模型没有声明自己的上下文窗口，所以不给百分比——不拿兜底数字冒充真实上限。';
/** 请求本身没拿到数据（与「窗口未知」区分开） */
export const CONTEXT_METER_UNREACHABLE_LABEL = '上下文用量：未知（这次没取到，点一下重试）';
/** T-219：请求失败/超时 —— 明确说「读取失败」，并告诉用户能点一下重试 */
export const CONTEXT_METER_UNREADABLE_LABEL = '上下文用量：读取失败（可点重试）';
/** T-219：还没选模型 —— 这不是「读取中」，也不是「窗口未知」，要各说各的 */
export const CONTEXT_NO_MODEL_LABEL = '上下文用量：未选择模型';
/** 未选择模型时的悬浮说明：为什么没有数字 */
export const CONTEXT_NO_MODEL_NOTE = '先在上面选一个模型，这里才会显示它能记住多少。';
/** 读取中的过渡态（必须很快离开，不留在界面上） */
export const CONTEXT_METER_LOADING_LABEL = '上下文用量：读取中…';
/** 读取失败/超时的悬浮说明：中性人话，不回显端点名与错误码 */
export const CONTEXT_METER_UNREADABLE_NOTE = '这次没读到用量，点一下重新读取；读不到时不显示 0%。';
/** 已知窗口时的那句话：上限是模型给的，不是软件设定 */
export const CONTEXT_WINDOW_IS_MODEL_NOTE =
  '上限来自模型本身：换成窗口不同的模型，这里的上限会跟着变。';
/** 成本提示：窗口不是越大越划算 */
export const CONTEXT_WINDOW_COST_HINT = '窗口越大越慢越贵：每次请求要过的内容更多。';
/** 材料比窗口更长：正解是分块/摘要，不是「无限」 */
export const CONTEXT_OVER_LIMIT_HINT = '材料比这个模型的窗口更长，建议分块发送，或先做摘要再发。';
/** 读数旁边那枚短提示（长句在悬浮说明里） */
export const CONTEXT_OVER_LIMIT_BADGE = '建议分块/摘要';

/** 1000 → 「1 千」、128000 → 「12.8 万」、1000000 → 「100 万」 */
export function formatAmountCn(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '0';
  const trim = (n: number) => String(Number(n.toFixed(1)));
  if (value >= 100_000_000) return `${trim(value / 100_000_000)} 亿`;
  if (value >= 10_000) return `${trim(value / 10_000)} 万`;
  if (value >= 1_000) return `${trim(value / 1_000)} 千`;
  return String(Math.round(value));
}

/** 上下文计量的唯一读法：「已用 2 千 / 上限 100 万」 */
export function formatContextUsage(used: number, limit: number): string {
  return `已用 ${formatAmountCn(used)} / 上限 ${formatAmountCn(limit)}`;
}

/**
 * 已知窗口时的完整读法（T-214）：
 * 「已用 7.8 万 / 当前模型窗口 12.8 万（扣除预留 8 千）」
 * 让用户一眼看出上限来自**模型本身**，且上限 = 窗口 − 预留。
 */
export function formatContextWindowUsage(used: number, window: number, reserved: number): string {
  return `已用 ${formatAmountCn(used)} / 当前模型窗口 ${formatAmountCn(window)}（扣除预留 ${formatAmountCn(reserved)}）`;
}

/* ── 10. 手机同屏端（views/mobile/MobileCompanionView）────────────── */
/**
 * T-216：这三句以前只写在组件里，测试又各抄一份，改文案时测试跟着假绿/假红。
 * 现在组件与用例都从这里取，改称呼只改这里一处。
 * 页面标题：原「专属移动同屏端」——强调的是"专属"，用户读不出这页能干什么。
 */
export const MOBILE_COMPANION_TITLE = '梨最好食 · 远程同屏';
/** 回到完整工作区的按钮（底栏） */
export const MOBILE_FULL_WORKSPACE = '完整工作区';
/** 同一个动作在顶栏的短写法 */
export const MOBILE_FULL_WORKSPACE_SHORT = '完整版';
export const MOBILE_TAB_READER = '同屏阅读';
export const MOBILE_TAB_MIRROR = '画面镜像';
export const MOBILE_TAB_REMOTE = '灵感遥控';

/* ── 11. 孵化步骤条的「勾」到底按什么判定（T-220）────────────────────
 * 用户原话：「第 6/8 步且各步有勾 —— 每一步的勾怎么判定？」
 * 勾以前只有一种绿勾，但背后是两件事：用户手动「标记本阶段完成」（记录态），
 * 以及系统看「这一阶段有没有录入内容」（自动推断）。两件事共用一个绿勾 =
 * 用户看到 7 个勾却不知道哪些是自己确认过的。这里把口径写成人话，界面只许引用。
 */
/** 步骤条下方常驻口径说明（打勾 ≠ 质量通过） */
export const STAGE_CHECK_RULE = '打勾 = 已录入内容，不代表质量通过（质量看「质量检查」）';
/** 两种勾各自叫什么（悬停与读屏共用同一份说法） */
export const STAGE_CHECK_CONFIRMED_LABEL = '你已确认完成';
export const STAGE_CHECK_CONTENT_LABEL = '已录入内容（自动判断）';

/* ── 12. 转成正式作品之后还能不能改（T-220）─────────────────────────
 * 用户原话：「点『一键转正式书架』…建好后不能一键撤回 — 若是想修改怎么办？」
 * 结论口径：不能一键撤回 ≠ 不能改。所以这句必须说清「之后怎么改」「怎么重做」，
 * 而不是只丢一句「不能一键撤回」让用户自己猜。
 */
export const CONVERT_TO_NOVEL_CONSEQUENCE =
  '会生成正式作品并进入你的书架（只进你自己的书架，不公开、不上传任何平台）；之后可以随时在作品里改；想从头再孵一版，可从作品另存一份新项目（原作品不受影响）';
/** 作品页 → 孵化项目的回流入口 */
export const BACK_TO_INCUBATION = '回到孵化项目';
/** 作品 → 复制设定成一份新孵化项目（重做路径） */
export const SAVE_AS_NEW_INCUBATION = '另存为新的孵化项目';


/* ── 13. 作品孵化质量检查浮层（T-221）────────────────────────────────
 * 用户原话：「作品孵化质量检查也需要检查优化」——原来只报 6 条阻断，
 * 每条点不动、不说怎样算完成、末尾还有一句「完整报告即『前往修复』入口见…」的病句。
 * 这里只放浮层要用的那几句；逐条内容（缺哪项、已完成几项）由面板按真实数据算，不写死。
 */
/** 原「机械检查」——用户读不懂"机械"，它查的就是必填项 */
export const QUALITY_CHECK_TERM = '必填项检查';
/** 全部通过时的那句话（不用"机械检查通过"这种内部口径） */
export const QUALITY_CHECK_ALL_PASSED = '必填项都填全了，可以继续。';
/** 分组按钮：直接调用该阶段已有的「AI 补齐空格」通道 */
export const QUALITY_CHECK_FILL_STAGE = '让 AI 补齐这一阶段';
/** 补齐后重算；内容也可能在别处改过，所以允许手动再点一次 */
export const QUALITY_CHECK_RECHECK = '重新检查';

/* ── 14. 技能与提示词设置（T-223）──────────────────────────────────
 * 用户原话：「一个页面中出现多个 skill 设置，为什么不集中？」
 * 同一个面板以前有 6 个叫法：Skill 设置 / AI 提示词配置 / 提示词技能 /
 * 风向标 Skill 设置 / 封面 Skill 设置 / 本页技能。界面只许引用这一个常量。
 */
/** 全站唯一的入口名（按钮、悬停提示、面板标题共用） */
export const SKILL_SETTINGS = '技能与提示词设置';
/** 从未保存过启用选择时的说明：系统按默认全开。用事实措辞，不用「未配置」（易被读成没装好/坏了） */
export const SKILL_SETTINGS_DEFAULT_ALL = '默认全开';
/** 已被本常量取代的旧叫法：只用于守卫用例，界面禁止再出现 */
export const SKILL_SETTINGS_RETIRED_NAMES = [
  'Skill 设置',
  'AI 提示词配置',
  '提示词技能',
  '本页技能',
  '风向标 Skill 设置',
  '封面 Skill 设置',
  '内置/提示词技能',
];

/* ── 15. 扫榜「今日创作风向标」的四种状态口径（T-222）──────────────────
 * 用户原话：「为什么还是样本不足？」——截图里数据根本没到（骨架屏还在转），
 * 徽标就写着「样本不足」，而该分类实际在榜 60 本。
 * 根因：老代码 sourceLabel() 把"来源不明"一律渲染成「样本不足」（状态撒谎）。
 * 这里把四件事分开说：生成中 / 已生成（AI 生成 或 本地兜底）/
 * 样本真不足（带真实计数与阈值 M）/ 其他不可用原因（各一句人话）。
 */
/** 数据未到时的徽标：说"在生成"，不许说任何失败原因 */
export const TREND_BADGE_GENERATING = '生成中…';
/** 报告由模型生成 */
export const TREND_BADGE_LLM = 'AI 生成';
/** 报告由本地确定性兜底生成（也是"有内容"，不是失败） */
export const TREND_BADGE_HEURISTIC = '本地兜底';

/** 样本真不足时带出真实计数与阈值，例如「样本不足（3/20 本）」 */
export function trendBadgeTooFew(count: number, min: number): string {
  return `样本不足（${count}/${min} 本）`;
}

/** 没有 AI 通道（不是样本问题） */
export const TREND_BADGE_AI_NOT_CONFIGURED = '未接入 AI';
/** 榜单取数失败（可重试） */
export const TREND_BADGE_UPSTREAM_FAILED = '榜单取数失败';
/** 榜单存档读不出来（结构变了） */
export const TREND_BADGE_STRUCTURE_CHANGED = '榜单存档异常';
/** 这个分类根本没有榜单数据（"没生成"，不是"样本不足"） */
export const TREND_BADGE_EMPTY = '暂无榜单数据';
/** 后端说不可用但没说是哪种：只许说"暂不可用"，不许猜原因 */
export const TREND_BADGE_UNKNOWN_REASON = '暂不可用';

/** 报告里某一项确实没生成出来时的占位：不许写成"样本不足"（那是另一件事） */
export const TREND_FIELD_EMPTY = '本期未生成这一项';

export const TREND_NOTE_TOO_FEW = '这个分类在榜的书太少，撑不起结论；先同步更多榜单再看。';
export const TREND_NOTE_AI_NOT_CONFIGURED = '这台机器还没接入 AI 通道，下面是按榜单数据自动归纳的版本。';
export const TREND_NOTE_UPSTREAM_FAILED = '这次没取到榜单数据，请稍后再试。';
export const TREND_NOTE_STRUCTURE_CHANGED = '榜单存档读不出来，重新同步一次即可。';
export const TREND_NOTE_EMPTY = '这个分类还没有榜单数据，先同步一次榜单。';
export const TREND_NOTE_UNKNOWN_REASON = '这次没有生成出可用的简报，请稍后再试。';

/* ── 15b. 「读不到」就说读不到（T-225）────────────────────────────────
 * 用户要求：不知道就说不知道，不许把"读不到"替换成某个具体原因。
 * 下面只有三类请求失败说法 + 三类 AI 没成的说法，全部是中性人话：
 * 不回显后端原文、端点名、堆栈，也不把异常翻译成一句结论。
 */
/** 趋势接口：请求没走通（断网 / 超时 / 被拦） */
export const TREND_LOAD_NETWORK_FAILED = '这次没连上服务，点重试再来一次。';
/** 趋势接口：服务回话了，但明确说这次没成 */
export const TREND_LOAD_SERVER_FAILED = '服务这次没给出结果，点重试再来一次。';
/** 趋势接口：回话读不懂（不是预期结构 / 读回来就散了） */
export const TREND_LOAD_PARSE_FAILED = '这次没拿到可用的风向，点重试再来一次。';

/** AI 没在时限内返回（本地兜底照看） */
export const TREND_BADGE_AI_TIMEOUT = 'AI 超时';
export const TREND_NOTE_AI_TIMEOUT = '这次 AI 没在时限内返回，下面是按榜单数据自动归纳的版本。';
/** AI 报了错 / 产出不可用 */
export const TREND_BADGE_AI_FAILED = 'AI 生成失败';
export const TREND_NOTE_AI_FAILED = '这次 AI 没生成成功，下面是按榜单数据自动归纳的版本。';
/** 后端说了"AI 这一环没成"，但没说哪种：只许照实说"没用上"，不猜原因 */
export const TREND_NOTE_AI_UNAVAILABLE = '这次没用上 AI，下面是按榜单数据自动归纳的版本。';

export type TrendLoadFailure = 'network' | 'server' | 'parse';

/**
 * 把一次趋势请求失败分成三类——三类都能说，但都不许说成别的原因。
 * 依据只有两样：有没有拿到响应、响应体能不能当结果读。
 */
export function classifyTrendFailure(error: any): TrendLoadFailure {
  const response = error?.response;
  if (!response) {
    // 一个响应都没拿到：断网 / 超时 / 被拦（axios 都带 code 或 request）。
    // 不是网络层的异常（自己代码炸了）不冒充"网络失败"。
    const code = String(error?.code || '');
    const transportLevel = Boolean(error?.isAxiosError || code || error?.request);
    return transportLevel ? 'network' : 'parse';
  }
  const body = response.data;
  if (typeof body === 'string' && body.trim()) {
    // 回来的是 HTML 错误页 / 纯文本：读不懂，不是"服务说这次没成"
    return 'parse';
  }
  if (body && typeof body === 'object' && 'success' in body) {
    return 'server';
  }
  return 'parse';
}

/** 三类失败的界面文案（唯一来源；调用方不许自己再拼一句） */
export function trendLoadFailureCopy(kind: TrendLoadFailure): string {
  if (kind === 'network') return TREND_LOAD_NETWORK_FAILED;
  if (kind === 'server') return TREND_LOAD_SERVER_FAILED;
  return TREND_LOAD_PARSE_FAILED;
}

/** 后端说"AI 这一环没成"时的说法；读不懂的值不许猜，落到"没用上 AI" */
export function trendAiReasonCopy(reason?: string | null): string | null {
  const text = String(reason ?? '').trim();
  if (!text) return null;
  if (text === 'ai_not_configured') return TREND_NOTE_AI_NOT_CONFIGURED;
  if (text === 'ai_timeout') return TREND_NOTE_AI_TIMEOUT;
  if (text === 'ai_error') return TREND_NOTE_AI_FAILED;
  return TREND_NOTE_AI_UNAVAILABLE;
}

/* ── 15c. 「多久以前」三态（T-225）────────────────────────────────────
 * 有记录但解析失败 ≠ 没有记录；也说不出一句"较早之前"这种具体时距。
 */
/** 真的没有这条记录 */
export const AGE_NEVER_RECORDED = '暂无记录';
/** 有记录，但时间读不出来 */
export const AGE_UNREADABLE = '记录时间读不出来';
/** 连数据时间字段都没有 */
export const DATA_TIME_UNKNOWN = '数据时间未知';
/** 有时间字段，但读不出来 */
export const DATA_TIME_UNREADABLE = '数据时间读不出来';

/** 时间戳统一到分钟：界面不显示微秒（2026-10-30 06:12:14.98085… → 2026-10-30 06:12） */
export function formatClockMinute(raw?: string | null): string {
  const s = String(raw ?? '').trim();
  if (!s) return '';
  const hit = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/.exec(s);
  if (hit) return `${hit[1]} ${hit[2]}`;
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const ts = new Date(s).getTime();
  if (!Number.isFinite(ts)) return '';
  const d = new Date(ts);
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/* ── 16. 跨页同一功能的统一叫法（T-224）─────────────────────────────
 * 排查表（docs/t223-skill-entry-audit.md）剩下的两类"同一目标两个名字"：
 *   模型配置中心：模型切换面板写「打开模型配置中心」、
 *                 本地模型气泡写「打开模型库配置中心」——都跳 /ai/models；
 *   推荐频率设置：推荐卡片 tooltip 写「频率设置」、气泡标题写「推荐频率设置」。
 */
/** 唯一名字：指向 /ai/models 的那颗齿轮（两个入口共用） */
export const MODEL_CONFIG_CENTER = '模型配置中心';
/** 被本常量取代的旧叫法：只用于守卫用例，界面禁止再出现 */
export const MODEL_CONFIG_CENTER_RETIRED_NAMES = [
  '打开模型配置中心',
  '打开模型库配置中心',
];

/* ── 17. 技能面板：分组、人话名称、一句话作用、什么时候用（T-226）──────
 * 用户原话：「你看看乱不乱？你站在新手小白用户角度了吗？」
 * 原来一屏 15 项技术名（拆书 L1 商业逆向工程师 / AI 封面词（JSON 正/负向）…），
 * 没有分组、没有一句话说明、不知道改了会影响什么。
 * 这里放的全部是**文案**：每一张卡 = 人话名 + 一句话作用 + 什么时候用。
 * 分组规则与搜索在 components/skill/skillCatalog.ts，本文件只管怎么说人话。
 */

export type SkillPlainGroupKey = 'ranking' | 'cover' | 'deconstruct' | 'incubate' | 'other';

/** 分组顺序即界面上的顺序：小白最常改的排前面 */
export const SKILL_GROUP_ORDER: SkillPlainGroupKey[] = ['ranking', 'cover', 'deconstruct', 'incubate', 'other'];

/** 每组一句话：这组东西决定 AI 做什么 */
export const SKILL_GROUP_COPY: Record<SkillPlainGroupKey, { title: string; intro: string }> = {
  ranking: { title: '扫榜', intro: '决定 AI 怎么读榜单、怎么下市场判断' },
  cover: { title: '封面', intro: '决定 AI 怎么想出封面画面、怎么写生图描述' },
  deconstruct: { title: '拆书', intro: '决定 AI 怎么把别人的书拆成你能用的套路' },
  incubate: { title: '孵化', intro: '决定 AI 在孵化工作台各阶段怎么帮你想' },
  other: { title: '其它', intro: '其余用途：审读、润色、灵感、对话等' },
};

/** 面板顶部唯一一次解释：小白第一次看到「提示词」三个字时能懂 */
export const SKILL_PANEL_GLOSSARY =
  '提示词 = 告诉 AI 怎么做的说明书。下面每一项就是一份说明书，改哪一条，用它的那个功能就换成你写的说法。';

export type SkillPlainStageCopy = {
  /** 对应的技术文件（后端技能 id），只是给内部对齐用，界面次行才显示 */
  skillId: string;
  plainName: string;
  purpose: string;
};

export type SkillPlainCardCopy = {
  /** 稳定 key，只用于渲染与测试 */
  key: string;
  group: SkillPlainGroupKey;
  /** 人话名称：主标题，小白读完就知道这是干嘛的 */
  plainName: string;
  /** 一句话作用：它替 AI 做了什么判断 */
  purpose: string;
  /** 什么时候触发：什么时候会用到这一条 */
  trigger: string;
  /** 这一条实际包含哪些技术文件（一个或多个） */
  skillIds: string[];
  /** 多个技术文件其实是同一件事的不同阶段时，在这里分阶段说明 */
  stages?: SkillPlainStageCopy[];
  /** 为什么要分成几段（只有需要解释时才写） */
  note?: string;
};

/** 每一张卡片的全部文案。新增技能时在这里补一行即可（找不到就按原名自动兜底） */
export const SKILL_PLAIN_CARDS: SkillPlainCardCopy[] = [
  /* ── 扫榜 ── */
  {
    key: 'ranking-wind',
    group: 'ranking',
    plainName: '今日风向标',
    purpose: '读一遍榜单，给出今天的市场判断和几条能直接写的灵感',
    trigger: '打开扫榜页时自动用',
    skillIds: ['trend_wind_vane'],
  },
  {
    key: 'ranking-scan',
    group: 'ranking',
    plainName: '扫榜：五步分析',
    purpose: '把榜单分五步读完，给出趋势结论和避开撞梗的灵感包',
    trigger: '在扫榜页点「开始扫榜」时用',
    skillIds: ['ranking_scan_prompt'],
  },
  {
    key: 'ranking-trend',
    group: 'ranking',
    plainName: '榜单趋势分析',
    purpose: '读榜单条目，提炼题材趋势和还能切的空档',
    trigger: '扫榜页生成趋势简报时用',
    skillIds: ['trend_analysis'],
  },
  {
    key: 'ranking-method',
    group: 'ranking',
    plainName: '排行榜分析方法',
    purpose: '给榜单分析定方法：怎么从书名和标签看出题材热度',
    trigger: '每次分析榜单前先读它',
    skillIds: ['ranking_analysis_prompt'],
  },
  {
    key: 'ranking-default',
    group: 'ranking',
    plainName: '榜单分析默认稿',
    purpose: '你没单独设置过时，榜单分析就用这一份',
    trigger: '没改过设置时自动用',
    skillIds: ['default_ranking_analysis'],
  },
  {
    key: 'market-default',
    group: 'ranking',
    plainName: '市场风向默认稿',
    purpose: '你没单独设置过时，市场风向按这一份做',
    trigger: '没改过设置时自动用',
    skillIds: ['default_market_analysis'],
  },

  /* ── 封面 ── */
  {
    key: 'cover-json',
    group: 'cover',
    plainName: '封面关键词：正面 / 负面',
    purpose: '按书名和简介写出画面里要什么、不要什么，再交给生图',
    trigger: '在封面工作室出封面词时用',
    skillIds: ['cover_prompt_json'],
  },
  {
    key: 'cover-designer',
    group: 'cover',
    plainName: '封面画面词助手',
    purpose: '把作品信息写成英文画面词，适配 3:4 竖版封面',
    trigger: '生图之前自动用',
    skillIds: ['cover_prompt_designer'],
  },
  {
    key: 'cover-concept',
    group: 'cover',
    plainName: '封面概念总监',
    purpose: '一次给出四个风格完全不同的封面构图方案',
    trigger: '在封面工作室点「出概念」时用',
    skillIds: ['cover_concept_art_director'],
  },
  {
    key: 'cover-style',
    group: 'cover',
    plainName: '封面风格分析',
    purpose: '看参考封面的配色和风格，给出结构化结论',
    trigger: '上传参考图时用',
    skillIds: ['cover_style_analyst'],
  },
  {
    key: 'cover-final',
    group: 'cover',
    plainName: '封面成图词终稿',
    purpose: '把概念和参考图合成一句真正能用的生图描述',
    trigger: '封面出图时用',
    skillIds: ['cover_v2_prompt'],
  },
  {
    key: 'cover-negative',
    group: 'cover',
    plainName: '封面负面词（默认）',
    purpose: '列出画面里不要出现的东西，比如文字和畸形手指',
    trigger: '每次生图都带上',
    skillIds: ['default_negative'],
  },

  /* ── 拆书：三份文件其实是同一件事的两步 + 一条总规则，列表里只出现一张卡 ── */
  {
    key: 'deconstruct-book',
    group: 'deconstruct',
    plainName: '拆书',
    purpose: '把一本书拆成能重复用的套路：先判断它靠什么赚钱，再逐章拆开',
    trigger: '在拆书入口点「开始拆」时自动用',
    skillIds: ['l1_system', 'l2_system', 'deconstruct_prompt'],
    stages: [
      {
        skillId: 'l1_system',
        plainName: '第一步：判断商业结构',
        purpose: '只看简介和分类，先判断这本书靠什么留住人（输入几百字）',
      },
      {
        skillId: 'l2_system',
        plainName: '第二步：拆到章节',
        purpose: '拿前十章正文逐章拆（输入几万字）',
      },
      {
        skillId: 'deconstruct_prompt',
        plainName: '总规则：写了就优先用它',
        purpose: '这里填过内容，第一步就以它为准；留空则用内置的第一步规则',
      },
    ],
    note: '为什么不合成一份：这两步是两次独立的模型调用，输入量差几十倍（几百字 vs 几万字）。塞进一份会截断，也会更贵。',
  },
  {
    key: 'deconstruct-outline',
    group: 'deconstruct',
    plainName: '拆书：拆章纲',
    purpose: '把全书章纲按拆书的标准逐章梳理一遍',
    trigger: '拆章纲时用',
    skillIds: ['outline_system'],
  },
  {
    key: 'deconstruct-opening',
    group: 'deconstruct',
    plainName: '拆书：爆款开篇',
    purpose: '专门拆前五章，看它靠什么把人抓住',
    trigger: '拆开篇时用',
    skillIds: ['opening_system'],
  },
  {
    key: 'deconstruct-merge',
    group: 'deconstruct',
    plainName: '拆书：全书报告汇总',
    purpose: '把逐段结果合成一份全书商业拆解报告',
    trigger: '拆书最后一步自动用',
    skillIds: ['merge_report_system'],
  },

  /* ── 孵化 ── */
  {
    key: 'incubate-chat',
    group: 'incubate',
    plainName: '孵化对话',
    purpose: '在孵化台跟你聊清楚想法，再往下推进',
    trigger: '打开孵化工作台时用',
    skillIds: ['incubate_assistant_chat'],
  },
  {
    key: 'incubate-draft',
    group: 'incubate',
    plainName: '孵化对话草稿',
    purpose: '把聊到的零散想法整理成能继续用的草稿',
    trigger: '聊完一轮时用',
    skillIds: ['incubate_assistant_draft'],
  },
  {
    key: 'incubate-scan',
    group: 'incubate',
    plainName: '孵化：榜单参考',
    purpose: '在孵化台里看看同类书是怎么起量的',
    trigger: '在孵化台看榜单参考时用',
    skillIds: ['incubate_ranking_scan'],
  },
  {
    key: 'incubate-system',
    group: 'incubate',
    plainName: '孵化总纲',
    purpose: '给孵化台每个阶段定同一个调子',
    trigger: '孵化台各阶段都用它',
    skillIds: ['incubate_system'],
  },
  {
    key: 'incubate-stages',
    group: 'incubate',
    plainName: '孵化：各阶段细规则',
    purpose: '孵化台每一步各有一份，写清楚这一步该产出什么',
    trigger: '走到对应那一步时用',
    skillIds: [
      'incubate_stage_title', 'incubate_stage_intro', 'incubate_stage_world',
      'incubate_stage_characters', 'incubate_stage_gold_finger',
      'incubate_stage_outline', 'incubate_stage_category',
    ],
    stages: [
      { skillId: 'incubate_stage_title', plainName: '起书名', purpose: '这一步决定 AI 给出什么样的书名' },
      { skillId: 'incubate_stage_intro', plainName: '写简介', purpose: '这一步决定 AI 怎么写简介' },
      { skillId: 'incubate_stage_world', plainName: '世界观', purpose: '这一步决定 AI 怎么搭世界观' },
      { skillId: 'incubate_stage_characters', plainName: '人物', purpose: '这一步决定 AI 怎么设计人物' },
      { skillId: 'incubate_stage_gold_finger', plainName: '金手指', purpose: '这一步决定 AI 怎么给主角设外挂' },
      { skillId: 'incubate_stage_outline', plainName: '大纲', purpose: '这一步决定 AI 怎么铺大纲' },
      { skillId: 'incubate_stage_category', plainName: '分类与标签', purpose: '这一步决定 AI 怎么定分类和标签' },
    ],
  },
];

/** 找不到人话文案时的兜底（宁可说"还没写说明"，也不假造一句） */
export const SKILL_PLAIN_FALLBACK_PURPOSE = '这一项还没写人话说明，作用见下行的原名';
export const SKILL_PLAIN_FALLBACK_TRIGGER = '在用到它的功能里自动用';

/* 面板自身的界面文案（加载 / 空 / 失败 / 展开 / 次行小字） */
export const SKILL_PANEL_SEARCH_PLACEHOLDER = '搜一下：名字、作用、分组都能搜';
export const SKILL_PANEL_LOADING = '正在读取技能列表…';
export const SKILL_PANEL_EMPTY = '这里还没有可改的项';
export const SKILL_PANEL_EMPTY_SEARCH_PREFIX = '没搜到「';
export const SKILL_PANEL_EMPTY_SEARCH_SUFFIX = '」，换个词试试';
export const SKILL_PANEL_ERROR = '列表没读出来，请稍后再试';
/** 单项正文读不出来（与"列表读不出来"分开说，别把两件事混成一句） */
export const SKILL_PANEL_DETAIL_ERROR = '这一项的正文没读出来，请稍后再试';
/** 保存/恢复失败：只说人话，不回显后端错误码 */
export const SKILL_PANEL_SAVE_ERROR = '没保存成功，请稍后再试';
export const SKILL_PANEL_RESTORE_ERROR = '没恢复成功，请稍后再试';
export const SKILL_PANEL_RETRY = '重试';
export const SKILL_PANEL_WHEN_LABEL = '什么时候用';
export const SKILL_PANEL_TECH_LABEL = '原名';
export const SKILL_PANEL_STAGE_LABEL = '这一步';
export function skillPanelShowAll(count: number): string {
  return `查看全部（${count} 张卡片）`;
}
export const SKILL_PANEL_SHOW_PAGE_ONLY = '只看本页相关的';

/* ── 技能「改正文 / 恢复默认 / 停用 / 删除」（T-337）─────────────────────
 *
 * 用户口径：「内置技能不能彻底删除，其他技能可以」。
 * 所以界面上两类技能的按钮必须**看起来就不一样**：
 *   内置（产品自带）→ 编辑正文 / 恢复默认 / 停用
 *   我的（自己新建）→ 编辑正文 / 删除
 * 文案里不给内置技能出现「删除」二字：那会让人以为点下去就彻底没了。
 */
export const SKILL_SOURCE_LABEL_BUILTIN = '来源：内置';
export const SKILL_SOURCE_LABEL_MINE = '来源：我的';
export const SKILL_SOURCE_LABEL_LEARNED = '来源：自动学习';
export const SKILL_MODIFIED_TAG = '已修改';
export const SKILL_MODIFIED_HINT = '已存为你的覆盖版，内置原版还在';
export const SKILL_ORIGINAL_KEPT_HINT = '你的改动单独存放，原版不会被改掉';

export const SKILL_ACTION_EDIT_BODY = '编辑正文';
export const SKILL_ACTION_SAVE_BODY = '保存正文';
export const SKILL_ACTION_RESTORE_DEFAULT = '恢复默认';
export const SKILL_ACTION_DISABLE = '停用';
export const SKILL_ACTION_ENABLE = '恢复启用';
export const SKILL_ACTION_DELETE = '删除';
export const SKILL_ACTION_DISCARD = '放弃修改';

export const SKILL_ARCHIVED_SECTION = '已停用';
export const SKILL_ARCHIVED_EMPTY = '没有被停用的技能';
export const SKILL_ARCHIVED_HINT = '停用只是收起来：随时能恢复，原文件不会丢';

export const SKILL_SAVE_OK = '已保存，改过什么都有记录';
export const SKILL_RESTORE_OK = '已恢复默认，回到原版了';
export const SKILL_DISABLE_OK = '已停用，随时能恢复';
export const SKILL_ENABLE_OK = '已恢复启用';
export const SKILL_DELETE_OK = '已删除';

export const SKILL_DISABLE_CONFIRM_TITLE = '停用这个技能？';
export const SKILL_DISABLE_CONFIRM_BODY =
  '停用后它不再参与写作，也不会出现在可用技能里；随时可以在「已停用」里恢复。';
export function skillDeleteConfirmTitle(name: string): string {
  return `删除「${name}」？`;
}
export const SKILL_DELETE_CONFIRM_BODY = '删除后这个技能的文件会从技能目录里移除，无法撤销。';
export const SKILL_DELETE_CONFIRM_OK = '删除';
export const SKILL_BUILTIN_UNDELETABLE = '内置技能不能删除，可以停用';
export const SKILL_MINE_NO_DEFAULT = '「我的」技能没有出厂原版可恢复';


/* ── 10. T-229 对话列表：新建了要看得见 / 拖拽调宽 ──────────────────── */
/** 点了「新建对话」但还没发消息的那一条：不给它名字，用户就以为"没新建成功" */
export const NEW_CHAT_DRAFT_TITLE = '新对话（还没开始）';
/** 占位行的次行小字：说清楚它去哪了（发第一条消息才保存） */
export const NEW_CHAT_DRAFT_NOTE = '发第一条消息后自动命名并保存';
/** 「新建对话」按钮在占位态下的说明（连点不会堆空会话） */
export const NEW_CHAT_DRAFT_BUTTON_HINT = '已经在新建中：直接开始打字就是这一条';
/** 列表右边缘拖拽把手 */
export const CHAT_LIST_RESIZE_LABEL = '拖动调整对话列表宽度';
/** 拖到最窄时出现的收起按钮 */
export const CHAT_LIST_COLLAPSE_LABEL = '收起对话列表';

/* ── 10b. T-349 会话摘要标题：自动起名，用户可改 ────────────────────── */
/** 会话行右侧「更多」按钮（菜单里给改名/重新生成标题） */
export const CHAT_SESSION_MORE_LABEL = '更多操作';
/** 手动改名：手动标题优先于自动摘要标题，且此后不再被自动覆盖 */
export const CHAT_SESSION_RENAME_LABEL = '重命名';
/** 重新生成标题（手动改过名的会话会先二次确认，避免悄悄覆盖用户的名字） */
export const CHAT_SESSION_REGENERATE_LABEL = '重新生成标题';
/** 改名输入框的说明：回车保存、Esc 取消 */
export const CHAT_SESSION_TITLE_INPUT_HINT = '输入标题后回车保存，Esc 取消';

/* ── 10c. T-403 会话列表：分组 / 置顶 / 归档 / 排序 ────────────────────
 * 分组口径与本体一致：置顶 → 今天 → 昨天 → 最近 7 天 → 更早 → 已归档；
 * 空分组整块不渲染（能用的才展示），所以这里的标题只在有内容时出现。
 */
/** 置顶分组标题（置顶会话永远排在最上面） */
export const CHAT_SESSION_GROUP_PINNED = '置顶';
export const CHAT_SESSION_GROUP_TODAY = '今天';
export const CHAT_SESSION_GROUP_YESTERDAY = '昨天';
export const CHAT_SESSION_GROUP_LAST7 = '最近 7 天';
export const CHAT_SESSION_GROUP_EARLIER = '更早';
/** 归档后的会话从主列表移出，进这个分组（可恢复） */
export const CHAT_SESSION_GROUP_ARCHIVED = '已归档';
/** 「更多操作」里的置顶 / 取消置顶 */
export const CHAT_SESSION_PIN_LABEL = '置顶';
export const CHAT_SESSION_UNPIN_LABEL = '取消置顶';
/** 「更多操作」里的归档 / 恢复 */
export const CHAT_SESSION_ARCHIVE_LABEL = '归档';
export const CHAT_SESSION_RESTORE_LABEL = '恢复';
/** 排序切换（两种都在组内生效，选择记在 localStorage） */
export const CHAT_SESSION_SORT_LABEL = '排序';
export const CHAT_SESSION_SORT_ACTIVITY = '最近活动';
export const CHAT_SESSION_SORT_CREATED = '创建时间';
/** 分组标题的朗读文案：说清楚点一下是收起还是展开 */
export function chatSessionGroupToggleHint(label: string, collapsed: boolean): string {
  return collapsed ? `展开「${label}」` : `收起「${label}」`;
}

/* ── 11. T-230 封面创作页：参数面板拖拽调宽 ──────────────────── */
/** 「封面参数」面板左外沿拖拽把手（与对话列表把手同一句话术形状） */
export const COVER_PARAM_RESIZE_LABEL = '拖动调整参数面板宽度';

/* ── 16. 同步进度（T-239）─────────────────────────────────────────────
 * 用户口径：进度要看得见；「已有任务在跑」是正常态、不许弹红；
 * 真失败给中性人话 + 重试；卡住只说「似乎中断」，不冒充成功。
 */
/** 完成后短暂出现的完成态（几秒后淡出，不常挂） */
export const SYNC_PROGRESS_DONE_PREFIX = '刚刚同步完成';
/** 进度 10 分钟没推进：中性说法，不做结论 */
export const SYNC_PROGRESS_STALLED = '同步似乎中断了（可重试）';
/** 点同步时后端回「已有任务在跑」：这是正常态 */
export const SYNC_ALREADY_RUNNING = '已在同步中';
/** 上次同步确实失败了（last_sync_error 非空）：中性人话 + 重试 */
export const SYNC_LAST_FAILED = '上次同步没成功，点重试再来一次。';
/** 同步进行中不显示「更新: 19 小时前」这种自相矛盾的时间 */
export const SYNC_UPDATING_AFTER = '同步完成后更新';
/** 频率未知（后端新枚举前端没跟）时明确说不知道 */
export const SYNC_NEXT_UNKNOWN = '未知';
/** 该同步了但下一次时刻算不出来（后端也没给未来值） */
export const SYNC_NEXT_PENDING = '待调度';

/* ── 17. 同步黄条的三态（T-241）─────────────────────────────────────
 * 「从来没跑过」不是「跑失败」。旧判据只看"不在跑 + 没到 done"，把 idle 也当成失败，
 * 还配上了一句只有开发才看得懂的内部口径 —— 现在改成三态，不发起就没话说。
 */
/** 本轮的同步一个分类都没推进（发起过、已停下、completed 还是 0）：中性、可重试 */
export const SYNC_NOT_ADVANCED = '这次同步没有推进，点重试再来一次。';
/** 从没同步过时的引导（不是错误，只是一句话） */
export const SYNC_NEVER_RUN_HINT = '还没同步过，点右侧刷新开始同步';

/* ── 18. 同步状态的"还没拿到"（T-242）────────────────────────────────
 * 「还没拉到」不是「没有记录」。首屏请求未回前给不确定态（省略号），
 * 拉失败给一句中性人话并自动重试——不许把两者都塌成「暂无记录」。
 */
/** 首屏请求未回：状态未知，只许用不确定态（骨架/省略号） */
export const SYNC_STATUS_PENDING = '…';
/** 这次没拉到同步状态：中性人话，说明会自动重试，不解释内部原因 */
export const SYNC_STATUS_UNREADABLE = '同步状态暂时读不到，稍后自动重试';
/** 同步没跑到 done 就停了：不冒充成功，也不断言失败 */
export const SYNC_MAYBE_UNFINISHED = '可能没跑完';

/* ── 19. 封面参考图分析（T-255）─────────────────────────────────────
 * 只有能看图的模型才配出现在「分析模型」里；没有就明说没有，
 * 并把「按色彩估算风格」交到用户手上（点了才算，且自报家门）。
 */
/** 用户选了看不了图的模型：在选择的那一刻就拦，不等点按钮才失败 */
export const COVER_ANALYZE_VISION_ONLY_HINT = '这个模型看不了图片，请换一个';
/** 一个能看图的模型都没有：按钮禁用 + 只给这一行原因 */
export const COVER_ANALYZE_NO_VISION_REASON = '当前没有能看图的模型，暂时无法分析参考图';
/** 不依赖模型的降级按钮（用户可点，不自动冒充完成） */
export const COVER_ANALYZE_COLOR_STATS_BUTTON = '按色彩估算风格';
/** 色彩统计结果必须标注来源，不许冒充「模型看过图」 */
export const COVER_ANALYZE_COLOR_STATS_NOTICE = '这是按色彩统计估算的（未经模型看图）';
/* ── 19.0 封面分析失败：一句中性说法 + 一句可执行下一步（T-425）──────
 * 现场：本机视觉模型没起，界面同时弹两条横幅，其中一条带着上游原文
 * 「AI 服务暂时不可用… (Last error: All connection attempts failed)」。
 * 失败不止一种，用户能做的也不一样 —— 所以按四类各给一句话，
 * 每句都必须能指向下一步；上游原文 / 端点 / 状态码一律不出现。
 * message 与 backend/app/api/cover.py 的 ANALYZE_*_MESSAGE 逐字一致
 * （backend/tests 有对齐断言，改一边不改另一边会红）。
 */
export type CoverAnalyzeFailureKind =
  | 'local_model_down'
  | 'local_model_warming'
  | 'upstream_unreachable'
  | 'upstream_rejected'
  | 'timeout'
  | 'model_blind'
  | 'reply_unusable'
  | 'unknown';

export interface CoverAnalyzeFailureCopy {
  message: string;
  action: string;
}

export const COVER_ANALYZE_FAILURE_COPY: Record<CoverAnalyzeFailureKind, CoverAnalyzeFailureCopy> = {
  /** 本机视觉模型没起：用户自己能去启动那一台 */
  local_model_down: { message: '本机视觉模型没在运行', action: '去『本地推理引擎』点启动' },
  /** 刚点过启动，模型还在加载 */
  local_model_warming: { message: '本机视觉模型还在加载', action: '等它加载完再点一次分析' },
  /** 远端模型服务连不上 */
  upstream_unreachable: { message: '连不上分析用的模型服务', action: '确认那个模型服务在运行，再试一次' },
  /** 鉴权 / 额度 */
  upstream_rejected: { message: '模型服务拒绝了这次分析', action: '检查这个模型的密钥和额度，再试一次' },
  /** 超时 */
  timeout: { message: '这次分析超时了', action: '再试一次；图太大就换张小一点的' },
  /** 选了看不了图的模型 */
  model_blind: { message: '这个模型看不了图片，请换一个', action: '换一个能看图的模型' },
  /** 上游回了空 / 不合法内容 */
  reply_unusable: { message: '模型回了看不清的内容', action: '再试一次；还不行就换一个模型' },
  /** 认不出来的失败：只说人话，不猜原因 */
  unknown: { message: '这次没分析成功，可以再试一次', action: '确认模型配置后再试，或换一张参考图' },
};

/** 认不出原因时的兜底（保留旧名，语义已改成中性人话） */
export const COVER_ANALYZE_BUSY = COVER_ANALYZE_FAILURE_COPY.unknown.message;
/** 该生图模型没有负向约束入参：回显栏不给假值，只给这一句（T-257） */
export const COVER_NEGATIVE_UNSUPPORTED = '该模型不支持负向约束';

/* ── 19.1 封面「分析结果」卡（T-265）──────────────────────────────────
 * 用户原话「选择好参考图后进行分析，但是用户看不到分析出的内容」。
 * 后端给了 8+ 个字段，界面过去只显示 3 个且贴在右栏底部 ⇒ 这张卡把
 * 后端返回的字段原样摊开：色板可复制、逐行字段、关键词成标签、构图细节折叠。
 */
/** 卡片标题：分析完成就紧跟参考图给这一张卡，不再埋在栏底 */
export const COVER_ANALYSIS_CARD_TITLE = '分析结果';
/** 来源徽标：模型真的看过图 */
export const COVER_ANALYSIS_SOURCE_VISION = '本地视觉模型';
/** 来源徽标：只做了像素统计，不许冒充「模型看过图」 */
export const COVER_ANALYSIS_SOURCE_COLOR_STATS = '按色彩统计估算（未经模型看图）';
/** 字段名 → 人话（顺序即界面顺序） */
export const COVER_ANALYSIS_TEXT_FIELDS: { key: string; label: string }[] = [
  { key: 'mood', label: '情绪' },
  { key: 'lighting', label: '光照' },
  { key: 'texture', label: '质感' },
  { key: 'composition', label: '构图' },
  { key: 'visual_density', label: '画面密度' },
  { key: 'art_direction', label: '美术方向' },
];
/** 构图子对象的字段名 → 人话（折叠区里逐行给） */
export const COVER_ANALYSIS_COMPOSITION_FIELDS: { key: string; label: string }[] = [
  { key: 'focal_subject', label: '画面主体' },
  { key: 'character_desc', label: '人物' },
  { key: 'scene_desc', label: '场景' },
  { key: 'subject_area', label: '主体占比' },
  { key: 'shot_type', label: '景别' },
  { key: 'camera_angle', label: '机位' },
  { key: 'foreground_elements', label: '前景元素' },
  { key: 'background_desc', label: '背景' },
  { key: 'negative_space', label: '留白' },
  { key: 'visual_hierarchy', label: '视觉层级' },
  { key: 'depth_of_field', label: '景深' },
  { key: 'atmosphere', label: '氛围' },
];
export const COVER_ANALYSIS_PALETTE_LABEL = '色板';
export const COVER_ANALYSIS_KEYWORDS_LABEL = '风格关键词';
export const COVER_ANALYSIS_COPY_HINT = '点色块复制色值';
export const COVER_ANALYSIS_COPIED = '已复制';
/** 后端没给这个字段：显式破折号，不留空、不留假值 */
export const COVER_ANALYSIS_MISSING = '—';
/** 返回 200 但字段全空：如实说「没读到」，并指出去哪点降级估算 */
export const COVER_ANALYSIS_EMPTY = '分析完成，但没读到可用的风格字段（可点「按色彩估算风格」）';
export const COVER_ANALYSIS_COMPOSITION_TOGGLE = (count: number): string => '构图细节（' + count + ' 项）';

/* ── 20. 控制台审计栏：空 ≠ 读不到（T-257）──────────────────────────
 * 空列表才配说「暂无记录」；请求失败只说「读不到」，不回显端点名/内部码。
 */
/** 后端确实返回了 0 条 */
export const CONSOLE_AUDIT_EMPTY = '暂无审计记录。';
/** 这次请求没走通（断网/超时/服务异常）：不许说成「没有记录」 */
export const CONSOLE_AUDIT_UNREADABLE = '这次没读到审计记录，稍后再试一次。';

/* ── 21. 可选本地引擎（strata）：三态各一句 + 一句门槛（T-259）───────────
 * 纪律：
 *  - 三态文案互不相同，且都是中性人话（不回显地址/端口/状态码）；
 *  - 「适合 32GB 以上内存的机器」这句**只在选择该引擎时**出现（本文件供 Tooltip 用），
 *    不做常驻段落；
 *  - 全组件不出现下载/安装按钮：模型由用户自己放进固定目录。
 */
export const STRATA_ENGINE_TITLE = '本地引擎（大模型）';
/** 三态（未检测到 / 已连接 / 连接失败）——措辞与后端 MESSAGE_* 一致 */
export const STRATA_ENGINE_NOT_DETECTED = '没有检测到本地引擎在运行';
export const STRATA_ENGINE_CONNECTED = '已连接';
export const STRATA_ENGINE_FAILED = '连接失败，请稍后再试';
/** 引擎进程崩溃/被关掉：如实说已停止，不假装还在跑 */
export const STRATA_ENGINE_STOPPED = '引擎已停止';
/** 没有可用显卡：独立状态，不是「连接失败」 */
export const STRATA_ENGINE_NO_GPU = '这台机器没有可用的显卡，用不了这个引擎';
/** 驱动太老（sm < 6.0）：算「用不了」，只在用户要选这台引擎时给一句人话，不给假按钮 */
export const STRATA_ENGINE_DRIVER_OUTDATED = '更新显卡驱动后再试';

export const STRATA_ENGINE_START = '启动引擎';
export const STRATA_ENGINE_STOP = '停止引擎';
export const STRATA_ENGINE_RETRY = '重新检测';

export const STRATA_ENGINE_MODEL_LABEL = '用哪个模型';
export const STRATA_ENGINE_ADDRESS_LABEL = '引擎地址';
export const STRATA_ENGINE_SAVE = '保存';
export const STRATA_ENGINE_SAVED = '已保存';
export const STRATA_ENGINE_SAVE_FAILED = '没保存成功，请稍后再试';
export const STRATA_ENGINE_NO_MODELS = '还没有可用的模型';
/** A3：不可用/读取失败明示（不再整块消失） */
export const STRATA_ENGINE_CHECKING = '正在检测本地引擎…';
export const STRATA_ENGINE_LOAD_FAILED = '本地引擎状态读取失败，暂时无法确认能不能用';
export const STRATA_ENGINE_NOT_INSTALLED = '固定路径里没有引擎文件，这个引擎暂时用不了';
/** 模型一律走固定目录（路径由后端给出，前端不写死） */
export const strataEnginePutModelsHint = (dir: string): string =>
  '把模型放进 ' + (dir || '软件的数据目录') + ' 即可';
/** 硬件门槛：只在选择/查看该引擎时给一句人话 */
export const STRATA_ENGINE_SIZE_HINT = '这类引擎适合 32GB 以上内存的机器';
/** 三态 → 显示文案（唯一映射，组件不再自己拼） */
export const STRATA_ENGINE_STATE_TEXT: Record<string, string> = {
  not_detected: STRATA_ENGINE_NOT_DETECTED,
  connected: STRATA_ENGINE_CONNECTED,
  failed: STRATA_ENGINE_FAILED,
  unavailable_no_gpu: STRATA_ENGINE_NO_GPU,
  unavailable_driver: STRATA_ENGINE_DRIVER_OUTDATED,
};

/* ── 22. 章节发布与版本记录（T-261）─────────────────────────────────
 * 纪律：
 *  - 徽标只在**确实有已发布版本**时出现；未发布什么都不显示（不给灰的「未发布」）；
 *  - 三种状态文案互不相同：「发布没成功」/「暂时读不到版本记录」/「还没有版本记录」，
 *    读不到 ≠ 没有，绝不允许把前者说成后者；
 *  - 失败一律中性一句话，不回显端点名 / 版本号 / 内部错误码。
 */
export const PUBLISH_ENTRY = '标记定稿';
export const PUBLISH_ENTRY_HINT = '把最新一版标记为定稿（只是梨白内部标记，不会发到任何平台）';
/** 已发布徽标：版本号是唯一能给用户看的发布信息 */
export const publishedBadge = (version: number): string => '已定稿 v' + version;
/** 徽标悬停：发布时间（调用处已把 ISO 格式化成人话） */
export const publishedAtHint = (time: string): string => '标记定稿时间 ' + time + '（内部标记，未发到平台）';
/** 发布没成功：中性一句话，不带端点/版本号/状态码 */
export const PUBLISH_FAILED = '标记定稿没成功，请稍后再试';
/** 空章定稿拦截（P0-1）：正文为空不许标记定稿 */
export const PUBLISH_EMPTY = '这一章正文是空的，不能标记定稿';

export const VERSIONS_PANEL_TITLE = '版本记录';
export const VERSIONS_LOADING = '正在读版本记录…';
/** 这次没读到：**不许**说成「还没有版本记录」 */
export const VERSIONS_UNREADABLE = '暂时读不到版本记录';
/** 后端确实返回了 0 版 */
export const VERSIONS_EMPTY = '还没有版本记录';
export const VERSIONS_RETRY = '重新读一次';

export const VERSION_ROW_LABEL = (version: number): string => 'v' + version;
export const versionWords = (words: number): string => words + ' 字';
export const versionPreviewTitle = (version: number): string => 'v' + version + ' 的正文';
export const VERSION_PREVIEW_LOADING = '正在读这一版…';
export const VERSION_PREVIEW_FAILED = '这一版暂时读不到，请稍后再试';
export const VERSION_BACK_TO_LIST = '返回版本列表';
export const VERSION_PUBLISH_ONE = '把这一版标记为定稿';
export const VERSION_PUBLISHED_MARK = '已定稿';
/** 版本来源 → 人话（后端只给 manual_save / revision） */
export const versionSourceLabel = (source: string): string => {
  if (source === 'revision') return 'AI 改写后保存';
  if (source === 'manual_save') return '手动保存';
  return '保存记录';
};

/* ── 23. 封面创作页「提示词」输入（T-267）──────────────────────────────
 * 用户原话「封面创作没有提示词输入框」：过去 state 与扫榜预填都在，
 * 但页面上没有任何地方能写/改/粘贴 ⇒ 这条链路对用户等于不通。
 * 这一块只做三件事：能写、能看出是扫榜带进来的、生成后能核对到底用了什么。
 */
/** 块标题 */
export const COVER_PROMPT_BLOCK_TITLE = '提示词';
/** 整块折叠/展开（默认展开，折叠状态只在本次会话内记住） */
export const COVER_PROMPT_BLOCK_TOGGLE = (open: boolean): string =>
  open ? '收起提示词' : '展开提示词';
/** 正向输入框占位：说清楚这里写的是「画什么」 */
export const COVER_PROMPT_PLACEHOLDER = '写下或粘贴正向提示词：画面里要有什么';
/** 负向输入框占位：说清楚这里写的是「不要出现什么」 */
export const COVER_NEGATIVE_PLACEHOLDER = '写下或粘贴负向提示词：画面里不要有什么';
/** 负向折叠条（默认收起：不想写负向的人不该被它挡住） */
export const COVER_NEGATIVE_TOGGLE = (open: boolean): string =>
  open ? '负向提示词' : '负向提示词（可选）';
/** 留空说明：留空不是「没设置」，是把提示词交给后端按风格与作品信息生成 */
export const COVER_PROMPT_AUTO_HINT = '留空则按你选的风格与作品信息自动生成';
/** AI 帮写按钮：按作品信息起草一版提示词，用户可再改 */
export const COVER_PROMPT_AI_WRITE = 'AI 帮写';
/** 扫榜带入的可见标记（不标出来，用户分不清哪些字是自己写的） */
export const COVER_PROMPT_PREFILL_BADGE = '已从扫榜带入';
/** 只清提示词（风格/尺寸/书名一概不动） */
export const COVER_PROMPT_PREFILL_CLEAR = '清空';
/** 字数（上限由输入框自身的 maxLength 保证） */
export const COVER_PROMPT_COUNT = (length: number, max: number): string =>
  length + ' / ' + max;
/** 输入上限：与后端 CoverGenerateRequest/GenerateV2Request 的 2000/4000 上限取小，前后端一致 */
export const COVER_PROMPT_MAX_LENGTH = 800;
/** 按钮文案：手写了提示词就明说这次是按你说的画（不是按概念方案） */
export const COVER_GENERATE_WITH_PROMPT = '生成封面（用你写的提示词）';
/** 手写提示词与已选概念并存时的说明：不解释内部端点，只说这次谁说了算 */
export const COVER_PROMPT_TAKES_OVER = '你写了提示词：这次按你写的画面生成，概念方案不参与';
/** 生成结果区：本次实际发给后端的提示词（回答「到底用没用我写的」） */
export const COVER_PROMPT_USED_TITLE = '本次实际提示词';
/** 标题后缀单独成一个节点：整块读起来是「本次实际提示词（英 / 中）」 */
export const COVER_PROMPT_USED_LANG_HINT = '（英 / 中）';
/** 两行各自的复制按钮（T-280：用户要能直接把英文/中文分别拿走） */
export const COVER_PROMPT_COPY_EN = '复制英文';
export const COVER_PROMPT_COPY_ZH = '复制中文';
export const COVER_PROMPT_COPIED = '已复制';
/** 展开/收起这份提示词 */
export const COVER_PROMPT_USED_TOGGLE = (open: boolean): string => (open ? '收起' : '查看');

/* ── 24. 封面「写描述 / 用参考图」二选一（T-274）──────────────────────
 * 用户原话「把用提示词创作和使用参考图创作这两种做切换」。
 * 界面用动词短语而不是术语：不提 prompt / 形态 / V2，只说用户要提供什么。
 */
/** 切换控件自身的人话名字（读屏用） */
export const COVER_APPROACH_ARIA_LABEL = '选择创作方式';
/** 两档：你要提供什么 */
export const COVER_APPROACH_PROMPT = '写描述';
export const COVER_APPROACH_REFERENCE = '用参考图';
/** 副标：一句话说清这一档怎么用（随形态变） */
export const COVER_APPROACH_PROMPT_HINT = '自己写一句画面描述，系统照这个画';
export const COVER_APPROACH_REFERENCE_HINT = '拿一张封面当样子，系统先分析画风和构图';

/* ── 24.1 用参考图形态里的「提示词只读说明」───────────────────────────
 * 这一档没有输入框（不是禁用输入框——禁用等于暗示"本来能写"），只说明谁来写。
 */
export const COVER_PROMPT_READONLY_TITLE = '提示词由系统自动生成';
export const COVER_PROMPT_READONLY_BODY = '这一档不用你写提示词：系统按你选的概念方案 + 风格/构图分析结果组稿。';
export const COVER_PROMPT_READONLY_USED = '生成后可在左侧记录里查看这一张实际用的提示词。';
export const COVER_PROMPT_READONLY_SWITCH = '想自己定画面，切到「写描述」。';

/* ── 24.2 参考图块（两槽固定：0=风格，1=构图）────────────────────────── */
export const COVER_REF_BLOCK_TITLE = '参考图（分开上传）';
export const COVER_REF_BLOCK_HINT = '风格槽只锁画风/色彩/光影/质感；构图槽只锁人物/背景/场景/构图。两槽分开上传、分开分析，不再混在一起。';
/** 两个槽的名字与各自管什么 */
export const COVER_REF_SLOT_LABELS: { label: string; hint: string }[] = [
  { label: '风格参考', hint: '画风 / 色彩 / 光影 / 质感' },
  { label: '构图参考', hint: '人物 / 背景 / 场景 / 构图' },
];
export const COVER_REF_SLOT_EMPTY = (label: string): string => '尚未选择' + label;
export const COVER_REF_ANALYZE_BOTH = '分析风格 + 构图';
export const COVER_ANALYZE_BUSY_LABEL = '分析中…';

/* ── 24.3 状态条与前置校验（两形态各说各的，不共用一套措辞）─────────── */
export const COVER_STATUS_PROMPT_FILLED = '描述 已填';
export const COVER_STATUS_PROMPT_EMPTY = '描述 待填';
export const COVER_STATUS_REF_COUNT = (count: number): string => '参考图 ' + count + ' 张';
export const COVER_STATUS_STYLE_DONE = '风格分析 已完成';
export const COVER_STATUS_STYLE_TODO = '风格分析 待分析';
export const COVER_STATUS_COMP_DONE = '构图/人物/背景 已完成';
export const COVER_STATUS_COMP_TODO = '构图/人物/背景 待分析';
export const COVER_NEED_NOVEL = '请先选择作品';
export const COVER_NEED_REFERENCE = '先上传或选一张参考图';
export const COVER_NEED_CONCEPT = '请先选一个概念方案';
/** 已选概念那一行的小标题（只在实际参与生成时才出现） */
export const COVER_SELECTED_CONCEPT_LABEL = '已选概念：';
export const COVER_NEED_STYLE_ANALYSIS = '请先点「分析参考图」提取风格，再生成';
export const COVER_NEED_COMP_ANALYSIS = '请先点「分析参考图」提取构图/人物/背景，再生成';
export const COVER_DIRECTOR_BUTTON = '用 AI Director 生成概念';
export const COVER_GENERATE_BUTTON = '生成封面';
export const COVER_GENERATE_WITH_CONCEPT = (title: string): string => '生成封面（' + title + '）';
export const COVER_GENERATING = '生成中…';
/** 清空按钮按形态换名字与范围：只清当前形态的输入 */
export const COVER_CLEAR_PROMPT = '清空描述';
export const COVER_CLEAR_REFERENCE = '清空参考图';

/* ── 24.4 参考图分析状态区（T-274 追加 / 用户第二次提同一件事）──────────
 * 现场事实：过去只在「分析成功后」才渲染结果卡 ⇒ 未分析、正在分析（本地视觉模型
 * 要 60–70 秒）、失败三种情况用户看到的都是一块空白，于是认为功能根本没做。
 * 现在四种状态各有一句人话，状态区摆在参考图区第一块（T-280 上移，不用往下滚），永远不空。
 */
/** 有图但还没分析：说清「点哪个按钮会怎样」，不停在「还没分析」这种无动作的陈述上 */
export const COVER_ANALYSIS_STATE_IDLE = '点「分析风格」，让 AI 说说这张参考图的风格和构图';
/** 未分析时就把按钮摆在眼前：不让用户猜要点哪里 */
export const COVER_ANALYSIS_STATE_IDLE_ACTION = '分析风格';
/** 连图都没有：把下一步动作说全（选/传一张图，再点分析） */
export const COVER_ANALYSIS_STATE_IDLE_NEED_REF = '选一张封面或自己上传，然后点「分析风格」';
export const COVER_ANALYSIS_STATE_RUNNING = '正在分析…';
/** 60–70 秒的等待必须有可见进度，否则必然被当成卡死 */
export const COVER_ANALYSIS_STATE_ELAPSED = (seconds: number): string => '已用 ' + seconds + ' 秒';
export const COVER_ANALYSIS_STATE_CANCEL = '取消';
/** 失败只说这一句：不回显上游原文、状态码、端点名 */
export const COVER_ANALYSIS_STATE_FAILED = '这次没分析成功，可以再试一次';
export const COVER_ANALYSIS_STATE_RETRY = '再试一次';

/* ── 25. 目标平台与导出（T-278）──────────────────────────────────────
 * 用户给的工作流：以最高需求尺寸为画布 → 按目标裁边 → 缩小；为缩略图设计；避坑
 * （禁二维码 / 水印 / 真人露脸，72dpi 足够，稳妥 ≤2MB）。
 *
 * 文案纪律：界面只说「画布 / 裁边 / 缩小 / 上限」，不出现 preset、platformId、
 * upscaled 这类内部词；dpi 是用户自己说过的词，保留原样。
 */
export const COVER_PLATFORM_GROUP_TITLE = '目标平台（可多选）';
export const COVER_PLATFORM_GROUP_HINT =
  '选好要投的平台：画布按其中要求最高的尺寸起步，导出时再按各平台裁切缩小，不会放大糊边。';
export const COVER_PLATFORM_EMPTY_HINT = '还没选平台：下面按你手动挑的比例和分辨率出图。';
/** 画布理由那一行的小标题（理由正文由 pickCanvasSize 给，原样显示，不二次加工） */
export const COVER_CANVAS_REASON_LABEL = '为什么是这张画布';
export const COVER_CANVAS_FOLLOW = (size: string, ratio: string): string =>
  '画布 ' + size + '（' + ratio + '）：比例和分辨率跟着它走，不用手调。';

/* 导出面板：一行一个平台 */
export const COVER_EXPORT_GROUP_TITLE = '导出到各平台';
export const COVER_EXPORT_GROUP_HINT = '同一张画布按各平台裁边缩小；每行写明裁哪条边、裁多少像素。';
export const COVER_EXPORT_SIZE = (width: number, height: number): string => width + ' × ' + height;
export const COVER_EXPORT_LIMIT = (size: string): string => '单个文件上限 ' + size;
export const COVER_EXPORT_SCALE_DOWN = (factor: number): string => '缩小到 ' + Math.round(factor * 100) + '%';
export const COVER_EXPORT_SCALE_UP = (factor: number): string => '要放大到 ' + Math.round(factor * 100) + '%';
/** 与画布同尺寸的平台：说「缩小到 100%」会让人以为白干一场，直接说不用缩 */
export const COVER_EXPORT_SCALE_SAME = '原尺寸导出，不用缩放';
/** 画布选小了：必须显式警告，不能只在数字里体现 */
export const COVER_EXPORT_UPSCALED = '画布选小了：这个平台会被放大导出，可能糊。把画布尺寸提上去，或去掉这个平台。';
export const COVER_EXPORT_FORBIDDEN_TITLE = '封面上别出现这些：';
export const COVER_EXPORT_DPI_TITLE = '关于清晰度：';
/** 下载后的结算行：实际多大、用了哪个质量档 */
export const COVER_EXPORT_VERDICT = (size: string, quality: number | null): string =>
  quality === null
    ? '上次导出 ' + size + '（原图直接导出）'
    : '上次导出 ' + size + '（压到质量 ' + quality + '）';
export const COVER_EXPORT_STILL_OVER = '压到最后一档仍超过这个平台的上限，可以换小一点的画布再试。';
export const COVER_EXPORT_FAILED = '导出没成功，请稍后再试';

/* 缩略图可读性：书名在 200×280 的列表图里还看不看得清 */
export const COVER_READABILITY_TOO_SMALL = (minPx: number): string =>
  '缩略图上会看不清，建议字号 ≥ ' + Math.ceil(minPx) + ' px';
export const COVER_READABILITY_TOO_MANY_LINES =
  '缩略图上会折成一条窄带，建议缩短书名或把字号再放大一号';
export const COVER_TITLE_FONT_LABEL = '书名字号';
export const COVER_TITLE_FONT_AUTO = (px: number): string => '留空按画布自动（约 ' + px + ' px）';


/* 封面文字三层配色（T-313：书名 > 标签 > 作者名 各取各的色，不再共用一色）
 *
 * 文案纪律：只说「书名 / 标签 / 作者名」和「亮 / 暗 / 抢戏」，不出现 role、weight、
 * 判定函数名这类内部词；判定依据（对比度、色相角）由纯函数给，原样引用不二次加工。 */
export const COVER_TEXT_PLATFORM_LABEL = '平台';
export const COVER_TEXT_GENRE_LABEL = '题材';
export const COVER_TEXT_GENRE_HINT = '题材决定书名该用什么色：读者先看名字猜类型，再看简介。';
/* T-424：题材按「男频 / 女频」两个频道选，分类名直接用平台的榜单分类 */
export const COVER_TEXT_CHANNEL_MALE = '男频';
export const COVER_TEXT_CHANNEL_FEMALE = '女频';
export const COVER_TEXT_CATEGORY_OTHER_CHANNEL = (channelName: string): string =>
  '所选题材属于' + channelName + '，切回该频道即可调色';
export const COVER_TEXT_RECOMMEND_BUTTON = '按题材推荐配色';
export const COVER_TEXT_LAYER_MAIN_TITLE = '书名颜色';
export const COVER_TEXT_LAYER_LABEL = '标签颜色';
export const COVER_TEXT_LAYER_AUTHOR = '作者名颜色';
export const COVER_TEXT_LABEL_TEXT = '标签文字';
export const COVER_TEXT_LABEL_TEXT_PLACEHOLDER = '比如：爆款爽文、全新修订';
export const COVER_TEXT_LABEL_BG = '标签底色';
export const COVER_TEXT_LABEL_FG = '标签字色';
export const COVER_TEXT_LABEL_PRESET_RED = '红底白字';
export const COVER_TEXT_LABEL_PRESET_YELLOW = '黄底黑字';
export const COVER_TEXT_CUSTOM_COLOR = '自定义';
export const COVER_TEXT_STROKE = '描边';
export const COVER_TEXT_STROKE_WIDTH = '描边强度';
export const COVER_TEXT_GLOW = '发光';
export const COVER_TEXT_SCRIM = '压暗背景块';
export const COVER_TEXT_SCRIM_OPACITY = '压暗透明度';
export const COVER_TEXT_FIX_BUTTON = '一键补上';
export const COVER_TEXT_HIERARCHY_WARN = '书名不够亮，作者名会抢戏。';
export const COVER_TEXT_GENRE_WARN_LEAD = '题材信号偏弱：';

/* ── 20. 三个 AI 面板（全局 / 封面停靠 / 孵化）统一文案（T-329）────
 * 同一个功能三处只许一个名字：面板名、工具区按钮、输入区按钮全部从这里取。
 * 面板里再写一份字面量就等于又长出第四套叫法（用户原话「风格不统一」）。
 */

/** 面板名：三处头部左侧一律显示这一句（页面名跟在后面当上下文，不当面板名） */
export const AI_PANEL_TITLE = 'AI 助手';

/** 工具区的「更多」折叠：次要操作收在这里，主操作永远不超过 3 个且都带文案 */
export const AI_PANEL_MORE = '更多';
export const AI_PANEL_MORE_HINT = '展开次要操作（这些不常用，收起来省地方）';
export const AI_PANEL_MORE_HINT_ACTIVE = '收起次要操作';

/** 输入区：附件 / 发送 / 停止 —— 三处同名同图标
 *  T-343：这两颗改成图标按钮后，界面上不再渲染文字，文案由 aria-label + 悬停 tooltip 承载
 *  （图标按钮也必须有无障碍名，否则读屏用户只听到「按钮」）。 */
export const AI_PANEL_ATTACH = '添加附件';
export const AI_PANEL_ATTACH_HINT = '添加附件（也可以直接把文件拖进输入框）';
export const AI_PANEL_SEND = '发送';
export const AI_PANEL_SEND_HINT = '发送（Enter）';
export const AI_PANEL_STOP = '停止生成';
export const AI_PANEL_STOP_HINT = '停止生成';

/** 工具区：引用上下文 */
export const AI_PANEL_CONTEXT = '引用上下文';
export const AI_PANEL_CONTEXT_HINT = '把当前章节、角色设定、世界观带进这次提问';
export const AI_PANEL_CONTEXT_MENU_TITLE = '要带上哪些内容';

/** 工具区：联网搜索（三态）。同一件事三处叫「联网搜索」，不再叫「智能」 */
export const AI_PANEL_WEB = '联网搜索';
export const AI_PANEL_WEB_AUTO = '联网搜索：自己判断';
export const AI_PANEL_WEB_ON = '联网搜索：每次都查';
export const AI_PANEL_WEB_OFF = '联网搜索：关闭';
export const AI_PANEL_WEB_HINT_AUTO = '让它自己决定要不要查资料';
export const AI_PANEL_WEB_HINT_ON = '每次提问都先去网上查一遍（更慢，但更新）';
export const AI_PANEL_WEB_HINT_OFF = '完全不联网，只用已有知识和你给的内容';
/** 工具条上的三态短标签（跟在「联网搜索 ·」后面），长句留在 tooltip 里 */
export const AI_PANEL_WEB_STATE_AUTO = '自动';
export const AI_PANEL_WEB_STATE_ON = '常开';
export const AI_PANEL_WEB_STATE_OFF = '关闭';

/** 输入卡底行的联网开关（T-364）：三处面板同一颗控件、同一句文案。
 *  三态照抄后端 backend/app/api/ai.py:1889（None=自判 / True=强制 / False=关闭），
 *  这里只是把长句压成底行放得下的短标签。 */
export const COMPOSER_WEB = '联网';
export const COMPOSER_WEB_STATE_AUTO = '自动';
export const COMPOSER_WEB_STATE_FORCE = '强制';
export const COMPOSER_WEB_STATE_OFF = '关';
export const COMPOSER_WEB_HINT_AUTO = '软件按问题判断：明确要查、含网址或问实时信息才检索，创作/改写类不查';
export const COMPOSER_WEB_HINT_FORCE = '每次提问都先检索网页再回答（更慢，但更新；设置里关了联网总开关时不会查）';
export const COMPOSER_WEB_HINT_OFF = '完全不联网，只用已有知识和你给的内容';
export const COMPOSER_WEB_HINT_CYCLE = '点一下换下一档：自动 / 强制 / 关';

/** 工具区：多模型群聊 */
export const AI_PANEL_GROUP = '多模型群聊';
export const AI_PANEL_GROUP_HINT = '让几个模型各答一遍，再对比着看';

/** 工具区：智能体操作权限（图标本身不解释，旁边必须有字） */
export const AI_PANEL_PERMISSION = '操作权限';

/** 会话区：空态引导与单条消息的动作 */
export const AI_PANEL_PRESET_TITLE = '试试这样问（点一下直接发）';
export const AI_PANEL_COPY_MESSAGE = '复制这条';
export const AI_PANEL_RETRY = '重新回答';

/* ── 会话区：单条消息的工具条（T-353 → T-357）────────────────────────
 * T-353：用户消息 → 铅笔「编辑这条消息」；AI 消息只有「重新生成」，没有回退。
 * T-357 用户原话：「编辑消息改成直接在那条消息中编辑」——不再弹确认、不再把消息删掉
 * 再把文字塞回输入框：点了就地变输入框，保存时用新文字重发，旧回答整段作废。 */
export const AI_MSG_EDIT = '编辑这条消息';
export const AI_MSG_EDIT_HINT = '在这条消息里直接改，保存后自动重发，它之后的回复会重新生成';
export const AI_MSG_EDIT_SAVE = '保存并重新发送';
export const AI_MSG_EDIT_CANCEL = '取消';
export const AI_MSG_EDIT_KEYS_HINT = 'Enter 保存 · Shift+Enter 换行 · Esc 取消';
export const AI_MSG_EDIT_UNCHANGED = '内容没有变化，没有重新发送';
export const AI_MSG_EDIT_EMPTY = '消息不能为空';

// ============================================================
// 权限（四档：仅可查看 / 工作区内修改 / 自动执行 / 完全权限）—— T-346
// ------------------------------------------------------------
// 全软件只有**一个**权限控件（对话面板顶部那颗盾牌），也只有一个真源：
// 后端 settings.access_mode。这里存四档的界面文案，与
// backend/app/core/agent_access_mode.py 的 ACCESS_MODE_LABELS / _DESCRIPTIONS 逐字一致
// （后端测试 test_t346 会比对，不一致就红）。
// ============================================================
export type PermissionTier = 'read_only' | 'workspace_write' | 'auto' | 'full';

export const PERMISSION_TITLE = '放手程度';
export const PERMISSION_HINT = '选择 AI 执行前的确认方式';

export const PERMISSION_TIER_ORDER: PermissionTier[] = [
  'read_only',
  'workspace_write',
  'auto',
  'full',
];
/** 顶栏控件仅展示日常两档（能力全开，控制打扰程度）；只看不改放进设置页 */
export const PERMISSION_PICKER_ORDER: PermissionTier[] = [
  'full',
  'workspace_write',
];
export const PERMISSION_DEFAULT_TIER: PermissionTier = 'full';

export const PERMISSION_TIER_LABELS: Record<PermissionTier, string> = {
  read_only: '只看不改',
  workspace_write: '先问我',
  auto: '自动执行',
  full: '直接干',
};

/** 各档一句：中性、不出现内部术语（与后端 ACCESS_MODE_DESCRIPTIONS 逐字一致） */
export const PERMISSION_TIER_DESCRIPTIONS: Record<PermissionTier, string> = {
  read_only: '只查看与检索，不改动任何文件或设定',
  workspace_write: '写文件、跑命令或联网前先向你确认，同意后再执行',
  auto: '项目内改动直接执行，每次都有记录；项目外只读',
  full: '能力全开自动执行；危险与系统级操作由安全保护层拦截并确认',
};

/** 旧值 → 四档（老库里的 read_only / confirm / auto / workspace 都要认） */
const LEGACY_TIER_ALIASES: Record<string, PermissionTier> = {
  read_only: 'read_only',
  confirm: 'workspace_write',
  workspace: 'workspace_write',
  workspace_write: 'workspace_write',
  auto: 'auto',
  full: 'full',
};

export function normalizePermissionTier(mode?: string | null): PermissionTier {
  const key = String(mode ?? '').trim().toLowerCase();
  return LEGACY_TIER_ALIASES[key] || PERMISSION_DEFAULT_TIER;
}

export function permissionTierLabel(mode?: string | null): string {
  return PERMISSION_TIER_LABELS[normalizePermissionTier(mode)];
}

export function permissionTierDescription(mode?: string | null): string {
  return PERMISSION_TIER_DESCRIPTIONS[normalizePermissionTier(mode)];
}

export function permissionSwitched(label: string): string {
  return '已切换：' + label;
}

export const PERMISSION_SWITCH_FAILED = '切换失败，请稍后再试';
export const PERMISSION_LOAD_FAILED = '读取失败，请稍后再试';

// ============================================================
// 工作区目录（T-346）—— 与权限档并列的独立一节，任何档位下都在
// ------------------------------------------------------------
// 与权限档说明里的"项目内 / 项目外"是同一个目录：写只限这里，读不受限（D-26）。
// ============================================================
export const WORKSPACE_ROOT_TITLE = '工作区目录';
export const WORKSPACE_ROOT_NOTE = 'AI 只能在这个目录里修改文件；读取不受限。';
export const WORKSPACE_ROOT_CHANGE = '更改…';
export const WORKSPACE_ROOT_SAVE = '保存';
export const WORKSPACE_ROOT_RESTORE = '恢复默认';
export const WORKSPACE_ROOT_COPY = '复制路径';
export const WORKSPACE_ROOT_COPIED = '路径已复制';
export const WORKSPACE_ROOT_COPY_FAILED = '复制失败，请手动选中路径复制';
export const WORKSPACE_ROOT_UNSET = '（未设置）';
export const WORKSPACE_ROOT_PLACEHOLDER = 'AI 只能在这个目录里修改文件';
// T-362：「通用」与「智能体安全与权限」复用同一个工作区组件，操作反馈共用这一套话术
export const WORKSPACE_SECTION_TITLE = '工作区';
export const WORKSPACE_ROOT_UNAVAILABLE = '暂时读不到当前工作区，请稍后再试';
export const WORKSPACE_ROOT_SAVED = '工作区设置已保存';
export const WORKSPACE_ROOT_SAVE_FAILED = '保存失败，请稍后再试';
export const WORKSPACE_ROOT_DEFAULT_MISSING = '默认目录暂时读不到，请稍后再试';
export const WORKSPACE_NOVEL_TITLE = '作品范围（可选）';
export const WORKSPACE_NOVEL_NOTE =
  '填作品 ID 后，带 novel_id 参数的读写工具只能操作该作品；留空 = 不限作品。';
export const WORKSPACE_NOVEL_PLACEHOLDER = '作品 ID，留空 = 不限';
export const WORKSPACE_NOVEL_SAVE = '保存作品范围';

// ------------------------------------------------------------
// 设置导出 / 导入（T-476 · 审计 D1-8）
// 中性口径：说明「不含密钥」是给用户的承诺，不是施工说明；失败只说人话，
// 不回显字段名、版本号、解析器内部原因。
// ============================================================
export const SETTINGS_PORTABLE_TITLE = '设置导出与导入';
export const SETTINGS_PORTABLE_HINT =
  '导出的文件只含偏好设置：主题、快捷键、面板与编辑器偏好、联网模式。不会包含密钥。';
export const SETTINGS_PORTABLE_EXPORT = '导出设置';
export const SETTINGS_PORTABLE_IMPORT = '选择文件导入';
export const SETTINGS_PORTABLE_EXPORTED = '设置文件已导出';
export const SETTINGS_PORTABLE_EXPORT_FAILED = '导出失败，请稍后再试';
export const SETTINGS_PORTABLE_IMPORT_FAILED = '这个文件读不出来，请确认是本软件导出的设置文件';
export const SETTINGS_PORTABLE_IMPORT_VERSION = '这个设置文件的版本不受支持，请换一个文件';
export const SETTINGS_PORTABLE_IMPORT_SHAPE = '这个设置文件的内容不完整，未做任何改动';
export const SETTINGS_PORTABLE_PREVIEW_TITLE = '导入预览';
export const SETTINGS_PORTABLE_PREVIEW_HINT = '确认后才会写入。导入前会自动备份当前设置，可随时撤销。';
export const SETTINGS_PORTABLE_CHANGE_COUNT = (n: number): string => '将变更 ' + n + ' 项';
export const SETTINGS_PORTABLE_NO_CHANGES = '与当前设置一致，没有需要变更的项';
export const SETTINGS_PORTABLE_CONFIRM = '确认导入';
export const SETTINGS_PORTABLE_CANCEL = '取消';
export const SETTINGS_PORTABLE_APPLIED = (n: number): string =>
  '已应用 ' + n + ' 项设置，立即生效，无需重启';
export const SETTINGS_PORTABLE_BACKUP_SAVED = '导入前的设置已自动备份';
export const SETTINGS_PORTABLE_UNDO = '撤销上次导入';
export const SETTINGS_PORTABLE_UNDONE = '已恢复到导入前的设置';
export const SETTINGS_PORTABLE_UNDO_MISSING = '没有可撤销的导入记录';
export const SETTINGS_PORTABLE_UNDO_HINT = '换机后模型与密钥需要重新填写，这里只迁移偏好设置。';

// 确认卡片（T-347：按动作类型分标题，正文给出命令原文 / 工作目录 / 目标路径 / 风险）
export const AI_WRITE_CARD_TITLE_COMMAND = 'AI 想运行一条命令';
export const AI_WRITE_CARD_TITLE_WRITE = 'AI 想修改一个文件';
export const AI_WRITE_CARD_TITLE_DELETE = 'AI 想删除一个文件';
export const AI_WRITE_CARD_TITLE_OTHER = 'AI 想执行一个会改动内容的操作';

// 正文标签
export const AI_WRITE_CARD_COMMAND = '命令';
export const AI_WRITE_CARD_CWD = '工作目录';
export const AI_WRITE_CARD_CWD_MISSING = '未提供';
export const AI_WRITE_CARD_TARGET = '目标';
export const AI_WRITE_CARD_ARGS = '参数';
export const AI_WRITE_CARD_PREVIEW = '内容前 3 行';
export const AI_WRITE_CARD_BEFORE = '改前';
export const AI_WRITE_CARD_AFTER = '改后';

// 变更规模
export const AI_WRITE_CARD_CHANGE_CREATE = '新增';
export const AI_WRITE_CARD_CHANGE_UPDATE = '修改';
export const AI_WRITE_CARD_CHANGE_DELETE = '删除';
export const AI_WRITE_CARD_CHANGE_WRITE = '写入';

// 风险（中性、可判断：说清后果，不吓人也不美化）
export const AI_WRITE_CARD_RISK = '风险';
export const AI_WRITE_RISK_COMMAND = '会执行系统命令';
export const AI_WRITE_RISK_WRITE = '会修改项目文件';
export const AI_WRITE_RISK_DELETE = '会删除文件，删掉后无法恢复';
export const AI_WRITE_RISK_OTHER = '会改动文件内容';
export const AI_WRITE_RISK_OUTSIDE = '会写入工作区之外的路径';

// 生效范围：两种后果各一行，都写在按钮上方
export const AI_WRITE_CARD_SCOPE_ONCE = '只对这一次生效，5 分钟内有效';
export const AI_WRITE_CARD_SCOPE_TOOL = '以后都允许该工具：它每次改动都不再问你，只留记录';

// 按钮
export const AI_WRITE_CARD_ALLOW = '允许这一次';
export const AI_WRITE_CARD_DENY = '拒绝';
export const AI_WRITE_CARD_ALLOW_TOOL = '以后都允许这个工具';
export const AI_WRITE_CARD_ALLOW_TOOL_CONFIRM = '确定，以后都允许';
export const AI_WRITE_CARD_ALLOW_TOOL_CANCEL = '取消';
export const AI_WRITE_CARD_DENY_REASON = '拒绝原因（可不填）';

export function aiWriteAllowToolQuestion(tool: string): string {
  return '以后都允许「' + tool + '」这个工具？它以后改动文件时不会再逐次问你，只留记录。';
}

// 长内容
export const AI_WRITE_CARD_EXPAND = '展开全部';
export const AI_WRITE_CARD_COLLAPSE = '收起';
export const AI_WRITE_CARD_COPY = '复制';
export const AI_WRITE_CARD_COPIED = '已复制';
export const AI_WRITE_CARD_TRUNCATED = '内容过长，已截断，可在原始参数里查看前 16 KB';

// 原始参数（默认收起：普通用户不该被一屏 JSON 劝退）
export const AI_WRITE_CARD_RAW_SHOW = '查看原始参数';
export const AI_WRITE_CARD_RAW_HIDE = '收起原始参数';

// 键盘约定（T-393 按本体改）：Enter 允许这一次、Esc 拒绝；焦点得先在卡上（安全缓冲）
export const AI_WRITE_CARD_KEY_HINT = '点一下卡片后：Enter 允许 · Esc 拒绝';

// 多条工单：屏上只留当前一张，其余收进一个可展开的清单（C-5 / T-406）
export function aiWritePendingMore(count: number): string {
  return '还有 ' + count + ' 条待确认';
}
export const AI_WRITE_CARD_PENDING_COLLAPSE = '收起其余';

/** 清单里那一条等了多久（说人话：秒 / 分钟 / 小时，不显示小数） */
export function aiWritePendingWait(seconds: number): string {
  const safe = Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
  if (safe < 60) return '已等 ' + Math.round(safe) + ' 秒';
  const minutes = Math.floor(safe / 60);
  if (minutes < 60) return '已等 ' + minutes + ' 分钟';
  return '已等 ' + Math.floor(minutes / 60) + ' 小时';
}

// 结果提示
export const AI_WRITE_CARD_ALLOWED = '已允许，AI 重试这一步时会执行';
export const AI_WRITE_CARD_DENIED = '已拒绝，这一步不会执行';
export const AI_WRITE_CARD_TOOL_ALLOWED = '已允许这个工具长期使用';
export const AI_WRITE_CARD_GONE = '这一步的确认已经失效';

// 通知弹窗（T-471 用户裁定：面板收起时由它承接同一张工单；面板开着时卡片在面板里，二者互斥）
export const AI_WRITE_NOTICE_TITLE = 'AI 想修改文件';
export const AI_WRITE_NOTICE_HINT = '处理完这一条，AI 才会继续这一步。';
export const AI_WRITE_NOTICE_ALLOW = '允许';
export const AI_WRITE_NOTICE_DENY = '拒绝';
/** 收起的 aria-label 说清「收起 ≠ 拒绝」，免得用户以为点 × 就是把话堵回去了 */
export const AI_WRITE_NOTICE_DISMISS = '先收起（工单还在，不是拒绝）';

// AI 改动一键撤销（40簇线A）：写确认执行后留的后悔药，只列最近几次，超出明说
export function aiUndoBarLabel(total: number, undoable: number): string {
  return 'AI 最近改动 ' + total + ' 次' + (undoable > 0 ? '，可撤回 ' + undoable + ' 次' : '，都已撤回');
}
export const AI_UNDO_EXPAND = '查看';
export const AI_UNDO_COLLAPSE = '收起';
export const AI_UNDO_ACTION = '撤回这次改动';
export const AI_UNDO_DONE = '已撤回';
export const AI_UNDO_CONFIRM_TITLE = '撤回这次 AI 改动？';
export const AI_UNDO_CONFIRM_OK = '撤回';
export const AI_UNDO_CONFIRM_CANCEL = '先不撤';
export const AI_UNDO_CONFLICT_TITLE = '这条内容之后又被改过';
export const AI_UNDO_CONFLICT_OK = '仍要撤回，覆盖新内容';
export const AI_UNDO_FAILED = '撤回没有成功，内容没有改动';
export function aiUndoSuccess(target: string, restoreSummary: string): string {
  return '已撤回对' + (target || '这条内容') + '的改动，' + restoreSummary;
}
export function aiUndoKeepRecentHint(keepRecent: number): string {
  return '只保留最近 ' + keepRecent + ' 次 AI 改动可撤回，更早的改动撤不了。';
}

/* ── 26. PDF 查看器（T-334；独立入口 ui-frontend/pdf-viewer.html）────────
 * 那一页是**独立文档**：拿不到主应用的 React 上下文与令牌样式表，
 * 但文案仍然只从 plainCopy 出，避免查看器里长出第二套中文硬编码。
 */
export const PDF_VIEWER_NAME_FALLBACK = 'document.pdf';
export const PDF_VIEWER_LOADING = '正在打开文档…';
export const PDF_VIEWER_MISSING = '没有要显示的文档';
export const PDF_VIEWER_FETCH_FAILED = '这份文档暂时打不开，请稍后再试';
export const PDF_VIEWER_READER_FAILED = '文档显示组件暂时不可用，可以先下载到本地打开';
export const PDF_VIEWER_PARSE_FAILED = '这份文档无法显示，可以先下载到本地打开';
export const PDF_VIEWER_RETRY = '重试';
export const PDF_VIEWER_DOWNLOAD = '下载';
export const PDF_VIEWER_PRINT = '打印';
export const PDF_VIEWER_PREV_PAGE = '上一页';
export const PDF_VIEWER_NEXT_PAGE = '下一页';
export const PDF_VIEWER_ZOOM_IN = '放大';
export const PDF_VIEWER_ZOOM_OUT = '缩小';
export const PDF_VIEWER_FIND_PLACEHOLDER = '在本页查找';
export const PDF_VIEWER_FIND_PREV = '上一个';
export const PDF_VIEWER_FIND_NEXT = '下一个';
/** 本页没有可选中文字：只说事实，不说"扫描件 / 需要 OCR"这种用户没要求的话 */
export const PDF_VIEWER_NO_TEXT = '本页无文字层';

/** 查找计数：「第 2 项 / 共 7 项」；0 项时只报总数，不编造「第 1 项」 */
export function pdfFindCounter(current: number, total: number): string {
  const t = Math.max(0, Math.floor(total || 0));
  if (t === 0) return '共 0 项';
  const c = Math.min(t, Math.max(1, Math.floor(current || 1)));
  return '第 ' + c + ' 项 / 共 ' + t + ' 项';
}

/* ── 27. 内置浏览器（T-341）：工具条悬停说明 + 起始页 + 左侧栏 ──────────
 * 工具条每个按钮的悬停说明**只从这里出**：文案集中，三处（地址栏右端小图标 /
 * 工具条 / 更多菜单）才不会各说各的。
 * 纪律：常量本身不含英文单词（快捷键括注由 browserTip 拼），这样源码断言能逐字
 * 锁住「每个按钮都有中文说明」，而不是靠肉眼看一遍。
 */
export const BROWSER_TOOLBAR_NAME = '内置浏览器工具条';

export const BROWSER_TIP_BACK = '后退到上一个网页';
export const BROWSER_TIP_FORWARD = '前进到下一个网页';
export const BROWSER_TIP_RELOAD = '重新加载当前网页';
export const BROWSER_TIP_HARD_RELOAD = '强制重新加载，不用旧缓存';
export const BROWSER_TIP_STOP = '停止加载';
export const BROWSER_TIP_HOME = '回到起始页';
export const BROWSER_TIP_ADDRESS = '输入网址或搜索内容';
export const BROWSER_TIP_GO = '打开地址栏里的网址';
export const BROWSER_TIP_CLEAR_ADDRESS = '清空地址栏';
export const BROWSER_TIP_COPY_URL = '复制网页地址';
export const BROWSER_TIP_FIND = '在网页中查找文字';
export const BROWSER_TIP_READER = '沉浸式阅读';
export const BROWSER_TIP_CAPTURE = '网页截图';
export const BROWSER_TIP_HISTORY = '浏览历史';
export const BROWSER_TIP_BOOKMARK = '收藏这个网页';
export const BROWSER_TIP_UNBOOKMARK = '取消收藏这个网页';
export const BROWSER_TIP_BOOKMARK_LIST = '收藏夹';
export const BROWSER_TIP_DELETE_BOOKMARK = '删除这条收藏';
/** 「自适应」是纯文字按钮，说明仍要说清它做了什么，而不是复述按钮上的两个字 */
export const BROWSER_TIP_RESPONSIVE = '自适应宽度：网页按窗口宽度显示';
export const BROWSER_TIP_MORE = '更多选项';
export const BROWSER_TIP_FULLSCREEN = '全屏浏览';
export const BROWSER_TIP_EXIT_FULLSCREEN = '退出全屏';
export const BROWSER_TIP_DECONSTRUCT = '采入拆书台，抓取开篇前三章深入拆解';
export const BROWSER_TIP_TRANSLATE = '翻译此页：原地替换或双语对照翻译当前网页';
export const BROWSER_TIP_TRANSLATE_RESTORE = '显示原文：还原网页原始语言内容';
export const BROWSER_TIP_TRANSLATE_REPLACE = '切换为原地替换译文模式';
export const BROWSER_TIP_TRANSLATE_BILINGUAL = '切换为原文与译文双语对照模式';
export const BROWSER_TIP_EXTENSIONS = '管理浏览器扩展：安装、启用或删除';
export const BROWSER_TIP_EXTENSIONS_DESKTOP_ONLY = '浏览器扩展只在桌面版可用';
export const BROWSER_TIP_OPEN_EXTERNAL = '用系统浏览器打开当前页（那边的扩展和登录更全）';

/** 缩放档位的悬停说明：「当前缩放 125%」 */
export function browserZoomTip(percent: number): string {
  return '当前缩放 ' + Math.round(percent) + '%';
}

/** 说明 + 快捷键括注：「重新加载当前网页（F5）」；不给快捷键就只说事 */
export function browserTip(text: string, key?: string): string {
  return key ? text + '（' + key + '）' : text;
}

/* 起始页 */
export const BROWSER_START_PAGE_NAME = '起始页';
export const BROWSER_START_SEARCH_PLACEHOLDER = '搜索或输入网址';
export const BROWSER_START_RECENT = '最近浏览';
export const BROWSER_START_SHORTCUTS = '常用网站';

/* 起始页 ·「最近浏览」的删除与清空（T-448：原来只能看不能删） */
export const BROWSER_START_RECENT_DELETE = '移除这条记录';
export const BROWSER_START_RECENT_CLEAR = '清空全部';
export const BROWSER_START_RECENT_CLEAR_CONFIRM = '确认清空';
export const BROWSER_START_RECENT_CLEAR_CANCEL = '不清了';

/* 起始页 · 搜索引擎管理（T-448：原来五个引擎写死，不能增删） */
export const BROWSER_ENGINE_MANAGE = '管理搜索引擎';
export const BROWSER_ENGINE_DIALOG_TITLE = '管理搜索引擎';
export const BROWSER_ENGINE_LIST_NAME = '搜索引擎列表';
export const BROWSER_ENGINE_ADD_SECTION = '新增一个';
export const BROWSER_ENGINE_LABEL_FIELD = '名称';
export const BROWSER_ENGINE_LABEL_PLACEHOLDER = '例如：番茄小说';
export const BROWSER_ENGINE_TEMPLATE_FIELD = '搜索地址模板';
export const BROWSER_ENGINE_TEMPLATE_PLACEHOLDER = 'https://www.example.com/search?q=%s';
export const BROWSER_ENGINE_TEMPLATE_HINT = '用 %s 代表关键词的位置，搜索时会替换成你输入的字。';
export const BROWSER_ENGINE_ADD = '添加';
export const BROWSER_ENGINE_PRESETS = '一键添加';
export const BROWSER_ENGINE_RESTORE_DEFAULT = '恢复默认引擎';
export const BROWSER_ENGINE_SAVE = '保存';
export const BROWSER_ENGINE_CANCEL = '取消';
export const BROWSER_ENGINE_DELETE = '删除这个引擎';
export const BROWSER_ENGINE_SET_DEFAULT = '设为默认';
export const BROWSER_ENGINE_IS_DEFAULT = '默认引擎';
export const BROWSER_ENGINE_MOVE_UP = '上移';
export const BROWSER_ENGINE_MOVE_DOWN = '下移';
export const BROWSER_ENGINE_EMPTY_NOTICE =
  '引擎可以删光：删光后搜索仍会用必应兜底，下面随时能加回来。';
export const BROWSER_ENGINE_FALLBACK_NOTICE = '搜索引擎已清空，暂时用必应搜索';

/* 左侧栏（默认收起成一条窄条，用户展开后记住） */
export const BROWSER_SIDE_PANEL_NAME = '常用网站与收藏';
export const BROWSER_SIDE_COLLAPSED = '常用网站与收藏已收起';
export const BROWSER_SIDE_EXPAND = '展开常用网站与收藏';
export const BROWSER_SIDE_COLLAPSE = '收起常用网站与收藏';

/* ── 20. AI 助手的执行步骤（T-342：真流式 + 步骤卡片） ──────────────
 * 形态对齐 DSH 本体：一次回答 = 一串步骤卡片（思考 / 工具调用 / 代码 / 结果），
 * 步骤在正文上方，可整体折叠。用词纪律：不出现内核名、事件名、英文类型名。
 */
export const ASSISTANT_STEPS = '步骤';
export const ASSISTANT_STEPS_HIDE = '收起步骤';
export const ASSISTANT_STEPS_SHOW = '展开步骤';
export const ASSISTANT_STEP_THINKING = '思考过程';
export const ASSISTANT_STEP_TOOL = '工具调用';
export const ASSISTANT_STEP_CODE = '代码';
export const ASSISTANT_STEP_RESULT = '结果';
export const ASSISTANT_STEP_OTHER = '其它';
export const ASSISTANT_STEP_RUNNING = '正在执行';
export const ASSISTANT_STEP_FAILED = '这一步没有完成';
export const ASSISTANT_STEP_DONE = '已完成';
export const ASSISTANT_STEP_DETAILS = '详情';
export const ASSISTANT_STEP_ARGS = '参数';


/* ── 21. 记忆胶囊与「滚动到最新消息」（T-348） ─────────────────────
 * 记忆胶囊：图标换成「书签 + 星」（书/文档在本软件里已经表示作品与文档，
 * 用它指记忆会被读成「打开我的作品」）；提示文案就是面板名，用户点开后标题一致。
 * 滚动到最新消息：按钮挪到对话区底部，读屏与键盘都能拿到这句名字。
 */
export const MEMORY_CAPSULE = '记忆胶囊';
export const MEMORY_CAPSULE_EMPTY = '没有记忆';
export const MEMORY_CAPSULE_CLOSE = '关闭记忆胶囊';
export const MEMORY_CAPSULE_LOAD_FAILED = '记忆没读出来，请稍后再试';
export const MEMORY_CAPSULE_SEARCH_PLACEHOLDER = '搜索记住的内容';
/* T-409：记忆是**全局同一份**（后端同一张表），所以三处面板的抽屉里说的是同一句话、
   同一套按钮字；以前孵化面板写的是「本面板尚未接入记忆库」，那是在替不接线找借口。 */
export const MEMORY_CAPSULE_HINT = '与 AI 的每轮对话会按重要性自动沉淀，寒暄不记。';
export const MEMORY_CAPSULE_DELETE = '删除';
export const MEMORY_CAPSULE_DELETE_FAILED = '这条记忆没删掉，请稍后再试';
export const MEMORY_CAPSULE_SEARCH = '搜索';
export const MEMORY_CAPSULE_ALL = '全部';
export const MEMORY_CAPSULE_LOADING = '正在读取记忆…';
/** 抽屉标题右侧的条数（当前这份列表里有多少条） */
export function memoryCapsuleCount(count: number): string {
  return count + ' 条';
}
export const SCROLL_TO_LATEST = '滚动到最新消息';
/** 待确认的操作卡片超过两张时，其余收进这一个入口 */
export function pendingActionMore(count: number): string {
  return '还有 ' + count + ' 条待确认';
}

/* ── 22. 消息排队（T-354：对齐 DSH 本体的排队手感）─────────────────
 * 用户原话：「优化全局的任务排队，我发现与dsh本体的完全不同」。
 * 生成中 Enter = 排队；Ctrl + Enter = 插话（不打断当前回复）。
 * 队列在输入框**外部正上方**，每条可编辑 / 立即发送 / 删除；空队列整块不渲染。
 * 用词纪律：不出现「队列引擎」「abort」「SSE」这类内部叫法。
 *
 * 2026-12-11 用户改口径：「排队任务立即发送后不要打断原有任务」。
 * 所以「立即发送」在生成中只是插到队首，当前这一轮继续写完；不再兼任打断。
 */
export const MESSAGE_QUEUE_TITLE = '排队中';
export const MESSAGE_QUEUE_NEXT_HINT = '下一条将在当前回复结束后发送';
export const MESSAGE_QUEUE_PAUSED_HINT = '已停止生成，点「立即发送」才发出';
/**
 * 2026-12-11 用户反馈：「排队任务面板增加折叠功能，避免大量排队任务遮挡对话页面」。
 * 折叠后只留一条摘要（标题 + 条数 + 展开），把对话区让出来；
 * 条数超过阈值时自动收一次，用户自己点过之后就按用户的选择来。
 */
export function MESSAGE_QUEUE_COUNT(total: number): string {
  return total + ' 条';
}
/** 收起时的一行预览：让用户不用展开也知道下一条是什么（超长交给 CSS 省略） */
export function MESSAGE_QUEUE_PEEK(content: string): string {
  return '下一条：' + String(content || '').replace(/\s+/g, ' ').trim();
}
export const MESSAGE_QUEUE_EXPAND = '展开';
export const MESSAGE_QUEUE_COLLAPSE = '收起';
export const MESSAGE_QUEUE_FOLDED_PAUSED = '已暂停';
export function MESSAGE_QUEUE_TOGGLE_LABEL(total: number, collapsed: boolean): string {
  return collapsed ? '展开 ' + total + ' 条排队消息' : '收起排队消息（共 ' + total + ' 条）';
}
export const MESSAGE_QUEUE_SENDING = '发送中';
export const MESSAGE_QUEUE_EDIT = '编辑';
export const MESSAGE_QUEUE_SEND_NOW = '立即发送';
export const MESSAGE_QUEUE_DELETE = '删除';
export const MESSAGE_QUEUE_EDIT_HINT = 'Enter 保存，Esc 取消';
export const MESSAGE_QUEUE_ADDED = '已加入排队，当前回复结束后自动发送';
/** 队列项的读屏名字：第 N 条排队消息 */
export function MESSAGE_QUEUE_ROW_LABEL(index: number): string {
  return '第 ' + index + ' 条排队消息';
}
export const MESSAGE_QUEUE_EDIT_LABEL = '编辑这条排队消息';
export const MESSAGE_QUEUE_SEND_NOW_LABEL = '立即发送这条（排到下一条，不打断当前回复）';
export const MESSAGE_QUEUE_DELETE_LABEL = '删除这条排队消息';
/** 输入框下角那一行：平时讲换行，生成中讲排队（T-441：Ctrl+Enter 也排队，不打断） */
export const COMPOSER_HINT_NEWLINE = 'Shift + Enter 换行';
export const COMPOSER_HINT_QUEUED = 'Enter 排队 · Ctrl + Enter 也排队（当前回复不打断）';
export const COMPOSER_HINT_INTERRUPT = 'Ctrl + Enter 立即发送';

/* ── 22b. 三面板一致（T-363）──────────────────────────────────────
 * 用户原话：「孵化ai、创作ai，总是和全局ai不一样，每次让你修改全局ai时能不能顺带看一下孵化」。
 * 同一个功能三处只许一个名字、一份实现；这三条是三处**共用件**自己的名字，
 * 面板里再写一份字面量就等于又长出第四套叫法。
 */
/** 步骤卡（思考 / 工具 / 代码 / 结果）：三处同一个组件 */
export const AI_STEPS_TITLE = '执行步骤';
/** 轨迹视图的关闭动作（Esc 同效） */
export const AI_TRACE_CLOSE = '回到对话';
/** 记忆胶囊入口按钮的悬停说明：写「点开能看到什么」，不写名词（T-213）
 *  T-348 之后这条同时是头部工具条里那颗记忆图标的提示文案 —— 一句话，一个来源。
 *  文案里不出现英文字（界面文案纪律 + T-213 的内部术语闸门）。 */
export const AI_MEMORY_ENTRY_HINT = '看它记住的关键设定与结论';
/** 审批卡片区（AI 想改文件时先问一句） */
export const AI_APPROVAL_TITLE = '等你确认';
/** 生成中按 Enter：入队而不是丢弃 */
export const AI_COMPOSER_QUEUED_HINT = '已排队，当前回复结束后自动发送';
/** 没有插话通道的面板只敢说「排队」：不许写 Ctrl+Enter 插话（那是假的） */
export const COMPOSER_HINT_QUEUE_ONLY = 'Enter 排队，当前回复结束后自动发';
/** 超长内容只在发送时提醒一句：不拦、不截断、不改写成附件（T-383） */
export const COMPOSER_HINT_LONG_TEXT = '内容较长，可能需要更久才能回复。';

/* ── 24. 运行中那一行（T-359 → T-395 → T-441 收敛）──────────────────
 * 这条口径被用户否过两次，别再往回改：
 *   1. T-359/T-395：首字之前界面必须「在动」，报**已用秒数**（本地计时器读数，
 *      不插值、不估算）——这一层保留；
 *   2. T-430 曾在这上面加了五档阶段名 + 「预计还需 N 秒」；
 *   3. T-441 按本体 RunningStatus.tsx:20-40 收回去：本体只有一个运行指示 + 已用时，
 *      **没有阶段名、没有剩余时间**。剩余时间是猜的，猜错就是撒谎，故整条删掉。
 * 现在只有一行、一句话、一个读数。
 */
/** 运行中唯一那句：正在回复 + 已用时（秒数只增不减，不随任何状态归零） */
export function assistantRunningElapsed(seconds: number): string {
  return '正在回复，已用时 ' + seconds + ' 秒';
}
/** 思考行：思考中 + 已用时（思考块自己的读数，与运行行无关） */
export function assistantThinkingElapsed(seconds: number): string {
  return '思考中 (' + seconds + ' 秒)';
}

/* ── 24c. 长时间没有新内容（T-451）───────────────────────────────
 * 用户原话：「模型路由失败时静默 30~70 秒，界面只有『正在准备/已用时 N 秒』，
 * 我不知道发生了什么」。两条口径：
 *   1. 15 秒没有新内容 ⇒ 说清楚这是在等模型 + 一句能做到的下一步（中性，不解释内部原因）；
 *   2. 30 秒 ⇒ 传输层自动收尾，界面按正常的失败展示（消息级「重新生成」就是重试入口）。
 * 只报秒数、不预测、不说「正在重试第 N 个模型」这类内部过程。
 */
/** 长时间没有新内容时那一行：说明在等模型 + 已等秒数 */
export function assistantWaitingElapsed(seconds: number): string {
  return '模型还在响应（已 ' + seconds + ' 秒）';
}
/** 那一行下面的下一步：一句能做到的事，不解释为什么慢 */
export const ASSISTANT_WAITING_HINT = '可以再等等；一直没字就换个模型再试';
/** 传输层 30 秒自动中止后界面给的那句结论（不是报错堆栈） */
export const ASSISTANT_SILENT_ABORTED = '模型太久没有回应，这一轮已经停下';
/** 自动中止后紧跟着的下一步 */
export const ASSISTANT_SILENT_ABORTED_NEXT = '换个模型再试，或稍后重发';

/* ── 24d. 封面生成失败：哪一步不行 + 下一步做什么（T-451）────────────
 * 用户原话（T-450 L9 断点）：「封面生成 HTTP 400，界面没有任何可执行提示」。
 * 后端在响应头 X-Cover-Failure-Kind 里给机器可判的步骤标记，这里只负责把它翻成人话。
 * 纪律：不出现 baseUrl / provider / 状态码这类内部词；每一步都要能给出一件能做的事。
 */
export interface CoverStepCopy {
  /** 哪一步不行 */
  step: string;
  /** 下一步做什么 */
  next: string;
}

const COVER_STEP_COPY: Record<string, CoverStepCopy> = {
  no_image_model: {
    step: '还没有能出图的模型',
    next: '去「模型设置」里选一个生图模型，再回来点生成',
  },
  image_model_missing: {
    step: '刚才用的那个生图模型已经不在了',
    next: '在「模型设置」里重新选一个生图模型',
  },
  image_model_not_configured: {
    step: '这个生图模型还没连好',
    next: '在「模型设置」里把它补全（连接地址与密钥），或换一个能用的',
  },
  image_provider_unsupported: {
    step: '当前这个模型不支持出图',
    next: '换一个生图模型再试',
  },
  reference_image_unusable: {
    step: '参考图没读出来',
    next: '换一张图片（或换成本地图片）再试',
  },
  request_invalid: {
    step: '这次的参数没通过检查',
    next: '检查标题文字与尺寸后重试；一直不行就换「写描述」形态',
  },
  upstream_failed: {
    step: '出图服务这边失败了',
    next: '稍等一会儿再试；连续失败就换一个生图模型',
  },
};

/** 认不出来的失败：只许说「暂时失败」，并给一件能做的事 */
export const COVER_FAILURE_FALLBACK: CoverStepCopy = {
  step: '封面生成暂时失败',
  next: '稍后再试；一直失败就换一个生图模型',
};

/** 按后端给的步骤标记取一句「哪一步不行 + 下一步做什么」；认不出来给最保守的那句 */
export function coverFailureCopy(kind?: string | null): CoverStepCopy {
  const key = String(kind || '').trim();
  return COVER_STEP_COPY[key] || COVER_FAILURE_FALLBACK;
}

/** 拼成一行（提示条与气泡用同一句话，避免两处口径分叉） */
export function coverFailureLine(kind?: string | null): string {
  const copy = coverFailureCopy(kind);
  return copy.step + '。' + copy.next;
}


/* ── 24b. 轮级用时 / 三阶段实时秒数 / 失败摆到面上（T-395）─────────────
 * 用户原话（依据 docs/audit/ai-panel-parity.md 差异 3/4/5）：
 * 「没有『这一轮用了多久』」「运行中不报实时时长」「失败被收起来」。
 * 三条纪律：秒数是本地计时器读出来的真实读数（不插值、不估算）；
 * 阶段只由事件决定（收到思考 / 收到正文）；停止与失败不显示用时。
 */
/** 轮级耗时：本轮结束后的「用时 X 秒」（X 来自这一轮的实测秒数，不是前端自算） */
export function assistantTurnElapsed(seconds: number): string {
  return '用时 ' + seconds.toFixed(1) + ' 秒';
}
/** 一轮里有失败步骤：轮级也要标出来，不许整轮显示「完成」 */
export function assistantFailedSteps(count: number): string {
  return '本轮 ' + count + ' 步失败';
}
/** 失败步骤的退出码胶囊（只在真的拿到退出码时渲染，没拿到就不显示） */
export function assistantStepExitCode(code: number): string {
  return '退出码 ' + code;
}
/** 失败步骤的错误码胶囊（拿得到状态码才显示，不编一个出来） */
export function assistantStepErrorCode(code: string): string {
  return '错误码 ' + code;
}
/** 失败详情块的标题：摘要中性一句话，原文（已过滤堆栈）留在展开区 */
export const ASSISTANT_STEP_FAILURE_DETAIL = '失败原因';

/* ── 24c. 会话账本（T-442）────────────────────────────────────────
 * 用户原话：「轨迹改成会话账本：按轮列 输入/输出/思考/模型/工具调用与结果/耗时」。
 * 原来占满整个轨迹页的业务审计台账**退到这一页里的二级入口「详细日志」**：
 * 排障还要用，所以一个字都不删，但它不再挡在用户面前（不新开一级导航）。
 */
export const LEDGER_TITLE = '会话账本';
export const LEDGER_SUBTITLE = '按轮记账：输入 · 输出 · 思考 · 模型 · 工具调用与结果 · 耗时';
export const LEDGER_EMPTY = '这个会话还没有记账内容：发一条消息就会记下来。';
/** 二级入口（就放在账本页头，不新开一级导航） */
export const LEDGER_DETAIL_ENTRY = '详细日志';
export const LEDGER_DETAIL_HINT = '排障用：每一步的原始事件与状态';
export const LEDGER_DETAIL_BACK = '返回账本';
export const LEDGER_FIELD_INPUT = '输入';
export const LEDGER_FIELD_OUTPUT = '输出';
export const LEDGER_FIELD_THINKING = '思考';
export const LEDGER_FIELD_MODEL = '模型';
export const LEDGER_FIELD_TOOLS = '工具调用';
export const LEDGER_FIELD_ELAPSED = '耗时';
export const LEDGER_NO_TOOLS = '这一轮没有工具调用';
export const LEDGER_NO_THINKING = '这一轮没有思考内容';
export const LEDGER_NO_OUTPUT = '这一轮还没有输出';
export const LEDGER_NO_INPUT = '（没有记下这一轮的输入）';
export const LEDGER_NO_MODEL = '（没有选定模型）';
/** T-451：这一轮失败的原因（账本里要能查到「为什么没出字」，不是只有界面上闪一下） */
export const LEDGER_FIELD_FAILED = '失败原因';
export const LEDGER_UNKNOWN_ELAPSED = '—';
export const LEDGER_TOOL_ARGS = '参数';
export const LEDGER_TOOL_RESULT = '结果';
export const LEDGER_RUNNING = '进行中';
/** 一轮的标题：第 N 轮 */
export function ledgerTurnTitle(turn: number): string {
  return '第 ' + turn + ' 轮';
}
/** 工具调用次数 */
export function ledgerToolCalls(count: number): string {
  return count + ' 次';
}

/* ── 25. 「获取可用模型」的失败文案（T-371）────────────────────────
 * 用户原话：「点获取可用模型一直失败，只给一句请稍后再试，没有任何可用信息」。
 * 纪律不变：不回显上游原文 / URL / 状态码 / 堆栈（那些进日志），
 * 但必须让用户知道下一步干什么：换密钥、手动填、还是查网络。
 * 后端按 provider 适配后回 reason，前端只认这五句。
 */
/** 密钥无效 / 无权限（401、403，或服务商明说 key 不对） */
export const MODEL_FETCH_KEY_INVALID = '这个密钥不能用，请检查是否填对';
/** 该服务商没有模型列表接口（404、405，或已知不支持的服务商） */
export const MODEL_FETCH_UNSUPPORTED = '这个服务商不能自动获取模型，请手动填写模型名';
/** 连不上 / 超时 */
export const MODEL_FETCH_NETWORK = '连接不上这个服务商，请检查网络后重试';
/** 请求通了但一个模型都没有 */
export const MODEL_FETCH_EMPTY = '没有取到模型，请手动填写';
/** 兜底：其它原因（仍不含任何内部细节） */
export const MODEL_FETCH_FAILED = '获取失败，请稍后再试';
/** 只问了一家、它如实回了空列表：说的是「这家」而不是整体失败（T-126R f） */
export const MODEL_FETCH_EMPTY_ONE = '这家没有返回模型列表';

/* ── 26. 全网 GGUF 模型检索（T-381）───────────────────────────────
 * 用户原话：「目前大部分是模糊搜索，且没有关键字符高亮显示」。
 * 检索改成了「全部词都命中」的严格模式；不够 3 条才会放宽成「任一词命中」，
 * 放宽了必须说清楚 —— 用户要知道自己看到的是不是「勉强凑出来的结果」。
 * 文案纪律：不说「失败」，不出现 relaxed / AND / OR 这类内部说法。
 */
/** 一条都没搜到：中性，给下一步动作（换个说法） */
export const GGUF_SEARCH_EMPTY = '没有找到匹配的模型，换个说法试试';
/** 无结果时的手边备选词 */
export const GGUF_SEARCH_EMPTY_HINT =
  '可尝试其他关键词：qwen、glm、llama、gemma、deepseek、mistral、phi、yi、minicpm';
/** 有结果、但已经放宽过：摆明「部分结果只命中一个词」 */
export const GGUF_SEARCH_RELAXED = '已放宽匹配：下面部分结果只命中了其中一个词';
/** 放宽过还是一条都没有：不撒谎说「就是没有」，如实说放宽过 */
export const GGUF_SEARCH_RELAXED_EMPTY = '已放宽匹配方式重试，仍没有找到相关模型';

/* ── 27. 模型编辑弹窗：密钥与地址归提供商（T-382）─────────────────
 * 用户原话：「优化编辑模型的面板，改为和 dsh 一样的」。
 * 弹窗只描述模型本身（ID/显示名/窗口/输出上限/输入类型/思考强度/启用）；
 * 密钥与接口地址是**提供商**的属性，弹窗里给一个入口跳过去，不再逐条模型各存一份。
 * 用词纪律：说「思考强度」，不出现档位/tier/low/high 这类内部说法；数字不知道就说「未知」。
 */
export const MODEL_DIALOG_PROVIDER_SCOPED_HINT = '密钥和接口地址由提供商统一管理，这里只描述模型本身。';
export const MODEL_DIALOG_MANAGE_PROVIDER = '管理该提供商的密钥与地址';
export const MODEL_DIALOG_MANAGE_PROVIDER_INLINE = '在该提供商设置里管理';
export const MODEL_DIALOG_FIELD_PROVIDER = '所属提供商';
export const MODEL_DIALOG_FIELD_DISPLAY_NAME = '显示名';
export const MODEL_DIALOG_FIELD_CONTEXT_WINDOW = '上下文窗口';
export const MODEL_DIALOG_FIELD_MAX_OUTPUT = '最大输出';
export const MODEL_DIALOG_FIELD_INPUT_TYPE = '输入类型';
export const MODEL_DIALOG_FIELD_ENABLED = '启用';
export const MODEL_DIALOG_INPUT_TYPE_HINT = '生视频、知识检索收在「更多」里。';
export const MODEL_DIALOG_INPUT_TYPE_TEXT = '文本';
export const MODEL_DIALOG_INPUT_TYPE_IMAGE = '图像';
export const MODEL_DIALOG_INPUT_TYPE_MORE = '更多';
export const MODEL_DIALOG_INPUT_TYPE_VIDEO = '生视频';
export const MODEL_DIALOG_INPUT_TYPE_RETRIEVAL = '知识检索';
export const MODEL_DIALOG_DISPLAY_NAME_PLACEHOLDER = '留空就与模型 ID 相同';
export const MODEL_DIALOG_UNKNOWN = '未知';
export const MODEL_DIALOG_UNKNOWN_INPUT_HINT = '不知道就留空，不填不编数';
export const MODEL_DIALOG_WINDOW_CURRENT = '当前生效：';
export const MODEL_DIALOG_WINDOW_UNKNOWN = '当前生效：未知';
export const MODEL_DIALOG_WINDOW_HINT = '模型一次能读进多少字；不确定就留空，不编数。';
export const MODEL_DIALOG_MAX_OUTPUT_HINT = '一次最多能写多少字；不确定就留空，不编数。';
export const MODEL_DIALOG_THINKING_HINT = '留空表示该模型不支持调思考强度。';
/** 思考强度下拉的占位：短一点，别在窄列里被截断 */
export const MODEL_DIALOG_THINKING_PLACEHOLDER = '不支持可留空';
export const MODEL_DIALOG_PROVIDER_ADDRESS = '接口地址';
export const MODEL_DIALOG_PROVIDER_KEY_ON = '密钥已配置';
export const MODEL_DIALOG_PROVIDER_KEY_OFF = '密钥未配置';
export const MODEL_DIALOG_NEED_PROVIDER_KEY = '该提供商还没有密钥，请先点「管理该提供商的密钥与地址」添加。';

/* ── 28. 提供商弹窗：密钥池、接口地址与模型行（T-386）─────────────────
 * 用户原话：「dsh 中模型的编辑页面是什么内容，你就给我改成什么样」「api 密钥增加多 api 轮转」。
 * 结构照 DSH 本体：提供商级（密钥池 / 接口地址）与模型行分开 ——
 * 密钥与地址改一次就影响该提供商下所有模型；模型行只描述它自己。
 * 模型行 = 「模型 ID + 模型名 + 删除」（用户给了本体截图后拍板：不要 chevron、
 * 不要「高级」、不要上下文窗口/最大输出/输入类型/推理档位那四项——界面不编辑就不展示）。
 * 用词纪律：说「推理档位」不说 tier；数字不知道就留空靠占位提示，不编数。
 */
export const PROVIDER_MODAL_TITLE_NEW = '连接提供商';
export const PROVIDER_MODAL_TITLE_EDIT = '提供商与模型';
export const PROVIDER_TAB_CATALOG = '第三方模型提供商';
export const PROVIDER_TAB_CUSTOM = '自定义模型 API';
export const PROVIDER_INTRO_CATALOG = '从目录中选择提供商，填入其 API 密钥即可使用。';
export const PROVIDER_INTRO_CUSTOM = '手动填写接口地址与模型 ID，适用于目录之外的服务。';
export const PROVIDER_FIELD_PROVIDER = '提供商';
export const PROVIDER_PROVIDER_PLACEHOLDER = '选择提供商';
export const PROVIDER_RELOAD = '重新读取';
export const PROVIDER_FIELD_API_KEY = 'API 密钥';
export const PROVIDER_KEY_PLACEHOLDER = '留空使用已保存凭据';
export const PROVIDER_KEY_ADD = '添加密钥';
export const PROVIDER_KEY_LABEL_PLACEHOLDER = '标签（可选，例如 主力 / 备用）';
export const PROVIDER_KEY_SHOW = '显示密钥';
export const PROVIDER_KEY_HIDE = '隐藏密钥';
export const PROVIDER_KEY_REMOVE = '删除这个密钥';
export const PROVIDER_KEY_EMPTY = '还没有密钥：这个提供商下的模型调用时需要密钥。';
export const PROVIDER_KEY_ROTATION_HINT = '同一接口地址的模型共用这个密钥池；按启用顺序轮换。';
export const PROVIDER_ADVANCED_OPEN = '自定义设置 ▼';
export const PROVIDER_ADVANCED_CLOSE = '收起自定义设置 ▲';
export const PROVIDER_FIELD_REGION = '地址区域';
export const PROVIDER_REGION_HINT = '自动按本机所在区域选择；手填地址始终优先。';
export const PROVIDER_FIELD_ADDRESS = 'API 地址';
export const PROVIDER_ADDRESS_PLACEHOLDER = 'https://api.example.com/v1';
export const PROVIDER_MODEL_RESTORE = '恢复默认';
export const PROVIDER_MODEL_FETCH = '获取可用模型';
/** 「获取可用模型」在没填接口地址时的悬停说明（本体 fetchNeedsBaseUrl 的中性说法） */
export const PROVIDER_MODEL_FETCH_NEED_ADDRESS = '先填接口地址';
export const PROVIDER_MODEL_ADD = '添加模型';
/** 目录被用户改过（有已保存的模型，或出现预设之外的 ID）时，模型列表上方的小标题 */
export const PROVIDER_MODELS_CUSTOMIZED = '已自定义模型目录';
export const PROVIDER_MODEL_EMPTY = '模型选择器中将不显示任何模型；目录外 ID 仍可直接发送。';
export const PROVIDER_MODEL_ID_PLACEHOLDER = '模型 ID';
export const PROVIDER_MODEL_NAME_PLACEHOLDER = '模型名（留空就用模型 ID）';
export const PROVIDER_MODEL_REMOVE = '删除这个模型';
export const PROVIDER_SCOPE_HINT = '密钥和地址属于提供商，改动会影响它下面所有模型；模型行里只描述这个模型自己。';
export const PROVIDER_SAVE_CONNECT = '保存并连接';
export const PROVIDER_SAVE = '保存';
export const PROVIDER_CANCEL = '取消';
export const PROVIDER_SAVED = '已保存';
export const PROVIDER_CUSTOM_NAME = '名称（可选）';
export const PROVIDER_CUSTOM_NAME_PLACEHOLDER = '例如：我的中转站';
export const PROVIDER_CUSTOM_MODELS = '模型 ID（多个用逗号分隔）';
export const PROVIDER_CUSTOM_MODELS_PLACEHOLDER = 'deepseek-chat, gpt-4o-mini';
export const PROVIDER_NEED_PROVIDER = '请选择提供商';
export const PROVIDER_NEED_KEY = '请填写 API 密钥';
export const PROVIDER_NEED_ADDRESS = '请填写 API 地址';
export const PROVIDER_NEED_MODEL = '请先添加至少一个模型，或填写模型 ID';
export const PROVIDER_SAVE_FAILED = '保存失败，请稍后再试';

/* ── T-457：保存必须「要么存上、要么说清」─────────────────────────
 * 由来：用户点「保存」界面一声不响（保存成功/失败的回执都发不出来），
 * 内容也没落盘。三句文案分工：
 *   · PROVIDER_SAVING —— 点下去立刻改变按钮字样，禁止「点了没反应」；
 *   · PROVIDER_SAVE_FAILED_NEXT —— 失败时留在弹窗里并给下一步；
 *   · providerSaveBlockedCopy —— 被保存防线拦下时说清「会被阻止」的原因。
 * 纪律：不回显 URL / 状态码 / 堆栈 / 上游原文，只讲人话。
 */
export const PROVIDER_SAVING = '正在保存…';
/** 什么都没改就点保存：说实话，不假装「已保存」 */
export const PROVIDER_NOTHING_CHANGED = '没有需要保存的改动';
/** 保存失败：中性说法 + 一句下一步（不带 HTTP 码、端点名、上游原文） */
export const PROVIDER_SAVE_FAILED_NEXT = '保存没成功，请再试一次';

/**
 * 被「断崖式缩水」防线拦下时的说明：把数量摊开讲，再给一句怎么办。
 * 参数只用来报数，缺数就退回到不含数字的中性说法（不编数）。
 */
export function providerSaveBlockedCopy(detail: {
  oldModels?: number; newModels?: number;
  oldProviders?: number; newProviders?: number;
} | null | undefined): string {
  const d = detail || {};
  if (typeof d.oldModels === 'number' && typeof d.newModels === 'number') {
    return '这次保存会把模型数量从 ' + String(d.oldModels) + ' 降到 ' + String(d.newModels)
      + '，已阻止。真要删这么多，请一次删一条再保存。';
  }
  if (typeof d.oldProviders === 'number' && typeof d.newProviders === 'number') {
    return '这次保存会把提供商数量从 ' + String(d.oldProviders) + ' 降到 ' + String(d.newProviders)
      + '，已阻止。真要删这么多，请一次删一家再保存。';
  }
  return '这次保存会一次性删掉太多模型，已阻止。真要删这么多，请一次删一条再保存。';
}

/* ── T-464：已添加的模型可以取消勾选，但移除只在「保存 + 确认」之后才生效 ─────
 * 用户原话：「已添加的模型无法取消勾选」。取消勾选 = 标记待移除（不立刻删），
 * 点保存时再问一次「从哪家移除几个」：点确定才提交，点取消什么都不改。
 */
/** 确认框正文：把「点了会怎样 / 不点会怎样」一次说清 */
export const PROVIDER_REMOVE_CONFIRM_DETAIL = '点确定后才会移除；点取消不会有任何改动。';
export const PROVIDER_REMOVE_CONFIRM_OK = '移除';
export const PROVIDER_REMOVE_CONFIRM_CANCEL = '取消';
/** 保存前的移除确认：提供商名与条数都摊开讲（不编数、不吞数） */
export function providerRemoveConfirmTitle(providerName: string, count: number): string {
  const who = String(providerName || '').trim() || '这个提供商';
  return '将从 ' + who + ' 移除 ' + String(count) + ' 个模型，确定吗？';
}
/** 目录里模型条数（沿用旧文案：模型目录（N）） */
export function providerModelDirTitle(count: number): string {
  return '模型目录（' + String(count) + '）';
}
/** 密钥框占位：留空 = 走环境认证（变量名来自后端探测，不前端写死） */
export function providerKeyPlaceholderWithEnv(envName: string): string {
  return envName ? '留空使用环境认证（' + envName + '）' : PROVIDER_KEY_PLACEHOLDER;
}
export function providerEnvPresentHint(envName: string): string {
  return '已检测到环境变量 ' + envName;
}
export function providerEnvMissingHint(envName: string): string {
  return '未检测到环境变量，请填写 API 密钥，或设置环境变量 ' + envName;
}


/* ── T-390：未经过工具验证的答复（中性提示，不指责模型）──────────────
 * 触发条件：本轮没有任何工具调用，回答里却出现链接或"已打开/已检索"这类动作声明。
 * 措辞只描述事实（没经过工具验证），不下"撒谎"的判语。
 */
export const UNVERIFIED_ANSWER_HINT = '这条回答未经过工具验证';
export const UNVERIFIED_ANSWER_HINT_TITLE =
  '本轮没有任何工具调用，因此其中的链接与"已打开/已检索"等描述无法核实';

/* ── C-12（T-400）：回答里的引用回查（中性提示，只报事实）──────────────
 * 触发条件：回答里点名的文件路径 / URL 逐条回查后，有查不到的。
 * 与 T-390 是两条独立的线：那条问「这轮有没有调工具」，这条问「引用本身对不对」。
 * 措辞只说「没找到」，不出现"幻觉""撒谎""错误"这类判语。
 */
export const CITATION_MISSING_HINT_LEAD = '这条回答里有';
export const CITATION_MISSING_HINT_UNIT = '处引用没找到';
export const CITATION_MISSING_HINT_TITLE =
  '这些路径或链接按当前工作区与网络回查时没找到，正文原样保留，没有改写';
/** 「这条回答里有 N 处引用没找到：」——列表由调用方拼在后面 */
export function citationMissingHint(count: number): string {
  return CITATION_MISSING_HINT_LEAD + ' ' + String(count) + ' ' + CITATION_MISSING_HINT_UNIT + '：';
}
/** 超过列表上限后补的一句：「还有 N 条」 */
export function citationMoreHint(count: number): string {
  return '还有 ' + String(count) + ' 条';
}

/* ── T-401：模型配置页「提供商」分组（数字与协议只读后端 providers 账本）────── */
/** 一家提供商都没有时的空态标题（沿用 T-377 的空态指引口径） */
export const MODEL_PROVIDER_START_HERE = '连接提供商开始';
export const MODEL_PROVIDER_UNIT_MODELS = '个模型';
export const MODEL_PROVIDER_UNIT_KEYS = '份密钥';
/** 本地家族不吃「密钥」这套，卡片上写免 Key（T-426 统一成「本地免 Key」） */
export const MODEL_PROVIDER_LOCAL_NO_KEY = '本地免 Key';

/* ── T-426：本地端点（回环 / 内网）的口径 ────────────────────────────
 * 用户原话：「本地视觉模型仍被当做云端需要 api」。
 * 本地端点永远不需要密钥，状态只看「引擎是否在跑」——所以本地模型行
 * 不出现「未配密钥」「连接失败」，只出现下面这几句。
 * 未启动时的那句下一步与 COVER_ANALYZE_FAILURE_COPY.local_model_down.action 同字。
 */
export const MODEL_LOCAL_NO_KEY = '本地免 Key';
export const MODEL_LOCAL_STATE_RUNNING = '运行中';
export const MODEL_LOCAL_STATE_STARTING = '启动中';
export const MODEL_LOCAL_STATE_STOPPED = '未启动';
export const MODEL_LOCAL_STOP_HINT = '去『本地推理引擎』点启动';
/** 行内空间只够四个字的短版（完整那句进悬浮提示，不丢信息） */
export const MODEL_LOCAL_STOP_SHORT = '去点启动';
export const MODEL_PROVIDER_EDIT = '编辑';
export const MODEL_PROVIDER_DELETE = '删除';
export const MODEL_PROVIDER_KEYS_LABEL = '密钥';
export const MODEL_PROVIDER_DELETE_TITLE = '删除这个提供商？';
export const MODEL_PROVIDER_DELETE_SIMPLE = '删除后这家提供商的密钥会一并清空，不再出现在列表里。';
export const MODEL_PROVIDER_DELETE_MODELS_BEFORE = '这家提供商下面还有';
export const MODEL_PROVIDER_DELETE_MODELS_AFTER = '个模型，删除会连同这些模型一起移除，密钥也一并清空。';
export const MODEL_PROVIDER_DELETE_DONE = '提供商已删除';
export const MODEL_PROVIDER_DELETE_FAILED = '删除没有完成，请稍后再试';
export const MODEL_PROVIDER_EMPTY_MODELS = '这家还没有模型：用顶部「一键拉取模型」把它可用的模型带进来。';
export function providerKeysLabel(count: number): string {
  return MODEL_PROVIDER_KEYS_LABEL + '（' + String(count) + '）';
}

/* ── T-405：轨迹面板的表格视图与回合用量胶囊（中性文案，只说怎么算）──────
 * 用户要求：用量是「胶囊」，挂在回合结束处；悬停给一句解释。
 * 用词纪律：只说速度/首字/缓存，不出现 TTFT、tok/s 公式这类术语堆叠；
 * 解释讲清「这一枚数字是怎么来的」，不承诺性能好坏。
 */
export const TRACE_VIEW_TIMELINE = '时间线';
export const TRACE_VIEW_TABLE = '表格';
export const TRACE_TABLE_COL_TIME = '时间';
export const TRACE_TABLE_COL_EVENT = '事件';
export const TRACE_TABLE_COL_STATUS = '状态';
export const TRACE_TABLE_COL_DURATION = '用时';
export const TRACE_TABLE_COL_TOKENS = 'tokens';
export const TRACE_TABLE_EMPTY_TOKENS = '—';
export const TRACE_CAPSULE_SPEED_HINT = '这一轮的速度：输出的 tokens 除以从第一个字到最后一个字的耗时';
export const TRACE_CAPSULE_TTFT_HINT = '从发出请求到第一个字出现用了多久';
export const TRACE_CAPSULE_CACHE_HINT = '这一轮的输入里命中缓存的比例，命中越多越省时间';
/** 胶囊正面文字的前缀（数字与单位由 usageCapsules 拼） */
export const TRACE_CAPSULE_TTFT_LEAD = '首字';
export const TRACE_CAPSULE_CACHE_LEAD = '缓存';


/* ── T-420：模型「测试 / 诊断」面板的结论与下一步（中性文案，可复制给他人排查）────
 * 用户原话：「只会说连接失败/诊断失败，全部字段是 -，拿不到任何可行动信息」。
 * 用词纪律：只说「哪一步 + 下一步怎么办」，不出现内部代号、端点路径、堆栈、英文错误码；
 * 拿不到的字段**整行不出现**，不写 "-"，也不编数字。
 */
export const DIAG_PANEL_TITLE = 'AI 连接诊断';
/** 复制按钮：一句话带走可粘贴的文本（已隐藏密钥） */
export const DIAG_COPY_BUTTON = '复制诊断信息';
export const DIAG_COPY_DONE = '诊断信息已复制（密钥已隐藏）';
export const DIAG_COPY_FAILED = '复制没有成功，请手动选中下面的内容';
/** 「测试」与「诊断」的分工，写在面板顶部一行 */
export const DIAG_TEST_VS_PROBE =
  '「测试」只探一下通不通；「诊断」会真发一次最小请求，把实际用到的模型、延迟和用量摊开。';
export const DIAG_UNKNOWN_STEP = '没能判断出原因';
export const DIAG_UNKNOWN_ADVICE = '把下面这段诊断信息复制给我，我来看。';
export const DIAG_RAW_TOGGLE = '查看服务商原始返回';
export const DIAG_PROVIDER_VOICE = '服务商原话';

/** 哪一步失败：键与后端的 reason 一一对应 */
export const DIAG_STEP_BY_REASON: Record<string, string> = {
  ok: '连接正常',
  address: '地址格式不对',
  dns: '域名解析失败',
  connect: '连不上服务商',
  auth: '密钥没有通过验证',
  model_missing: '这家提供商没有这个模型',
  model_not_entitled: '这个模型当前账户用不了',
  model_retired: '该模型已被服务商下线',
  endpoint_missing: '地址里的路径不存在',
  timeout: '等太久没有响应',
  bad_response: '返回内容不是预期的格式',
  bad_request: '请求被服务商拒绝了',
  quota: '账户余额或额度不够',
  rate_limit: '请求太频繁被限流',
  server: '服务商那边出错了',
};

/** 下一步怎么办：一句可执行的话，不含操作代号 */
export const DIAG_ADVICE_BY_REASON: Record<string, string> = {
  ok: '不用改，直接用。',
  address: '检查地址是否以 https:// 开头，并保留结尾的 /v1。',
  dns: '检查网络或代理设置，确认这台电脑能打开该服务商的官网。',
  connect: '检查网络或代理设置；本地引擎请先确认它已经启动。',
  auth: '密钥无效或已失效，去提供商那里更新密钥。',
  model_missing: '这家提供商没有这个模型，去模型目录里换一个能用的。',
  model_not_entitled: '换一个模型；要用这个就在服务商后台为当前账户开通它。',
  model_retired: '这个模型已停止服务，请从模型列表里换一个仍在运行的模型。',
  endpoint_missing: '地址里的路径不对，检查是否以 /v1 结尾、有没有多余斜杠。',
  timeout: '稍后再试，或换一个更轻量的模型。',
  bad_response: '确认这家提供商的接口是标准格式，或换一个模型再试。',
  bad_request: '检查模型名与参数量设置，再试一次。',
  quota: '去服务商后台充值后再试。',
  rate_limit: '等一会儿再试，或降低同时发送的请求数。',
  server: '这是服务商那边的问题，稍后重试。',
};

/* 字段标签：只有拿到真值才显示这一行 */
export const DIAG_ROW_PROVIDER = '提供商';
export const DIAG_ROW_REQUESTED = '请求模型';
export const DIAG_ROW_ACTUAL = '实际模型';
export const DIAG_ROW_HTTP = 'HTTP 状态码';
export const DIAG_ROW_LATENCY = '响应延迟';
export const DIAG_ROW_PROMPT_TOKENS = '输入 tokens';
export const DIAG_ROW_COMPLETION_TOKENS = '输出 tokens';
export const DIAG_ROW_TOTAL_TOKENS = '总计 tokens';
export const DIAG_ROW_REQUEST_ID = '请求 ID';
export const DIAG_MODEL_MISMATCH = '与服务商实际使用的不是一个';

/* ── T-421：融合源选书的「全站搜索」两种空态 ──────────────────────
 * 用户原话：「这个搜索要包含番茄所有小说，不仅仅是榜单上的」。
 * 纪律：搜不到 ≠ 搜不了。真没搜到说"换个关键词"，搜索故障说"稍后再试"，
 * 两句互斥，绝不把故障写成"没有匹配"，也不回显接口名/错误码。
 */
/** 真没搜到（番茄确实没有这本书）：T-463 起把「怎么换」说具体 —— 书名或作者都行 */
export const FUSION_SEARCH_NO_RESULT = '没搜到这本书，换个书名或作者试试';
/** 搜索失败/超时（不代表没有这本书） */
export const FUSION_SEARCH_UNAVAILABLE = '搜索暂时不可用，请稍后再试';
export const FUSION_SEARCH_RETRY = '重试';
/** 搜索模式下结果区标题（说明搜的是番茄全站，不是榜单） */
export const FUSION_SEARCH_SCOPE_HINT = '番茄全站搜索';

/* ── T-458：复制回执 / 本会话用量 / 顶部那一排按钮 ───────────────────
 * 用户原话：「复制消息无法完整复制，面板上面的功能按钮也不可用」。
 * 文案纪律：说法只说明「发生了什么、还能做什么」，不出现剪贴板 API / execCommand /
 * permissions / 端点名这类内部说法。
 */
/** 单条消息复制成功 */
export const COPY_MSG_DONE = '已复制';
/** 复制失败：给一条手工退路，不解释原因 */
export const COPY_MSG_FAILED = '复制失败，请手动选择文本';
/** 整段会话复制成功（n = 条数） */
export const copyAllDone = (n: number) => `已复制整段对话（${n} 条）`;
/** 会话里一条消息都没有 */
export const COPY_ALL_EMPTY = '这段对话还没有内容可复制';
/** 导出成功（带文件名） */
export const exportDone = (filename: string) => `已导出：${filename}`;
/** 刷新会话 */
export const SESSION_REFRESH_DONE = '已重新读取这段对话';
export const SESSION_REFRESH_EMPTY = '这段对话在磁盘上还没有存档';
/** 本会话用量弹层 */
export const SESSION_STATS_TITLE = '本会话用量';
/** 一条用量都没采到时的中性说明（不显示 0 冒充数据） */
export const SESSION_STATS_EMPTY = '这一轮还没有采到用量数据';

/* ── 快捷键（T-473 · 审计 D1-4）：设置页「快捷键」分区与清单页 ───────────────
 * 文案纪律：只说「这个组合被别人占了，换一个」，不回显内部 id、不解释实现。
 * ──────────────────────────────────────────────────────────────────────── */
/** 分区名 / 清单页标题 */
export const SHORTCUTS_TITLE = '快捷键';
export const SHORTCUTS_HINT = '点某一条的「改键」，再按下你想用的组合；Esc 取消。';
export const SHORTCUTS_SEARCH_PLACEHOLDER = '搜索快捷键（按功能或按键）';
export const SHORTCUTS_EMPTY = '没有匹配的快捷键';
/** 来源标签：这条是注册表默认值还是用户改过的 */
export const SHORTCUT_SOURCE_DEFAULT = '默认';
export const SHORTCUT_SOURCE_CUSTOM = '自定义';
/** 改键进行中（那一行的提示） */
export const SHORTCUT_RECORDING_HINT = '按下新的组合键，Esc 取消';
/** 冲突：中性提示，不指认是谁占了 */
export const SHORTCUT_CONFLICT_HINT = '这个组合已经被别的功能用了，换一个再试。';
/** 改键合法性：裸字母会让「打字就触发」，所以要带上修饰键 */
export const SHORTCUT_NEEDS_MODIFIER_HINT = '请连同 Ctrl（Mac 上是 ⌘）或 Alt 一起按，或改用 F1 这类功能键。';
/** 恢复默认 */
export const SHORTCUT_RESET_DEFAULT = '恢复默认';
export const SHORTCUT_RESET_ALL = '全部恢复默认';
export const SHORTCUT_EDIT = '改键';
export const SHORTCUT_CANCEL = '取消';
/** 清单表头 */
export const SHORTCUT_COL_ACTION = '功能';
export const SHORTCUT_COL_KEYS = '按键';
export const SHORTCUT_COL_SOURCE = '来源';

/* ── 8. 目录/文件自动刷新（T-475，域C D1-6）─────────────────────
 * 用词纪律：只说「文件/目录/外部/重新载入」。
 * 不出现 WebSocket、fs_change、watch、轮询、事件、增量 这些内部词（界面纪律）。
 * 被外部改动时**只提示不覆盖**：文案必须是中性的"改过"，不是"冲突/失败/危险"。
 */
/** 正在编辑的章节在外部被改过时的那一句 */
export const FS_EXTERNAL_CHANGED = '这个文件在外部被改过，点这里重新载入';
/** 上面那句里的动作 */
export const FS_EXTERNAL_RELOAD = '重新载入';
/** 自动刷新开关的两个状态（开关本身只有这两三个字，别写成整句） */
export const FS_AUTO_REFRESH_ON = '自动刷新已开';
export const FS_AUTO_REFRESH_OFF = '自动刷新已关';
/** 悬停说明：一句话讲清这个开关在干什么 */
export const FS_AUTO_REFRESH_HINT = '外面的文件变了，这边的目录会自己更新';


