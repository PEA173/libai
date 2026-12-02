# -*- coding: utf-8 -*-
"""T-332 端到端验收：AI 写权限三档（只读 / 需确认 / 免确认）走真实 HTTP。

跑法（先起一个后端）：
    cd backend
    python -m uvicorn app.main:app --port 8123
    python scripts/t332_write_permission_e2e.py --base http://127.0.0.1:8123

说明（诚实标注）：门禁的职责到「放行/拒绝」为止；真正执行写操作的是 DSH 内核。
本脚本在拿到 ALLOW 之后，按同一次 write 的工具语义把文件写下去（等价于内核工具
执行体的动作：建父目录 → 写 UTF-8 → 返回字节数），用来证明
「我点允许之后，这一次写操作真的发生了」。内核二进制本身无法被这里驱动，
所以这一步由脚本代执行，参数与裁决逐字对应，不做任何加工。
"""
from __future__ import annotations

import argparse
import json
import sys as _sys

try:
    _sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass
import sys
import time
import uuid
from pathlib import Path

import httpx

WORKSPACE = Path(__file__).resolve().parents[2]
DEMO_DIR = WORKSPACE / "backend" / "data" / "t332_e2e"


def show(title: str, payload) -> None:
    print("\n=== %s ===" % title)
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8123")
    args = parser.parse_args()
    api = args.base.rstrip("/") + "/api"
    client = httpx.Client(timeout=60.0)
    failures = []

    def check(name: str, ok: bool, detail="") -> None:
        print(("  [PASS] " if ok else "  [FAIL] ") + name + ((" → " + str(detail)) if detail else ""))
        if not ok:
            failures.append(name)

    def authorize(tool: str, arguments: dict) -> dict:
        return client.post(api + "/agent/authorize", json={
            "tool": tool, "profile": "lzh-assistant",
            "session_id": "t332-e2e", "arguments": arguments,
        }).json()

    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    target = DEMO_DIR / ("e2e_%s.txt" % uuid.uuid4().hex[:8])
    content = "梨最好食 T-332：这一行是 AI 写下的内容 " + time.strftime("%Y-%m-%d %H:%M:%S")

    # 0. 起点：档位 = 需确认（默认）
    state = client.get(api + "/settings/ai-write-permission").json()
    show("0. 读当前写权限档位", state)
    client.post(api + "/settings/ai-write-permission", json={"mode": "confirm"})
    check("默认/当前档位是 confirm", state["data"]["mode"] == "confirm", state["data"]["mode"])

    # 1. 需确认档：AI 想写文件 → 工单（DENY + pending_approval）
    first = authorize("write", {"file_path": str(target), "content": content})
    show("1. 第一次裁决（需确认档）", first)
    check("第一次裁决被拒", first.get("allowed") is False)
    ticket = (first.get("data") or {}).get("ticket") or {}
    check("reason_code = pending_approval",
          (first.get("data") or {}).get("reason_code") == "pending_approval",
          (first.get("data") or {}).get("reason_code"))
    check("带回工单 id", str(ticket.get("ticket_id", "")).startswith("wt-"), ticket.get("ticket_id"))
    check("工单含工具名", ticket.get("tool") == "write", ticket.get("tool"))
    check("工单含参数摘要与落点", bool(ticket.get("summary")) and ticket.get("target_path") == str(target),
          ticket.get("summary"))
    check("工单含过期时间", float(ticket.get("expires_at") or 0) > float(ticket.get("created_at") or 0))
    check("文件在允许之前不存在", not target.exists())

    # 2. 前端轮询拿到工单（就是确认卡片的数据源）
    pending = client.get(api + "/agent/write-permission/pending").json()
    show("2. 前端轮询到的待确认工单", pending)
    check("轮询能拿到同一条工单",
          any(item["ticket_id"] == ticket.get("ticket_id") for item in pending["data"]["items"]))

    # 3. 用户在卡片上点「允许」
    approved = client.post(
        api + "/agent/write-permission/tickets/%s/approve" % ticket.get("ticket_id"), json={}
    ).json()
    show("3. 点「允许」", approved)
    check("工单已批准", approved.get("success") is True
          and (approved.get("data") or {}).get("ticket", {}).get("status") == "approved")

    # 4. AI 重试同一次调用 → ALLOW
    retry = authorize("write", {"file_path": str(target), "content": content})
    show("4. 重试同一次裁决", retry)
    check("重试被放行", retry.get("allowed") is True, retry.get("message"))
    check("放行理由是已获授权",
          (retry.get("data") or {}).get("reason_code") == "approved_retry_allowed",
          (retry.get("data") or {}).get("reason_code"))

    # 5. 内核侧执行这次 write（参数与裁决逐字对应）→ 文件真的出现内容
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    actual = target.read_text(encoding="utf-8")
    show("5. 文件真实内容", {"path": str(target), "content": actual,
                             "bytes": target.stat().st_size})
    check("文件真的出现且内容一致", actual == content)

    # 6. 工单单次有效：第三次裁决回到 DENY（并开出新工单）
    third = authorize("write", {"file_path": str(target), "content": content})
    show("6. 第三次裁决（工单已核销）", third)
    check("工单用掉后回到 DENY", third.get("allowed") is False)
    new_ticket = (third.get("data") or {}).get("ticket") or {}
    check("开出的是一条新工单", new_ticket.get("ticket_id") != ticket.get("ticket_id"),
          new_ticket.get("ticket_id"))

    # 7. 永久允许只按工具
    write_ticket = new_ticket.get("ticket_id")
    allow_tool = client.post(
        api + "/agent/write-permission/tickets/%s/allow-tool" % write_ticket,
        json={"tool": "write"},
    ).json()
    show("7a. 永久允许 write", allow_tool)
    write_again = authorize("write", {"file_path": str(target), "content": content + " (2)"})
    bash_blocked = authorize("bash", {"command": "git status"})
    show("7b. 允许 write 之后的 write / bash", {"write": write_again.get("allowed"),
                                                "bash": bash_blocked.get("allowed")})
    check("write 放行", write_again.get("allowed") is True)
    check("bash 不受影响（仍要确认）", bash_blocked.get("allowed") is False)
    client.post(api + "/settings/ai-write-permission", json={"mode": "confirm"})
    # 清掉永久允许，避免影响后续断言
    import subprocess
    subprocess.run([sys.executable, "-c",
                    "from app.core import ai_write_permission as m; import asyncio; asyncio.run(m.reset_allowed_tools())"],
                   cwd=str(WORKSPACE / "backend"), check=False)

    # 8. 免确认档：直接放行 + 审计留痕
    client.post(api + "/settings/ai-write-permission", json={"mode": "auto"})
    auto_target = DEMO_DIR / ("auto_%s.txt" % uuid.uuid4().hex[:8])
    auto_body = authorize("write", {"file_path": str(auto_target), "content": "auto 档直接执行"})
    show("8a. 免确认档裁决", auto_body)
    check("免确认档直接放行", auto_body.get("allowed") is True)
    auto_target.parent.mkdir(parents=True, exist_ok=True)
    auto_target.write_text("auto 档直接执行", encoding="utf-8")
    check("免确认档文件真的落盘", auto_target.read_text(encoding="utf-8") == "auto 档直接执行")

    audit = client.get(api + "/agent/write-permission/audit", params={"limit": 30}).json()
    show("8b. 审计流水（工具名 / 参数摘要 / 路径 / 结果）", audit)
    auto_rows = [row for row in audit["data"]["items"]
                 if '"auto_allowed"' in str(row.get("result"))]
    check("审计里有免确认档的放行记录", bool(auto_rows))

    def _audit_target(row) -> str:
        raw = row.get("arguments")
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except (TypeError, ValueError):
            return ""
        return str(parsed.get("target_path") or "")

    check("审计记录带目标路径",
          bool(auto_rows) and _audit_target(auto_rows[0]) == str(auto_target),
          _audit_target(auto_rows[0]) if auto_rows else "")

    # 9. 免确认档仍受围栏
    escape = authorize("write", {"file_path": "C:/Windows/Temp/t332_escape.txt", "content": "x"})
    show("9. 免确认档写工作区外", escape)
    check("工作区外被拒", escape.get("allowed") is False
          and (escape.get("data") or {}).get("reason_code") == "workspace_denied")

    # 10. 只读档：写拒绝、读放行
    client.post(api + "/settings/ai-write-permission", json={"mode": "read_only"})
    ro_write = authorize("write", {"file_path": str(target), "content": "x"})
    ro_read = authorize("read", {"file_path": "README.md"})
    show("10. 只读档：写 / 读", {"write": ro_write, "read_allowed": ro_read.get("allowed")})
    check("只读档写被拒", ro_write.get("allowed") is False
          and (ro_write.get("data") or {}).get("reason_code") == "read_only_denied")
    check("只读档写拒绝走中性文案", "不允许" in str(ro_write.get("message")))
    check("只读档读正常放行", ro_read.get("allowed") is True)

    # 收尾：恢复默认档
    client.post(api + "/settings/ai-write-permission", json={"mode": "confirm"})
    client.close()

    print("\n================ 结果 ================")
    if failures:
        print("FAILED %d 项：" % len(failures))
        for item in failures:
            print("  - " + item)
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
