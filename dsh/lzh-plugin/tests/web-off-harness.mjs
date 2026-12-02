/**
 * T-404：本轮级联网开关的可执行探针 —— 在**真内核注册表**（patched ToolRuntime）上验两件事：
 *
 *   ① 工具面：LZH_WEB_OFF=1 时插件注册了哪几个工具（浏览器 4 个动作该消失）；
 *   ② 拦截点：插件给内核原生 web 工具装的 tools.guard 是否**在 dispatch 之前**生效
 *      （被拒的调用不许留下执行痕迹：marker 文件 = handler 真的跑过）。
 *
 * 为什么不用源码正则：本任务的全部断言都是"调不动" —— 只有在 prepareExecution →
 * dispatchToolBody 这条真链上跑一次，"模型看到什么 / handler 有没有被执行"才是事实。
 *
 * 用法（由 backend/tests/test_t404_kernel_web_off.py 拉起，不要手工改端口）：
 *   DSH_SRC=<checkout> LZH_GATE_URL=http://127.0.0.1:PORT/api/agent/authorize \
 *   node dsh/lzh-plugin/tests/web-off-harness.mjs --marker <标记目录>
 *
 * 输出（stdout，单行 JSON）：
 *   { ok, pluginTools:[...], providerTools:{...}, calls:{...}, marker:{...} }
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

/** 冒充内核原生提供方（tool-web 的 web_search / web_fetch）与一个与联网无关的原生工具（read）。 */
function providerTool(name) {
  return defineTool({
    name,
    description: 'stand-in for a kernel-native provider tool (T-404)',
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

/** 插件这一侧可能出现的全部工具名（11 个）；逐个问注册表"在不在"，比猜总数可靠。 */
const pluginCandidates = [
  'lzh_query_novels', 'lzh_list_chapters', 'lzh_read_chapter', 'lzh_read_outline',
  'lzh_list_characters', 'lzh_save_chapter_content', 'lzh_update_outline',
  'lzh_browser_open', 'lzh_browser_read', 'lzh_browser_tabs', 'lzh_browser_close',
]
const pluginTools = pluginCandidates.filter((name) => ctx.tools.get(name) !== undefined)
const providerVisible = {}
for (const name of providerTools) providerVisible[name] = ctx.tools.get(name) !== undefined

async function call(name) {
  const result = await ctx.tools.execute({
    signal: new AbortController().signal,
    callId: 't404-' + name,
    name,
    arguments: name === 'read' ? { path: 'x' } : { query: '本轮联网关掉了吗' },
  })
  const texts = []
  for (const block of result.content || []) {
    if (block && block.type === 'text' && typeof block.text === 'string') texts.push(block.text)
  }
  return { isError: result.isError === true, text: texts.join(' ') }
}

const calls = {
  web_search: await call('web_search'),
  web_fetch: await call('web_fetch'),
  read: await call('read'),
}
const marker = {}
for (const name of providerTools) {
  marker[name] = existsSync(markerDir + '/' + name.replace(/[^a-z0-9_]/gi, '_') + '.marker')
}

for (const dispose of disposers) dispose()
await ctx.fiber.dispose()
process.stdout.write(JSON.stringify({
  ok: true,
  webOff: process.env.LZH_WEB_OFF || '',
  pluginTools,
  providerVisible,
  calls,
  marker,
}) + '\n')
