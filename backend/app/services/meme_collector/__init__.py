"""
热梗采集管道模块
提供从微博、百度、知乎等平台采集热门梗的采集器和流水线
"""

from .collectors import WeiboHotCollector, BaiduHotCollector, ZhihuHotCollector, close_shared_client
from .pipeline import HotMemePipeline

__all__ = [
    "WeiboHotCollector",
    "BaiduHotCollector",
    "ZhihuHotCollector",
    "HotMemePipeline",
    "close_shared_client",
]
