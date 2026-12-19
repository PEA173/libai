import { defineConfig, type Connect, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { resolve } from 'path'
import fs from 'node:fs'
import zlib from 'node:zlib'
import { spawn } from 'node:child_process'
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
 * 开发版「重试连接」真重连：后端进程死了时，纯探测永远探不活（正式版有
 * desktop 看门狗静默重启，开发版此前没有等价物，点重试只是反复发心跳）。
 * 这里给 dev server 加一个仅开发、仅回环的拉起端点：
 * POST /__dev/backend/reconnect —— 先探 health，已活直接返回；
 * 没活就用固定程序/参数（backend venv 的 uvicorn app.main:app）拉起，
 * 等 health 就绪再返回。单飞：并发点击只拉起一次。
 * 安全边界：只接受回环来源且无转发头（隧道/局域网访问一律拒绝），
 * 目标地址只认 VITE_API_TARGET 且必须是回环，不接受请求传入任何参数。
 */
function devBackendReconnect(): Plugin {
  let inflight: Promise<{ ok: boolean; pid?: number; error?: string }> | null = null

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

  const startBackend = async (): Promise<{ ok: boolean; pid?: number; error?: string }> => {
    const base = target()
    if (!isLoopback(base.hostname)) {
      return { ok: false, error: '后端目标不是本机地址，开发版重连只拉起本机后端' }
    }
    if (await probeHealth(base)) return { ok: true }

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

  return {
    name: 'dev-backend-reconnect',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use('/__dev/backend/reconnect', (req, res) => {
        const send = (code: number, body: unknown) => {
          res.writeHead(code, { 'Content-Type': 'application/json' })
          res.end(JSON.stringify(body))
        }
        if (req.method !== 'POST') return send(405, { ok: false, error: 'method not allowed' })
        const remote = req.socket.remoteAddress || ''
        if (!isLoopback(remote) || req.headers['x-forwarded-for']) {
          return send(403, { ok: false, error: '仅限本机开发环境调用' })
        }
        if (!inflight) {
          inflight = startBackend().finally(() => { inflight = null })
        }
        inflight.then(
          (r) => send(r.ok ? 200 : 502, r),
          (e) => send(500, { ok: false, error: String(e) }),
        )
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
          'vendor-utils': ['axios', 'zustand', 'echarts'],
        },
      },
    },
  },
})
