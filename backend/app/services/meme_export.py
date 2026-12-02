"""
梗库分析导出服务
支持格式：JSON、Excel/CSV、Markdown、TXT
"""
import json
import io
import csv
import logging
from typing import Dict, List, Optional, Literal
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

ExportFormat = Literal["json", "excel", "csv", "markdown", "txt"]


class MemeExportService:
    """梗库导出服务"""
    
    def export(
        self,
        analysis_data: Dict,
        format: ExportFormat,
        novel_id: str = "unknown"
    ) -> tuple[bytes, str, str]:
        """
        导出分析数据
        
        Args:
            analysis_data: 分析结果数据
            format: 导出格式
            novel_id: 小说ID
            
        Returns:
            (文件内容, 文件名, MIME类型)
        """
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = f"meme_analysis_{novel_id}_{timestamp}"
        
        if format == "json":
            return self._export_json(analysis_data, base_name)
        elif format == "excel" or format == "csv":
            return self._export_csv(analysis_data, base_name)
        elif format == "markdown":
            return self._export_markdown(analysis_data, base_name)
        elif format == "txt":
            return self._export_txt(analysis_data, base_name)
        else:
            raise ValueError(f"不支持的导出格式: {format}")
    
    def _export_json(self, data: Dict, base_name: str) -> tuple[bytes, str, str]:
        """导出为JSON"""
        content = json.dumps(data, ensure_ascii=False, indent=2)
        filename = f"{base_name}.json"
        return content.encode('utf-8'), filename, "application/json"
    
    def _export_csv(self, data: Dict, base_name: str) -> tuple[bytes, str, str]:
        """导出为CSV（多表格合并）"""
        output = io.StringIO()
        writer = csv.writer(output)
        
        # 1. 技法卡表
        writer.writerow(["=== 技法卡 ===", "", "", "", "", ""])
        writer.writerow(["名称", "分类", "使用频率", "置信度", "抽象模式", "应用指导"])
        
        technique_cards = data.get("technique_cards", [])
        if not technique_cards and data.get("meme_pipeline"):
            technique_cards = data.get("meme_pipeline", {}).get("technique_cards", [])
        
        for card in technique_cards:
            writer.writerow([
                card.get("name", ""),
                card.get("category", ""),
                card.get("usage_frequency", 0),
                card.get("confidence", 0),
                card.get("abstract_pattern", "")[:50],
                card.get("application_guide", "")[:50]
            ])
        
        writer.writerow([])
        
        # 2. 梗实例表
        writer.writerow(["=== 梗实例 ===", "", "", "", "", ""])
        writer.writerow(["名称", "分类", "引擎", "陈词滥调指数", "证据", "位置"])
        
        memes = data.get("memes", [])
        if not memes and data.get("meme_pipeline"):
            memes = data.get("meme_pipeline", {}).get("memes", [])
        
        for meme in memes[:100]:  # 限制数量
            writer.writerow([
                meme.get("meme_name", meme.get("name", "")),
                meme.get("category", ""),
                meme.get("engine", ""),
                meme.get("cliché_level", 0),
                meme.get("text_evidence", "")[:30],
                meme.get("source_location", "")
            ])
        
        writer.writerow([])
        
        # 3. 统计信息
        writer.writerow(["=== 统计信息 ===", ""])
        stats = data.get("statistics", {})
        if not stats and data.get("meme_pipeline"):
            stats = data.get("meme_pipeline", {}).get("statistics", {})
        
        for key, value in stats.items():
            if not isinstance(value, (list, dict)):
                writer.writerow([key, str(value)])
        
        writer.writerow([])
        
        # 4. 伏笔追踪
        writer.writerow(["=== 伏笔追踪 ===", "", "", "", ""])
        writer.writerow(["实体名称", "类型", "章节跨度", "状态", "事件数"])
        
        threads = data.get("thread_tracker", {}).get("threads", [])
        for thread in threads:
            writer.writerow([
                thread.get("entity_name", ""),
                thread.get("entity_type", ""),
                thread.get("chapter_span", 0),
                "已回收" if thread.get("is_closed") else "活跃中",
                len(thread.get("events", []))
            ])
        
        content = output.getvalue()
        filename = f"{base_name}.csv"
        return content.encode('utf-8-sig'), filename, "text/csv"
    
    def _export_markdown(self, data: Dict, base_name: str) -> tuple[bytes, str, str]:
        """导出为Markdown"""
        lines = []
        
        # 标题
        lines.append("# 梗库分析报告")
        lines.append(f"\n生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"小说ID: {data.get('novel_id', 'unknown')}")
        lines.append("\n---\n")
        
        # 1. 统计概览
        lines.append("## 📊 统计概览\n")
        stats = data.get("statistics", {})
        if not stats and data.get("meme_pipeline"):
            stats = data.get("meme_pipeline", {}).get("statistics", {})
        
        if stats:
            lines.append("| 指标 | 数值 |")
            lines.append("|------|------|")
            for key, value in stats.items():
                if not isinstance(value, (list, dict)):
                    lines.append(f"| {key} | {value} |")
            lines.append("")
        
        # 2. 技法卡
        lines.append("## 🎴 技法卡\n")
        technique_cards = data.get("technique_cards", [])
        if not technique_cards and data.get("meme_pipeline"):
            technique_cards = data.get("meme_pipeline", {}).get("technique_cards", [])
        
        for i, card in enumerate(technique_cards, 1):
            lines.append(f"### {i}. {card.get('name', '未知')}\n")
            lines.append(f"- **分类**: {card.get('category', '')}")
            lines.append(f"- **使用频率**: {card.get('usage_frequency', 0)}次")
            lines.append(f"- **置信度**: {card.get('confidence', 0)}")
            lines.append(f"- **抽象模式**: {card.get('abstract_pattern', '')}")
            if card.get('application_guide'):
                lines.append(f"- **应用指导**: {card.get('application_guide', '')}")
            lines.append("")
        
        # 3. 梗实例
        lines.append("## 🔍 梗实例\n")
        memes = data.get("memes", [])
        if not memes and data.get("meme_pipeline"):
            memes = data.get("meme_pipeline", {}).get("memes", [])
        
        lines.append("| 名称 | 分类 | 引擎 | 陈词滥调指数 |")
        lines.append("|------|------|------|--------------|")
        for meme in memes[:50]:
            name = meme.get("meme_name", meme.get("name", ""))
            category = meme.get("category", "")
            engine = meme.get("engine", "")
            cliche = "⭐" * meme.get("cliché_level", 1)
            lines.append(f"| {name} | {category} | {engine} | {cliche} |")
        lines.append("")
        
        # 4. 伏笔追踪
        threads = data.get("thread_tracker", {}).get("threads", [])
        if threads:
            lines.append("## 🔗 伏笔追踪\n")
            lines.append("| 实体 | 类型 | 章节跨度 | 状态 |")
            lines.append("|------|------|----------|------|")
            for thread in threads:
                name = thread.get("entity_name", "")
                etype = thread.get("entity_type", "")
                span = thread.get("chapter_span", 0)
                status = "✅ 已回收" if thread.get("is_closed") else "🔄 活跃中"
                lines.append(f"| {name} | {etype} | {span}章 | {status} |")
            lines.append("")
        
        content = "\n".join(lines)
        filename = f"{base_name}.md"
        return content.encode('utf-8'), filename, "text/markdown"
    
    def _export_txt(self, data: Dict, base_name: str) -> tuple[bytes, str, str]:
        """导出为纯文本"""
        lines = []
        
        lines.append("=" * 60)
        lines.append("梗库分析报告")
        lines.append("=" * 60)
        lines.append(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"小说ID: {data.get('novel_id', 'unknown')}")
        lines.append("")
        
        # 统计
        lines.append("-" * 40)
        lines.append("【统计信息】")
        lines.append("-" * 40)
        stats = data.get("statistics", {})
        if not stats and data.get("meme_pipeline"):
            stats = data.get("meme_pipeline", {}).get("statistics", {})
        for key, value in stats.items():
            if not isinstance(value, (list, dict)):
                lines.append(f"  {key}: {value}")
        lines.append("")
        
        # 技法卡
        lines.append("-" * 40)
        lines.append("【技法卡】")
        lines.append("-" * 40)
        technique_cards = data.get("technique_cards", [])
        if not technique_cards and data.get("meme_pipeline"):
            technique_cards = data.get("meme_pipeline", {}).get("technique_cards", [])
        
        for i, card in enumerate(technique_cards, 1):
            lines.append(f"\n[{i}] {card.get('name', '未知')}")
            lines.append(f"    分类: {card.get('category', '')}")
            lines.append(f"    频率: {card.get('usage_frequency', 0)}次")
            lines.append(f"    模式: {card.get('abstract_pattern', '')[:60]}...")
        lines.append("")
        
        # 梗实例
        lines.append("-" * 40)
        lines.append("【梗实例列表】")
        lines.append("-" * 40)
        memes = data.get("memes", [])
        if not memes and data.get("meme_pipeline"):
            memes = data.get("meme_pipeline", {}).get("memes", [])
        
        for meme in memes[:30]:
            name = meme.get("meme_name", meme.get("name", ""))
            category = meme.get("category", "")
            lines.append(f"  - [{category}] {name}")
        lines.append("")
        
        # 伏笔
        threads = data.get("thread_tracker", {}).get("threads", [])
        if threads:
            lines.append("-" * 40)
            lines.append("【伏笔追踪】")
            lines.append("-" * 40)
            for thread in threads:
                name = thread.get("entity_name", "")
                span = thread.get("chapter_span", 0)
                status = "已回收" if thread.get("is_closed") else "活跃中"
                lines.append(f"  - {name}: 跨越{span}章 ({status})")
            lines.append("")
        
        lines.append("=" * 60)
        lines.append("报告结束")
        lines.append("=" * 60)
        
        content = "\n".join(lines)
        filename = f"{base_name}.txt"
        return content.encode('utf-8'), filename, "text/plain"


# 便捷函数
def export_analysis(
    analysis_data: Dict,
    format: ExportFormat,
    novel_id: str = "unknown"
) -> tuple[bytes, str, str]:
    """便捷函数：导出分析结果"""
    service = MemeExportService()
    return service.export(analysis_data, format, novel_id)
