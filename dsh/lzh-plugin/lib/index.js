/**
 * 服务端半边：把梨最好食的领域工具挂进 DSH 的工具注册表。
 *
 * 关键约束（T-043 / T-045A / T-115）：**每个工具在 execute 里先回梨最好食后端过门禁**，
 * 后端按 profile 映射档位（profile→tier 的映射写死在 backend/app/api/agent.py，
 * 请求体里的 tier 一律不读），并叠加用户权限档与工作区围栏。
 * 门禁不放行就**什么都不做**，把拒绝原因原样返回给模型 —— 拒绝即零副作用、零数据访问。
 *
 * 插件只做三件事：声明工具面 + 转发 + 过门。领域查询、权限判定、审计全在后端：
 *   门禁：POST {LZH_GATE_URL}（由 dsh_bridge 注入；缺失即明确失败，见下面 resolveGate）
 *   领域：POST {LZH_TOOLS_URL}/{domainTool}（默认 .../api/agent/tools/{domainTool}）
 *   请求体：{ profile, session_id?, scope_novel_id?, <工具入参见 chapter_id/keyword/limit …> }
 *   控制字段（profile / session_id / scope_novel_id）由本文件填，**工具入参里没有 novel_id**
 *   ——"当前作品"是会话事实（T-132），不是模型自报的参数（T-089）
 *
 * T-175 分工（二选一里的"插件侧保留"）：**原生工具**（read/write/bash/web/mcp…）的门禁
 * 已由内核补丁 dsh/patches/P-05 在 ToolRuntime.prepareExecution 里统一拦（原生调用以前
 * 既不进门禁也不进审计，T-165 实证）；本文件的 5 个工具继续在 handler 里自调 authorize，
 * 内核侧对这张名单**明确让位**（P-05 的 LZH_SELF_GATED_TOOLS，与本文件 tool-face.json
 * 由 backend/tests/test_dsh_kernel_tool_gate.py 棘轮比对）。两边覆盖的工具集不相交，
 * 所以一次调用**只会有一次授权往返**，不会出现两套拒绝理由。
 *
 * 内核侧看到的工具面**就是本文件的 TOOL_FACE**（profile 里 DSH 原生工具提供方一个都不开）。
 * 工具面契约另有一份机器可读副本 dsh/lzh-plugin/tool-face.json：backend 的能力闸门读它
 * 判定「工具面来自我们、每次调用回门禁」，两边由
 * backend/tests/test_dsh_tool_face_slice.py 做棘轮比对（改一边不改另一边 = 测试失败）。
 *
 * 环境变量：
 *   LZH_GATE_URL    门禁地址，**由 dsh_bridge 在 spawn 时按后端实际监听地址注入**；
 *                   这里不再写死 8000（T-130：猜错端口 = 每次调用都被判拒绝，
 *                   模型于是对用户说「我做不到」）
 *   LZH_TOOLS_URL   领域工具地址，默认由门禁地址推导（.../api/agent/tools）
 *   LZH_PROFILE     门禁身份（决定档位），默认 lzh-assistant；由 dsh_bridge 按档位注入
 *   LZH_SESSION_ID  可选：会话 ID，随每次调用回传（审计用）
 *   LZH_NOVEL_ID    可选：当前作品 ID。**每轮现读**（T-434/P-11：常驻内核在每轮请求里
 *                   带 env 覆盖），以**控制字段** scope_novel_id 发门禁与领域工具（不进工具入参）
 *   LZH_WEB_OFF     可选（T-404/T-434）：本轮级联网开关，同样**每轮现读**。=1 ⇒
 *                   web_search/web_fetch/浏览器动作在 dispatch 之前被 tools.guard 拒绝；
 *                   未设 / 0 ⇒ 全部可用。工具面本身恒定 11 个（挂载只发生一次）
 */

const GATE_PATH = '/api/agent/authorize'
// 面向模型/用户的统一中性文案（界面文案纪律：不回显端点、开关名、内部错误码）。
// 失败细节一律只进 stderr —— 模型拿到「fetch failed / <ip>:<port>」这种词会把它
// 改写成「我没有权限 / 我做不到」，用户看到的就是一个残废的 AI（T-130 实测）。
const UNAVAILABLE_TEXT = '读取服务暂时不可用，请稍后再试'

function trimUrl(value) {
  return String(value || '').trim().replace(/\/+$/, '')
}

/**
 * 门禁地址的唯一来源链（T-130）：注入值 → 部署配置 → 都没有就不猜。
 * 注意**没有**最后那个「兜底 8000」：宁可明确失败（fail-closed + stderr 写清原因），
 * 也不打到一个猜出来的端口上 —— 那正是「模型莫名其妙说我做不到」的成因。
 */
function resolveGate() {
  const injected = trimUrl(process.env.LZH_GATE_URL)
  if (injected) return { url: injected, source: 'LZH_GATE_URL' }
  const base = trimUrl(process.env.LZH_BACKEND_URL)
  if (base) return { url: base + GATE_PATH, source: 'LZH_BACKEND_URL' }
  const port = String(process.env.LZH_BACKEND_PORT || '').trim()
  if (/^\d+$/.test(port)) return { url: 'http://127.0.0.1:' + port + GATE_PATH, source: 'LZH_BACKEND_PORT' }
  return { url: '', source: 'unset' }
}

const GATE = resolveGate()
const GATE_URL = GATE.url
const TOOLS_URL = trimUrl(process.env.LZH_TOOLS_URL)
  || (GATE_URL ? GATE_URL.replace(/\/authorize$/, '') + '/tools' : '')
// 浏览器动作工具的执行端点，由 TOOLS_URL 推导（.../api/agent/tools → .../api/agent/browser-tools）：
// 两处地址必须同源，不另设环境变量（T-130 的教训：多一个可猜的地址 = 多一种"猜错就全拒"）。
const BROWSER_TOOLS_URL = TOOLS_URL ? TOOLS_URL.replace(/\/tools$/, '') + '/browser-tools' : ''
const PROFILE = process.env.LZH_PROFILE || 'lzh-assistant'

/**
 * T-434 · 当前作品：**每个调用点现读**，不在挂载时定死。
 *
 * 内核是常驻的（P-10）：一个挂载好的进程服务多轮对话。而"当前作品"是**会话事实**
 * （本体把工作区当 session 属性，从不因此重启进程）。挂载时读一次 env = 把第一轮的
 * 作品冻在进程上，之后切作品只能重建进程 —— 那是我们的实现债，不是本体通性。
 *
 * 现在由 P-11 在**每轮请求**里带 env 覆盖（内核在开跑前写进 process.env），
 * 这里现读即得，切作品不再需要新进程。
 */
function novelId() {
  return String(process.env.LZH_NOVEL_ID || '').trim()
}

/**
 * T-434 · 本轮联网开关：同样是**每轮**事实（本体把它当每轮参数，不是进程属性）。
 * 判据与 T-404 逐字一致：=1/true/yes/on 视为关，未设/其它值视为开。
 */
function webOff() {
  return /^(1|true|yes|on)$/i.test(String(process.env.LZH_WEB_OFF || '').trim())
}

/** 本轮上下文的可读标签（只进 stderr，绝不进模型回复）。 */
function contextLabel() {
  return 'novel=' + (novelId() || '-') + ' web=' + (webOff() ? 'off' : 'on')
}

// 只在**变化**时打一行：这是"同一 pid 内切了作品/联网"的唯一可观测证据。
let lastContextLabel = ''
function noteContext() {
  const current = contextLabel()
  if (current !== lastContextLabel) {
    lastContextLabel = current
    log('本轮上下文：' + current)
  }
}

/**
 * T-404 / T-434：**本轮级**联网开关（工具面级，不是提示词级）。
 *
 * LZH_WEB_OFF=1 ⇒ 内核原生 tool-web 的 web_search / web_fetch 与梨侧浏览器 4 个动作
 * （lzh_browser_*）**一律由 tools.guard 在 dispatch 之前拒绝**，模型拿到一条中性拒绝语。
 *
 * T-434 改掉了 T-404 的"两套"做法：联网关时浏览器工具不再从工具面摘掉。
 * 原因是常驻（P-10）：挂载只发生一次，摘掉的工具再也装不回来，于是"切回联网"
 * 只能重建整个内核进程 —— 那是我们的实现债。现在工具面恒定 11 个，判据放在
 * 守卫里**每次调用现读** webOff()，切开关只是下一轮的 env 变了，pid 不动。
 * 代价（如实记在 docs/T-434-常驻去重建.md）：关网时模型看得到浏览器工具、
 * 调不动（多一次尝试的可能），换来的是一整代重建延迟的消失。
 *
 * 未设 / 0 / 其它值 ⇒ 守卫一律放行（与改动前的"开"逐条一致）。
 */
// 给模型看的中性文案：不回显环境变量名/端点/内部错误码，只说清"这轮没有联网"。
const WEB_OFF_TEXT = '联网已关闭：本轮不允许访问互联网，请基于已有知识回答，不要编造来源'
// 内核原生 web_search / web_fetch（packages/web/tool-web）+ 梨侧历史联网工具名（reach_*）+ MCP/web 变体
const WEB_TOOL_NAMES = new Set([
  'web_search', 'web_fetch', 'web',
  'reach_web_read', 'reach_bilibili_search', 'reach_exa_search', 'reach_search',
])

function isWebToolName(name) {
  const normalized = String(name || '').trim().toLowerCase()
  if (!normalized) return false
  if (WEB_TOOL_NAMES.has(normalized)) return true
  return normalized.startsWith('reach_')
    || normalized.includes('web_search')
    || normalized.includes('web_fetch')
}

/** 内核侧工具日志一律走 stderr：headless 的 stdout 是模型回复正文，不能掺东西。 */
function log(line) {
  try {
    process.stderr.write('[lzh-plugin] ' + line + '\n')
  } catch (err) {
    /* 日志写不出去不影响工具调用本身 */
  }
}

/**
 * 门禁/领域请求的**控制字段**：profile 决定档位（服务端映射）。
 *
 * scope_novel_id（T-132）是"本次会话服务的项目"的显式声明：后端（T-089）把它当会话
 * 事实来验证工作区围栏，低档（孵化/创作）没有它就是 workspace_scope_required。
 * 它**必须**留在控制字段这一层，不能混进工具入参：
 *   · 混进入参就成了"模型自报的作品"，后端明确不认（T-089），围栏照旧不成立；
 *   · 也会让模型看见一个它没填过的参数，产生"我已经知道是哪本书"的错觉。
 * 没注入（没绑定作品）就一个字段都不发 —— 不写空串、不写 0。
 */
function gateContext(extra) {
  const ctx = { profile: PROFILE }
  // 常驻进程跨会话复用：session 与 novel 一样是每轮事实，不能在加载时冻结。
  const sessionId = String(process.env.LZH_SESSION_ID || '').trim()
  if (sessionId) ctx.session_id = sessionId
  const novel = novelId()
  if (novel) ctx.scope_novel_id = novel
  return Object.assign(ctx, extra || {})
}

function describeError(err) {
  return err && err.message ? err.message : String(err)
}

/**
 * 回后端过门禁。任何异常/不可解析一律按拒绝处理（fail-closed）。
 * 返回的 message 是**给模型看的**：只有两种 —— 服务端自己的裁决语（allowed=false 时）
 * 或中性文案；地址与异常名只写 stderr（T-130）。
 */
async function gate(tool, args, needsApproval) {
  // 每轮上下文变了就在这里留一行（同一 pid 内切作品的证据；未变则一行都不打）
  noteContext()
  if (!GATE_URL) {
    // 不猜端口：没有地址就明确失败，原因只进 stderr
    log('DENY(gate) ' + tool + ' profile=' + PROFILE + ' 门禁地址未配置（来源=' + GATE.source
      + '）：LZH_GATE_URL / LZH_BACKEND_URL / LZH_BACKEND_PORT 全缺失')
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
  try {
    const res = await fetch(GATE_URL, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(
        // 非确认调用同样要带真实参数：写前检索门禁（read-before-write）与
        // decide_write 的路径/命令判定都依赖它；只传工具名等于让门禁盲判。
        gateContext(
          needsApproval
            ? { tool, arguments: args || {}, await_approval: true }
            : { tool, arguments: args || {} },
        ),
      ),
    })
    const body = await res.json().catch(() => null)
    if (!body) {
      log('DENY(gate) ' + tool + ' profile=' + PROFILE + ' 门禁返回不可解析 http=' + res.status
        + ' url=' + GATE_URL)
      return { ok: false, message: UNAVAILABLE_TEXT }
    }
    const data = (body && body.data) || {}
    return {
      ok: res.ok && body.allowed === true,
      message: body.message || '',
      // 写面专用（T-142）：人工确认之后服务端签发的一次性凭据，紧接着交给写端点核销
      token: data.approval_token || '',
      approval: data.approval || null,
    }
  } catch (err) {
    log('DENY(gate) ' + tool + ' profile=' + PROFILE + ' 门禁不可达 url=' + GATE_URL
      + ' 原因=' + describeError(err))
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
}

/**
 * 转发写工具（T-142）：POST {WRITE_TOOLS_URL}/{domain}，请求体带 approval_token。
 * WRITE_TOOLS_URL 由 TOOLS_URL 推导（.../api/agent/tools → .../api/agent/write-tools），
 * 不另设环境变量：两处地址必须同源，否则"门禁放行了但写端点打不通"。
 */
async function callWriteTool(tool, args, token) {
  const url = TOOLS_URL.replace(/\/tools$/, '') + '/write-tools/' + tool
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(gateContext(Object.assign({}, args || {}, { approval_token: token }))),
    })
    const body = await res.json().catch(() => null)
    if (!body) {
      log('DENY(write) ' + tool + ' 写端点返回不可解析 http=' + res.status)
      return { ok: false, message: UNAVAILABLE_TEXT }
    }
    if (body.allowed !== true) return { ok: false, message: body.message || '这次改动没有执行' }
    return { ok: true, data: body.data }
  } catch (err) {
    log('DENY(write) ' + tool + ' 写端点不可达 url=' + url + ' 原因=' + describeError(err))
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
}

/** 转发到后端的只读领域工具端点（后端会再过一次门 + 工作区围栏 + 写审计）。 */
async function callTool(tool, args) {
  try {
    const res = await fetch(TOOLS_URL + '/' + tool, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(gateContext(args)),
    })
    const body = await res.json().catch(() => null)
    if (!body) {
      log('DENY(endpoint) ' + tool + ' 领域端点返回不可解析 http=' + res.status + ' url=' + TOOLS_URL)
      return { ok: false, message: UNAVAILABLE_TEXT }
    }
    if (body.allowed !== true) return { ok: false, message: body.message || '被权限档拒绝' }
    return { ok: true, data: body.data }
  } catch (err) {
    log('DENY(endpoint) ' + tool + ' 领域端点不可达 url=' + TOOLS_URL + ' 原因=' + describeError(err))
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
}

/**
 * 转发浏览器动作工具（T-338）：POST {BROWSER_TOOLS_URL}/{browserTool}。
 *
 * 插件里**没有任何浏览器业务逻辑**：页面怎么打开、正文怎么截取、标签怎么关，
 * 全在梨侧的 browser_action_tools（那里才是 Playwright 会话的唯一持有者）。
 * 这里只做三件事：声明工具面、把参数原样转过去、把结果/中性失败交回模型。
 */
async function callBrowserTool(tool, args) {
  if (!BROWSER_TOOLS_URL) {
    log('DENY(browser) ' + tool + ' 执行端点未配置（门禁地址缺失，无法推导）')
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
  const url = BROWSER_TOOLS_URL + '/' + tool
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(gateContext(args)),
    })
    const body = await res.json().catch(() => null)
    if (!body || body.allowed !== true) {
      const message = body && typeof body.message === 'string' && body.message.trim()
        ? body.message.trim()
        : '这次浏览器操作没有执行'
      log('DENY(browser) ' + tool + ' 执行端点未放行 http=' + res.status + ' reason=' + message)
      return { ok: false, message }
    }
    return { ok: true, data: body.data }
  } catch (err) {
    log('DENY(browser) ' + tool + ' 执行端点不可达 url=' + url + ' 原因=' + describeError(err))
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
}

/**
 * P0-1：工具网关的转发（catalog / execute 两个端点）。
 *
 * 与领域工具端点同一套"薄转发"原则：插件不做权限判断，只把外壳参数带过去，
 * 后端 `/agent/tools/execute` 会用**内层工具名 + 真实参数**再审一次门禁。
 * 失败细节只进 stderr；模型拿到的是后端的人话（不回显端点/内部码）。
 */
async function callGatewayTool(tool, args) {
  if (!TOOLS_URL) {
    log('DENY(gateway) ' + tool + ' 执行端点未配置（门禁地址缺失，无法推导）')
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
  const url = TOOLS_URL + (tool === 'lzh_tools_call' ? '/execute' : '/catalog')
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(gateContext(args)),
    })
    const body = await res.json().catch(() => null)
    if (!body) {
      log('DENY(gateway) ' + tool + ' 端点返回不可解析 http=' + res.status + ' url=' + url)
      return { ok: false, message: UNAVAILABLE_TEXT }
    }
    if (body.allowed !== true) {
      return { ok: false, message: body.message || '这一步没有通过检查，未执行' }
    }
    // 把 success/message 一并交回模型：执行失败时「为什么没做成」不能只留在 data.result 里。
    const payload = body.data && typeof body.data === 'object' ? { ...body.data } : {}
    payload.success = body.success !== false
    if (body.message) payload.message = body.message
    return { ok: true, data: payload }
  } catch (err) {
    log('DENY(gateway) ' + tool + ' 端点不可达 url=' + url + ' 原因=' + describeError(err))
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
}

function textOutput() {
  return {
    schema: { type: 'object', additionalProperties: false, properties: { allowed: { type: 'boolean' }, result: { type: 'string' } } },
    render: (_args, value) => [{ type: 'text', text: String(value && value.result ? value.result : '') }],
  }
}

/**
 * 工具面：内核侧工具名 → 梨侧领域工具名。
 * 只读集 = backend 的 DOMAIN_READ_TOOLS 五个（backend/app/api/agent.py:409-427）。
 * 增删这里**必须**同步 tool-face.json（棘轮测试会拦）。
 */
const TOOL_FACE = [
  {
    name: 'lzh_query_novels',
    domainTool: 'novels.list',
    description: '查询梨最好食里的作品列表（只读，经权限门禁）',
    parameters: { type: 'object', properties: { keyword: { type: 'string', description: '可选：按标题/作者/题材关键词过滤' } } },
    args: (a) => (a.keyword ? { keyword: a.keyword } : {}),
  },
  {
    name: 'lzh_list_chapters',
    domainTool: 'chapters.list',
    description: '列出指定作品的章节清单（只读，不含正文，经权限门禁）',
    parameters: { type: 'object', properties: { novel_id: { type: 'string', description: '作品 ID' } }, required: ['novel_id'] },
    args: (a) => ({ novel_id: a.novel_id }),
  },
  {
    name: 'lzh_read_chapter',
    domainTool: 'chapter.read',
    description: '读取指定章节的标题与正文（只读，经权限门禁；超长会标注截断）',
    parameters: { type: 'object', properties: { chapter_id: { type: 'string', description: '章节 ID' } }, required: ['chapter_id'] },
    args: (a) => ({ chapter_id: a.chapter_id }),
  },
  {
    name: 'lzh_read_outline',
    domainTool: 'outline.current',
    description: '读取指定作品的当前大纲（只读，经权限门禁；超长会标注截断）',
    parameters: { type: 'object', properties: { novel_id: { type: 'string', description: '作品 ID' } }, required: ['novel_id'] },
    args: (a) => ({ novel_id: a.novel_id }),
  },
  {
    name: 'lzh_list_characters',
    domainTool: 'characters.list',
    description: '列出指定作品的人物设定（只读，经权限门禁）',
    parameters: { type: 'object', properties: { novel_id: { type: 'string', description: '作品 ID' } }, required: ['novel_id'] },
    args: (a) => ({ novel_id: a.novel_id }),
  },
  {
    // P1-7：system 段只有 1200 字摘要，完整禁用清单在这里按需取。
    // novel_id 故意**不设为必填**：当前作品是会话事实，后端会用 scope_novel_id 补上。
    name: 'lzh_rules',
    domainTool: 'author_rules.current',
    description: '读取当前作品的作者规则全量：写作定位、正文统计出的节奏特征、命中的声纹包与禁用清单（只读，经权限门禁）',
    parameters: {
      type: 'object',
      properties: { novel_id: { type: 'string', description: '作品 ID（可空：默认当前作品）' } },
      required: [],
    },
    args: (a) => (a && a.novel_id ? { novel_id: a.novel_id } : {}),
  },
  {
    // P2-6：会话账本查询——AI 能查历史会话了（与软件里「会话账本」页同源，P1-8）。
    // list 列最近的会话（只给元数据），read 按 chat_session_id 读某次会话的账本明细。
    // 只读档：门禁各权限档自动放行。
    name: 'lzh_session_ledger',
    domainTool: 'session_ledger.query',
    description: '查询历史会话账本：action=list 列出最近的会话（会话 id、条目数、起止时间）；'
      + 'action=read 按会话 id 读取那次会话的账本明细（模型调用、工具调用、状态变化都有记录）',
    parameters: {
      type: 'object',
      properties: {
        action: { type: 'string', description: "查询动作：'list'（列最近会话，默认）或 'read'（读指定会话明细）", enum: ['list', 'read'] },
        chat_session_id: { type: 'string', description: "会话 ID（action=read 时必填；list 的结果里有）" },
        limit: { type: 'number', description: '条数上限（list 默认 20 上限 50；read 默认 100 上限 200）' },
      },
      required: ['action'],
    },
    args: (a) => {
      const out = { action: (a && a.action) || 'list' }
      if (a && a.chat_session_id) out.chat_session_id = a.chat_session_id
      if (a && a.limit) out.limit = a.limit
      return out
    },
  },
  {
    // P2-8：git 工作树列表（只读）。建/用/删树走内核原生 bash（full 档已启用，
    // 执行经 P-05 门禁裁决）；新建类不进写面是 DOMAIN_WRITE_TOOLS 的既有纪律。
    name: 'lzh_worktree_list',
    domainTool: 'worktree.list',
    description: '列出软件仓库的 git 工作树（路径/分支/是否主工作树）。'
      + '要新建或删除工作树时，用 bash 跑 git worktree add / remove 命令',
    parameters: { type: 'object', properties: {}, required: [] },
    args: () => ({}),
  },
]

/**
 * 写面（T-142）：同样是"先回门禁、再执行"，区别只有两点：
 *   ① 门禁请求带 arguments + await_approval=true（梨侧会挂起等人在界面上点确认）；
 *   ② 放行后拿到**一次性凭据**，用它调 /api/agent/write-tools/{domain} 执行。
 * 只收"改"类工具：新建类没有 pre-image（撤回不了），宁可不进写面。
 * 名单必须与 tool-face.json 的 write_tools 逐条一致（后端棘轮会拦）。
 */
const WRITE_FACE = [
  {
    name: 'lzh_save_chapter_content',
    domainTool: 'save_chapter_content',
    mode: 'write',
    description: '改写指定章节的标题与正文（需要你确认后才执行；可撤回）',
    parameters: {
      type: 'object',
      properties: {
        novel_id: { type: 'string', description: '作品 ID' },
        chapter_id: { type: 'string', description: '章节 ID（可选，给了优先）' },
        chapter_number: { type: 'number', description: '章节序号（可选，如第 1 章传 1）' },
        title: { type: 'string', description: '新标题（可选）' },
        content: { type: 'string', description: '要写入的正文' },
      },
      required: ['novel_id', 'content'],
    },
    args: (a) => {
      const out = { novel_id: a.novel_id, content: a.content }
      if (a.chapter_id) out.chapter_id = a.chapter_id
      if (a.chapter_number !== undefined) out.chapter_number = a.chapter_number
      if (a.title !== undefined) out.title = a.title
      return out
    },
  },
  {
    name: 'lzh_update_outline',
    domainTool: 'outline.update',
    mode: 'write',
    description: '修改一条大纲条目（需要你确认后才执行；可撤回）',
    parameters: {
      type: 'object',
      properties: {
        outline_id: { type: 'string', description: '大纲条目 ID' },
        title: { type: 'string', description: '新标题（可选）' },
        content: { type: 'string', description: '新的大纲正文（可选）' },
        chapter_range: { type: 'string', description: '覆盖章节（可选）' },
      },
      required: ['outline_id'],
    },
    args: (a) => {
      const out = { outline_id: a.outline_id }
      if (a.title !== undefined) out.title = a.title
      if (a.content !== undefined) out.content = a.content
      if (a.chapter_range !== undefined) out.chapter_range = a.chapter_range
      return out
    },
  },
]

/**
 * 浏览器动作面（T-338）：内核工具名 → 梨侧浏览器动作工具名。
 * 权限口径与梨侧注册表逐条一致（browser.open_url / read_page / list_tabs = READ，
 * browser.close_tab = WRITE），所以关标签这一个 mode:'write' 会带参数走确认门：
 *   · 只读档 ⇒ 拒绝（连确认框都不该弹）；
 *   · 需确认档 ⇒ 生成一张工单，用户允许后模型重试才执行；
 *   · 免确认档 ⇒ 直接执行，但每次写操作都落审计。
 * 名单增删**必须**同步 tool-face.json 与内核让位名单（两处都有棘轮测试会拦）。
 */
const BROWSER_FACE = [
  {
    name: 'lzh_browser_open',
    domainTool: 'browser.open_url',
    channel: 'browser',
    description: '在软件内置浏览器里打开一个网址或搜索词（经权限门禁）。默认复用当前标签页，'
      + '可要求等页面达到某状态再返回：wait_for=navigation 等地址跳转、network_idle 等加载静默、'
      + 'element_visible 等某元素可见（wait_expected 传 CSS 选择器）、text_present 等正文出现某段文字（wait_expected 传文本）。'
      + '等待超时不算失败：返回 wait.satisfied=false，页面可能已经打开。',
    parameters: {
      type: 'object',
      properties: {
        url: { type: 'string', description: '要打开的网址（如 http://127.0.0.1:5200）或搜索词' },
        session_id: { type: 'string', description: '可选：目标标签页标识；留空则复用当前标签页' },
        new_tab: { type: 'boolean', description: '可选：强制新建标签页（默认复用当前页）' },
        switch_to_tab: { type: 'boolean', description: '可选：是否把界面切到该标签页（默认 true）' },
        wait_for: {
          type: 'string',
          enum: ['', 'navigation', 'network_idle', 'element_visible', 'text_present'],
          description: '可选：打开后要等待成立的条件（留空=不等）',
        },
        wait_expected: { type: 'string', description: '可选：等待目标（element_visible 传 CSS 选择器，text_present 传要出现的文字）' },
        wait_timeout_ms: { type: 'number', description: '可选：等待上限毫秒数（默认 10000）' },
      },
      required: ['url'],
    },
    // 标签页标识在线路上叫 tab_id：session_id 在门禁上下文里是**会话**标识，
    // 同名会让"关哪个标签"和"哪次会话"混成一个字段（后端执行端点负责换回 session_id）。
    args: (a) => {
      const out = { url: a.url }
      if (a.session_id) out.tab_id = a.session_id
      if (a.new_tab !== undefined) out.new_tab = a.new_tab
      if (a.switch_to_tab !== undefined) out.switch_to_tab = a.switch_to_tab
      if (a.wait_for) out.wait_for = a.wait_for
      if (a.wait_expected) out.wait_expected = a.wait_expected
      if (a.wait_timeout_ms !== undefined) out.wait_timeout_ms = a.wait_timeout_ms
      return out
    },
  },
  {
    name: 'lzh_browser_read',
    domainTool: 'browser.read_page',
    channel: 'browser',
    description: '读取内置浏览器当前标签页（或指定标签页）的标题、网址、正文摘要与可交互元素摘要（只读，经权限门禁）。'
      + '正文超长会按 max_chars 截断并标注 truncated。',
    parameters: {
      type: 'object',
      properties: {
        session_id: { type: 'string', description: '可选：标签页标识；留空读当前标签页' },
        max_chars: { type: 'number', description: '可选：正文最多截取多少字（默认 5000）' },
        include_elements: { type: 'boolean', description: '可选：是否附带可交互元素摘要（按钮/链接/输入框，默认 true）' },
        max_elements: { type: 'number', description: '可选：元素摘要条数上限（默认 20）' },
      },
      required: [],
    },
    args: (a) => {
      const out = {}
      if (a.session_id) out.tab_id = a.session_id
      if (a.max_chars !== undefined) out.max_chars = a.max_chars
      if (a.include_elements !== undefined) out.include_elements = a.include_elements
      if (a.max_elements !== undefined) out.max_elements = a.max_elements
      return out
    },
  },
  {
    name: 'lzh_browser_tabs',
    domainTool: 'browser.list_tabs',
    channel: 'browser',
    description: '列出内置浏览器里当前打开的所有标签页（标识、标题、网址，只读，经权限门禁）。',
    parameters: { type: 'object', properties: {}, required: [] },
    args: () => ({}),
  },
  {
    name: 'lzh_browser_close',
    domainTool: 'browser.close_tab',
    channel: 'browser',
    mode: 'write',
    description: '关闭内置浏览器里的一个标签页（会改动你眼前的浏览器，需要你确认后才执行）。'
      + '要关哪个标签先列出来：session_id 来自标签页清单。',
    parameters: {
      type: 'object',
      properties: {
        session_id: { type: 'string', description: '要关闭的标签页标识' },
      },
      required: ['session_id'],
    },
    args: (a) => ({ tab_id: a.session_id }),
  },
  // ---- P1-6：自动化四动作（act / extract / observe / screenshot）----
  // 与上面四条同一形态：先回门禁、再过 /agent/browser-tools 执行，插件里没有业务逻辑。
  // act 是**写面**：点击/输入/回车会改用户眼前的页面，可能触发表单提交或下载，
  // 所以它和 close 一样走确认门；extract / observe / screenshot 只读，直接放行。
  {
    name: 'lzh_browser_act',
    domainTool: 'browser.act',
    channel: 'browser',
    mode: 'write',
    description: '在内置浏览器当前页面执行一次动作（会改动你眼前的页面，需要你确认后才执行）：'
      + 'click 点击 / type 输入 / press 按键 / scroll 滚动 / wait 等待。'
      + '先 lzh_browser_observe 拿到元素 ref 再点；动作后建议带 wait_for 等页面稳定'
      + '（navigation 地址跳转 / network_idle 加载静默 / element_visible 元素可见 / text_present 出现文字），'
      + '返回的 before/after 页面指纹能说明这一下到底有没有生效。',
    parameters: {
      type: 'object',
      properties: {
        action: { type: 'string', enum: ['click', 'type', 'press', 'scroll', 'wait'], description: '动作类型' },
        session_id: { type: 'string', description: '可选：标签页标识；留空操作当前标签页' },
        ref: { type: 'string', description: '目标元素引用（来自 observe / tabs 的元素清单，如 e3）' },
        value: { type: 'string', description: '输入文本（type）或按键名（press，如 Enter）' },
        scroll_y: { type: 'number', description: '可选：滚动距离（scroll 时生效，默认 300）' },
        wait_ms: { type: 'number', description: '可选：等待毫秒数（wait 时生效，默认 500）' },
        wait_for: {
          type: 'string',
          enum: ['', 'navigation', 'network_idle', 'element_visible', 'text_present'],
          description: '可选：动作后要等待成立的条件（留空=不等）',
        },
        wait_expected: { type: 'string', description: '可选：等待目标（element_visible 传 CSS 选择器，text_present 传文本）' },
        wait_timeout_ms: { type: 'number', description: '可选：等待上限毫秒数（默认 10000）' },
      },
      required: ['action'],
    },
    args: (a) => {
      const out = { action: a.action }
      if (a.session_id) out.tab_id = a.session_id
      if (a.ref) out.ref = a.ref
      if (a.value !== undefined) out.value = a.value
      if (a.scroll_y !== undefined) out.scroll_y = a.scroll_y
      if (a.wait_ms !== undefined) out.wait_ms = a.wait_ms
      if (a.wait_for) out.wait_for = a.wait_for
      if (a.wait_expected) out.wait_expected = a.wait_expected
      if (a.wait_timeout_ms !== undefined) out.wait_timeout_ms = a.wait_timeout_ms
      return out
    },
  },
  {
    name: 'lzh_browser_extract',
    domainTool: 'browser.extract',
    channel: 'browser',
    description: '从内置浏览器当前页面抽取结构化数据（只读，经权限门禁）。'
      + '精确抽取：给 selector（条目的 CSS 选择器）+ fields（输出字段 → "@text" / "@href" / '
      + '"attr:name" / 内部 CSS 选择器），按元素逐条取值；'
      + '语义抽取：给 instruction（要抽什么）和/或 schema，把正文交给模型按 JSON 回填。'
      + '要拿"前 10 条标题和链接"这类列表，优先用精确抽取，快且不会编造。',
    parameters: {
      type: 'object',
      properties: {
        session_id: { type: 'string', description: '可选：标签页标识；留空读当前标签页' },
        selector: { type: 'string', description: '精确抽取：条目的 CSS 选择器（如 ul.list > li）' },
        fields: { type: 'object', description: '精确抽取：输出字段 → 取值规格（@text / @href / @value / attr:name / 内部选择器）' },
        instruction: { type: 'string', description: '语义抽取：要抽取什么' },
        schema: { type: 'object', description: '语义抽取：期望的 JSON Schema（可选）' },
        max_items: { type: 'number', description: '可选：最多返回多少条（默认 10，上限 50）' },
        max_chars: { type: 'number', description: '可选：语义抽取时最多读多少字正文（默认 6000）' },
        include_text: { type: 'boolean', description: '可选：语义抽取时是否把正文一并回传（默认 false）' },
      },
      required: [],
    },
    args: (a) => {
      const out = {}
      if (a.session_id) out.tab_id = a.session_id
      if (a.selector) out.selector = a.selector
      if (a.fields && typeof a.fields === 'object') out.fields = a.fields
      if (a.instruction) out.instruction = a.instruction
      if (a.schema && typeof a.schema === 'object') out.schema = a.schema
      if (a.max_items !== undefined) out.max_items = a.max_items
      if (a.max_chars !== undefined) out.max_chars = a.max_chars
      if (a.include_text !== undefined) out.include_text = a.include_text
      return out
    },
  },
  {
    name: 'lzh_browser_observe',
    domainTool: 'browser.observe',
    channel: 'browser',
    description: '看一眼内置浏览器当前页面（只读，经权限门禁）：网址、标题、加载状态、正文长度、'
      + '页面指纹，附带可交互元素清单（带 ref，可直接给 lzh_browser_act 用）。'
      + '还能带一条断言（url_contains / element_present / text_present）确认上一步动作到底成没成。'
      + '比 lzh_browser_read 轻得多，适合「执行 → 观察 → 纠错」循环里反复调用。',
    parameters: {
      type: 'object',
      properties: {
        session_id: { type: 'string', description: '可选：标签页标识；留空看当前标签页' },
        include_elements: { type: 'boolean', description: '可选：是否附带可交互元素清单（默认 true）' },
        max_elements: { type: 'number', description: '可选：元素条数上限（默认 20）' },
        assert_kind: { type: 'string', enum: ['', 'url_contains', 'element_present', 'text_present'], description: '可选：断言类型' },
        assert_expected: { type: 'string', description: '可选：断言期望值（URL 子串 / CSS 选择器 / 正文文本）' },
        assert_timeout_ms: { type: 'number', description: '可选：断言等待上限毫秒数（默认 3000）' },
      },
      required: [],
    },
    args: (a) => {
      const out = {}
      if (a.session_id) out.tab_id = a.session_id
      if (a.include_elements !== undefined) out.include_elements = a.include_elements
      if (a.max_elements !== undefined) out.max_elements = a.max_elements
      if (a.assert_kind) out.assert_kind = a.assert_kind
      if (a.assert_expected) out.assert_expected = a.assert_expected
      if (a.assert_timeout_ms !== undefined) out.assert_timeout_ms = a.assert_timeout_ms
      return out
    },
  },
  {
    name: 'lzh_browser_screenshot',
    domainTool: 'browser.screenshot',
    channel: 'browser',
    description: '给内置浏览器当前页面截图（只读）：返回图片路径；有视觉模型时还返回 '
      + 'visual_summary（可见区域、按钮、弹窗和操作阻碍），用于截图后的纠错与点击决策。',
    parameters: {
      type: 'object',
      properties: {
        session_id: { type: 'string', description: '可选：标签页标识；留空截当前标签页' },
        full_page: { type: 'boolean', description: '可选：是否整页截图（默认 false=当前视口）' },
        analyze: { type: 'boolean', description: '可选：是否进行视觉解读（默认 true）' },
      },
      required: [],
    },
    args: (a) => {
      const out = {}
      if (a.session_id) out.tab_id = a.session_id
      if (a.full_page !== undefined) out.full_page = a.full_page
      if (a.analyze !== undefined) out.analyze = a.analyze
      return out
    },
  },
]

/**
 * P0-1：工具网关（两枚元工具）
 * ------------------------------------------------------------
 * 病：内核只看得见本插件声明的 11 个领域工具，梨侧注册表里另外一百多个工具
 * （narrative / outline / character / world / mcp / skill / memory …）在 DSH 里
 * **完全不可见**。模型不知道它们存在，就谈不上完整的「执行 → 观察 → 纠错」。
 *
 * 治：先查目录、再按名字调用。真正的权限裁决全在梨侧后端：
 *   · 外壳（lzh_tools_search / lzh_tools_call）只是 READ 通道；
 *   · `/api/agent/tools/execute` 用**内层工具名 + 真实参数**再过一次门禁，
 *     写/删/系统级工具走 T-332 的工单（用户允许则同一轮继续执行）；
 *   · 结果与审计都在梨侧落地。插件保持薄转发，没有第二套权限逻辑。
 *
 * 这两枚工具与工具面契约的 tools / write_tools **分开记账**：它们不是领域工具，
 * 不能混进 DOMAIN_READ_TOOLS / DOMAIN_WRITE_TOOLS 的核账里（见 tool-face.json
 * 的 gateway_tools 段与 test_dsh_tool_face_slice.py 的棘轮）。
 */
const GATEWAY_FACE = [
  {
    name: 'lzh_tools_search',
    domainTool: 'lzh_tools_search',
    channel: 'gateway',
    description: '检索「梨最好食」软件自身的全部内置工具目录（含 MCP 外部服务部署与连接：mcp_deploy_custom_server / mcp_add_server / mcp_list_servers / mcp_mount_preset / mcp_call_tool，以及角色、伏笔、世界观、大纲、守卫、技能、记忆等 80+ 工具）。'
      + '返回工具名、用途、权限等级与参数 schema；查到名字后再用 lzh_tools_call 直接调用执行。'
      + '凡涉及操作本软件功能（如连接 MCP、管理角色/大纲/设定），优先先查此目录再调用。',
    parameters: {
      type: 'object',
      properties: {
        query: { type: 'string', description: '可选：关键词（工具名 / 用途 / 类别，如 chapter、角色、goal）' },
        category: { type: 'string', description: '可选：按类别精确筛（如 narrative / outline / character / mcp / skill）' },
        permission: {
          type: 'string',
          enum: ['READ', 'WRITE', 'DELETE', 'SYSTEM'],
          description: '可选：按权限等级筛',
        },
        limit: { type: 'number', description: '可选：返回条数上限（默认 20，最大 50）' },
        include_schema: { type: 'boolean', description: '可选：是否返回参数 schema（默认 true）' },
      },
      required: [],
    },
    args: (a) => {
      const out = {}
      if (a.query) out.query = a.query
      if (a.category) out.category = a.category
      if (a.permission) out.permission = a.permission
      if (a.limit !== undefined) out.limit = a.limit
      if (a.include_schema !== undefined) out.include_schema = a.include_schema
      return out
    },
  },
  {
    name: 'lzh_tools_call',
    domainTool: 'lzh_tools_call',
    channel: 'gateway',
    description: '直接调用「梨最好食」软件内置工具（包括 MCP 部署/添加/连接：mcp_deploy_custom_server / mcp_add_server / mcp_mount_preset / mcp_call_tool，以及全部创作与管理能力）。参数：tool = 工具名（可先用 lzh_tools_search 查），'
      + 'arguments = 该工具的参数对象。只读工具直接返回结果；写/删/系统级工具按当前权限档放行或征求确认。',
    parameters: {
      type: 'object',
      properties: {
        tool: { type: 'string', description: '要调用的工具名（如 novels.list / chapter.read / outline.create）' },
        arguments: { type: 'object', description: '该工具的参数对象（按目录里给出的 schema 填）' },
      },
      required: ['tool', 'arguments'],
    },
    args: (a) => {
      let parsedArgs = a.arguments
      if (parsedArgs === undefined && a.args !== undefined) parsedArgs = a.args
      if (parsedArgs === undefined && a.params !== undefined) parsedArgs = a.params
      if (typeof parsedArgs === 'string') {
        try {
          const obj = JSON.parse(parsedArgs)
          parsedArgs = obj && typeof obj === 'object' && !Array.isArray(obj) ? obj : {}
        } catch {
          parsedArgs = {}
        }
      }
      if (!parsedArgs || typeof parsedArgs !== 'object' || Array.isArray(parsedArgs)) {
        parsedArgs = {}
      }
      if (Object.keys(parsedArgs).length === 0 && a && typeof a === 'object') {
        const extra = {}
        for (const [k, v] of Object.entries(a)) {
          if (k !== 'tool' && k !== 'arguments' && k !== 'args' && k !== 'params') {
            extra[k] = v
          }
        }
        if (Object.keys(extra).length > 0) parsedArgs = extra
      }
      return {
        tool: a.tool,
        arguments: parsedArgs,
      }
    },
  },
]

// 不强制依赖 tools：web profile 里没有工具服务，若声明为必需依赖，DSH 会一直等它（实测：
// 进程活着但一个字都不输出、web 地址永远不打印）。拿不到就只保留客户端半边，安静跳过。
//
// 拿法必须走 ctx.reflect.get('tools')，**不能**写 ctx.tools：
// cordis 的 ctx.<服务> 访问器在没声明 inject 时是**直接抛错**、不是返回 undefined
// （vendor/cordis/lib/index.js:676 "cannot get property ... without inject"），
// 于是整个条目激活失败 ⇒ "1 entry did not activate" ⇒ web 白屏、侧栏永远挂不上
// （T-108F 复验时 60s 超时等 [data-lzh-sidebar] 的真因）。ctx.reflect.get 不要求 inject，
// 服务缺席时返回 undefined，才是"没有就安静跳过"的正确写法。
export const inject = []

/** 所有工具都只能经由这一个函数注册：它是门禁的唯一入口（见 tool-face.json 的 gate 段）。 */
function defineTool(tools, { name, domainTool, description, parameters, args, mode, channel }) {
  const isWrite = mode === 'write'
  // 浏览器面走自己的执行端点（browser-tools）；写面的一次性凭据通道（write-tools）只属于
  // 领域写工具，浏览器关闭不涉 pre-image/撤回，混进去会多出一条凭据核销路径。
  const isBrowser = channel === 'browser'
  // P0-1：网关元工具走 catalog / execute 两个端点；内层工具的真实权限由梨侧再判。
  const isGateway = channel === 'gateway'
  tools.register({
    name,
    description,
    parameters,
    output: textOutput(),
    async execute(input) {
      const passed = args && input && typeof input === 'object' ? args(input) : {}
      // 写调用的门禁要看见**参数**：确认框上必须显示"改哪一章、正文多少字"，
      // 而且凭据要绑在参数指纹上（确认后被改动 ⇒ 梨侧直接拒）。
      const verdict = await gate(domainTool, passed, isWrite)
      if (!verdict.ok) {
        log('DENY(gate) ' + domainTool + ' profile=' + PROFILE + ' reason=' + (verdict.message || '被权限档拒绝'))
        return { allowed: false, result: '未执行：' + (verdict.message || '被权限档拒绝') }
      }
      const outcome = isGateway
        ? await callGatewayTool(domainTool, passed)
        : (isBrowser
          ? await callBrowserTool(domainTool, passed)
          : (isWrite
            ? await callWriteTool(domainTool, passed, verdict.token)
            : await callTool(domainTool, passed)))
      if (!outcome.ok) {
        log('DENY(endpoint) ' + domainTool + ' profile=' + PROFILE + ' reason=' + outcome.message)
        return { allowed: false, result: '未执行：' + outcome.message }
      }
      const count = outcome.data && typeof outcome.data.count === 'number' ? ' count=' + outcome.data.count : ''
      log('OK ' + domainTool + ' profile=' + PROFILE + count + (isWrite ? ' (confirmed)' : ''))
      return { allowed: true, result: JSON.stringify(outcome.data, null, 2) }
    },
  })
}

/**
 * T-404：本轮禁网时给内核原生 web 工具上锁。
 *
 * tools.guard 是内核公开的单调守卫（ToolGuard = (exec) => 拒绝原因|undefined），在
 * prepareExecution 里于 tools/pre-execute 之后、**dispatch 之前**求值：返回原因的调用
 * 不会进 execute（handler 零调用），也不会走到梨侧门禁 —— 拒绝是本地判定，零往返。
 * 内核没有这个 API 时如实打一行 stderr（不假装已关，浏览器工具那条仍然生效）。
 */
function installWebGuard(tools) {
  if (typeof tools.guard !== 'function') {
    log('WEB: 内核不支持 tools.guard -> web_search/web_fetch 无法在工具面拒绝')
    return false
  }
  // 判据必须**在调用时**读：常驻进程不再因为切联网而重建（T-434），
  // "这轮关不关"只能是每轮的事实。返回原因即拒绝，发生在 dispatch 之前
  // ⇒ handler 零调用、零往返，模型拿到一条中性原因。
  tools.guard((exec) => {
    if (!exec || !webOff()) return undefined
    const name = String(exec.name || '')
    if (!isWebToolName(name) && !name.startsWith('lzh_browser_')) return undefined
    noteContext()
    return WEB_OFF_TEXT
  })
  return true
}

function installFace(tools) {
  if (!tools || typeof tools.register !== 'function') {
    log('tools service unavailable -> tool face skipped (zero tools)')
    return
  }
  const isWebOff = webOff()
  // P0-1：网关元工具不依赖联网，禁网与否都保留（它们是领域工具的发现入口）。
  const face = isWebOff
    ? TOOL_FACE.concat(WRITE_FACE).concat(GATEWAY_FACE)
    : TOOL_FACE.concat(WRITE_FACE).concat(BROWSER_FACE).concat(GATEWAY_FACE)

  for (const tool of face) defineTool(tools, tool)
  const browserCount = face.filter((tool) => tool.channel === 'browser').length
  const gatewayCount = face.filter((tool) => tool.channel === 'gateway').length
  log('tool face = ' + face.length + ' tools (' + TOOL_FACE.length + ' read / '
    + WRITE_FACE.length + ' write / ' + browserCount + ' browser / '
    + gatewayCount + ' gateway): '
    + face.map((t) => t.name).join(', ')
    + ' (profile=' + PROFILE + ')')
  const guarded = installWebGuard(tools)
  if (isWebOff) {
    log('本轮 web 工具已禁用（LZH_WEB_OFF=1）：web_search/web_fetch 调用一律拒绝'
      + (guarded ? '' : '（守卫未装上）')
      + '；浏览器工具未注册（' + BROWSER_FACE.length + ' 个）')
  } else {
    log('联网守卫已常驻（每轮按 LZH_WEB_OFF 判定）：当前 ' + contextLabel()
      + (guarded ? '' : '（内核无 tools.guard：禁网只能靠梨侧门禁兜底）'))
  }
  lastContextLabel = contextLabel()
}

// 不强制依赖 tools：web profile 里没有工具服务，若声明为静态 inject: ['tools']，
// DSH 会一直等它（实测：进程活着但一个字都不输出、web 地址永远不打印；T-108F）。
//
// 正确的拿法是 **ctx.inject(['tools'], cb)**（cordis 的"依赖到位再跑"）：服务缺席时
// 这段回调永远不执行、插件本身照常激活；服务存在时它保证顺序 —— 这是 T-115 的实测教训：
// 用 ctx.reflect.get('tools') 在 apply 里裸取，headless profile 下拿到 undefined
// （注册发生在工具注册表挂载之前），于是工具面静默归零、模型侧一个工具都没有。
export function apply(ctx) {
  if (!ctx) return
  if (typeof ctx.inject === 'function') {
    // P1-7：作者规则块挂成 **system 段**（不是用户消息）。与工具面同一套 inject 拿法：
    // 服务缺席（web profile）时回调不执行、插件照常激活。
    ctx.inject(['systemPrompt'], (scope) => {
      installAuthorRules(scope)
      installTurnContext(scope)
    })
    ctx.inject(['tools'], (scope) => {
      const tools = scope && scope.reflect && typeof scope.reflect.get === 'function'
        ? scope.reflect.get('tools')
        : null
      installFace(tools)
    })
    return
  }
  // 退化路径：老内核没有 ctx.inject 时按反射取一次（拿不到就零工具，不抛错）。
  installFace(ctx.reflect && typeof ctx.reflect.get === 'function' ? ctx.reflect.get('tools') : null)
}

/** 作者规则段的唯一名字（重复注册会抛，故用标志位兜住热重载）。 */
const AUTHOR_RULES_SECTION = 'lzh-author-rules'
let authorRulesInstalled = false

/**
 * 把 `LZH_AUTHOR_RULES`（每轮由后端按当前作品生成）注册成 system 段。
 *
 * 为什么用**函数**形式的 text：内核是常驻的，一个进程服务多轮；作者规则是**每轮**事实
 * （切作品、关开关都要立刻生效）。挂载时读一次等于把第一本的约定冻在进程上 —— P-11 的
 * 环境变量覆盖正是为这种场景准备的，这里每次 assembly 现读即得。
 *
 * 为什么是 system 段而不是往用户消息里塞：往用户消息塞会冒充用户发言，模型会当成
 * "用户刚说的要求"去回应用户，还会污染对话历史（同一段规则每轮重复出现）。
 */
/** P1-5：本轮上下文段（记忆/证据/提醒/前端系统提示），与作者规则同一通道。 */
const TURN_CONTEXT_SECTION = 'lzh-turn-context'
let turnContextInstalled = false

function installTurnContext(scope) {
  if (turnContextInstalled) return
  const prompt = scope && scope.reflect && typeof scope.reflect.get === 'function'
    ? scope.reflect.get('systemPrompt')
    : null
  if (!prompt || typeof prompt.section !== 'function') {
    log('内核没有 systemPrompt 服务：本轮上下文段不注入（工具面照常）')
    return
  }
  try {
    prompt.section({
      name: TURN_CONTEXT_SECTION,
      order: 41,
      text: () => String(process.env.LZH_TURN_CONTEXT || '').trim(),
      interpolate: false,
    })
    turnContextInstalled = true
    log('本轮上下文段已就位（每轮按 LZH_TURN_CONTEXT 现读）')
  } catch (err) {
    log('本轮上下文段注册失败：' + (err && err.message ? err.message : String(err)))
  }
}

function installAuthorRules(scope) {
  if (authorRulesInstalled) return
  const prompt = scope && scope.reflect && typeof scope.reflect.get === 'function'
    ? scope.reflect.get('systemPrompt')
    : null
  if (!prompt || typeof prompt.section !== 'function') {
    log('内核没有 systemPrompt 服务：作者规则块本轮不注入（工具面照常）')
    return
  }
  try {
    prompt.section({
      name: AUTHOR_RULES_SECTION,
      order: 40,
      text: () => String(process.env.LZH_AUTHOR_RULES || '').trim(),
      // 规则块里可能有 `{{`（例如作者写的模板占位），不做变量插值，原样进 system
      interpolate: false,
    })
    authorRulesInstalled = true
    log('作者规则段已就位（每轮按 LZH_AUTHOR_RULES 现读）')
  } catch (err) {
    log('作者规则段注册失败：' + (err && err.message ? err.message : String(err)))
  }
}
