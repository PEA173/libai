import os
import sys
import json
import asyncio
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.main import app, _mount_deferred_routers
from starlette.routing import Match

async def run_route_resolution_test():
    print("=" * 60)
    print("正在挂载所有路由以执行极速路由解析测试...")
    await _mount_deferred_routers()
    
    test_targets = [
        # 1. 角色促膝对谈沙盒
        ("GET", "/api/creative/roleplay/probes", "角色对谈-审讯探针列表"),
        ("GET", "/api/creative/roleplay/character-profile/novel_1/char_1", "角色对谈-角色全息档案"),
        ("POST", "/api/creative/roleplay/chat", "角色对谈-对谈交互"),
        ("POST", "/api/creative/roleplay/extract-monologue", "角色对谈-独白萃取"),
        ("POST", "/api/creative/roleplay/save-monologue", "角色对谈-独白固化"),

        # 2. 多角色知情差沙盘
        ("POST", "/api/creative/info-gap/secret", "知情差沙盘-前端使用的创建秘密端点"),
        ("POST", "/api/creative/info-gap/secret/create", "知情差沙盘-后端原生创建秘密端点"),
        ("GET", "/api/creative/info-gap/matrix/novel_1", "知情差沙盘-矩阵拉取"),
        ("POST", "/api/creative/info-gap/knowledge/update", "知情差沙盘-更新知情状态"),
        ("POST", "/api/creative/info-gap/verify-leakage", "知情差沙盘-防透视外挂核验"),

        # 3. 闲时夜间梦境推演
        ("POST", "/api/creative/dreaming/run", "梦境推演-前端使用的run端点"),
        ("POST", "/api/creative/dreaming/evolve", "梦境推演-后端原生的evolve端点"),
        ("GET", "/api/creative/dreaming/list/novel_1", "梦境推演-前端使用的list端点"),
        ("GET", "/api/creative/dreaming/history/novel_1", "梦境推演-后端原生的history端点"),
        ("POST", "/api/creative/dreaming/adopt", "梦境推演-采纳分支"),

        # 4. 生产级故事圣经
        ("GET", "/api/creative/bible/compile/novel_1", "故事圣经-前端compile GET端点"),
        ("POST", "/api/creative/bible/compile", "故事圣经-前端compile POST端点"),
        ("GET", "/api/creative/bible/export/novel_1", "故事圣经-Markdown导出"),
        ("POST", "/api/creative/bible/export-zip", "故事圣经-ZIP包打包导出"),

        # 5. 黄金三章张力诊断仪
        ("POST", "/api/creative/hook-tension/diagnose", "黄金三章-诊断端点"),
        ("GET", "/api/creative/hook-tension/report/novel_1", "黄金三章-报告端点"),

        # 6. 因果暗线闭环自愈网络
        ("GET", "/api/creative/causality-healing/scan/novel_1", "因果暗线-扫描端点"),
        ("POST", "/api/creative/causality-healing/auto-heal", "因果暗线-自愈端点"),

        # 7. 地缘政治博弈沙盘
        ("GET", "/api/creative/geopolitics/factions/novel_1", "地缘政治-前端调用的factions端点"),
        ("GET", "/api/creative/geopolitics/overview/novel_1", "地缘政治-后端原生的overview端点"),
        ("POST", "/api/creative/geopolitics/simulate", "地缘政治-推演端点"),
        ("POST", "/api/creative/geopolitics/generate-beats", "地缘政治-生成beats端点"),
        ("POST", "/api/creative/geopolitics/adopt", "地缘政治-采纳端点"),

        # 8. 世界观主线冲突消解
        ("POST", "/api/creative/worldview/scan", "世界观冲突-扫描"),
        ("POST", "/api/creative/worldview/propose-resolutions", "世界观冲突-方案生成"),
        ("POST", "/api/creative/worldview/apply-resolution", "世界观冲突-应用方案"),

        # 9. 大决战时序交织编排仪
        ("GET", "/api/creative/battle/campaign/novel_1", "大决战-战役初始化"),
        ("POST", "/api/creative/battle/choreograph", "大决战-时序切片编排"),
        ("POST", "/api/creative/battle-choreographer/plan", "大决战-前端兼容别名"),
        ("POST", "/api/creative/battle/apply-outline", "大决战-回写大纲"),

        # 10. 伏笔长跨度休眠唤醒雷达
        ("GET", "/api/creative/dormant-radar/scan/novel_1", "伏笔雷达-扫描"),
        ("POST", "/api/creative/dormant-radar/adopt-micro-quake", "伏笔雷达-采纳微震"),

        # 11. 全书收官与商业评估
        ("GET", "/api/creative/culmination/audit/novel_1", "全书收官-收官审计"),
        ("GET", "/api/creative/culmination/latest/novel_1", "全书收官-获取最新评估"),

        # 12. 三层递进细纲蓝图
        ("GET", "/api/creative/three-tier-outline/novel_1", "三层大纲-获取蓝图"),
        ("GET", "/api/creative/three-tier-outline/verify/novel_1", "三层大纲-前端调用的校验端点"),
        ("POST", "/api/creative/three-tier-outline/breakdown-chunk", "三层大纲-智能分块端点"),
        ("POST", "/api/creative/three-tier-outline/save", "三层大纲-保存蓝图"),

        # 13. 平台预设下拉
        ("GET", "/api/creative/platform-presets", "平台预设-前端调用的获取预设"),
        ("POST", "/api/creative/platform-presets/apply", "平台预设-前端调用的应用预设"),

        # 14. 移动端网络信息
        ("GET", "/api/settings/mobile/ips", "移动端-前端调用的获取IP列表"),
        ("GET", "/api/settings/mobile/network", "移动端-后端原生的network端点"),

        # 15. 排行榜
        ("GET", "/api/ranking/platform-timestamps", "排行榜-前端调用的时间戳端点"),
        ("GET", "/api/v1/ranking/platform-timestamps", "排行榜-原生的时间戳端点"),
        ("GET", "/api/ranking/cross-platform-ip-entities", "排行榜-前端调用的跨平台实体"),
        ("GET", "/api/v1/ranking/cross-platform-ip-entities", "排行榜-原生的跨平台实体"),
        ("GET", "/api/ranking/macro-trend", "排行榜-前端调用的宏观趋势"),

        # 16. 硬件与显存
        ("GET", "/api/ollama/hardware-wizard", "显存调节-前端调用的hardware-wizard"),
        ("GET", "/api/hardware-wizard", "显存调节-原生的hardware-wizard"),
        ("POST", "/api/ollama/vram-budget", "显存调节-前端调用的vram-budget"),
        ("POST", "/api/vram-budget", "显存调节-原生的vram-budget"),

        # 17. 内置浏览器划词与元数据提取
        ("GET", "/api/browser/sessions/dummy_session/selection", "浏览器-划词提取"),
        ("GET", "/api/browser/sessions/dummy_session/novel-meta", "浏览器-番茄元数据提取"),
    ]

    print(f"\n开始极速路由匹配测试 (共 {len(test_targets)} 项)...")
    failed = []
    passed = []

    for method, path, desc in test_targets:
        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "headers": []
        }
        matched = False
        for route in app.router.routes:
            match, _ = route.matches(scope)
            if match == Match.FULL:
                matched = True
                break

        if matched:
            print(f"✅ [MATCHED] {desc} -> {method} {path}")
            passed.append((desc, method, path))
        else:
            print(f"❌ [404 NOT MATCHED] {desc} -> {method} {path}")
            failed.append((desc, method, path))

    print("\n" + "=" * 60)
    print(f"解析结果：共 {len(test_targets)} 项测试，成功匹配 {len(passed)} 项，404 未命中 {len(failed)} 项！")
    print("=" * 60)

    if failed:
        print("\n存在未匹配的路由:")
        for desc, m, p in failed:
            print(f"  • {desc}: {m} {p}")
        sys.exit(1)
    else:
        print("\n🎉 恭喜！所有近期闭环功能与端点已 100% 精准对齐后端路由，绝无 404！")

if __name__ == "__main__":
    asyncio.run(run_route_resolution_test())
