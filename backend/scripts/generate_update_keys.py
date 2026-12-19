"""生成 .lzhupd 热更新 Ed25519 密钥对（一次性 provisioning）。

用法（在打包机上跑，不要在用户机器上跑）：
    python backend/scripts/generate_update_keys.py --private-out D:\\keys\\lzh_update_signing_key.txt

- 公钥写到 backend/config/update_public_key.txt（随安装包分发，可进仓库）；
- 私钥只写到 --private-out 指定路径，拒绝写进仓库目录内；
  打包时把私钥文件内容设为环境变量 LZH_UPDATE_SIGNING_KEY 再跑打包，
  私钥绝不进仓库、安装包或日志。丢私钥 = 以后无法再签热更新包，
  须发完整安装包换公钥，请离线备份。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import stat
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PUBLIC_OUT = REPO_ROOT / "backend" / "config" / "update_public_key.txt"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--private-out", required=True, help="私钥输出路径（必须在仓库目录外）")
    ap.add_argument("--public-out", default=str(DEFAULT_PUBLIC_OUT), help="公钥输出路径")
    ap.add_argument("--force", action="store_true", help="覆盖已有密钥文件（换钥匙，旧包将无法验签）")
    args = ap.parse_args()

    private_out = Path(args.private_out).resolve()
    public_out = Path(args.public_out).resolve()
    if REPO_ROOT in private_out.parents or private_out == REPO_ROOT:
        print("拒绝：私钥不能写进仓库目录内，请选仓库外路径（如离线备份目录）", file=sys.stderr)
        return 2
    for p in (private_out, public_out):
        if p.exists() and not args.force:
            print(f"拒绝：{p} 已存在，换钥匙请加 --force（旧热更新包将无法验签）", file=sys.stderr)
            return 2

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    priv = Ed25519PrivateKey.generate()
    seed = priv.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    pub = priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )

    private_out.parent.mkdir(parents=True, exist_ok=True)
    private_out.write_text(base64.b64encode(seed).decode("ascii") + "\n", encoding="utf-8")
    try:
        os.chmod(private_out, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    public_out.parent.mkdir(parents=True, exist_ok=True)
    public_out.write_text(base64.b64encode(pub).decode("ascii") + "\n", encoding="utf-8")

    print(f"公钥已写: {public_out}（随安装包分发，可进仓库）")
    print(f"私钥已写: {private_out}（离线备份，打包时设 LZH_UPDATE_SIGNING_KEY，绝不进仓库）")
    print(f"公钥指纹 sha256: {hashlib.sha256(pub).hexdigest()[:16]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
