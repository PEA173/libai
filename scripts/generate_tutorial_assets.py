"""
全自动实机教程截图生成器（Playwright 驱动真实前端 + Pillow 彩色标注框与气泡说明）
"""
import os
import sys
import time
import json
import urllib.request
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

OUTPUT_DIR = os.path.abspath("docs/images/tutorial")
os.makedirs(OUTPUT_DIR, exist_ok=True)

BASE_API = "http://127.0.0.1:8000/api"

def update_demo_novel_data():
    novel_id = "1794406288096"
    chapter_id = "1794406288129_ch1"

    # 更新正文
    content = (
        "寒风如刀，割在青阳宗外门杂役院的青石板上。\n\n"
        "林云浑身是血，咬紧牙关，死死护住怀中那枚残破的石碑。那是他在后山断崖下舍命捡来的奇物。\n\n"
        "「林云，交出在古洞所得，赵执事或许还能留你全尸！」前方，几个外门弟子狞笑着合围上来。\n\n"
        "林云深吸一口气，掌心鲜血浸透了怀中的古碑。刹那间，一股浩瀚无匹的星辰伟力轰然灌顶！\n\n"
        "轰！他体内的灵气漩涡疯狂席卷，竟在剧痛中轰然突破，踏入轰然筑基一层！\n\n"
        "同时，石碑化作一道流光遁入识海，留下一枚金光闪闪的护道古符——【天雷令】。\n\n"
        "然而这一击的反噬也极其凶猛，狂暴的冲击力当场震碎了左肩骨，鲜血染透了半边衣袍。\n\n"
        "距离三个月后的宗门大比期限，唯有三个月，必须活下去！"
    )
    
    put_payload = json.dumps({
        "title": "第1章 凡骨染血，星碑初现",
        "content": content
    }).encode("utf-8")
    
    req = urllib.request.Request(
        f"{BASE_API}/novel/{novel_id}/chapters/{chapter_id}",
        data=put_payload,
        headers={"Content-Type": "application/json"},
        method="PUT"
    )
    try:
        with urllib.request.urlopen(req) as resp:
            print(f"Updated chapter content for {novel_id} / {chapter_id}")
    except Exception as e:
        print(f"Update chapter note: {e}")

    # 保存状态 patch
    patch_payload = json.dumps({
        "novel_id": novel_id,
        "chapter_id": chapter_id,
        "chapter_number": 1,
        "summary": "修为突破至轰然筑基一层，获得天雷令，左肩碎裂重创，锁定宗门大比三月时限",
        "realms_delta": [{"character": "林云", "old_realm": "凡胎境", "new_realm": "轰然筑基一层"}],
        "inventory_delta": [{"item": "天雷令", "action": "gain", "detail": "星辰天碑认主遗留"}],
        "injuries_delta": [{"injury": "震碎了左肩骨", "action": "inflict", "severity": "major"}],
        "deadlines_delta": [{"deadline": "距离三个月后的宗门大比期限", "action": "set"}]
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE_API}/creative/state-delta/save",
        data=patch_payload,
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req) as resp:
            print("Saved state patch for demo chapter: 200 OK")
    except Exception as e:
        print(f"State patch save note: {e}")

    # 保存符合规范的三层大纲
    outline_data = {
        "novel_id": novel_id,
        "book_title": "万古星神录",
        "core_conflict": "杂役凡骨逆天修行与宗门世家利益垄断的阶层对抗",
        "narrative_arc": "凡骨染血 -> 天碑认主 -> 外门大比夺魁 -> 揭开星神神迹",
        "master_causal_statement": "主角林云因凡骨濒死而以血激活星辰天碑，逆天筑基突破，从而打破宗门垄断踏上星神至尊之路。",
        "volumes": [
            {
                "volume_index": 1,
                "volume_title": "第一卷：龙潜于渊，星碑裂云",
                "volume_theme": "破局与立足",
                "volume_goal": "在三个月后的宗门大比中击败外门执事赵坤，夺得内门弟子身份",
                "chunks": [
                    {
                        "chunk_id": "c1_k1",
                        "chunk_index": 1,
                        "chunk_name": "星碑认主与左肩受创",
                        "stage_desire": "在强敌合围中活下去并完成筑基",
                        "realm_anchor": "凡胎境 -> 轰然筑基一层",
                        "chunk_causal_story": "外门弟子围杀逼迫交宝，林云以血饲碑激活星辰伟力，虽震碎左肩骨却踏入筑基一层并获得护道古符天雷令，成功斩退强敌，但也背上了三个月必须痊愈且大比夺魁的生死契机。",
                        "closure_cliffhanger": "赵执事得知手下受创暴怒，设下毒计要在全宗大比前除掉林云",
                        "chapters": [
                            {
                                "chapter_index": 1,
                                "chapter_title": "第1章 凡骨染血，星碑初现",
                                "initial_state": "林云身为杂役重伤逃遁",
                                "incident": "外门弟子截杀逼问古洞异宝",
                                "confrontation": "以血饲碑引动星辰伟力反抗",
                                "result": "突破筑基一层，获得天雷令，重伤左肩",
                                "hook": "三个月后宗门大比生死时限敲响",
                                "causal_statement": "林云在重伤濒死之际以热血激活星碑，突破筑基一层获得天雷令反杀围敌，虽碎裂左肩却赢得了逆天改命的一线生机。"
                            }
                        ]
                    }
                ]
            }
        ]
    }
    req = urllib.request.Request(
        f"{BASE_API}/creative/three-tier-outline/save",
        data=json.dumps(outline_data).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req) as resp:
            print("Saved three-tier outline for demo chapter: 200 OK")
    except Exception as e:
        print(f"Three-tier outline save note: {e}")

    return novel_id

def get_font(size=18, bold=False):
    candidates = [
        "C:\\Windows\\Fonts\\msyhbd.ttc" if bold else "C:\\Windows\\Fonts\\msyh.ttc",
        "C:\\Windows\\Fonts\\simhei.ttf",
        "C:\\Windows\\Fonts\\simsun.ttc",
    ]
    for c in candidates:
        if os.path.exists(c):
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()

def annotate_image(image_path, annotations):
    im = Image.open(image_path).convert("RGBA")
    overlay = Image.new("RGBA", im.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)

    font_badge = get_font(20, bold=True)
    font_title = get_font(16, bold=True)
    font_desc = get_font(13, bold=False)

    for item in annotations:
        box = item.get("box")
        b_color = item.get("border_color", (255, 77, 79))
        if box:
            x1, y1, x2, y2 = box
            draw.rectangle([x1-1, y1-1, x2+1, y2+1], outline=(*b_color, 120), width=6)
            draw.rectangle([x1, y1, x2, y2], outline=(*b_color, 255), width=3)
            draw.rectangle([x1, y1, x2, y2], fill=(*b_color, 20))

        card_pos = item.get("card_pos")
        if card_pos:
            cx, cy = card_pos
            badge_text = item.get("badge", "★")
            title_text = item.get("title", "")
            desc_text = item.get("desc", "")

            badge_size = 32
            max_len = max(len(title_text), len(desc_text))
            card_w = max(270, max_len * 15 + badge_size + 35)
            card_h = 58

            draw.rounded_rectangle(
                [cx, cy, cx + card_w, cy + card_h],
                radius=8,
                fill=(18, 22, 34, 245),
                outline=(*b_color, 255),
                width=2
            )
            draw.rounded_rectangle(
                [cx + 8, cy + 13, cx + 8 + badge_size, cy + 13 + badge_size],
                radius=6,
                fill=(*b_color, 255)
            )
            draw.text((cx + 15, cy + 17), badge_text, font=font_badge, fill=(255, 255, 255, 255))
            draw.text((cx + badge_size + 18, cy + 9), title_text, font=font_title, fill=(255, 255, 255, 255))
            draw.text((cx + badge_size + 18, cy + 32), desc_text, font=font_desc, fill=(215, 225, 245, 255))

    result = Image.alpha_composite(im, overlay)
    result.convert("RGB").save(image_path, "PNG", quality=95)
    print(f"Successfully annotated: {image_path}")

def generate_all_screenshots(novel_id):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1560, "height": 960})
        # 彻底关闭 OpeningSplash 动画遮罩
        context.add_init_script("sessionStorage.setItem('pear_opening_splash_played_v18', '1');")
        page = context.new_page()
        page.set_default_timeout(25000)

        # 1. 书架概览
        print("Capturing 01_bookshelf_overview...")
        page.goto("http://localhost:5200/", wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
        p1 = os.path.join(OUTPUT_DIR, "01_bookshelf_overview.png")
        page.screenshot(path=p1)
        annotate_image(p1, [
            {
                "box": [68, 70, 240, 115],
                "border_color": (255, 77, 79),
                "badge": "①",
                "card_pos": [80, 130],
                "title": "新建作品入口",
                "desc": "小白第一步：点击此处一键新建专属小说"
            },
            {
                "box": [60, 135, 410, 480],
                "border_color": (250, 173, 20),
                "badge": "②",
                "card_pos": [430, 150],
                "title": "作品管理卡片",
                "desc": "直观查看书名、总字数、更新进度，点击封面秒进写作"
            },
            {
                "box": [0, 50, 56, 900],
                "border_color": (24, 144, 255),
                "badge": "③",
                "card_pos": [75, 520],
                "title": "全局侧边导航栏",
                "desc": "随时切换书架、大纲库、全网题材风向榜与系统设置"
            }
        ])

        # 2. 从书架点击作品卡片进入编辑器
        print(f"Clicking demo novel card for {novel_id}...")
        try:
            demo_card = page.locator('text="万古星神录"')
            if demo_card.count() > 0:
                demo_card.first.click()
            else:
                page.goto(f"http://localhost:5200/chapters/{novel_id}", wait_until="domcontentloaded")
        except Exception as e:
            print(f"Navigation fallback: {e}")
            page.goto(f"http://localhost:5200/chapters/{novel_id}", wait_until="domcontentloaded")

        page.wait_for_timeout(3500)
        p2 = os.path.join(OUTPUT_DIR, "02_chapter_editor_workspace.png")
        page.screenshot(path=p2)
        annotate_image(p2, [
            {
                "box": [290, 100, 1220, 930],
                "border_color": (82, 196, 26),
                "badge": "①",
                "card_pos": [310, 120],
                "title": "沉浸式正文创作区",
                "desc": "支持 Markdown 排版、字数统计、快捷格式化与流式伴写"
            },
            {
                "box": [50, 48, 1530, 96],
                "border_color": (255, 77, 79),
                "badge": "②",
                "card_pos": [460, 105],
                "title": "工业级创作工具栏",
                "desc": "集成【物理状态】、【三层细纲】、【美学审读】一键开箱"
            },
            {
                "box": [0, 48, 280, 950],
                "border_color": (250, 173, 20),
                "badge": "③",
                "card_pos": [35, 420],
                "title": "时序章节目录树",
                "desc": "自由增删调整章节顺序，清晰掌握全书行文节奏"
            }
        ])

        # 3. 物理法则状态增量机
        print("Capturing 03_state_delta_machine...")
        try:
            btn_state = page.locator('button[aria-label="状态版本机"]')
            if btn_state.count() > 0:
                btn_state.first.click()
            else:
                page.click('text="物理状态"')
            page.wait_for_timeout(1500)
            chk = page.locator('button:has-text("物理防吃书体检")')
            if chk.count() > 0:
                chk.first.click()
                page.wait_for_timeout(1500)
        except Exception as e:
            print(f"State delta open error: {e}")
        p3 = os.path.join(OUTPUT_DIR, "03_state_delta_machine.png")
        page.screenshot(path=p3)
        annotate_image(p3, [
            {
                "box": [1020, 50, 1545, 950],
                "border_color": (255, 77, 79),
                "badge": "①",
                "card_pos": [560, 75],
                "title": "物理法则状态版本机抽屉",
                "desc": "逆向 WinkNovel 状态链，杜绝重伤秒愈与消耗品凭空复活"
            },
            {
                "box": [1040, 100, 1530, 200],
                "border_color": (250, 173, 20),
                "badge": "②",
                "card_pos": [560, 190],
                "title": "刚性物理防吃书体检",
                "desc": "一键扫描全书，若检测到吃书违规直接红灯拦截！"
            },
            {
                "box": [1040, 210, 1530, 480],
                "border_color": (114, 46, 209),
                "badge": "③",
                "card_pos": [560, 310],
                "title": "境界锚点与未愈伤势倒计时",
                "desc": "骨折受创自动锁定未愈时限，严禁无故自愈"
            },
            {
                "box": [1040, 490, 1530, 780],
                "border_color": (82, 196, 26),
                "badge": "④",
                "card_pos": [560, 520],
                "title": "道具背包流动账本",
                "desc": "清晰呈现每件法宝【获得/消耗】，彻底解决道具混乱"
            }
        ])
        page.keyboard.press("Escape")
        page.wait_for_timeout(800)

        # 4. 三层因果细纲
        print("Capturing 04_three_tier_outline...")
        try:
            btn_outline = page.locator('button[aria-label="三层细纲"]')
            if btn_outline.count() > 0:
                btn_outline.first.click()
            else:
                page.click('text="三层细纲"')
            page.wait_for_timeout(1500)
        except Exception as e:
            print(f"Three tier open error: {e}")
        p4 = os.path.join(OUTPUT_DIR, "04_three_tier_outline.png")
        page.screenshot(path=p4)
        annotate_image(p4, [
            {
                "box": [1030, 90, 1540, 300],
                "border_color": (24, 144, 255),
                "badge": "①",
                "card_pos": [560, 100],
                "title": "宏观因果驱动层",
                "desc": "确定本章核心驱动力：解决什么矛盾，达成何种质变"
            },
            {
                "box": [1030, 310, 1540, 540],
                "border_color": (250, 173, 20),
                "badge": "②",
                "card_pos": [560, 250],
                "title": "中观戏剧冲突阻碍层",
                "desc": "设置强敌围剿、反噬重创等物理内外冲突，拉满戏剧张力"
            },
            {
                "box": [1030, 550, 1540, 850],
                "border_color": (82, 196, 26),
                "badge": "③",
                "card_pos": [560, 480],
                "title": "微观情节点节拍器",
                "desc": "前三千字三幕节奏分配与反转悬念，让作者下笔如有神"
            }
        ])
        page.keyboard.press("Escape")
        page.wait_for_timeout(800)

        # 5. 微观文字美学审读
        print("Capturing 05_micro_aesthetic_audit...")
        try:
            q_btn = page.locator('button:has-text("质检")')
            if q_btn.count() == 0:
                q_btn = page.locator('span:has-text("质检")')
            if q_btn.count() > 0:
                q_btn.first.click()
                page.wait_for_timeout(400)
                item = page.locator('text="微观文字美学审读"')
                if item.count() > 0:
                    item.first.click()
                    page.wait_for_timeout(1500)
                    run_audit = page.locator('button:has-text("一键全面美学体检")')
                    if run_audit.count() > 0:
                        run_audit.first.click()
                        page.wait_for_timeout(1200)
        except Exception as e:
            print(f"Micro aesthetic error: {e}")
        p5 = os.path.join(OUTPUT_DIR, "05_micro_aesthetic_audit.png")
        page.screenshot(path=p5)
        annotate_image(p5, [
            {
                "box": [1030, 100, 1540, 360],
                "border_color": (114, 46, 209),
                "badge": "①",
                "card_pos": [560, 110],
                "title": "五感描写分布平衡雷达",
                "desc": "视、听、嗅、味、触五维平衡，避免干瘪白开水流水账"
            },
            {
                "box": [1030, 370, 1540, 600],
                "border_color": (255, 77, 79),
                "badge": "②",
                "card_pos": [560, 310],
                "title": "高频词与套话过度重复排查",
                "desc": "精准揪出过度密集的同模词汇，消灭 AI 腔与陈词滥调"
            },
            {
                "box": [1030, 610, 1540, 880],
                "border_color": (82, 196, 26),
                "badge": "③",
                "card_pos": [560, 510],
                "title": "句式节奏韵律与呼吸感诊断",
                "desc": "诊断长短句交错比，让网文阅读体验如行云流水般轻快"
            }
        ])

        # 6. 排行榜大盘
        print("Capturing 06_ranking_market_radar...")
        try:
            page.goto("http://localhost:5200/ranking", wait_until="domcontentloaded")
            page.wait_for_timeout(2500)
            p6 = os.path.join(OUTPUT_DIR, "06_ranking_market_radar.png")
            page.screenshot(path=p6)
            annotate_image(p6, [
                {
                    "box": [220, 50, 1540, 160],
                    "border_color": (255, 77, 79),
                    "badge": "①",
                    "card_pos": [260, 180],
                    "title": "跨平台全网多榜单切换",
                    "desc": "番茄、飞卢、起点实时榜单与上升最快新星一览无余"
                },
                {
                    "box": [220, 180, 1540, 880],
                    "border_color": (250, 173, 20),
                    "badge": "②",
                    "card_pos": [450, 340],
                    "title": "爆款作品题材雷达与黄金三章拆解",
                    "desc": "提供热度、字数、核心标签，一键拆解开篇黄金爽点"
                }
            ])
        except Exception as e:
            print(f"Ranking capture note: {e}")

        # 7. 随身灵感闪记
        print("Capturing 07_mobile_memo...")
        try:
            page.goto("http://localhost:5200/mobile-memo", wait_until="domcontentloaded")
            page.wait_for_timeout(2500)
            p7 = os.path.join(OUTPUT_DIR, "07_mobile_memo.png")
            page.screenshot(path=p7)
            annotate_image(p7, [
                {
                    "box": [200, 60, 1360, 320],
                    "border_color": (82, 196, 26),
                    "badge": "①",
                    "card_pos": [220, 340],
                    "title": "局域网免配对 P2P 极速同步",
                    "desc": "手机微信/浏览器扫码即可打开，随时随地录入灵感闪念"
                },
                {
                    "box": [200, 360, 1360, 920],
                    "border_color": (24, 144, 255),
                    "badge": "②",
                    "card_pos": [220, 580],
                    "title": "灵感时光胶囊与一键入书",
                    "desc": "记录角色突发金句或意外反转，点击一键注入当前章节或大纲"
                }
            ])
        except Exception as e:
            print(f"Mobile memo capture note: {e}")

        browser.close()
    print("ALL 7 REAL TUTORIAL SCREENSHOTS COMPLETED!")

if __name__ == "__main__":
    nid = update_demo_novel_data()
    generate_all_screenshots(nid)
