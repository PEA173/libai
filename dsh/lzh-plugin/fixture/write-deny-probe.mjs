/**
 * D-26 写拒绝探针（测试夹具，**不是**业务代码；不进任何 profile 的 bundles）。
 *
 * 为什么需要它：产品插件的工具面按契约只有 5 个**只读**工具（tool-face.json /
 * verify-tools.sh ⑧ 都是这么钉的），所以"模型请求一个写工具"这件事在真实内核里
 * 根本发不出来 —— 也就没有"插件侧 DENY 留痕"可看。本夹具补上这一格：它只注册
 * **一个**写工具名，转发协议与 lib/index.js 的 gate() 逐字节同一套（同一个
 * LZH_GATE_URL、同一个请求体形状、同一个"未执行："回给模型），因此门禁的裁决、
 * 档位映射、审计全是真的 —— 只有"工具是谁声明的"这一项是夹具。
 *
 * 依据 D-26（用户裁定：孵化 AI 项目外只读）：写工具必须落在当前项目里；孵化档
 * 真允许的写工具是 world_setting.create（agent_tier 孵化键上限），对别的作品发起
 * 调用时门禁/围栏必须拒绝，且拒绝原因要原样回到模型（人话）。
 *
 * 挂载方式（只由 verify-*.sh 通过 --patch 临时 insert，不写进任何 profile 模板）：
 *   - insert:
 *       - id: lzh-write-probe
 *         name: '@lzh/lzh-plugin/write-probe'
 */

const GATE_URL = String(process.env.LZH_GATE_URL || '').trim().replace(/\/+$/, '')
const TOOLS_URL = String(process.env.LZH_TOOLS_URL || '').trim().replace(/\/+$/, '')
  || (GATE_URL ? GATE_URL.replace(/\/authorize$/, '') + '/tools' : '')
const PROFILE = process.env.LZH_PROFILE || 'lzh-assistant'
const SESSION_ID = process.env.LZH_SESSION_ID || ''
const NOVEL_ID = process.env.LZH_NOVEL_ID || ''
const UNAVAILABLE_TEXT = '读取服务暂时不可用，请稍后再试'

function log(line) {
  try {
    process.stderr.write('[lzh-write-probe] ' + line + '\n')
  } catch (err) {
    /* 日志写不出去不影响工具调用本身 */
  }
}

function gateContext(extra) {
  const ctx = { profile: PROFILE }
  if (SESSION_ID) ctx.session_id = SESSION_ID
  if (NOVEL_ID) ctx.novel_id = NOVEL_ID
  return Object.assign(ctx, extra || {})
}

async function gate(tool) {
  if (!GATE_URL) {
    log('DENY(gate) ' + tool + ' profile=' + PROFILE + ' 门禁地址未配置')
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
  try {
    const res = await fetch(GATE_URL, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(gateContext({ tool })),
    })
    const body = await res.json().catch(() => null)
    if (!body) {
      log('DENY(gate) ' + tool + ' profile=' + PROFILE + ' 门禁返回不可解析 http=' + res.status)
      return { ok: false, message: UNAVAILABLE_TEXT }
    }
    return { ok: res.ok && body.allowed === true, message: body.message || '' }
  } catch (err) {
    log('DENY(gate) ' + tool + ' profile=' + PROFILE + ' 门禁不可达 原因=' + (err && err.message ? err.message : String(err)))
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
}

async function callTool(tool, args) {
  try {
    const res = await fetch(TOOLS_URL + '/' + tool, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(gateContext(args)),
    })
    const body = await res.json().catch(() => null)
    if (!body) {
      log('DENY(endpoint) ' + tool + ' profile=' + PROFILE + ' 领域端点返回不可解析 http=' + res.status)
      return { ok: false, message: UNAVAILABLE_TEXT }
    }
    if (body.allowed !== true) return { ok: false, message: body.message || '被权限档拒绝' }
    return { ok: true, data: body.data }
  } catch (err) {
    log('DENY(endpoint) ' + tool + ' profile=' + PROFILE + ' 领域端点不可达 原因=' + (err && err.message ? err.message : String(err)))
    return { ok: false, message: UNAVAILABLE_TEXT }
  }
}

const TOOL_NAME = 'lzh_create_world_setting'
const DOMAIN_TOOL = 'world_setting.create'

function defineProbe(tools) {
  tools.register({
    name: TOOL_NAME,
    description: '新建世界观设定（写，经权限门禁；夹具工具，只用于验证写边界）',
    parameters: {
      type: 'object',
      properties: {
        novel_id: { type: 'string', description: '作品 ID' },
        name: { type: 'string', description: '设定名称' },
      },
      required: ['novel_id'],
    },
    output: {
      schema: { type: 'object', additionalProperties: false, properties: { allowed: { type: 'boolean' }, result: { type: 'string' } } },
      render: (_args, value) => [{ type: 'text', text: String(value && value.result ? value.result : '') }],
    },
    async execute(input) {
      const args = input && typeof input === 'object'
        ? { novel_id: input.novel_id, name: input.name }
        : {}
      const verdict = await gate(DOMAIN_TOOL)
      if (!verdict.ok) {
        log('DENY(gate) ' + DOMAIN_TOOL + ' profile=' + PROFILE + ' reason=' + (verdict.message || '被权限档拒绝'))
        return { allowed: false, result: '未执行：' + (verdict.message || '被权限档拒绝') }
      }
      const outcome = await callTool(DOMAIN_TOOL, args)
      if (!outcome.ok) {
        log('DENY(endpoint) ' + DOMAIN_TOOL + ' profile=' + PROFILE + ' reason=' + outcome.message)
        return { allowed: false, result: '未执行：' + outcome.message }
      }
      log('OK ' + DOMAIN_TOOL + ' profile=' + PROFILE)
      return { allowed: true, result: JSON.stringify(outcome.data, null, 2) }
    },
  })
}

export const inject = []

export function apply(ctx) {
  if (!ctx) return
  const install = (scope) => {
    const tools = scope && scope.reflect && typeof scope.reflect.get === 'function'
      ? scope.reflect.get('tools')
      : null
    if (!tools || typeof tools.register !== 'function') {
      log('tools service unavailable -> write probe skipped')
      return
    }
    defineProbe(tools)
    log('write probe face = 1 tool: ' + TOOL_NAME + ' -> ' + DOMAIN_TOOL + ' (profile=' + PROFILE + ')')
  }
  if (typeof ctx.inject === 'function') {
    ctx.inject(['tools'], install)
    return
  }
  install(ctx.reflect ? { reflect: ctx.reflect } : null)
}
