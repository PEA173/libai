"""T-309 S7：逐处 AST / 缩进 / 结构断言（另含 difflib 去缩进无关的删除行数）。"""
import ast
import difflib

PATH = "backend/app/api/creative.py"
BAK = "docs/t309_canon/creative_pre_s7.py.bak"

new_src = open(PATH, encoding="utf-8", newline="").read()
old_src = open(BAK, encoding="utf-8", newline="").read()

FUNCS = ["adapt_revision_findings", "plan_revision", "execute_revision", "full_revision_run",
         "get_chapter_review_report", "get_all_anomalies", "apply_preview_slot"]


def func(tree, name):
    for node in tree.body:
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name:
            return node
    raise AssertionError("找不到函数 " + name)


def any_if(node):
    return [n for n in ast.walk(node) if isinstance(n, ast.If)]


tree = ast.parse(new_src)
print("== 逐处结构 ==")
for name in FUNCS:
    node = func(tree, name)
    body = ast.get_source_segment(new_src, node)
    ifs = any_if(node)
    sw = [n for n in ifs if "_CREATIVE_LEGACY_SQL_AB" in (ast.get_source_segment(new_src, n.test) or "")]
    assert not sw, name + " 仍有 B 臂开关节点"
    assert "_CREATIVE_LEGACY_SQL_AB" not in body, name + " 函数体仍有开关串"
    assert "CREATIVE." in body, name + " 没直连 CREATIVE"
    assert body.startswith("async def "), name + " 函数体异常"
    # 每条语句必须缩进恰好 4（函数体直接层），证明 A 臂已归位、没跑到模块级
    direct = [n for n in node.body]
    for stmt in direct:
        assert stmt.col_offset == 4, name + " 直接层语句缩进异常 col=" + str(stmt.col_offset)
    print("  %-27s def=L%-5d end=L%-5d stmts=%d ifs=%d orelse_total=%d" % (
        name, node.lineno, node.end_lineno, len(direct), len(ifs),
        sum(1 for n in ifs if n.orelse)))

# --- else 形态专项 ---
exec_node = func(tree, "execute_revision")
assert not any(n.orelse for n in any_if(exec_node)), "execute_revision 仍有 else 分支"
exec_src = ast.get_source_segment(new_src, exec_node)
assert "record_revision_snapshot" in exec_src, "else 之后的共用语句（版本快照）没了"
assert exec_src.count("return {") == 1, "execute_revision 返回点数量异常"

ano_node = func(tree, "get_all_anomalies")
assert not any(n.orelse for n in any_if(ano_node)), "get_all_anomalies 仍有 else 分支"
tries = [n for n in ast.walk(ano_node) if isinstance(n, ast.Try)]
assert len(tries) == 1, "get_all_anomalies 的 try 结构丢了"
assert len(tries[0].handlers) == 1 and tries[0].finalbody == [], "异常兜底/结构变了"
ano_src = ast.get_source_segment(new_src, ano_node)
assert "except Exception" in ano_src and "异常聚合失败" in ano_src, "兜底分支内容变了"
assert any(isinstance(n, ast.Try) for n in ano_node.body), "函数第一层语句里没有 try"

# --- 全库守卫 ---
async_funcs = [n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)]
with_switch = []
for node in async_funcs:
    if "_CREATIVE_LEGACY_SQL_AB" in (ast.get_source_segment(new_src, node) or ""):
        with_switch.append(node.name)
assert with_switch == [], "仍有函数带开关: " + repr(with_switch)
print("  函数体带开关的端点: 0 / 全部", len(async_funcs))

# --- difflib（两侧 strip，去缩进无关）---
old_lines = [l.strip() for l in old_src.splitlines()]
new_lines = [l.strip() for l in new_src.splitlines()]
sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
deleted = inserted = replaced_old = replaced_new = 0
for tag, i1, i2, j1, j2 in sm.get_opcodes():
    if tag == "delete":
        deleted += i2 - i1
    elif tag == "insert":
        inserted += j2 - j1
    elif tag == "replace":
        replaced_old += i2 - i1
        replaced_new += j2 - j1
print("== difflib（strip 后）==")
print("  delete=%d  replace: old=%d new=%d  insert=%d" % (deleted, replaced_old, replaced_new, inserted))
print("  删除行合计（delete+replace.old）=%d  新增/保留改写=%d" % (deleted + replaced_old, replaced_new))
print("  行数 %d -> %d（净 %+d）" % (len(old_src.splitlines()), len(new_src.splitlines()),
                                     len(new_src.splitlines()) - len(old_src.splitlines())))
