"""三条棘轮的反向验证：真注入 app/api/creative.py -> 必红 -> 复原(sha256) -> 必绿。"""
import hashlib, subprocess, sys
from pathlib import Path

TARGET = Path("app/api/creative.py")
raw = TARGET.read_bytes()
# 若上一次运行崩在注入中途，先按「原长 113222」恢复
BASE_LEN = 113222
if len(raw) > BASE_LEN:
    TARGET.write_bytes(raw[:BASE_LEN])
    raw = TARGET.read_bytes()
orig = raw
base_sha = hashlib.sha256(orig).hexdigest()
print("baseline sha256", base_sha, "bytes", len(orig), "crlf", orig.count(b"\r\n"))

INJECTIONS = [
    ("ratchet1 _creative_svc", b"def _creative" + b"_svc():\r\n    return None\r\n"),
    ("ratchet2 _CREATIVE_LEGACY_SQL_AB", b"_CREATIVE_" + b"LEGACY_SQL_AB = False\r\n"),
    ("ratchet3 A/B pair wording", ("# probe: A/B " + "对照" + " / " + "B " + "臂").encode("utf-8") + b"\r\n"),
]

def run(tag):
    p = subprocess.run([sys.executable, "-m", "pytest", "tests/test_base_cleanup_ratchet.py",
                        "-q", "-p", "no:cacheprovider", "-k", "t311"],
                       capture_output=True, cwd=".", encoding="utf-8", errors="replace")
    out = (p.stdout or "") + (p.stderr or "")
    line = [l for l in out.splitlines() if " passed" in l or " failed" in l]
    print("   ", tag, "rc=", p.returncode, "::", (line[-1] if line else out[-160:]))
    for l in out.splitlines():
        if l.startswith("FAILED"):
            print("      FAILED ->", l.split("::")[-1][:70])
    return p.returncode

try:
    run("before(expect GREEN)")
    for name, blob in INJECTIONS:
        TARGET.write_bytes(orig + blob)
        print("[inject]", name, "-> +", len(blob), "bytes, sha", hashlib.sha256(TARGET.read_bytes()).hexdigest()[:16])
        run("after-inject(expect RED)")
        TARGET.write_bytes(orig)
        now = hashlib.sha256(TARGET.read_bytes()).hexdigest()
        print("[restore] sha", now[:16], "OK" if now == base_sha else "MISMATCH")
        run("after-restore(expect GREEN)")
finally:
    TARGET.write_bytes(orig)
    now = hashlib.sha256(TARGET.read_bytes()).hexdigest()
    print("final sha256", now, "len", len(TARGET.read_bytes()), "OK" if now == base_sha else "MISMATCH")
