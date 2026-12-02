"""比对 T-309 canon pre/post（逐例全等；时间戳归一为 <TS>，其余一律不动）。"""
import json
import re
from pathlib import Path

TS = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(\.\d+)?$")


def norm(obj):
    if isinstance(obj, dict):
        return {k: norm(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [norm(v) for v in obj]
    if isinstance(obj, str) and TS.match(obj):
        return "<TS>"
    return obj


d = Path("docs/t309_canon")
pre = json.loads((d / "canon_pre.json").read_text(encoding="utf-8"))
post = json.loads((d / "canon_post.json").read_text(encoding="utf-8"))
assert len(pre) == len(post) == 18, (len(pre), len(post))
bad = []
for a, b in zip(pre, post):
    assert a["case"] == b["case"], (a["case"], b["case"])
    na, nb = norm(a), norm(b)
    if json.dumps(na, sort_keys=True, ensure_ascii=False) != json.dumps(nb, sort_keys=True, ensure_ascii=False):
        bad.append(a["case"])
        print("DIFF", a["case"])
        for key in ("status", "body", "db"):
            if na[key] != nb[key]:
                print("   ", key, "pre=", json.dumps(na[key], ensure_ascii=False, sort_keys=True)[:600])
                print("   ", key, "post=", json.dumps(nb[key], ensure_ascii=False, sort_keys=True)[:600])
    else:
        print("SAME %-34s status=%s db_rows=%s"
              % (a["case"], a["status"], {k: len(v) for k, v in a["db"].items()}))
print("TOTAL", len(pre), "DIFF", len(bad), bad)
raise SystemExit(1 if bad else 0)
