/**
 * P1-7：作者规则段的可执行探针 —— 在**真插件**上验证「LZH_AUTHOR_RULES 进了 system 段」。
 *
 * 为什么不用源码正则：这条能力的全部价值在"每轮现读"——挂载时读一次会把第一本书的约定
 * 冻在常驻内核上。这里用一个最小 ctx 桩：`inject(names, cb)` 立刻回调，`systemPrompt.section`
 * 把注册下来的段原样捕获，然后**改 env 再取一次 text()**，两次结果不同才算通过。
 *
 * 用法：node dsh/lzh-plugin/tests/author-rules-harness.mjs
 * 输出（stdout 单行 JSON）：{ ok, registered, first, second, empty }
 */
import { pathToFileURL } from 'node:url'

const pluginPath = process.cwd().replace(/\\/g, '/') + '/dsh/lzh-plugin/lib/index.js'

const captured = []
const stubPrompt = {
  section(spec) {
    captured.push(spec)
    return () => {}
  },
}

const ctx = {
  inject(names, cb) {
    // 与真内核一致的语义：服务到位才回调
    if (!names.includes('systemPrompt')) return
    cb({ reflect: { get: (name) => (name === 'systemPrompt' ? stubPrompt : null) } })
  },
}

process.env.LZH_AUTHOR_RULES = '【本书】第一本\n题材=玄幻'
const mod = await import(pathToFileURL(pluginPath).href)
mod.apply(ctx)

const spec = captured.find((s) => s && s.name === 'lzh-author-rules')
const first = spec && typeof spec.text === 'function' ? spec.text() : null

// 常驻内核切作品：只改 env，不重新 apply —— 段内容必须跟着变
process.env.LZH_AUTHOR_RULES = '【本书】第二本\n题材=言情'
const second = spec && typeof spec.text === 'function' ? spec.text() : null

// 关掉开关：env 清空 ⇒ 段为空（assembly 侧不贡献内容）
delete process.env.LZH_AUTHOR_RULES
const empty = spec && typeof spec.text === 'function' ? spec.text() : 'MISSING'

const result = {
  ok: Boolean(spec) && first === '【本书】第一本\n题材=玄幻' && second === '【本书】第二本\n题材=言情' && empty === '',
  registered: captured.map((s) => s && s.name),
  first,
  second,
  empty,
  interpolate: spec ? spec.interpolate : null,
  order: spec ? spec.order : null,
}
process.stdout.write(JSON.stringify(result) + '\n')
