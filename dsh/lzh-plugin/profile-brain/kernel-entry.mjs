/**
 * T-117C：助手路径端到端用的 CLI 入口壳子（只有验证脚本用它）。
 *
 * 为什么需要它：助手路径的 spawn 命令由 dsh_bridge.run_dsh_task 拼成
 *   node <DSH_CLI_ENTRY> --profile <name> <prompt>
 * 而端到端要确定性（只有"模型"是脚本化的），必须再加一层 --patch 把路由指到
 * backend/scripts/lzh_llm_stub.py。DSH_CLI_ENTRY 是 dsh_bridge 已有的覆盖点
 * （dsh_bridge.py 的 _cli_entry），所以这里做一个只加 --patch 的透明壳子：
 * 真正跑内核的仍然是 <DSH_SRC>/apps/cli/lib/bin.js，cwd 也必须是 DSH 包根。
 *
 * 环境变量：
 *   LZH_DSH_SRC  DSH 源码根（必需）
 *   LZH_OVERLAY  --patch overlay 文件（可选；缺省时与直接用 bin.js 完全等价）
 */
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { join } from 'node:path'

function fail(message) {
  process.stderr.write('[lzh-entry] ' + message + '\n')
  process.exit(2)
}

const src = (process.env.LZH_DSH_SRC || '').trim()
if (!src) fail('LZH_DSH_SRC 未设置（需要 DSH 源码根）')
const bin = join(src, 'apps', 'cli', 'lib', 'bin.js')
if (!existsSync(bin)) fail('找不到 DSH CLI 入口：' + bin)

const rest = process.argv.slice(2)
const overlay = (process.env.LZH_OVERLAY || '').trim()
let argv = [bin, ...rest]
if (overlay) {
  // --patch 必须排在 app 参数（prompt）之前：bin.js 的用法是
  // [--profile] <name> [options] [app-args...]
  argv = rest[0] === '--profile' && rest.length >= 2
    ? [bin, '--profile', rest[1], '--patch', overlay, ...rest.slice(2)]
    : [bin, '--patch', overlay, ...rest]
}

const child = spawn(process.execPath, argv, { cwd: src, stdio: 'inherit', env: process.env })
child.on('exit', (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal)
    return
  }
  process.exit(code === null ? 1 : code)
})
child.on('error', (err) => fail('启动内核失败：' + (err && err.message ? err.message : String(err))))
