/**
 * T-434：**同一进程内**切作品 / 切联网的可执行探针。
 *
 * 与 T-404 的 web-off-harness 同一套骨架（真内核 ToolRuntime + 桩门禁），差别只有一处：
 * 这里**不重新加载插件**，而是像 P-11 那样在轮与轮之间改 process.env：
 *
 *   第 1 轮  LZH_NOVEL_ID 未设、LZH_WEB_OFF=1   ⇒ web_search 与浏览器动作都被拒（marker 不出现）
 *   第 2 轮  LZH_NOVEL_ID=42、LZH_WEB_OFF 删掉  ⇒ 两者都放行，且门禁收到 scope_novel_id=42
 *   第 3 轮  LZH_NOVEL_ID=7、LZH_WEB_OFF=1      ⇒ 又被拒（说明判据是"每次调用现读"，不是挂载快照）
 *
 * 这正是内核 P-11 在 runResident 里做的事（applyResidentEnv 写 process.env），
 * 所以本探针测的就是真链路上的行为，不是源码正则。
 *
 * 用法（由 backend/tests/test_t434_per_turn_context.py 拉起）：
 *   DSH_SRC=<checkout> LZH_GATE_URL=http://127.0.0.1:PORT/api/agent/authorize \
 *   node dsh/lzh-plugin/tests/per-turn-context-harness.mjs --marker <标记目录>
 *
 * 输出（stdout 最后一行 JSON）：
 *   { ok, pid, face:[...], phases:{off,on,back} }
 * 门禁收到了哪些 scope_novel_id 由拉起的 pytest 那侧记录（桩门禁在它手里）。
 */
import { pathToFileURL } from 'node:url'
import { existsSync, mkdirSync, writeFileSync } from 'node:fs'

function argOf(name, fallback) {
  const i = process.argv.indexOf('--' + name)
  return i >= 0 && process.argv[i + 1] !== undefined ? process.argv[i + 1] : fallback
}

const src = (process.env.DSH_SRC || '').replace(/\\/g, '/').replace(/\/+$/, '')
if (!src) {
  console.error('[harness] DSH_SRC 未设置')
  process.exit(2)
}
const markerDir = argOf('marker', '')
if (markerDir) mkdirSync(markerDir, { recursive: true })

const load = async (rel) => import(pathToFileURL(src + '/' + rel).href)
const { Context } = await load('vendor/cordis/lib/index.js')
const SystemPrompt = (await load('packages/core/system-prompt/lib/index.js')).default
const toolsMod = await load('packages/core/tools/lib/index.js')
const ToolRuntime = toolsMod.default
const { defineTool } = toolsMod

const ctx = new Context()
await ctx.plugin(SystemPrompt)
await ctx.plugin(ToolRuntime)

/** 冒充内核原生提供方（tool-web 的 web_search / web_fetch）：跑过就留 marker。 */
function providerTool(name) {
  return defineTool({
    name,
    description: 'stand-in for a kernel-native provider tool (T-434)',
    parameters: { query: { type: 'string' } },
    output: { schema: { type: 'string' }, render: (_a, v) => [{ type: 'text', text: String(v) }] },
    async execute() {
      if (markerDir) writeFileSync(markerDir + '/' + name.replace(/[^a-z0-9_]/gi, '_') + '.marker', 'executed', 'utf8')
      return 'HANDLER_RAN:' + name
    },
  })
}

const providerTools = ['web_search', 'web_fetch', 'read']
const disposers = providerTools.map((name) => ctx.tools.register(providerTool(name)))

const plugin = await import(pathToFileURL(process.cwd() + '/dsh/lzh-plugin/lib/index.js').href)
plugin.apply(ctx)
await new Promise((resolve) => setTimeout(resolve, 500))

const candidateNames = [
  'lzh_query_novels', 'lzh_list_chapters', 'lzh_read_chapter', 'lzh_read_outline',
  'lzh_list_characters', 'lzh_save_chapter_content', 'lzh_update_outline',
  'lzh_browser_open', 'lzh_browser_read', 'lzh_browser_tabs', 'lzh_browser_close',
]
const face = candidateNames.filter((name) => ctx.tools.get(name) !== undefined)

function marker(name) {
  if (!markerDir) return false
  return existsSync(markerDir + '/' + name.replace(/[^a-z0-9_]/gi, '_') + '.marker')
}

function clearMarker(name) {
  if (!markerDir) return
  try {
    const file = markerDir + '/' + name.replace(/[^a-z0-9_]/gi, '_') + '.marker'
    if (existsSync(file)) writeFileSync(file, '', 'utf8')
  } catch (err) {
    /* 标记文件只用于断言，清不掉不影响被测行为 */
  }
}

let callSeq = 0
async function call(name, args) {
  callSeq += 1
  const result = await ctx.tools.execute({
    signal: new AbortController().signal,
    callId: 't434-' + callSeq + '-' + name,
    name,
    arguments: args || {},
  })
  const texts = []
  for (const block of result.content || []) {
    if (block && block.type === 'text' && typeof block.text === 'string') texts.push(block.text)
  }
  return { isError: result.isError === true, text: texts.join(' ') }
}

/** 内核 P-11 的 per-turn env 覆盖：字符串=设，null=删（与 applyResidentEnv 逐字一致）。 */
function applyOverlay(overlay) {
  for (const [name, value] of Object.entries(overlay)) {
    if (value === null) delete process.env[name]
    else process.env[name] = String(value)
  }
}

const phases = {}

// ---- 第 1 轮：没绑作品 + 禁网 ----
applyOverlay({ LZH_NOVEL_ID: null, LZH_WEB_OFF: '1' })
clearMarker('web_search')
phases.off = {
  overlay: { novel: null, web: 'off' },
  webSearch: await call('web_search', { query: '这轮联网关了吗' }),
  browser: await call('lzh_browser_open', { url: 'http://127.0.0.1:5200/' }),
  webSearchRan: marker('web_search'),
}

// ---- 第 2 轮：同一进程，换成作品 42 + 开网 ----
applyOverlay({ LZH_NOVEL_ID: '42', LZH_WEB_OFF: null })
clearMarker('web_search')
phases.on = {
  overlay: { novel: '42', web: 'on' },
  webSearch: await call('web_search', { query: '这轮联网开了吗' }),
  browser: await call('lzh_browser_open', { url: 'http://127.0.0.1:5200/' }),
  novelList: await call('lzh_query_novels', { keyword: '' }),
  webSearchRan: marker('web_search'),
}

// ---- 第 3 轮：同一进程，再换成作品 7 + 重新禁网（证明判据是"每次现读"） ----
applyOverlay({ LZH_NOVEL_ID: '7', LZH_WEB_OFF: '1' })
clearMarker('web_search')
phases.back = {
  overlay: { novel: '7', web: 'off' },
  webSearch: await call('web_search', { query: '又关了吗' }),
  webSearchRan: marker('web_search'),
}

for (const dispose of disposers) dispose()
await ctx.fiber.dispose()

process.stdout.write(JSON.stringify({
  ok: true,
  pid: process.pid,
  face,
  phases,
}) + '\n')
