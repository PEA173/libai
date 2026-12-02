# -*- coding: utf-8 -*-
"""sqlite_story_db —— 梨最好食第一方 MCP stdio 服务端（只读）。

为什么存在：MCP_PRESET_CATALOG 里的 `sqlite_story_db` 一直指向
`app.core.mcp_sqlite_server`，而那个模块从未随仓库提供 —— 用户点「一键挂载」
只会起一个立刻报 `No module named ...` 的子进程。P1-2 的闭环判据要求
「对话里挂载预设 → 下一轮工具真实可调用」，所以这里补上真实服务端。

协议：MCP JSON-RPC 2.0 over stdio（纯标准库，不引入任何依赖）。
能力：tools（角色 / 伏笔因果链 / 章节记录）+ resources（作品总览）
     + resource templates（角色 / 伏笔 / 章节）。

安全：所有查询都以 SQLite 只读 URI 打开（``mode=ro``），并在 SQL 层限制
返回行数；本服务端不提供任何写工具，也不接受文件路径参数。
"""

import json
import os
import sqlite3
import sys
from pathlib import Path

SERVER_NAME = "sqlite_story_db"
SERVER_VERSION = "1.0.0"
DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def _db_path() -> Path:
    """数据根：LIZUI_DATA_DIR 优先，否则 backend/data（与 app.core.paths 同口径）。"""
    env = (os.environ.get("LIZUI_DATA_DIR") or "").strip()
    if env:
        return Path(env) / "app.db"
    return Path(__file__).resolve().parents[2] / "data" / "app.db"


def _connect() -> sqlite3.Connection:
    path = _db_path()
    if not path.is_file():
        raise FileNotFoundError(f"数据库不存在：{path}")
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def _clip(limit, default=DEFAULT_LIMIT) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, MAX_LIMIT))


TOOLS_SCHEMA = [
    {
        "name": "query_character_db",
        "description": "只读查询指定作品的角色档案（姓名/别名/简介/性格），支持关键词过滤",
        "inputSchema": {
            "type": "object",
            "properties": {
                "novel_id": {"type": "string", "description": "作品 ID"},
                "keyword": {"type": "string", "description": "可选，按姓名/别名/简介模糊匹配"},
                "limit": {"type": "integer", "description": f"返回条数（默认 {DEFAULT_LIMIT}）"},
            },
            "required": ["novel_id"],
        },
    },
    {
        "name": "query_causality_graph",
        "description": "只读查询指定作品的伏笔因果链（埋设/回收章节、状态、回收等级）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "novel_id": {"type": "string", "description": "作品 ID"},
                "status": {
                    "type": "string",
                    "description": "可选过滤：planted / resolved / abandoned",
                },
                "limit": {"type": "integer", "description": f"返回条数（默认 {DEFAULT_LIMIT}）"},
            },
            "required": ["novel_id"],
        },
    },
    {
        "name": "query_chapter_records",
        "description": "只读查询指定作品的章节清单（序号/标题/字数/状态），不返回章节正文",
        "inputSchema": {
            "type": "object",
            "properties": {
                "novel_id": {"type": "string", "description": "作品 ID"},
                "limit": {"type": "integer", "description": f"返回条数（默认 {DEFAULT_LIMIT}）"},
                "newest_first": {
                    "type": "boolean",
                    "description": "是否按章节号倒序（默认 false）",
                },
            },
            "required": ["novel_id"],
        },
    },
]


def _text_doc(text: str, *, error: bool = False) -> dict:
    result = {"content": [{"type": "text", "text": text}]}
    if error:
        result["isError"] = True
    return result


def _json_text(payload) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _handle_query_character_db(arguments: dict) -> dict:
    novel_id = str(arguments.get("novel_id") or "").strip()
    if not novel_id:
        return _text_doc("缺少 novel_id：需要指定要查询的作品 ID", error=True)
    keyword = str(arguments.get("keyword") or "").strip()
    limit = _clip(arguments.get("limit"))
    conn = _connect()
    try:
        sql = (
            "SELECT id, name, alias, description, personality FROM characters "
            "WHERE novel_id = ?"
        )
        params = [novel_id]
        if keyword:
            sql += " AND (name LIKE ? OR alias LIKE ? OR description LIKE ?)"
            like = f"%{keyword}%"
            params.extend([like, like, like])
        sql += " ORDER BY id LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        if not rows:
            return _text_doc(f"作品 {novel_id} 下没有匹配的角色记录")
        payload = [dict(row) for row in rows]
        return _text_doc(_json_text({"novel_id": novel_id, "count": len(payload), "characters": payload}))
    finally:
        conn.close()


def _handle_query_causality_graph(arguments: dict) -> dict:
    novel_id = str(arguments.get("novel_id") or "").strip()
    if not novel_id:
        return _text_doc("缺少 novel_id：需要指定要查询的作品 ID", error=True)
    status = str(arguments.get("status") or "").strip()
    limit = _clip(arguments.get("limit"))
    conn = _connect()
    try:
        columns = (
            "id, title, description, category, recovery_level, plant_chapter, "
            "resolve_chapter, status, priority"
        )
        sql = f"SELECT {columns} FROM foreshadowings WHERE novel_id = ?"
        params = [novel_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY priority DESC, id LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        if not rows:
            return _text_doc(f"作品 {novel_id} 下没有匹配的伏笔/因果链记录")
        payload = [dict(row) for row in rows]
        return _text_doc(_json_text({"novel_id": novel_id, "count": len(payload), "links": payload}))
    finally:
        conn.close()


def _handle_query_chapter_records(arguments: dict) -> dict:
    novel_id = str(arguments.get("novel_id") or "").strip()
    if not novel_id:
        return _text_doc("缺少 novel_id：需要指定要查询的作品 ID", error=True)
    limit = _clip(arguments.get("limit"))
    newest_first = bool(arguments.get("newest_first"))
    order = "DESC" if newest_first else "ASC"
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT chapter_number, title, word_count, status, updated_at "
            "FROM chapters WHERE novel_id = ? "
            f"ORDER BY chapter_number {order} LIMIT ?",
            [novel_id, limit],
        ).fetchall()
        if not rows:
            return _text_doc(f"作品 {novel_id} 下没有章节记录")
        payload = [dict(row) for row in rows]
        return _text_doc(_json_text({"novel_id": novel_id, "count": len(payload), "chapters": payload}))
    finally:
        conn.close()


TOOL_HANDLERS = {
    "query_character_db": _handle_query_character_db,
    "query_causality_graph": _handle_query_causality_graph,
    "query_chapter_records": _handle_query_chapter_records,
}


def _list_novels(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id, title, description, genre, status, word_count FROM novels "
        "ORDER BY updated_at DESC LIMIT ?",
        [MAX_LIMIT],
    ).fetchall()
    return [dict(row) for row in rows]


def _novel_markdown(conn: sqlite3.Connection, novel_id: str, kind: str) -> str:
    novel = conn.execute(
        "SELECT id, title, description, genre, status, word_count, author FROM novels WHERE id = ?",
        [novel_id],
    ).fetchone()
    title = f"《{novel['title']}》" if novel else f"作品 {novel_id}"
    if kind == "overview":
        if not novel:
            return f"# {title}\n\n未找到该作品的基本信息。"
        lines = [
            f"# {title} · 总览",
            "",
            f"- 作品 ID：{novel['id']}",
            f"- 类型：{novel['genre'] or '未标注'}",
            f"- 状态：{novel['status'] or '未知'}",
            f"- 字数：{novel['word_count'] or 0}",
            f"- 作者：{novel['author'] or '未标注'}",
            "",
            "## 简介",
            novel["description"] or "（无简介）",
        ]
        return "\n".join(lines)

    if kind == "characters":
        rows = conn.execute(
            "SELECT name, alias, description, personality FROM characters "
            "WHERE novel_id = ? ORDER BY id LIMIT ?",
            [novel_id, MAX_LIMIT],
        ).fetchall()
        lines = [f"# {title} · 角色档案", ""]
        if not rows:
            lines.append("（该作品还没有角色记录）")
        for row in rows:
            alias = f"（{row['alias']}）" if row["alias"] else ""
            lines.append(f"## {row['name']}{alias}")
            lines.append(row["description"] or "（无简介）")
            if row["personality"]:
                lines.append(f"\n性格：{row['personality']}")
            lines.append("")
        return "\n".join(lines)

    if kind == "foreshadowings":
        rows = conn.execute(
            "SELECT title, category, recovery_level, plant_chapter, resolve_chapter, status, description "
            "FROM foreshadowings WHERE novel_id = ? ORDER BY priority DESC, id LIMIT ?",
            [novel_id, MAX_LIMIT],
        ).fetchall()
        lines = [f"# {title} · 伏笔因果链", ""]
        if not rows:
            lines.append("（该作品还没有伏笔记录）")
        for row in rows:
            lines.append(f"## {row['title']} [{row['status']}]")
            lines.append(
                f"- 分类：{row['category']}；回收等级：{row['recovery_level']}"
                f"；埋设：{row['plant_chapter'] or '未指定'}；回收：{row['resolve_chapter'] or '未回收'}"
            )
            lines.append(row["description"] or "（无描述）")
            lines.append("")
        return "\n".join(lines)

    if kind == "chapters":
        rows = conn.execute(
            "SELECT chapter_number, title, word_count, status FROM chapters "
            "WHERE novel_id = ? ORDER BY chapter_number ASC LIMIT ?",
            [novel_id, MAX_LIMIT],
        ).fetchall()
        lines = [f"# {title} · 章节清单", ""]
        if not rows:
            lines.append("（该作品还没有章节记录）")
        for row in rows:
            lines.append(
                f"{row['chapter_number']}. {row['title']}（{row['word_count'] or 0} 字 / {row['status'] or 'draft'}）"
            )
        return "\n".join(lines)

    return f"# {title}\n\n未知资源类型：{kind}"


def _parse_story_uri(uri: str) -> tuple[str, str]:
    """story://novel/{novel_id}/{kind} → (novel_id, kind)；不合法抛 ValueError。"""
    prefix = "story://novel/"
    if not uri.startswith(prefix):
        raise ValueError(f"不支持的资源 URI：{uri}")
    parts = [p for p in uri[len(prefix):].split("/") if p]
    if len(parts) != 2:
        raise ValueError(f"资源 URI 结构不合法：{uri}")
    return parts[0], parts[1]


RESOURCE_TEMPLATES = [
    {
        "uriTemplate": "story://novel/{novel_id}/overview",
        "name": "作品总览",
        "description": "作品基本信息与简介（Markdown）",
        "mimeType": "text/markdown",
    },
    {
        "uriTemplate": "story://novel/{novel_id}/characters",
        "name": "角色档案",
        "description": "该作品的角色档案（Markdown）",
        "mimeType": "text/markdown",
    },
    {
        "uriTemplate": "story://novel/{novel_id}/foreshadowings",
        "name": "伏笔因果链",
        "description": "该作品的伏笔与回收信息（Markdown）",
        "mimeType": "text/markdown",
    },
    {
        "uriTemplate": "story://novel/{novel_id}/chapters",
        "name": "章节清单",
        "description": "该作品的章节序号与字数（Markdown）",
        "mimeType": "text/markdown",
    },
]


def _handle_list_resources() -> dict:
    conn = _connect()
    try:
        novels = _list_novels(conn)
    finally:
        conn.close()
    resources = [
        {
            "uri": f"story://novel/{item['id']}/overview",
            "name": f"{item['title']} · 总览",
            "description": item["description"] or f"{item['genre'] or '未标注类型'}",
            "mimeType": "text/markdown",
        }
        for item in novels
    ]
    return {"resources": resources}


def _handle_read_resource(uri: str) -> dict:
    novel_id, kind = _parse_story_uri(uri)
    conn = _connect()
    try:
        text = _novel_markdown(conn, novel_id, kind)
    finally:
        conn.close()
    return {
        "contents": [
            {"uri": uri, "mimeType": "text/markdown", "text": text}
        ]
    }


def _write(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _respond(req_id, result) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "result": result})


def _respond_error(req_id, message: str) -> None:
    _write({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": message}})


def main() -> None:
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        if not isinstance(req, dict):
            continue
        req_id = req.get("id")
        method = str(req.get("method") or "")
        params = req.get("params") if isinstance(req.get("params"), dict) else {}

        if method == "initialize":
            _respond(req_id, {
                "protocolVersion": str(params.get("protocolVersion") or "2024-11-05"),
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "capabilities": {
                    "tools": {},
                    "resources": {"listChanged": False},
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            _respond(req_id, {})
        elif method == "tools/list":
            _respond(req_id, {"tools": TOOLS_SCHEMA})
        elif method == "tools/call":
            name = str(params.get("name") or "")
            arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            handler = TOOL_HANDLERS.get(name)
            if handler is None:
                _respond_error(req_id, f"未知工具：{name}")
                continue
            try:
                _respond(req_id, handler(arguments))
            except Exception as exc:  # noqa: BLE001 - 必须把失败原因交回客户端，不许静默
                _respond(req_id, _text_doc(f"查询失败：{exc}", error=True))
        elif method == "resources/list":
            try:
                _respond(req_id, _handle_list_resources())
            except Exception as exc:  # noqa: BLE001
                _respond_error(req_id, f"读取资源列表失败：{exc}")
        elif method == "resources/templates/list":
            _respond(req_id, {"resourceTemplates": RESOURCE_TEMPLATES})
        elif method == "resources/read":
            uri = str(params.get("uri") or "")
            try:
                _respond(req_id, _handle_read_resource(uri))
            except Exception as exc:  # noqa: BLE001
                _respond_error(req_id, f"读取资源失败：{exc}")
        elif req_id is not None:
            _respond_error(req_id, f"不支持的方法：{method}")


if __name__ == "__main__":
    main()
