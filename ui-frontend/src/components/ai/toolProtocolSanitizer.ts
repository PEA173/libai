/* ============================================================
 * 工具协议标记净化 —— 唯一实现在此
 *
 * 原生 Function Calling 的模型偶尔会把 <tool_call>/<tool_results> 这类调用语法当正文
 * 吐出来，界面上就是"一堵墙"的原始标记。任何把它渲染出来的路径都必须经过本模块；
 * 渲染入口只有 chat-renderer 的 renderMessageContent（以及个别纯文本行），
 * 因此新增渲染路径自动继承净化，不需要各自再写一遍。
 * ============================================================ */

/** 覆盖 tool_call(s) / tool_result(s) / tool_use / tool_response 四族 */
export const TOOL_MARKER_NAMES = 'tool_calls?|tool_results?|tool_use|tool_response';

/**
 * 单个标记：开/闭标签、可带属性（`<tool_call name="x">`）、可缺结尾 `>`，以及转义形态。
 * 属性段写成"非 `>` 的 0..200 字 + `>`"而不是 `[^>]*`：后者在缺 `>` 时会把后面整段正文吃掉。
 */
export const TOOL_MARKER_RE = new RegExp(
  `&lt;\\/?(?:${TOOL_MARKER_NAMES})\\b(?:[^&]{0,200}&gt;)?|<\\/?(?:${TOOL_MARKER_NAMES})\\b(?:[^>]{0,200}>)?`,
  'gi',
);

/** 成对区块：标签之间的内容是模型发给工具的参数/结果，整段丢弃（含跨行与转义形态） */
const TOOL_BLOCK_RES: RegExp[] = [
  new RegExp(`<(${TOOL_MARKER_NAMES})\\b[^>]*>[\\s\\S]*?<\\/\\1\\s*>`, 'gi'),
  new RegExp(`&lt;(${TOOL_MARKER_NAMES})\\b[^&]*?&gt;[\\s\\S]*?&lt;\\/\\1\\s*&gt;`, 'gi'),
];

/**
 * 只剩开标签、没有配对闭标签：它之后的内容是模型没写完的工具载荷（半截 JSON 之类），
 * 整段丢弃。原实现只处理"开标签正好在结尾"，于是"正文 + <tool_call> + 载荷"这种就漏了一半。
 */
const TOOL_OPEN_TAIL_RE = new RegExp(
  `(?:<|&lt;)(?:${TOOL_MARKER_NAMES})\\b(?:[^>]{0,200}>)?[\\s\\S]*$`,
  'i',
);

/**
 * 流式分片：末尾可能是「半个标记」（`<tool_ca`、`&lt;tool_re`）。
 * 分块到达时上一帧只拼到一半，按标记名前缀把它裁掉，避免闪一帧原始语法；
 * 前缀长度 ≥ 2 才裁，单独一个 `<` 不动（"a < b" 这类正文不该被吃掉）。
 */
const PARTIAL_MARKER_TAIL_RE = (() => {
  const names = ['tool_call', 'tool_calls', 'tool_result', 'tool_results', 'tool_use', 'tool_response'];
  const prefixes = new Set<string>();
  for (const name of names) {
    for (let i = 2; i <= name.length; i++) prefixes.add(name.slice(0, i));
  }
  const alt = [...prefixes]
    .sort((a, b) => b.length - a.length)
    .map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
    .join('|');
  return new RegExp(`(?:(?:<|&lt;)\\/?(?:${alt}))$`, 'i');
})();

/** 一条消息里的工具标记超过这个数即视为异常输出（防退化断言，见 T-117） */
export const TOOL_MARKER_ANOMALY_THRESHOLD = 20;

/**
 * 推理模型偶尔把思考标签当正文吐出来（用户截图：正文里漏出孤立的 `</thinking>`）。
 * 成对块整段丢弃（思考只应出现在思考卡里）；孤立的闭标签说明模型把思考残片写进了正文，
 * 它之前的内容一并丢弃；剩下的零散标签直接删掉。
 */
const THINK_BLOCK_RE = /<think(?:ing)?\b[^>]*>[\s\S]*?<\/think(?:ing)?\s*>/gi;
const ORPHAN_THINK_CLOSE_RE = /^[\s\S]*?<\/think(?:ing)?\s*>/i;
const THINK_TAG_RE = /<\/?think(?:ing)?\b[^>]*>/gi;
const PARTIAL_THINK_TAG_RE = /<\/?think(?:ing)?[^>]*$/i;

/** 清完一字不剩时的中性提示；只在"确实出现过工具标记"时才给，普通空消息不给 */
export const TOOL_PROTOCOL_EMPTY_HINT = '这一步没有产生可执行的操作，请再说一次。';

/** 渲染层提示语：正文被工具标记吃光时，界面上仍要留一句人话，而不是空白气泡 */
export const TOOL_CALLING_HINT = '正在调用工具…';

export interface ToolArtifactStripResult {
  /** 清完的正文（可能为空串） */
  text: string;
  /** 原始正文里工具标记的出现次数（0 = 本来就没有标记） */
  markers: number;
}

export interface StripOptions {
  /** 额外裁掉末尾「半个标记」（流式分片/流式中断时用） */
  partialTail?: boolean;
}

/**
 * 剥离工具协议残留。纯函数、不写日志 —— 流式 onChunk 与每次渲染都会调它。
 * 反复清到稳定：成对区块删掉后可能露出新的成对区块，相邻重复标记也必须一次清完不留残余。
 */
export function stripToolProtocolArtifactsDetailed(
  raw: string,
  options: StripOptions = {},
): ToolArtifactStripResult {
  const source = raw || '';
  if (!source) return { text: '', markers: 0 };
  const markers = (source.match(TOOL_MARKER_RE) || []).length;
  let out = source;
  for (let pass = 0; pass < 6; pass++) {
    const before = out;
    // 先清思考标签，再清工具标记：两类都是"内部语法不该出现在正文"
    out = out.replace(THINK_BLOCK_RE, '');
    out = out.replace(ORPHAN_THINK_CLOSE_RE, '');
    out = out.replace(THINK_TAG_RE, '');
    for (const re of TOOL_BLOCK_RES) out = out.replace(re, '');
    out = out.replace(TOOL_OPEN_TAIL_RE, '');
    out = out.replace(TOOL_MARKER_RE, '');
    if (options.partialTail) {
      out = out.replace(PARTIAL_MARKER_TAIL_RE, '');
      out = out.replace(PARTIAL_THINK_TAG_RE, '');
    }
    if (out === before) break;
  }
  return { text: out.trim(), markers };
}

/** 只要结果串的形态（消息收尾 / 纯文本行用） */
export function stripToolProtocolArtifacts(text: string): string {
  return stripToolProtocolArtifactsDetailed(text, { partialTail: true }).text;
}

/**
 * 消息收尾：清标记 + 空正文兜底 + 一条诊断日志（每条消息一次，流式期间不刷屏）。
 * 清完为空且确实有过标记时给中性提示 —— 既不渲染空气泡，也不把内部语法回显给用户。
 */
export function finalizeAssistantText(raw: string, hasToolEvents = false): string {
  const { text, markers } = stripToolProtocolArtifactsDetailed(raw, { partialTail: true });
  if (markers > 0) {
    const level = markers >= TOOL_MARKER_ANOMALY_THRESHOLD ? '异常输出（疑似工具调用未被解析）' : '工具协议残留';
    console.warn(
      `[AIAssistant] ${level}：本条消息剥离了 ${markers} 处工具标记（模型侧工具事件=${hasToolEvents ? '有' : '无'}），剩余正文 ${text.length} 字`,
    );
  }
  if (text) return text;
  if (markers > 0) return TOOL_PROTOCOL_EMPTY_HINT;
  if (hasToolEvents) return '操作已执行完成。';
  return '未产生文本回复，请点击重试。';
}

/**
 * 渲染层唯一净化入口：任何要显示给用户的 assistant 文本都过这里。
 * 返回 `hint` 表示"正文被工具标记吃光、但确实有过标记"，界面要给一句人话。
 */
export function sanitizeForRender(raw: string): {
  text: string;
  markers: number;
  hint: boolean;
} {
  const { text, markers } = stripToolProtocolArtifactsDetailed(raw, { partialTail: true });
  return { text, markers, hint: !text && markers > 0 };
}
