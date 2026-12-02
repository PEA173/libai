/**
 * T-175：内核门禁的可执行探针 —— 在**真内核注册表**（patched ToolRuntime）上跑一次工具调用，
 * 用 JSON 回报「handler 有没有被执行 / 模型看到什么 / 门禁往返了几次」。
 *
 * 为什么不是只看源码：本任务的全部断言都是"调用前拦住、handler 零调用"。
 * 只有在真 ToolRuntime.prepareExecution → dispatchToolBody 这条链上跑一次，
 * 才能证明拦截点真的在 tool.execute() 之前，而不是事后遮掩。
 *
 * 用法（由 backend/tests/test_dsh_kernel_tool_gate.py 拉起，不要手工改端口）：
 *   DSH_SRC=<checkout> LZH_GATE_URL=http://127.0.0.1:PORT/api/agent/authorize \
 *   node dsh/lzh-plugin/tests/kernel-gate-harness.mjs \
 *        --tool read --args '{"path":"C:/x.txt"}' --marker <标记文件> --repeat 1 [--lib <另一份 lib/index.js>]
 *
 * 输出（stdout，单行 JSON）：{ ok, calls, gateLog:[...], lib }
 */
import { pathToFileURL } from 'node:url'
import { writeFileSync, mkdirSync } from 'node:fs'
import { dirname } from 'node:path'

function argOf(name, fallback) {
  const i = process.argv.indexOf('--' + name)
  return i >= 0 && process.argv[i + 1] !== undefined ? process.argv[i + 1] : fallback
}

const src = (process.env.DSH_SRC || '').replace(/\\/g, '/').replace(/\/+$/, '')
if (!src) {
  console.error('[harness] DSH_SRC 未设置')
  process.exit(2)
}
const toolName = argOf('tool', 'read')
const rawArgs = argOf('args', '{}')
const marker = argOf('marker', '')
const repeat = Number(argOf('repeat', '1')) || 1
const withPlugin = process.argv.includes('--with-plugin')
const libPath = argOf('lib', src + '/packages/core/tools/lib/index.js')

const load = async (rel) => import(pathToFileURL(src + '/' + rel).href)
const { Context } = await load('vendor/cordis/lib/index.js')
const SystemPrompt = (await load('packages/core/system-prompt/lib/index.js')).default
const toolsMod = await import(pathToFileURL(libPath).href)
const ToolRuntime = toolsMod.default
const { defineTool } = toolsMod

const ctx = new Context()
await ctx.plugin(SystemPrompt)
await ctx.plugin(ToolRuntime)

const gateEvents = []
// 门禁/审计的往返次数由内核侧日志统计：每条门禁决策都写一行 [lzh-gate] ...
const stderrWrite = process.stderr.write.bind(process.stderr)
process.stderr.write = (chunk, ...rest) => {
  const text = String(chunk)
  if (text.includes('[lzh-gate]')) gateEvents.push(text.trim())
  return stderrWrite(chunk, ...rest)
}

if (withPlugin) {
  // 真插件装进**真注册表**：这样一次调用同时经过"内核门禁(让位) + 插件自调 authorize +
  // 领域端点"，往返次数才数得准（double authorize 就是在这条链上出现的）。
  const pluginUrl = pathToFileURL(process.cwd() + '/dsh/lzh-plugin/lib/index.js').href
  const plugin = await import(pluginUrl)
  plugin.apply(ctx)
  await new Promise((resolve) => setTimeout(resolve, 400))
  if (ctx.tools.get(toolName) === undefined) {
    console.error('[harness] 插件没有把 ' + toolName + ' 注册进注册表')
    process.exit(3)
  }
} else {
ctx.tools.register(defineTool({
  name: toolName,
  description: 'probe tool (T-175)',
  parameters: { path: { type: 'string' } },
  output: { schema: { type: 'string' }, render: (_a, v) => [{ type: 'text', text: String(v) }] },
  async execute(args) {
    if (marker) {
      mkdirSync(dirname(marker), { recursive: true })
      writeFileSync(marker, 'executed:' + toolName, 'utf8')
    }
    return 'HANDLER_RAN:' + toolName + ':' + String(args && args.path ? args.path : '')
  },
}))
}

const calls = []
for (let i = 0; i < repeat; i += 1) {
  const startedAt = Date.now()
  const result = await ctx.tools.execute({
    signal: new AbortController().signal,
    callId: 't175-' + i,
    name: toolName,
    arguments: JSON.parse(rawArgs),
  })
  const texts = []
  for (const block of result.content || []) {
    if (block && block.type === 'text' && typeof block.text === 'string') texts.push(block.text)
  }
  calls.push({
    isError: result.isError === true,
    text: texts.join(' '),
    error: result.error ? String(result.error.message || '') : '',
    elapsedMs: Date.now() - startedAt,
  })
}

await ctx.fiber.dispose()
process.stdout.write(JSON.stringify({ ok: true, tool: toolName, lib: libPath, calls, gateLog: gateEvents }) + '\n')
