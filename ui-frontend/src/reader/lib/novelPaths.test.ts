import { describe, it, expect } from "vitest"
import { novelPath } from "./novelPaths"

describe("novelPath (创作软件融合模式)", () => {
  it("生成全屏工作台路径", () => {
    expect(novelPath("abc", "graph")).toBe("/chapters/abc/tools/graph")
    expect(novelPath("abc", "map")).toBe("/chapters/abc/tools/map")
    expect(novelPath("abc", "timeline")).toBe("/chapters/abc/tools/timeline")
    expect(novelPath("abc", "chat", "q=1")).toBe("/chapters/abc/tools/chat?q=1")
  })

  it("encyclopedia 归一为 bible", () => {
    expect(novelPath("abc", "encyclopedia")).toBe("/chapters/abc/tools/bible")
  })

  it("read 进入全屏工作台阅读页（bridge- 前缀由 ToolsLayout 解包）", () => {
    expect(novelPath("bridge-42", "read")).toBe("/chapters/bridge-42/tools/read")
    expect(novelPath("bridge-42", "read", "chapter=5")).toBe("/chapters/bridge-42/tools/read?chapter=5")
    expect(novelPath("abc", "read", "chapter=3")).toBe("/chapters/abc/tools/read?chapter=3")
  })
})