import { defineConfig, type Connect, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { resolve } from 'path'
import fs from 'node:fs'
import zlib from 'node:zlib'
import { spawn, execFile } from 'node:child_process'
import type { ServerResponse } from 'node:http'

/**
 * 远程访问提速（手机 / cloudflare 隧道场景）：dev server 的模块与静态文本资源按需 gzip。
 *
 * 实测（2026-10-22）：经隧道访问 dev server 时，首屏要拉取数百个未压缩 ES 模块与
 * antd 等大体积 JS，是手机端首屏慢的主因之一；文本类资源 gzip 后体积缩到 1/3~1/5。
 *
 * 边界（都刻意跳过，避免破坏流式/二进制）：
 * - /api、/fanqie-api 代理：SSE 屏幕流与 WebSocket 透传一律原样直通；
 * - 二进制类型（图片/字体/媒体）：按 Content-Type 判定不压缩；
 * - 已带 Content-Encoding 的响应：不二次压缩；
 * - HEAD 请求与已发出的响应头（headersSent）：回退原样输出。
 */
function devServerGzip(): Plugin {
  const COMPRESSIBLE = /text\/|application\/(?:javascript|json|xml|typescript|wasm)/
  const SKIP_PREFIXES = ['/api', '/fanqie-api']
  const attachGzip = (res: ServerResponse) => {
    // 双通道判定：writeHead 内联头的场景在补丁里当场建流；setHeader 场景在首次 write 判定
    let decided: boolean | null = null
    let gz: zlib.Gzip | null = null
    let done = false
    const origWrite = res.write.bind(res) as (...args: unknown[]) => boolean
    const origEnd = res.end.bind(res) as (...args: unknown[]) => unknown
    const origWriteHead = res.writeHead.bind(res) as (...args: unknown[]) => unknown

    const buildStream = () => {
      gz = zlib.createGzip({ level: 6 })
      // 响应终结必须挂在「end 事件」上：zlib 的 gz.end(cb) 回调可能先于最后的 data 事件
      // 触发（实测复现），若在回调里 origEnd 会把尚未写出的压缩负载整体丢掉，客户端拿到空 body
      gz.on('data', (d: Buffer) => {
        try {
          origWrite(d)
        } catch (e) {
          // 输出流已断（客户端切走）：停掉压缩流即可，不再往已断的连接写
          (gz as unknown as zlib.Gzip | null)?.destroy()
          gz = null
        }
      })
      gz.on('end', () => {
        done = true
        origEnd()
      })
      gz.on('error', () => {
        if (!done) {
          done = true
          try {
            origEnd()
          } catch (e) {
            // 连接已断：无需收尾
          }
        }
      })
      try {
        res.setHeader('Content-Encoding', 'gzip')
        res.setHeader('Vary', 'Accept-Encoding')
        res.removeHeader('Content-Length')
      } catch (e) {
        // 响应头已发出：回退原样输出（不会再走压缩分支）
        gz = null
        decided = false
      }
    }

    res.writeHead = function (status: unknown, ...rest: unknown[]) {
      try {
        const headers = rest.find(
          (a) => a && typeof a === 'object' && !Array.isArray(a),
        ) as Record<string, unknown> | undefined
        const ct = String(headers?.['Content-Type'] ?? headers?.['content-type'] ?? '')
        if (COMPRESSIBLE.test(ct) && !gz) {
          decided = true
          buildStream()
          // 压缩后长度必变：writeHead 内联的 Content-Length 必须剥掉，否则浏览器按旧长度截断 gzip 流
          if (headers) {
            delete headers['Content-Length']
            delete headers['content-length']
          }
        }
      } catch (e) {
        // 头解析异常：按不压缩继续
      }
      return origWriteHead(status, ...rest)
    } as typeof res.writeHead

    res.write = function (chunk: unknown, enc?: unknown, cb?: unknown) {
      if (typeof enc === 'function') {
        cb = enc
        enc = undefined
      }
      if (decided === null) decided = COMPRESSIBLE.test(String(res.getHeader('Content-Type') || ''))
      if (decided && !gz && !res.headersSent) buildStream()
      if (gz) {
        if (chunk != null) gz.write(chunk as never, typeof enc === 'string' ? (enc as never) : undefined)
        return true
      }
      return origWrite(chunk, enc, cb)
    } as typeof res.write

    res.end = function (chunk?: unknown, enc?: unknown, cb?: unknown) {
      if (typeof chunk === 'function') {
        cb = chunk
        chunk = undefined
      }
      if (typeof enc === 'function') {
        cb = enc
        enc = undefined
      }
      if (decided === null) decided = COMPRESSIBLE.test(String(res.getHeader('Content-Type') || ''))
      if (decided && !gz && !res.headersSent) buildStream()
      if (gz) {
        if (chunk != null) gz.write(chunk as never, typeof enc === 'string' ? (enc as never) : undefined)
        gz.end() // 不传回调：origEnd 由上面的 end 事件驱动（保证所有 data 事件写完后再终结响应）
        return
      }
      done = true
      return origEnd(chunk, enc, cb)
    } as typeof res.end
  }

  return {
    name: 'dev-server-gzip',
    apply: 'serve',
    configureServer(server) {
      const middleware: Connect.NextHandleFunction = (req, res, next) => {
        const url = (req.url || '').split('?')[0]
        if (SKIP_PREFIXES.some((p) => url === p || url.startsWith(`${p}/`))) {
          next()
          return
        }
        // 本地开发与本地 Electron（127.0.0.1 / ::1）直连无需消耗 CPU 做实时 gzip 压缩
        const remoteIp = req.socket?.remoteAddress || ''
        const isLocalLoopback = remoteIp === '127.0.0.1' || remoteIp === '::1' || remoteIp === '::ffff:127.0.0.1'
        const isTunnel = req.headers['x-forwarded-for'] || req.headers['cf-connecting-ip']
        if (isLocalLoopback && !isTunnel) {
          next()
          return
        }
        if (!/\bgzip\b/i.test(String(req.headers['accept-encoding'] || ''))) {
          next()
          return
        }
        if ((req.method || 'GET').toUpperCase() === 'HEAD') {
          next()
          return
        }
        attachGzip(res as ServerResponse)
        next()
      }
      server.middlewares.use(middleware)
    },
  }
}

/**
 * pdf.js 的静态资源（cmaps / standard_fonts / wasm）：
 * dev 直接从 node_modules 流出去，build 拷进 dist/pdfjs-assets。
 *
 * 为什么不用 CDN：内置浏览器要能离线打开本地 PDF，用户机器上也未必有外网；
 * 为什么不用 /node_modules 直连：打包后那个目录不存在，两条路径会分裂成两套行为。
 */
function pdfjsAssets(): Plugin {
  const PREFIX = '/pdfjs-assets/'
  const DIRS = ['cmaps', 'standard_fonts', 'wasm']
  const SOURCE = resolve(__dirname, 'node_modules/pdfjs-dist')
  const MIME: Record<string, string> = {
    '.wasm': 'application/wasm',
    '.ttf': 'font/ttf',
    '.otf': 'font/otf',
    '.json': 'application/json',
  }

  const copyRecursive = (from: string, to: string) => {
    fs.mkdirSync(to, { recursive: true })
    for (const entry of fs.readdirSync(from, { withFileTypes: true })) {
      const src = resolve(from, entry.name)
      const dest = resolve(to, entry.name)
      if (entry.isDirectory()) copyRecursive(src, dest)
      else fs.copyFileSync(src, dest)
    }
  }

  return {
    name: 'pdfjs-assets',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const url = (req.url || '').split('?')[0]
        if (!url.startsWith(PREFIX)) return next()
        const target = resolve(SOURCE, decodeURIComponent(url.slice(PREFIX.length)))
        try {
          // 越界（../）一律当不存在：这个中间件只发 pdf.js 自己的资源
          if (!target.startsWith(SOURCE) || !fs.statSync(target).isFile()) {
            res.statusCode = 404
            res.end('not found')
            return
          }
          res.setHeader('Content-Type', MIME[target.slice(target.lastIndexOf('.'))] || 'application/octet-stream')
          fs.createReadStream(target).pipe(res)
        } catch (e) {
          res.statusCode = 404
          res.end('not found')
        }
        return undefined
      })
    },
    writeBundle(options) {
      const outDir = options.dir || resolve(__dirname, 'dist')
      for (const dir of DIRS) {
        const from = resolve(SOURCE, dir)
        if (fs.existsSync(from)) copyRecursive(from, resolve(outDir, 'pdfjs-assets', dir))
      }
    },
  }
}

// https://vite.dev/config/
/**
 * 兜底热更新：Windows 下 HMR 偶发只更新模块、不刷新已挂载的页面，
 * 导致“代码改了但界面还是旧 UI”。这里对 src 下源码直接发 full-reload，
 * 保证所有路由页面都拿到最新实现。
 */
function fullReloadOnSrcChange(): Plugin {
  return {
    name: 'dsh-full-reload-on-src-change',
    apply: 'serve',
    handleHotUpdate({ file, server }) {
      const normalized = file.replace(/\\/g, '/')
      if (normalized.includes('/src/') && /\.(tsx?|jsx?|css|less|scss)$/.test(normalized)) {
        server.ws.send({ type: 'full-reload' })
        return []
      }
      return undefined
    },
  }
}


/**
 * T-445：构建期预压缩。后端（app/core/remote_web.py）静态托管时优先直发
 * 同名 .br / .gz，避免每个请求现压一遍 —— brotli 用 node:zlib 生成，不引入新依赖。
 *
 * 只压文本类且体积 >= 1KB 的产物：图片/字体/wasm 本身已压缩，再压只浪费构建时间。
 */
function precompressAssets(): Plugin {
  const TEXT_EXT = new Set(['.js', '.mjs', '.css', '.html', '.json', '.svg', '.txt', '.xml'])
  const MIN_SIZE = 1024

  const walk = (dir: string): string[] => {
    const out: string[] = []
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = resolve(dir, entry.name)
      if (entry.isDirectory()) out.push(...walk(full))
      else out.push(full)
    }
    return out
  }

  return {
    name: 't445-precompress',
    apply: 'build',
    closeBundle() {
      const outDir = resolve(__dirname, 'dist')
      if (!fs.existsSync(outDir)) return
      let kept = 0
      let bytes = 0
      for (const file of walk(outDir)) {
        const ext = file.slice(file.lastIndexOf('.')).toLowerCase()
        if (!TEXT_EXT.has(ext)) continue
        try {
          if (!fs.existsSync(file)) continue
          const raw = fs.readFileSync(file)
          if (raw.length < MIN_SIZE) continue
          const gz = zlib.gzipSync(raw, { level: 9 })
          const br = zlib.brotliCompressSync(raw, {
            params: {
              [zlib.constants.BROTLI_PARAM_QUALITY]: 11,
              [zlib.constants.BROTLI_PARAM_SIZE_HINT]: raw.length,
            },
          })
          fs.writeFileSync(file + '.gz', gz)
          fs.writeFileSync(file + '.br', br)
          kept += 1
          bytes += raw.length
        } catch {}
      }
      // 构建日志里给一行数字，便于「改了到底省了多少」复核
      console.warn(`[t445-precompress] ${kept} 个文本产物已生成 .gz/.br（原始 ${(bytes / 1024 / 1024).toFixed(1)} MB）`)
    },
  }
}


/**
 * 开发版后端重连 + 看门狗（仅 dev server，安装版走 desktop 看门狗，不带这一套）：
 * 后端进程死了/僵死时，纯探测永远探不活。手动「重试连接」走
 * POST /__dev/backend/reconnect；看门狗在 dev server 里周期探 health，
 * 连续失败达阈值自动走同一条拉起链（核端口→杀僵死树→拉起→等 health），
 * 不另起一套。状态经 GET /__dev/backend/watchdog 给界面明示。
 * 阈值（避开启动期与长请求误判）：
 * - 启动宽限 90 秒：dev server 刚起、后端还没健康过时不计数（后端冷启动
 *   约 30~40 秒，宽限内杀它只会重启风暴）；健康过一次后立刻武装。
 * - 明确不可达（进程不在/连接被拒）：连续 3 次（每 5 秒探一次、单次 5 秒
 *   超时）自动重启。
 * - 连得上但不答话（超时，可能是长任务堵住事件循环）：连续 6 次才重启，
 *   给忙碌后端留约一分钟，不误杀正在干活的后端。
 * - 限流：两次自动重启间隔至少 60 秒冷却；连续 3 次自动重启仍不健康就
 *   停手明示，等手动重试（手动重试重置计数）。
 * 安全边界：端点只接受回环来源且无转发头（隧道/局域网一律拒绝），
 * 目标地址只认 VITE_API_TARGET 且必须是回环，不接受请求传入任何参数。
 * 环境变量（仅供自测缩短阈值）：LIBAI_DEV_WATCHDOG=0 关闭，
 * LIBAI_DEV_WATCHDOG_INTERVAL_MS / _TIMEOUT_MS / _UNREACHABLE_THRESHOLD /
 * _UNRESPONSIVE_THRESHOLD / _STARTUP_GRACE_MS / _COOLDOWN_MS / _MAX_ATTEMPTS。
 */
function devBackendReconnect(): Plugin {
  let inflight: Promise<{ ok: boolean; pid?: number; error?: string }> | null = null

  const envInt = (name: string, fallback: number, min: number) => {
    const v = Number(process.env[name])
    return Number.isFinite(v) && v >= min ? Math.floor(v) : fallback
  }
  const watchdogCfg = {
    enabled: process.env.LIBAI_DEV_WATCHDOG !== '0',
    intervalMs: envInt('LIBAI_DEV_WATCHDOG_INTERVAL_MS', 5_000, 200),
    timeoutMs: envInt('LIBAI_DEV_WATCHDOG_TIMEOUT_MS', 5_000, 200),
    unreachableThreshold: envInt('LIBAI_DEV_WATCHDOG_UNREACHABLE_THRESHOLD', 3, 1),
    unresponsiveThreshold: envInt('LIBAI_DEV_WATCHDOG_UNRESPONSIVE_THRESHOLD', 6, 1),
    startupGraceMs: envInt('LIBAI_DEV_WATCHDOG_STARTUP_GRACE_MS', 90_000, 0),
    cooldownMs: envInt('LIBAI_DEV_WATCHDOG_COOLDOWN_MS', 60_000, 0),
    maxAttempts: envInt('LIBAI_DEV_WATCHDOG_MAX_ATTEMPTS', 3, 1),
  }
  type WatchdogPhase = 'starting' | 'idle' | 'restarting' | 'cooldown' | 'gave-up' | 'recovered'
  const watchdog = {
    phase: 'starting' as WatchdogPhase,
    message: '',
    downStreak: 0,
    attempts: 0,
    everHealthy: false,
    startedAt: Date.now(),
    lastHealthyAt: 0,
    lastRestartAt: 0,
    recoveredAt: 0,
  }
  const watchdogStatus = () => ({
    ok: true,
    enabled: watchdogCfg.enabled,
    phase: watchdog.phase,
    message: watchdog.message,
    downStreak: watchdog.downStreak,
    attempts: watchdog.attempts,
    maxAttempts: watchdogCfg.maxAttempts,
  })

  const target = () => {
    try {
      return new URL(process.env.VITE_API_TARGET || 'http://127.0.0.1:8000')
    } catch {
      return new URL('http://127.0.0.1:8000')
    }
  }
  const isLoopback = (host: string) =>
    host === '127.0.0.1' || host === '::1' || host === 'localhost' || host === '::ffff:127.0.0.1'

  const probeHealth = async (base: URL): Promise<boolean> => {
    try {
      const r = await fetch(new URL('/api/health', base), {
        signal: AbortSignal.timeout(2000),
      })
      return r.ok
    } catch {
      return false
    }
  }

  /** 看门狗探测：区分「进程不在」与「连得上但不答话」，阈值不同（后者可能是长任务忙碌） */
  const probeHealthDetailed = async (
    base: URL,
  ): Promise<'reachable' | 'unreachable' | 'unresponsive'> => {
    try {
      const r = await fetch(new URL('/api/health', base), {
        signal: AbortSignal.timeout(watchdogCfg.timeoutMs),
      })
      return r.ok ? 'reachable' : 'unreachable'
    } catch (e) {
      const name = (e as { name?: string })?.name || ''
      const cause = String((e as { cause?: { code?: string } })?.cause?.code || '')
      return name === 'TimeoutError' || name === 'AbortError' || cause === 'UND_ERR_HEADERS_TIMEOUT'
        ? 'unresponsive'
        : 'unreachable'
    }
  }

  // ---- 僵死后端清理（2026-12-22 实测）----
  // 后端进程还在、端口还占着，但 HTTP 僵死不答话时，只拉新进程必然
  // bind 失败（Errno 10048）退出，重试永远拉不活。拉起前先核端口占用：
  // 确认是梨白自己的 uvicorn 才终止进程树（--reload 父进程不杀会把
  // worker 重新拉起，所以向上找到同为梨白后端的祖先一起杀）；
  // 是别的程序占用则明示报错，绝不误杀。
  const run = (cmd: string, args: string[]): Promise<string> =>
    new Promise((resolveRun) => {
      execFile(cmd, args, { timeout: 10_000, windowsHide: true }, (_err, stdout) =>
        resolveRun(String(stdout || '')),
      )
    })

  const portOccupantPid = async (port: string): Promise<number | null> => {
    if (process.platform === 'win32') {
      const out = await run('netstat', ['-ano', '-p', 'TCP'])
      for (const line of out.split(/\r?\n/)) {
        const m = line.match(/^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$/)
        if (m && m[1] === port) return Number(m[2])
      }
      return null
    }
    const out = await run('ss', ['-ltnpH', `sport = :${port}`])
    const m = out.match(/pid=(\d+)/)
    if (m) return Number(m[1])
    const lsof = await run('lsof', ['-ti', `tcp:${port}`, '-sTCP:LISTEN'])
    const pid = Number(lsof.trim().split(/\s+/)[0])
    return Number.isInteger(pid) && pid > 0 ? pid : null
  }

  const processInfo = async (
    pid: number,
  ): Promise<{ cmdline: string; ppid: number } | null> => {
    if (process.platform === 'win32') {
      const script =
        `$p=Get-CimInstance Win32_Process -Filter 'ProcessId=${pid}';` +
        `if($p){$p.CommandLine; $p.ParentProcessId}`
      const out = await run('powershell', ['-NoProfile', '-NonInteractive', '-Command', script])
      const lines = out.split(/\r?\n/).map((s) => s.trim()).filter(Boolean)
      if (!lines.length) return null
      return { cmdline: lines[0], ppid: Number(lines[1]) || 0 }
    }
    try {
      const cmdline = fs.readFileSync(`/proc/${pid}/cmdline`, 'utf-8').replace(/\0/g, ' ').trim()
      const stat = fs.readFileSync(`/proc/${pid}/stat`, 'utf-8')
      const ppid = Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[1]) || 0
      return cmdline ? { cmdline, ppid } : null
    } catch {
      return null
    }
  }

  const isLibaiBackend = (cmdline: string) =>
    /uvicorn/i.test(cmdline) && /app\.main:app/.test(cmdline)

  const killTree = async (rootPid: number): Promise<void> => {
    if (process.platform === 'win32') {
      await run('taskkill', ['/PID', String(rootPid), '/T', '/F'])
      return
    }
    // Linux：收集全部后代，先 TERM 后 KILL
    const out = await run('ps', ['-eo', 'pid=,ppid='])
    const children = new Map<number, number[]>()
    for (const line of out.split('\n')) {
      const [pid, ppid] = line.trim().split(/\s+/).map(Number)
      if (pid && ppid) children.set(ppid, [...(children.get(ppid) || []), pid])
    }
    const tree: number[] = []
    const walk = (pid: number) => {
      tree.push(pid)
      for (const c of children.get(pid) || []) walk(c)
    }
    walk(rootPid)
    for (const pid of tree.reverse()) {
      try { process.kill(pid, 'SIGTERM') } catch {}
    }
    await new Promise((r) => setTimeout(r, 1500))
    for (const pid of tree) {
      try { process.kill(pid, 'SIGKILL') } catch {}
    }
  }

  /** health 不通时清理端口占用；返回 error 表示不能拉起（原因明示给界面） */
  const clearPortOccupant = async (port: string): Promise<{ error?: string }> => {
    const pid = await portOccupantPid(port)
    if (!pid) return {}
    const info = await processInfo(pid)
    if (!info || !isLibaiBackend(info.cmdline)) {
      return {
        error: `端口 ${port} 被其他程序占用（pid ${pid}${info ? `：${info.cmdline.slice(0, 120)}` : ''}），不是梨白后端，不敢终止，请先关掉它再重试`,
      }
    }
    // 向上找同为梨白后端的祖先（--reload 父进程），从根上终止整棵树
    let rootPid = pid
    let cur = info
    for (let i = 0; i < 5 && cur.ppid > 0; i++) {
      const parent = await processInfo(cur.ppid)
      if (!parent || !isLibaiBackend(parent.cmdline)) break
      rootPid = cur.ppid
      cur = parent
    }
    await killTree(rootPid)
    const deadline = Date.now() + 10_000
    while (Date.now() < deadline) {
      if (!(await portOccupantPid(port))) return {}
      await new Promise((r) => setTimeout(r, 500))
    }
    return { error: `已终止僵死的梨白后端（pid ${rootPid}），但端口 ${port} 10 秒内未释放，请稍后再重试` }
  }

  const startBackend = async (): Promise<{ ok: boolean; pid?: number; error?: string }> => {
    const base = target()
    if (!isLoopback(base.hostname)) {
      return { ok: false, error: '后端目标不是本机地址，开发版重连只拉起本机后端' }
    }
    if (await probeHealth(base)) return { ok: true }

    const cleared = await clearPortOccupant(base.port || '8000')
    if (cleared.error) return { ok: false, error: cleared.error }

    const backendDir = resolve(__dirname, '..', 'backend')
    const python =
      process.platform === 'win32'
        ? resolve(backendDir, 'venv_win', 'Scripts', 'python.exe')
        : resolve(backendDir, 'venv', 'bin', 'python')
    if (!fs.existsSync(python)) {
      return { ok: false, error: `后端 Python 不存在：${python}` }
    }

    const logDir = resolve(backendDir, 'data', 'logs')
    fs.mkdirSync(logDir, { recursive: true })
    const logFd = fs.openSync(resolve(logDir, 'dev-backend.log'), 'a')
    const args = [
      '-m', 'uvicorn', 'app.main:app',
      '--host', '127.0.0.1',
      '--port', base.port || '8000',
      // 与开发版正常启动口径一致：重连拉起的后端也要能热重载，
      // 否则同步代码后界面还是旧后端（2026-12-22 僵死恢复时补齐）
      '--reload',
    ]
    if (process.platform === 'win32') {
      args.push('--loop', 'asyncio.windows_events:ProactorEventLoop')
    }
    let child
    try {
      child = spawn(python, args, {
        cwd: backendDir,
        detached: true,
        windowsHide: true,
        stdio: ['ignore', logFd, logFd],
      })
    } finally {
      fs.closeSync(logFd)
    }
    child.unref()

    let exited: number | null = null
    child.on('exit', (code) => { exited = code ?? -1 })
    const deadline = Date.now() + 90_000
    while (Date.now() < deadline) {
      if (await probeHealth(base)) return { ok: true, pid: child.pid }
      if (exited !== null) {
        return { ok: false, error: `后端进程已退出（code ${exited}），日志见 backend/data/logs/dev-backend.log` }
      }
      await new Promise((r) => setTimeout(r, 1000))
    }
    return { ok: false, error: '后端拉起后 90 秒内 health 未就绪，日志见 backend/data/logs/dev-backend.log' }
  }

  /** 手动重试与看门狗共用同一条拉起链，单飞；成败都写进看门狗状态给界面明示 */
  const ensureRestart = (source: 'manual' | 'watchdog') => {
    if (inflight) return inflight
    if (source === 'manual') watchdog.attempts = 0
    else watchdog.attempts += 1
    watchdog.phase = 'restarting'
    watchdog.lastRestartAt = Date.now()
    watchdog.message =
      source === 'watchdog'
        ? `后端无响应，正在自动重启…（第 ${watchdog.attempts}/${watchdogCfg.maxAttempts} 次）`
        : '正在重启后端…'
    inflight = startBackend()
      .then((r) => {
        if (r.ok) {
          watchdog.phase = 'recovered'
          watchdog.message = '后端已恢复'
          watchdog.downStreak = 0
          watchdog.attempts = 0
          watchdog.everHealthy = true
          watchdog.lastHealthyAt = Date.now()
          watchdog.recoveredAt = Date.now()
        } else if (source === 'watchdog' && watchdog.attempts >= watchdogCfg.maxAttempts) {
          watchdog.phase = 'gave-up'
          watchdog.message = `后端自动重启 ${watchdog.attempts} 次仍未恢复，已停手：${r.error || '未知原因'}。请手动点重试连接，或看 backend/data/logs/dev-backend.log`
        } else {
          watchdog.phase = 'cooldown'
          watchdog.message = `后端重启失败：${r.error || '未知原因'}。${Math.round(watchdogCfg.cooldownMs / 1000)} 秒后自动再试，也可以手动点重试连接`
        }
        return r
      })
      .finally(() => { inflight = null })
    return inflight
  }

  let watchdogTimer: ReturnType<typeof setTimeout> | null = null
  const scheduleWatchdog = () => {
    if (!watchdogCfg.enabled || watchdogTimer) return
    watchdogTimer = setTimeout(() => {
      watchdogTimer = null
      void watchdogTick().finally(scheduleWatchdog)
    }, watchdogCfg.intervalMs)
    watchdogTimer.unref?.()
  }
  const watchdogTick = async (): Promise<void> => {
    if (inflight || watchdog.phase === 'gave-up') return
    const base = target()
    if (!isLoopback(base.hostname)) return
    const outcome = await probeHealthDetailed(base)
    if (outcome === 'reachable') {
      watchdog.everHealthy = true
      watchdog.lastHealthyAt = Date.now()
      watchdog.downStreak = 0
      watchdog.attempts = 0
      if (watchdog.phase !== 'recovered' || Date.now() - watchdog.recoveredAt > 20_000) {
        watchdog.phase = 'idle'
        watchdog.message = ''
      }
      return
    }
    // 启动宽限：后端还没健康过且 dev server 刚起，不计数、不杀正在启动的后端
    if (!watchdog.everHealthy && Date.now() - watchdog.startedAt < watchdogCfg.startupGraceMs) {
      watchdog.phase = 'starting'
      watchdog.downStreak = 0
      return
    }
    watchdog.downStreak += 1
    const threshold =
      outcome === 'unresponsive'
        ? watchdogCfg.unresponsiveThreshold
        : watchdogCfg.unreachableThreshold
    if (watchdog.downStreak < threshold) return
    if (Date.now() - watchdog.lastRestartAt < watchdogCfg.cooldownMs) {
      if (watchdog.phase !== 'cooldown') {
        watchdog.phase = 'cooldown'
        watchdog.message = `后端无响应，自动重启冷却中，${Math.round(watchdogCfg.cooldownMs / 1000)} 秒内不再重复重启；也可以手动点重试连接`
      }
      return
    }
    await ensureRestart('watchdog')
  }

  return {
    name: 'dev-backend-reconnect',
    apply: 'serve',
    configureServer(server) {
      const guard = (req: { socket: { remoteAddress?: string }; headers: Record<string, unknown> }) =>
        isLoopback(req.socket.remoteAddress || '') && !req.headers['x-forwarded-for']
      server.middlewares.use('/__dev/backend/watchdog', (req, res) => {
        res.writeHead(guard(req) ? 200 : 403, { 'Content-Type': 'application/json' })
        res.end(JSON.stringify(guard(req) ? watchdogStatus() : { ok: false, error: '仅限本机开发环境调用' }))
      })
      server.middlewares.use('/__dev/backend/reconnect', (req, res) => {
        const send = (code: number, body: unknown) => {
          res.writeHead(code, { 'Content-Type': 'application/json' })
          res.end(JSON.stringify(body))
        }
        if (req.method !== 'POST') return send(405, { ok: false, error: 'method not allowed' })
        if (!guard(req)) return send(403, { ok: false, error: '仅限本机开发环境调用' })
        ensureRestart('manual').then(
          (r) => send(r.ok ? 200 : 502, r),
          (e) => send(500, { ok: false, error: String(e) }),
        )
      })
      scheduleWatchdog()
      server.httpServer?.once('close', () => {
        if (watchdogTimer) clearTimeout(watchdogTimer)
        watchdogTimer = null
      })
    },
  }
}

const __appVersion = (() => {
  try { return JSON.parse(fs.readFileSync(resolve(__dirname, '../desktop/package.json'), 'utf-8')).version || ''; }
  catch { return ''; }
})()

export default defineConfig({
  define: { __APP_VERSION__: JSON.stringify(__appVersion) },
  plugins: [devBackendReconnect(), devServerGzip(), react(), tailwindcss(), fullReloadOnSrcChange(), pdfjsAssets(), precompressAssets()],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  server: {
    allowedHosts: true,
    host: process.env.VITE_HOST || (process.env.LIZUI_LAN_SHARE === '1' ? '0.0.0.0' : '127.0.0.1'),
    // 端口与后端地址都可以用环境变量覆盖：e2e 独立模式要另起一个 dev server
    // 指向测试后端，不能和你正在用的 5200/8001 抢。不设时就是原来的写死值。
    port: Number(process.env.VITE_PORT) || 5200,
    // Windows 原生文件事件偶尔漏报；开发态默认用短间隔轮询兜底，
    // 保证所有路由页面（懒加载 chunk）改动后都会触发 HMR。
    watch: {
      usePolling: process.env.VITE_USE_POLLING !== '0',
      interval: 300,
      // 编辑工具会写原子临时目录（`.<file>.<pid>.<uuid>.tmpdir/`）到 src/ 下，
      // Windows 上这类目录常被占用，chokidar 收到 EBUSY 会**直接崩掉 dev server**
      // （2026-10-29 实测：前端 5200 因此退出）。这里显式忽略临时产物。
      ignored: [
        '**/node_modules/**',
        '**/.git/**',
        '**/*.tmpdir/**',
        '**/.*.tmpdir/**',
        '**/*.tmp',
        '**/.*.tmp',
        '**/~*',
        '**/verify_*.mjs',
        '**/verify_*.png',
        '**/_tmp*.mjs',
        '**/tmp_*.mjs',
        '**/*.log',
      ],
    },
    hmr: {
      overlay: true,
    },
    strictPort: process.env.VITE_STRICT_PORT !== '0',
    // 预热常用入口：dev server 启动后立刻预编译核心入口与常驻主界面，
    // 用户首次打开浏览器不再等按需编译，首屏秒开
    warmup: {
      clientFiles: [
        './src/main.tsx',
        './src/App.tsx',
        './src/router/index.tsx',
        './src/layouts/MainLayout.tsx',
        './src/views/bookshelf/Bookshelf.tsx',
        './src/views/editor/ChapterEditor.tsx',
        './src/views/inspiration/InspirationBox.tsx',
        './src/stores/useNovelStore.ts',
        './src/stores/useSettingsStore.ts',
        './src/stores/useIncubationStore.ts',
        './src/components/browser/BrowserTab.tsx',
        './src/components/browser/BrowserEngine.tsx',
        // T-365：首屏壳层（MainLayout 里**静态** import 的常驻组件）也进预热名单。
        // 之前只预热到 MainLayout，它下面这一圈组件仍要等第一次访问现编译，
        // 冷启动实测首屏 loadURL 要 18s+（2026-11-02）。这里只加"首屏一定会加载"的文件。
        './src/components/GlobalAIAssistant.tsx',
        './src/components/ModelSwitcherPanel.tsx',
        './src/components/TokenUsagePanel.tsx',
        './src/components/layout/SideBar.tsx',
        './src/components/layout/ActivityBar.tsx',
        './src/components/layout/WorkbenchToolbar.tsx',
        './src/stores/useGlobalAIAssistantStore.ts',
        './src/stores/useLayoutStore.ts',
      ],
    },
    // 注意：这里**不能**再写第二个 watch 块 —— 同名键后者覆盖前者，
    // 曾把上面的 usePolling 覆盖掉，导致编辑器写临时文件时 fs.watch EBUSY 崩掉 dev server。
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
        xfwd: true,
        rewrite: (path) => path,
        // 内置浏览器的屏幕流走 /api/browser/sessions/{id}/stream（WebSocket）。
        // 不显式 ws:true 的话这一路会被当普通 HTTP 代理，握手失败、控制台报
        // "WebSocket connection failed"（实测 2026-10-04）。
        ws: true,
        configure: (proxy) => {
          proxy.on('error', (err, _req, res) => {
            // 核心防护：捕获 ECONNRESET / ECONNREFUSED 等代理异常，杜绝 Node.js 崩溃退出
            if (res && !res.headersSent && typeof res.writeHead === 'function') {
              try {
                res.writeHead(502, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ error: 'bad_gateway', message: err.message }));
              } catch {}
            }
          });
        },
      },
      // 全局 AI 助手的前端动作通道：/ws/notifications 必须由 Vite 转发到后端。
      // 之前只代理了 /api，浏览器直连 5200/ws/notifications 握手失败，
      // 后端 proactive_system._connections 永远为空，所有 page_query/page_action 都报
      // “当前无活动前端客户端连接”。（2026-10-24 修复）
      '/ws': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
        xfwd: true,
        ws: true,
      },
      // dsh 插件注入页面后，widget 资源（/dsh-whale/image.png 等）按宿主 origin 解析；
      // 这里把插件资源前缀转发给 sidecar，否则注入脚本能跑但图片全 404。
      '/dsh-whale': {
        target: process.env.VITE_DSH_WIDGET_TARGET || 'http://127.0.0.1:18472',
        changeOrigin: true,
      },
      '/fanqie-api': {
        target: 'https://fanqienovel.com',
        changeOrigin: true,
        rewrite: (path) => path.replace('/fanqie-api', '/api'),
        secure: false,
      },
    },
  },
  optimizeDeps: {
    include: [
      'react',
      'react-dom',
      'react-router-dom',
      'zustand',
      'axios',
      'antd',
      '@ant-design/icons',
      '@ant-design/colors',
      '@tanstack/react-query',
      'react-activation',
      'clsx',
      'tailwind-merge',
      'class-variance-authority',
      // 重依赖预打包：编辑器页首次访问时这些若走按需编译，会一次性请求
      // 几百个模块（实测单页 4.6s）——预打包后 dev 模式首开与页面切换明显变快
      '@tiptap/react',
      '@tiptap/starter-kit',
      '@tiptap/extension-highlight',
      '@tiptap/extension-placeholder',
      '@tiptap/extension-text-align',
      'echarts',
      'recharts',
      'lucide-react',
      'react-markdown',
      'remark-gfm',
      'prism-react-renderer',
      'dayjs',
      'three',
    ],
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      /**
       * 两个入口：主应用（index.html）与 PDF 查看器（pdf-viewer.html）。
       * 分开是为了让 pdf.js 只住在查看器的那几个 chunk 里 —— 首屏 bundle 一个字节都不带。
       */
      input: {
        main: resolve(__dirname, 'index.html'),
        'pdf-viewer': resolve(__dirname, 'pdf-viewer.html'),
      },
      onwarn(warning, warn) {
        // 忽略 pipeline 组件中类型导入的警告（预存问题）
        if (warning.code === 'UNRESOLVED_IMPORT') return;
        warn(warning);
      },
      output: {
        manualChunks: {
          'vendor-react': ['react', 'react-dom', 'react-router-dom'],
          'vendor-antd': ['antd', '@ant-design/icons', '@ant-design/colors'],
          'vendor-tiptap': [
            '@tiptap/react', '@tiptap/starter-kit',
            '@tiptap/extension-highlight', '@tiptap/extension-text-align',
            '@tiptap/extension-placeholder',
          ],
          /* 冷启动分帧（2026-12-23）：echarts 只被设置页 TokenSavingsRadar 用，
             此前钉在 vendor-utils 里每页冷启动都解析 ~1MB。摘出后随设置页 chunk 按需加载。 */
          'vendor-utils': ['axios', 'zustand'],
        },
      },
    },
  },
})
