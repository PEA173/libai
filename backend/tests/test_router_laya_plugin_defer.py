"""T-235 / 测试 d：用户手动选了固定思考强度 ⇒ 插件不干预（也不去调判定服务）。

这一条跑的是插件**真实代码**：node 里加载 dsh-router-laya/index.js，注册它自己的
agent/request 监听，然后把一份"已经写明 reasoningEffort"的请求交给它，看它动不动手。
反向验证也在这里：把行配置的 mode 从 manual 改成 auto，同一个脚本必须真的去 POST /judge
（证明这条断言不是空过）。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path.home() / ".dsh" / "profiles" / "desktop" / "node_modules" / "dsh-router-laya" / "index.js"
NODE = shutil.which("node") or shutil.which("node.exe")

HARNESS = r"""
const here = process.argv[1];
const mode = process.argv[2];
const judgeCalls = [];
let judging = 0;
globalThis.fetch = async (url, init) => {
  const text = String(url);
  if (text.includes('/judge')) { judging += 1; judgeCalls.push(text); }
  if (text.includes('/health')) { throw new Error('down'); }
  return { ok: false, json: async () => ({}) };
};
const mod = await import('file:///' + here.replace(/\\/g, '/'));
const listeners = {};
const ctx = {
  on: (name, fn) => { listeners[name] = fn; },
  get: () => undefined,
  inject: () => {},   // webServer 没注册：这里只测 agent/request 这一条路
  effect: () => {},
  loader: { entries: () => [] },
};
mod.apply(ctx, { auto: true, mode, global: false });
// 用户这一轮说的话：插件靠 agent/inbox/claimed 拿任务文本，没有它就不会去判定
if (listeners['agent/inbox/claimed']) {
  listeners['agent/inbox/claimed']({
    agent: { session: { id: 's1' } },
    message: { content: [{ type: 'text', text: '帮我重新梳理这部长篇的因果链和伏笔' }] },
  });
}
const cfg = { reasoningEffort: 'high', model: 'fixed-model' };
const out = await listeners['agent/request'](
  { agent: { session: { id: 's1' } }, turn: 1 },
  async () => cfg,
);
await new Promise((r) => setTimeout(r, 400));
console.log(JSON.stringify({
  mount_mode: mod.mountMode({ mode }, 'auto'),
  carries_explicit: mod.carriesExplicitRoute(cfg),
  same_object: out === cfg,
  effort_after: out && out.reasoningEffort,
  judge_calls: judging,
}));
"""


def _run(mode: str) -> dict:
    proc = subprocess.run(
        [NODE, "--input-type=module", "-e", HARNESS, str(PLUGIN), mode],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        cwd=str(PLUGIN.parent),
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(NODE is None, reason="这台机器没有 node")
@pytest.mark.skipif(not PLUGIN.is_file(), reason="插件没装在 desktop profile 里")
def test_d_手动选了固定强度时插件不干预也不调判定():
    result = _run("manual")
    assert result["mount_mode"] == "manual"
    assert result["carries_explicit"] is True
    assert result["same_object"] is True, "请求对象被改写了：手动选择必须原样发出"
    assert result["effort_after"] == "high"
    assert result["judge_calls"] == 0, "手动选固定强度时不许去问判定服务"


@pytest.mark.skipif(NODE is None, reason="这台机器没有 node")
@pytest.mark.skipif(not PLUGIN.is_file(), reason="插件没装在 desktop profile 里")
def test_d_反向验证_改成auto就必须真的去判定():
    result = _run("auto")
    assert result["mount_mode"] == "auto"
    assert result["judge_calls"] >= 1, "auto 档下没有调判定 —— 上一条断言就成了空过"
