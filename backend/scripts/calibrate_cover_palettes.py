"""Sample real novel ranking covers across platforms & categories to calibrate typography palettes.

Reads real ranking entries from backend/data/crawler.db (fanqie, qidian, faloo, jjwxc)
and fetches live public ranking pages from qimao.com, downloads balanced samples per
(platform, genre), measures title/author background luminance and extracts BOTH:
  - dominant chromatic typography colors (gold foil, ice cyan, crimson, burgundy, navy, rose...)
  - dominant neutral typography colors (ivory/white on dark, deep charcoal/ink on light)
separated cleanly by dark-cover vs light-cover typography conventions.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
from PIL import Image, ImageFilter

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger("calibrate_cover_palettes")

REPO_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = REPO_ROOT / "backend" / "data" / "crawler.db"
OUT_JSON = (
    Path(r"C:\Users\91537\.gemini\antigravity\brain\eae490ba-ca5a-4da2-a23b-e3f92036f733\scratch")
    / "cover_palette_calibration.json"
)

GENRES = ("xuanhuan", "dushi", "xuanyi", "kehuan", "yanqing", "xifang")

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

_PLATFORM_REFERER = {
    "fanqie": "https://fanqienovel.com/",
    "qimao": "https://www.qimao.com/",
    "qidian": "https://www.qidian.com/",
    "jjwxc": "https://www.jjwxc.net/",
    "feilu": "https://b.faloo.com/",
}


def map_category_to_genre(category: str) -> str:
    """Mirror frontend paletteGenreOf() mapping plus JJWXC/Qimao/Qidian compound tags."""
    cat = (category or "").strip()
    if not cat:
        return "xuanhuan"
    if re.search(r"科幻|未来|星际|末世|网游|无限|进化|机甲", cat):
        return "kehuan"
    if re.search(r"悬疑|灵异|恐怖|推理|军事|谍战|刑侦|惊悚|抗战|无限流", cat):
        return "xuanyi"
    if re.search(r"西方|奇幻|克苏鲁|魔幻|异世", cat) and not re.search(r"玄幻", cat):
        return "xifang"
    if re.search(
        r"言情|爱情|青春|甜宠|纯爱|百合|校园|穿书|年代|种田|浪漫|宫斗|宫闱|宅斗|豪门|总裁|职场|婚恋|古言|现言|女生|女频|衍生|经商",
        cat,
    ):
        return "yanqing"
    if re.search(r"都市|现实|游戏|体育|竞技|娱乐|职场|商战|神医|赘婿|高手", cat):
        return "dushi"
    return "xuanhuan"


def srgb_to_linear(c: float) -> float:
    c = c / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance_rgb(rgb: Tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.2126 * srgb_to_linear(r) + 0.7152 * srgb_to_linear(g) + 0.0722 * srgb_to_linear(b)


def rgb_chroma(rgb: Tuple[int, int, int]) -> int:
    return max(rgb) - min(rgb)


def rgb_hue(rgb: Tuple[int, int, int]) -> Optional[float]:
    r, g, b = rgb
    mx, mn = max(r, g, b), min(r, g, b)
    d = mx - mn
    if d <= 15:
        return None
    if mx == r:
        h = ((g - b) / d + 6) % 6
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    return round(h * 60.0, 1)


def rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    return f"{int(rgb[0]):02X}{int(rgb[1]):02X}{int(rgb[2]):02X}"


def rgb_dist(a: Tuple[int, int, int], b: Tuple[int, int, int]) -> float:
    rmean = (a[0] + b[0]) * 0.5
    dr = a[0] - b[0]
    dg = a[1] - b[1]
    db = a[2] - b[2]
    return math.sqrt((2 + rmean / 256.0) * dr * dr + 4 * dg * dg + (2 + (255 - rmean) / 256.0) * db * db)


def fetch_qimao_live_entries() -> List[Dict[str, str]]:
    """Fetch real Qimao ranking entries with actual cover_url & category from public SSR HTML."""
    routes = [
        ("male", "https://www.qimao.com/paihang/boy/hot/date/"),
        ("male", "https://www.qimao.com/paihang/boy/new/date/"),
        ("male", "https://www.qimao.com/paihang/boy/collect/date/"),
        ("male", "https://www.qimao.com/paihang/boy/update/date/"),
        ("female", "https://www.qimao.com/paihang/girl/hot/date/"),
        ("female", "https://www.qimao.com/paihang/girl/new/date/"),
        ("female", "https://www.qimao.com/paihang/girl/collect/date/"),
        ("female", "https://www.qimao.com/paihang/girl/update/date/"),
    ]
    seen_ids = set()
    rows: List[Dict[str, str]] = []
    with httpx.Client(headers=_HEADERS, timeout=25.0, follow_redirects=True) as client:
        for gender, url in routes:
            try:
                resp = client.get(url)
                if resp.status_code != 200:
                    logger.warning("Qimao HTTP %s on %s", resp.status_code, url)
                    continue
                blocks = re.split(r'<li class="rank-list-item"', resp.text)[1:]
                for block in blocks:
                    id_m = re.search(r'href="https://www\.qimao\.com/shuku/(\d+)/"', block)
                    img_m = re.search(r'<img[^>]+(?:data-src|src)="(https://cdn\.qimao\.com/bookimg/[^"]+)"', block)
                    cats = re.findall(r'href="https://www\.qimao\.com/shuku/a-\d+[^"]*"[^>]*>([^<]+)</a>', block)
                    if not id_m or not img_m:
                        continue
                    bid = f"qimao_{id_m.group(1)}"
                    if bid in seen_ids:
                        continue
                    seen_ids.add(bid)
                    cat = cats[0].strip() if cats else ("现代言情" if gender == "female" else "都市")
                    rows.append({
                        "platform": "qimao",
                        "book_id": bid,
                        "category": cat,
                        "genre": map_category_to_genre(cat),
                        "cover_url": img_m.group(1),
                    })
            except Exception as exc:
                logger.warning("Qimao fetch error on %s: %s", url, exc)
    return rows


def load_db_entries() -> List[Dict[str, str]]:
    """Load real DB ranking rows across fanqie, qidian, faloo (-> feilu), jjwxc."""
    rows: List[Dict[str, str]] = []
    con = sqlite3.connect(str(DB_PATH))
    cur = con.cursor()
    q_rows = cur.execute(
        """
        SELECT platform, book_id, COALESCE(category, ''), COALESCE(sub_category, ''), COALESCE(cover_url, '')
        FROM ranking_books
        WHERE platform IN ('fanqie', 'qidian', 'faloo', 'jjwxc')
        """
    ).fetchall()
    con.close()

    seen = set()
    for plat, bid, cat, subcat, cover_url in q_rows:
        norm_plat = "feilu" if plat == "faloo" else plat
        if norm_plat == "jjwxc" and not cover_url:
            m = re.search(r"(\d+)", str(bid))
            if not m:
                continue
            cover_url = f"https://i9-static.jjwxc.net/novelimage.php?novelid={m.group(1)}"
        if not cover_url or (norm_plat, bid) in seen:
            continue
        seen.add((norm_plat, bid))
        cat_text = f"{cat} {subcat}".strip()
        rows.append({
            "platform": norm_plat,
            "book_id": str(bid),
            "category": cat or subcat or "",
            "genre": map_category_to_genre(cat_text),
            "cover_url": cover_url,
        })
    return rows


def select_balanced_sample(entries: List[Dict[str, str]], max_per_bucket: int = 18) -> List[Dict[str, str]]:
    buckets: Dict[Tuple[str, str], List[Dict[str, str]]] = defaultdict(list)
    for row in entries:
        buckets[(row["platform"], row["genre"])].append(row)
    selected: List[Dict[str, str]] = []
    for key in sorted(buckets):
        items = buckets[key]
        if len(items) <= max_per_bucket:
            selected.extend(items)
        else:
            step = len(items) / max_per_bucket
            selected.extend(items[int(i * step)] for i in range(max_per_bucket))
    return selected


def analyze_single_cover(client: httpx.Client, item: Dict[str, str]) -> Optional[Dict[str, Any]]:
    url = item["cover_url"]
    plat = item["platform"]
    headers = dict(_HEADERS)
    if plat in _PLATFORM_REFERER:
        headers["Referer"] = _PLATFORM_REFERER[plat]

    try:
        resp = client.get(url, headers=headers, timeout=10.0)
        if resp.status_code != 200 or len(resp.content) < 2500:
            return None
        ctype = resp.headers.get("content-type", "").lower()
        if ctype and "image" not in ctype and "octet-stream" not in ctype:
            return None
        im = Image.open(BytesIO(resp.content)).convert("RGB")
    except Exception as exc:
        logger.debug("Cover skip (%s %s): %s", plat, item["book_id"], exc)
        return None

    w, h = im.size
    if w < 60 or h < 80:
        return None

    # Normalized 150x200 frame + wide median background filter to capture full title stroke interiors!
    work = im.resize((150, 200), Image.Resampling.BILINEAR)
    bg_est = work.filter(ImageFilter.MedianFilter(size=17))

    arr = np.asarray(work, dtype=np.float32)
    bg_arr = np.asarray(bg_est, dtype=np.float32)

    norm = arr / 255.0
    lin = np.where(norm <= 0.03928, norm / 12.92, ((norm + 0.055) / 1.055) ** 2.4)
    lum = 0.2126 * lin[:, :, 0] + 0.7152 * lin[:, :, 1] + 0.0722 * lin[:, :, 2]

    bg_norm = bg_arr / 255.0
    bg_lin = np.where(bg_norm <= 0.03928, bg_norm / 12.92, ((bg_norm + 0.055) / 1.055) ** 2.4)
    bg_lum = 0.2126 * bg_lin[:, :, 0] + 0.7152 * bg_lin[:, :, 1] + 0.0722 * bg_lin[:, :, 2]

    # Interior-inclusive local contrast: contrast vs wide median background OR sharp stroke edge
    color_diff = np.linalg.norm(arr - bg_arr, axis=2)
    lum_delta = np.abs(lum - bg_lum)
    chroma = np.max(arr, axis=2) - np.min(arr, axis=2)

    # Title region (avoid extreme outer 10% borders/watermarks)
    t_bg_lum = float(np.median(bg_lum[16:105, 18:132]))
    is_light_cover = t_bg_lum >= 0.42

    t_mask = np.zeros((200, 150), dtype=bool)
    t_mask[16:105, 18:132] = True

    a_mask = np.zeros((200, 150), dtype=bool)
    a_mask[8:26, 24:126] = True
    a_mask[160:188, 24:126] = True

    def extract_pixels(mask: np.ndarray, min_lum_delta: float, want_chroma: bool) -> List[Tuple[int, int, int]]:
        if want_chroma:
            # Vibrant metallic/ink text interiors against background
            sel = mask & (color_diff > 40.0) & (lum_delta > min_lum_delta * 0.65) & (chroma >= 32.0)
        else:
            sel = mask & (color_diff > 45.0) & (lum_delta > min_lum_delta)
        pts = arr[sel]
        if len(pts) == 0:
            return []
        step = max(1, len(pts) // 100)
        return [(int(r), int(g), int(b)) for r, g, b in pts[::step]]

    return {
        "platform": plat,
        "genre": item["genre"],
        "bg_lum": t_bg_lum,
        "is_light": is_light_cover,
        "title_neutral_px": extract_pixels(t_mask, 0.24, False),
        "title_chroma_px": extract_pixels(t_mask, 0.20, True),
        "author_neutral_px": extract_pixels(a_mask, 0.16, False),
        "author_chroma_px": extract_pixels(a_mask, 0.14, True),
    }


def quantize_clusters(
    pixels: List[Tuple[int, int, int]],
    *,
    num_clusters: int = 6,
    min_dist: float = 42.0,
) -> List[Tuple[Tuple[int, int, int], int]]:
    if not pixels:
        return []
    bins: Dict[Tuple[int, int, int], List[Tuple[int, int, int]]] = defaultdict(list)
    for r, g, b in pixels:
        key = (r // 22, g // 22, b // 22)
        bins[key].append((r, g, b))
    ranked = sorted(bins.items(), key=lambda kv: len(kv[1]), reverse=True)
    clusters: List[Tuple[Tuple[int, int, int], int]] = []
    for _, group in ranked:
        n = len(group)
        avg = (
            int(round(sum(p[0] for p in group) / n)),
            int(round(sum(p[1] for p in group) / n)),
            int(round(sum(p[2] for p in group) / n)),
        )
        if any(rgb_dist(avg, c[0]) < min_dist for c in clusters):
            continue
        clusters.append((avg, n))
        if len(clusters) >= num_clusters:
            break
    return clusters


def main() -> None:
    db_rows = load_db_entries()
    qm_rows = fetch_qimao_live_entries()
    sample = select_balanced_sample(db_rows + qm_rows, max_per_bucket=18)

    results: List[Dict[str, Any]] = []
    with httpx.Client(http2=False, follow_redirects=True) as client:
        with ThreadPoolExecutor(max_workers=12) as pool:
            futs = [pool.submit(analyze_single_cover, client, item) for item in sample]
            for fut in as_completed(futs):
                res = fut.result()
                if res is not None:
                    results.append(res)

    logger.info("Analyzed %d/%d covers", len(results), len(sample))

    by_pg: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    by_g: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in results:
        by_pg[(r["platform"], r["genre"])].append(r)
        by_g[r["genre"]].append(r)

    summary: Dict[str, Any] = {"by_platform_genre": {}, "by_genre": {}}

    print("\n=== CROSS-PLATFORM CHROMATIC & LUMINANCE SUMMARY ===")
    for g in GENRES:
        items = by_g[g]
        if not items:
            continue
        lums = sorted(x["bg_lum"] for x in items)
        med_lum = lums[len(lums) // 2]
        light_pct = round(100.0 * sum(1 for x in items if x["is_light"]) / len(items), 1)
        t_chr = quantize_clusters([p for x in items for p in x["title_chroma_px"]], num_clusters=6)
        t_neu = quantize_clusters([p for x in items for p in x["title_neutral_px"]], num_clusters=4)
        a_chr = quantize_clusters([p for x in items for p in x["author_chroma_px"]], num_clusters=5)
        a_neu = quantize_clusters([p for x in items for p in x["author_neutral_px"]], num_clusters=4)
        entry = {
            "count": len(items),
            "median_bg_lum": round(med_lum, 3),
            "light_cover_pct": light_pct,
            "title_chroma": [{"hex": rgb_to_hex(c), "n": n, "L": round(luminance_rgb(c), 3), "hue": rgb_hue(c)} for c, n in t_chr],
            "title_neutral": [{"hex": rgb_to_hex(c), "n": n, "L": round(luminance_rgb(c), 3)} for c, n in t_neu],
            "author_chroma": [{"hex": rgb_to_hex(c), "n": n, "L": round(luminance_rgb(c), 3)} for c, n in a_chr],
            "author_neutral": [{"hex": rgb_to_hex(c), "n": n, "L": round(luminance_rgb(c), 3)} for c, n in a_neu],
        }
        summary["by_genre"][g] = entry
        print(
            f"[{g:8s}] n={len(items):2d} med_L={med_lum:.2f} light={light_pct:4.1f}% | "
            f"t_chr={[x['hex'] for x in entry['title_chroma'][:5]]} | "
            f"t_neu={[x['hex'] for x in entry['title_neutral'][:3]]} | "
            f"a_chr={[x['hex'] for x in entry['author_chroma'][:3]]} a_neu={[x['hex'] for x in entry['author_neutral'][:3]]}"
        )

    print("\n=== PER-(PLATFORM, GENRE) CHROMATIC BREAKDOWN ===")
    for (plat, g) in sorted(by_pg):
        items = by_pg[(plat, g)]
        lums = sorted(x["bg_lum"] for x in items)
        med_lum = lums[len(lums) // 2]
        light_pct = round(100.0 * sum(1 for x in items if x["is_light"]) / len(items), 1)
        t_chr = quantize_clusters([p for x in items for p in x["title_chroma_px"]], num_clusters=5)
        t_neu = quantize_clusters([p for x in items for p in x["title_neutral_px"]], num_clusters=4)
        a_chr = quantize_clusters([p for x in items for p in x["author_chroma_px"]], num_clusters=4)
        a_neu = quantize_clusters([p for x in items for p in x["author_neutral_px"]], num_clusters=4)
        entry = {
            "count": len(items),
            "median_bg_lum": round(med_lum, 3),
            "light_cover_pct": light_pct,
            "title_chroma": [{"hex": rgb_to_hex(c), "n": n, "L": round(luminance_rgb(c), 3)} for c, n in t_chr],
            "title_neutral": [{"hex": rgb_to_hex(c), "n": n, "L": round(luminance_rgb(c), 3)} for c, n in t_neu],
            "author_chroma": [{"hex": rgb_to_hex(c), "n": n, "L": round(luminance_rgb(c), 3)} for c, n in a_chr],
            "author_neutral": [{"hex": rgb_to_hex(c), "n": n, "L": round(luminance_rgb(c), 3)} for c, n in a_neu],
        }
        summary["by_platform_genre"][f"{plat}:{g}"] = entry
        print(
            f"  {plat:7s} {g:8s} n={len(items):2d} med_L={med_lum:.2f} light={light_pct:5.1f}% | "
            f"t_chr={[x['hex'] for x in entry['title_chroma'][:4]]} "
            f"t_neu={[x['hex'] for x in entry['title_neutral'][:2]]} | "
            f"a_chr={[x['hex'] for x in entry['author_chroma'][:2]]} a_neu={[x['hex'] for x in entry['author_neutral'][:2]]}"
        )

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
