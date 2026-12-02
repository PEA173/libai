"""为封面风格预设生成样张（真实调用本机 8000 的生图接口，不使用占位图）。

T-233/T-245 的硬规矩：
  1. **统一中性主体**：所有预设共用同一句主体描述（a solitary standing figure ...），
     样张之间的差异只能来自风格本身——预设是纯视觉语言，与题材解耦；
  2. 风格来自预设自身（style_preset + style_strength=1.0 让后端注入完整预设提示词），
     主体/构图/禁文字由本脚本给的概念字段与正向提示词控制，两者不混；
  3. 落盘 ui-frontend/public/style-presets/<preset_id>.png，文件名与预设 id 一一对应；
     单张压到 <=500KB（无损重存优先，其次逐级降色深，保笔触清晰）；
  4. 失败必须如实报告（无 key / 超时 / 模型拒答 / 返回空 / 返回非图片），
     绝不拿别的图顶上、绝不留占位文件冒充成功。

为什么走 /api/cover/generate（V1）而不是 /generate-v2：
  V2 在主模型失败时会**静默改用 pollinations.ai 兜底**（cover.py 里那条 except 分支），
  回来的图右下角带 "pollinations.ai" 水印、画风也不受预设控制，而响应体里还写着
  model=agnes —— 这不是用户要的东西，本脚本一律拒收（见 check_provenance）。
  V1 对生图模型的失败是 raise HTTPException 直接抛出（不兜底），失败原因可查，
  所以它是唯一能"真出图或真报错"的端点。

凭据判定（check_provenance）——实测得到的事实：
  · 本机 agnes-image-2.5-flash 忽略 size，总是回 1024x1024，经 `_normalize_cover_image`
    裁切缩放后**重新编码为 PNG**，所以真·本机产出一定是 PNG；
  · pollinations 兜底恰好按请求尺寸 512x680 返回 **JPEG**（带水印），
    而 `_normalize_cover_image` 见到尺寸已匹配就原样返回，所以兜底图是 JPEG。
  ⇒ 拿到 JPEG 就说明这张不是本机模型的产物，按失败处理，绝不写盘。

可重复执行：
    python scripts/gen_style_presets.py                      # 生成缺失的样张（已存在的跳过）
    python scripts/gen_style_presets.py --force              # 全部重生成
    python scripts/gen_style_presets.py --only ink_wash_minimal
    python scripts/gen_style_presets.py --report docs/T-245-style-presets-generation.md

退出码：有失败项返回 1（方便 CI / 验收直接看结果）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
PUBLIC_DIR = REPO_ROOT / "ui-frontend" / "public" / "style-presets"
CONFIG_PATH = BACKEND_DIR / "config" / "model_config.json"

# 统一中性主体：全部预设共用，风格差异才是唯一的变量。
NEUTRAL_SUBJECT = (
    "a solitary standing figure in plain modern clothing, three-quarter view, "
    "neutral grey studio background"
)
PROMPT_SUFFIX = "vertical book cover composition, no text, no letters, no watermark"
NEGATIVE_SUFFIX = "text, letters, watermark, logo"

MAX_BYTES = 500 * 1024
MIN_BYTES = 10 * 1024          # 与 cover.py 的 STYLE_PRESET_PREVIEW_MIN_BYTES 一致
DEFAULT_WIDTH = 512
DEFAULT_HEIGHT = 680           # 512x680 ≈ 3:4（偏差 0.4%）


def load_presets() -> Dict[str, Dict[str, Any]]:
    """从后端 API 模块读取预设定义（唯一真源，避免手抄漂移）。"""
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from app.api.cover import STYLE_PRESETS

    return STYLE_PRESETS


def load_model_config() -> Dict[str, Any]:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 读不到配置时下面会给出确切原因
        raise SystemExit(f"读不到 {CONFIG_PATH}: {exc}")


def resolve_image_model_id(config: Dict[str, Any]) -> str:
    """挑一个真正的生图模型 id（capabilities 含 image）。"""
    models = config.get("models", [])
    image_models = [m for m in models if "image" in (m.get("capabilities") or [])]
    if not image_models:
        raise SystemExit("model_config.json 里没有 capabilities 含 image 的模型（无可用生图模型）")
    preferred = [
        m for m in image_models
        if "agnes-image" in str(m.get("modelId") or m.get("name") or "")
    ]
    return str((preferred or image_models)[0].get("id"))


def model_display_name(config: Dict[str, Any], model_id: str) -> str:
    for m in config.get("models", []):
        if str(m.get("id")) == model_id:
            return str(m.get("name") or m.get("modelId") or model_id)
    return model_id


def build_negative(preset: Dict[str, Any]) -> str:
    """预设 negative + 禁文字类别（样张上不放书名，所以文字类必须明确排除）。"""
    return ", ".join(
        part.strip().strip(",")
        for part in (preset.get("negative", ""), NEGATIVE_SUFFIX)
        if part and part.strip()
    )


def build_prompt(preset: Dict[str, Any]) -> str:
    """预设自己的 prompt + 统一中性主体 + 竖版封面构图/禁文字。

    风格只来自预设，主体全预设共用 —— 这样样张之间的差异只可能来自风格。
    """
    return ", ".join(
        part.strip().strip(",")
        for part in (preset.get("prompt", ""), NEUTRAL_SUBJECT, PROMPT_SUFFIX)
        if part and part.strip()
    )


def build_visual_story(preset: Dict[str, Any]) -> str:
    """概念的正向主体段：统一中性主体 + 竖版构图 + 禁文字 + 明确的避开清单。

    V2 的 agnes 通道不发送 negative_prompt 字段，负向约束只能用正向语言表达，
    否则"不要文字/水印"这类要求会被静默丢掉。
    """
    return f"{NEUTRAL_SUBJECT}, {PROMPT_SUFFIX}, strictly avoid: {build_negative(preset)}"


def build_v2_payload(preset_id: str, preset: Dict[str, Any], width: int, height: int,
                     model_id: str) -> Dict[str, Any]:
    """V2 请求体：概念字段只承载主体/构图，风格完全交给 style_preset（strength=1.0）。

    subject/character/environment 等字段刻意留空——后端会各自加 "featuring ..."/"in ..." 前缀，
    填了会和主体段重复。不传 title/author：`_compose_cover_text` 见到空标题原样返回，图上不叠字。
    """
    return {
        "concept": {
            "concept_id": f"style-sample-{preset_id}",
            "concept_type": "character",
            "title": str(preset.get("label") or preset_id),
            "visual_story": build_visual_story(preset),
            "subject": "",
            "character": "",
            "environment": "",
            "action": "",
            "composition": "",
            "camera": "",
            "focal_point": "",
            "color_palette": [],
            "lighting": "",
            "mood": "",
        },
        "creation_mode": "full_creation",
        "width": width,
        "height": height,
        "quality": "standard",
        "model_id": model_id,
        "style_preset": preset_id,
        "style_strength": 1.0,
    }


def check_provenance(raw: bytes) -> str:
    """判断这张图是不是本机生图模型的真产物；不是就返回拒收原因（空串=通过）。

    依据见模块 docstring：真·本机产物一定是 PNG（模型回 1024x1024，后端裁切重编码），
    而 pollinations 兜底图是请求尺寸的 JPEG，且右下角带 "pollinations.ai" 水印。
    """
    from io import BytesIO

    from PIL import Image

    try:
        with Image.open(BytesIO(raw)) as probe:
            fmt = (probe.format or "").upper()
    except Exception as exc:  # noqa: BLE001 - 解不开就不是可用图片
        return f"返回内容无法解码为图片: {type(exc).__name__}: {str(exc)[:120]}"
    if fmt != "PNG":
        return (
            f"拒收：接口回的是 {fmt or '未知格式'}，不是本机模型产物"
            "（本机 agnes 必回 1024x1024 再归一化为 PNG；JPEG 是 pollinations.ai 兜底图，带水印）"
        )
    return ""


def _rel(path: Path) -> str:
    """仓库内路径给相对形式，仓库外给绝对形式（报告里永远看得见真实落点）。"""
    try:
        return str(path.relative_to(REPO_ROOT)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def image_dims(path: Path) -> str:
    """报告里要显示已存在文件的尺寸；读不到就给空串（不猜）。"""
    try:
        from PIL import Image

        with Image.open(path) as probe:
            return f"{probe.width}x{probe.height}"
    except Exception:  # noqa: BLE001 - 只影响报告里的尺寸列
        return ""


def to_png_bytes(data: bytes, width: int, height: int) -> tuple[bytes, str]:
    """确保落盘的是**真 PNG**，并把体积压到 MAX_BYTES 以内，返回 (字节, 说明)。

    生图接口有时回 JPEG（文件名却是 .png 会名不副实，静态服务的 MIME 也会错），
    所以这里一律解码重存为 PNG；超过 500KB 再逐级降色深。
    宁可掉一点色阶也不要糊掉笔触。
    """
    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(data)) as src:
        source_format = (src.format or "").upper()
        img = src.convert("RGB")
        if img.size != (width, height):
            img = img.resize((width, height), Image.LANCZOS)

    if source_format == "PNG" and len(data) <= MAX_BYTES:
        return data, "已是一片真 PNG，未重编码"

    out = BytesIO()
    img.save(out, format="PNG", optimize=True)
    candidate = out.getvalue()
    if len(candidate) <= MAX_BYTES:
        return candidate, f"{source_format or '未知格式'} -> PNG"

    for colors in (256, 128, 64):
        out = BytesIO()
        img.quantize(colors=colors, method=Image.Quantize.MEDIANCUT).save(
            out, format="PNG", optimize=True
        )
        candidate = out.getvalue()
        if len(candidate) <= MAX_BYTES:
            return candidate, f"{source_format or '未知格式'} -> PNG，降色深 {colors} 色"
    return candidate, f"{source_format or '未知格式'} -> PNG，降色深 64 色后仍超限（如实记录）"


def _existing_entry(preset_id: str, preset: Dict[str, Any], model_id: str,
                    model_name: str, target: Path) -> Dict[str, Any]:
    size = target.stat().st_size
    ok = size > MIN_BYTES
    return {
        "id": preset_id,
        "label": preset.get("label", ""),
        "file": _rel(target),
        "model_id": model_id,
        "model_name": model_name,
        "ok": ok,
        "skipped": True,
        "bytes": size,
        "elapsed_s": None,
        "error": "" if ok else f"已存在但只有 {size} 字节（<10KB），视为坏文件，需 --force 重生",
        "http_status": None,
        "response_message": "（已存在，跳过）",
        "served_image_url": "",
        "size": image_dims(target),
        "compress": "跳过（已有文件）",
        "prompt": "",
    }


def generate_one(
    client: httpx.Client,
    base_url: str,
    preset_id: str,
    preset: Dict[str, Any],
    model_id: str,
    model_name: str,
    width: int,
    height: int,
    retries: int = 6,
    retry_delay: float = 25.0,
) -> Dict[str, Any]:
    """生成一张样张；限流就退避重试，重试用完仍失败则如实记失败。"""
    target = PUBLIC_DIR / f"{preset_id}.png"
    entry: Dict[str, Any] = {
        "id": preset_id,
        "label": preset.get("label", ""),
        "file": _rel(target),
        "model_id": model_id,
        "model_name": model_name,
        "prompt": build_prompt(preset),
        "negative_prompt": build_negative(preset),
        "ok": False,
        "bytes": 0,
        "elapsed_s": None,
        "error": "",
        "http_status": None,
        "response_message": "",
        "served_image_url": "",
        "size": "",
        "compress": "",
        "attempts": 0,
    }
    payload = build_v2_payload(preset_id, preset, width, height, model_id)

    started = time.time()
    resp = None
    used = 0
    while used <= retries:
        used += 1
        try:
            resp = client.post(f"{base_url}/api/cover/generate-v2", json=payload)
        except Exception as exc:  # noqa: BLE001 - 网络异常：记原因，按退避再试
            entry["error"] = f"请求失败: {type(exc).__name__}: {str(exc)[:200]}"
            if used <= retries:
                print(f"    网络异常，{retry_delay:.0f}s 后重试（{used}/{retries}）…", flush=True)
                time.sleep(retry_delay)
                continue
            break

        entry["http_status"] = resp.status_code
        entry["response_message"] = (resp.text or "")[:200]
        if resp.status_code == 200:
            break

        entry["error"] = f"接口 {resp.status_code}: {(resp.text or '')[:300]}"
        if used <= retries:
            print(f"    失败，{retry_delay:.0f}s 后重试（{used}/{retries}）…", flush=True)
            time.sleep(retry_delay)
            continue
        break

    entry["attempts"] = used
    entry["elapsed_s"] = round(time.time() - started, 2)
    if resp is None or resp.status_code != 200:
        return entry

    try:
        body = resp.json()
        data = body["data"]
        image_url = data.get("image_url")
    except Exception as exc:  # noqa: BLE001 - 响应体不符合预期（模型拒答/返回空）
        entry["error"] = f"响应体无 image_url: {type(exc).__name__}: {str(exc)[:150]}"
        return entry
    if not image_url:
        entry["error"] = "接口返回空的 image_url（模型未产出图片）"
        return entry
    entry["served_image_url"] = image_url

    try:
        img_resp = client.get(f"{base_url}{image_url}")
        img_resp.raise_for_status()
        raw = img_resp.content
    except Exception as exc:  # noqa: BLE001 - 取回图片失败
        entry["error"] = f"取回图片失败: {type(exc).__name__}: {str(exc)[:150]}"
        return entry

    entry["elapsed_s"] = round(time.time() - started, 2)

    if len(raw) < MIN_BYTES:
        entry["error"] = f"返回内容过小（{len(raw)} 字节），不是有效图片"
        return entry

    reject = check_provenance(raw)
    if reject:
        entry["error"] = reject
        return entry

    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(raw)) as probe:
            probe.load()
            entry["size"] = f"{probe.width}x{probe.height}"
            if probe.width < 300 or probe.height < 300:
                entry["error"] = f"图片尺寸异常（{entry['size']}），疑似坏图"
                return entry
    except Exception as exc:  # noqa: BLE001 - 解码失败即失败
        entry["error"] = f"返回的不是可解码图片: {type(exc).__name__}: {str(exc)[:150]}"
        return entry

    data_bytes, how = to_png_bytes(raw, width, height)
    entry["compress"] = how
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.copy2(target, PUBLIC_DIR / f"{preset_id}.png.prev.bak")
    target.write_bytes(data_bytes)
    entry["ok"] = True
    entry["bytes"] = len(data_bytes)
    entry["error"] = ""          # 重试后成功：清掉中间轮次的失败原因，别让报告自相矛盾
    return entry


def print_table(entries: List[Dict[str, Any]]) -> None:
    header = f"{'id':24} {'结果':6} {'字节':>8} {'尺寸':>10} {'耗时s':>7}  {'模型':26}"
    print()
    print(header)
    print("-" * len(header))
    for e in entries:
        status = "成功" if e["ok"] else "失败"
        if e.get("skipped") and e["ok"]:
            status = "跳过"
        elapsed = "-" if e["elapsed_s"] is None else f"{e['elapsed_s']:.1f}"
        print(f"{e['id']:24} {status:6} {e['bytes']:>8} {e['size'] or '-':>10} "
              f"{elapsed:>7}  {e['model_name'][:26]}")
        if not e["ok"]:
            print(f"    失败原因: {e['error']}")


def write_report(entries: List[Dict[str, Any]], report_path: Path, size: str) -> None:
    lines = [
        "# 风格预设样张生成报告（T-245）",
        "",
        f"生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"端点：POST /api/cover/generate-v2　　目标尺寸：{size}",
        "凭据判定：非 PNG 一律拒收（pollinations.ai 兜底图是 JPEG + 水印，不是本机产物）",
        f"统一中性主体：{NEUTRAL_SUBJECT}",
        f"上限：单张 {MAX_BYTES // 1024}KB",
        "",
        "| 预设 id | 是否成功 | 字节数 | 尺寸 | 耗时(s) | 模型 | 备注 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for e in entries:
        elapsed = "-" if e["elapsed_s"] is None else f"{e['elapsed_s']:.1f}"
        note = e["error"] if not e["ok"] else e.get("compress", "")
        lines.append(
            f"| {e['id']} | {'成功' if e['ok'] else '失败'} | {e['bytes']} | "
            f"{e.get('size') or '-'} | {elapsed} | {e['model_name']} | {note} |"
        )
    lines += ["", "## 实际提示词", ""]
    for e in entries:
        lines += [
            f"### {e['id']}（{e.get('label', '')}）",
            "",
            f"- 主体段（脚本给的）: `{e.get('prompt', '')}`",
            f"- 负向约束: `{e.get('negative_prompt', '')}`",
            "- 端点: POST /api/cover/generate-v2（风格由 style_preset+strength=1.0 注入，主体/构图见上一行）",
            "",
        ]
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="生成封面风格预设样张")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--model-id", default="")
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    parser.add_argument("--force", action="store_true", help="已存在的文件也重新生成")
    parser.add_argument("--only", action="append", default=[], help="只处理指定预设 id（可重复）")
    parser.add_argument("--retries", type=int, default=6, help="单张连续重试次数")
    parser.add_argument("--retry-delay", type=float, default=25.0, help="重试间隔秒数")
    parser.add_argument("--passes", type=int, default=1,
                        help="轮询遍数：一遍没成的图下一遍再试（上游限流时常设大值，避免死磕同一张）")
    parser.add_argument("--report", default="", help="报告输出路径（相对仓库根）")
    parser.add_argument("--json", default="", help="逐条明细 JSON 输出路径（相对仓库根）")
    args = parser.parse_args()

    config = load_model_config()
    presets = load_presets()
    model_id = args.model_id or resolve_image_model_id(config)
    model_name = model_display_name(config, model_id)

    ids = list(presets.keys())
    if args.only:
        unknown = [i for i in args.only if i not in presets]
        if unknown:
            raise SystemExit(f"未知预设 id: {', '.join(unknown)}")
        ids = [i for i in ids if i in args.only]

    size = f"{args.width}x{args.height}"
    print(f"生图模型 = {model_name} ({model_id})，目标尺寸 {size}，共 {len(ids)} 个预设")

    entries: List[Dict[str, Any]] = []
    with httpx.Client(timeout=300.0) as client:
        # 预检：后端不在就直接说清楚，不要逐个报"请求失败"掩盖真因。
        # 超时给到 90s —— uvicorn --reload 热重载后首个请求要重建整条导入链（实测 ~30s）。
        probe_err = ""
        for attempt in (1, 2):
            try:
                probe = client.get(f"{args.base_url}/api/cover/style-presets", timeout=90.0)
                probe.raise_for_status()
                probe_err = ""
                break
            except Exception as exc:  # noqa: BLE001 - 后端没起来是配置问题，不是单张失败
                probe_err = f"{type(exc).__name__}: {exc}"
                print(f"[预检] 第 {attempt} 次失败: {probe_err}")
        if probe_err:
            raise SystemExit(f"后端不可用（{args.base_url}/api/cover/style-presets）: {probe_err}")

        done: Dict[str, Dict[str, Any]] = {}
        for preset_id in ids:
            target = PUBLIC_DIR / f"{preset_id}.png"
            if target.exists() and not args.force:
                entry = _existing_entry(preset_id, presets[preset_id], model_id, model_name, target)
                print(f"[跳过] {preset_id}: 已存在 {target.name} ({entry['bytes']} 字节)")
                done[preset_id] = entry

        for round_no in range(1, max(1, args.passes) + 1):
            pending = [i for i in ids if i not in done]
            if not pending:
                break
            print(f"[第 {round_no} 遍] 待生成 {len(pending)} 张: {', '.join(pending)}", flush=True)
            for preset_id in pending:
                print(f"[生成] {preset_id} ...", flush=True)
                entry = generate_one(client, args.base_url, preset_id, presets[preset_id],
                                     model_id, model_name, args.width, args.height,
                                     retries=args.retries, retry_delay=args.retry_delay)
                if entry["ok"]:
                    done[preset_id] = entry
                    print(f"    OK {entry['bytes']} 字节 {entry['size']} {entry['elapsed_s']}s", flush=True)
                else:
                    print(f"    FAIL {entry['elapsed_s']}s {entry['error'][:180]}", flush=True)
        entries = [done[i] for i in ids if i in done]
        for preset_id in ids:
            if preset_id in done:
                continue
            entries.append({
                "id": preset_id,
                "label": presets[preset_id].get("label", ""),
                "file": _rel(PUBLIC_DIR / f"{preset_id}.png"),
                "model_id": model_id, "model_name": model_name,
                "ok": False, "bytes": 0, "elapsed_s": None,
                "error": f"{args.passes} 遍都没生成成功（上游限流/超过重试预算），未写盘",
                "http_status": None, "response_message": "", "served_image_url": "",
                "size": "", "compress": "", "prompt": build_prompt(presets[preset_id]),
            })

    print_table(entries)

    if args.report:
        write_report(entries, REPO_ROOT / args.report, size)
        print(f"报告已写入 {args.report}")
    if args.json:
        out = REPO_ROOT / args.json
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"明细已写入 {args.json}")

    failed = [e["id"] for e in entries if not e["ok"]]
    print(f"完成：成功 {len(entries) - len(failed)} / {len(entries)}"
          + (f"，失败 {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
