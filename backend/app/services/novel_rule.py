"""
novel_rule.py - 小说书源规则 Pydantic 模型

定义通用书源规则的数据结构，同时支持原生格式和 Legado 格式导入。
所有 JSONB 读写均通过 Pydantic 强校验。
"""

from typing import Optional
from pydantic import BaseModel, Field, field_validator


class NovelRule(BaseModel):
    """
    小说书源规则定义。

    规则表达式语法（与 any-reader 兼容）：
    - @css:selector@attr   → CSS 选择器（@text/@href/@src 等后缀）
    - @xpath://expression   → XPath 表达式
    - @json:$.path          → JSONPath
    - @js:code              → JavaScript 脚本（quickjs 沙箱）
    - @regexp:pattern       → 正则提取

    链式操作符：
    - rule1 && rule2        → 合并所有结果
    - rule1 || rule2        → 取第一个非空结果
    - rule##regex##replace  → 正则替换

    模板变量：
    - {{rule}}              → 嵌套规则求值
    - $keyword / $page      → URL 变量替换
    """

    # ── 基础信息 ──
    id: str = Field(default="", description="唯一标识（UUID 或自定义）")
    name: str = Field(default="", description="书源名称")
    host: str = Field(default="", description="站点域名（如 https://www.example.com）")
    group: str = Field(default="默认分组", description="书源分组")
    author: str = Field(default="", description="书源作者")
    enabled: bool = Field(default=True, description="是否启用")
    sort_order: int = Field(default=0, description="排序权重")

    @field_validator("host", mode="before")
    @classmethod
    def _clean_host(cls, v: str) -> str:
        """清理 host 字段：去除 Legado 注释标记 ## 及尾部斜杠"""
        if not v or not isinstance(v, str):
            return ""
        # 去除 Legado 注释: https://example.com##注释 → https://example.com
        v = v.split("##")[0].strip()
        # 去除尾部斜杠
        v = v.rstrip("/")
        return v

    # ── 请求配置 ──
    user_agent: str = Field(
        default="",
        description="自定义 User-Agent（空则使用默认）",
    )
    headers: str = Field(
        default="{}",
        description="额外请求头（JSON 字符串）",
    )
    encoding: str = Field(
        default="",
        description="页面编码（空则自动检测，常见: utf-8, gbk, gb2312）",
    )
    request_interval: float = Field(
        default=1.0,
        ge=0.1,
        le=30.0,
        description="请求间隔（秒），防止触发站点速率限制。不同站点限制不同，建议 1~5 秒",
    )

    # ── 搜索 ──
    enable_search: bool = Field(default=True, description="是否启用搜索")
    search_url: str = Field(
        default="",
        description="搜索 URL 模板，支持 $keyword / $page 变量",
    )
    search_list: str = Field(default="", description="搜索结果列表选择器")
    search_name: str = Field(default="", description="书名提取规则")
    search_author: str = Field(default="", description="作者提取规则")
    search_cover: str = Field(default="", description="封面提取规则")
    search_intro: str = Field(default="", description="简介提取规则")
    search_chapter: str = Field(default="", description="最新章节提取规则")
    search_book_url: str = Field(default="", description="书籍 URL 提取规则")
    search_result_url: str = Field(default="", description="搜索结果 URL 后处理规则")

    # ── 书籍信息 ──
    book_info_url: str = Field(
        default="",
        description="书籍信息页 URL（空则使用搜索返回的 URL）",
    )
    book_name: str = Field(default="", description="书名提取规则")
    book_author: str = Field(default="", description="作者提取规则")
    book_cover: str = Field(default="", description="封面提取规则")
    book_intro: str = Field(default="", description="简介提取规则")
    book_status: str = Field(default="", description="状态提取规则（连载/完结）")
    book_word_count: str = Field(default="", description="字数提取规则")

    # ── 目录 ──
    toc_url: str = Field(
        default="",
        description="目录页 URL（空则使用书籍信息页 URL）",
    )
    toc_list: str = Field(default="", description="章节列表选择器")
    toc_name: str = Field(default="", description="章节名提取规则")
    toc_chapter_url: str = Field(default="", description="章节 URL 提取规则")
    toc_next_page: str = Field(default="", description="目录下一页 URL 规则")

    # ── 正文 ──
    content_items: str = Field(default="", description="正文内容提取规则")
    content_next_page: str = Field(default="", description="正文下一页 URL 规则")
    content_replace: str = Field(
        default="",
        description="正文替换规则（每行一条: regex##replacement）",
    )

    # ── 元数据 ──
    source_type: str = Field(default="rule", description="书源类型: rule=规则书源, api=API书源")
    api_key: str = Field(default="", description="API 书源密钥（source_type=api 时使用）")
    create_time: str = Field(default="", description="创建时间")
    update_time: str = Field(default="", description="更新时间")
    last_check_time: str = Field(default="", description="最后可用性检查时间")
    check_status: str = Field(default="", description="检查状态: ok / failed / empty")

    class Config:
        json_schema_extra = {
            "example": {
                "id": "example-001",
                "name": "示例书源",
                "host": "https://www.example.com",
                "search_url": "https://www.example.com/search?q=$keyword&page=$page",
                "search_list": "@css:.book-list .book-item",
                "search_name": "@css:.book-title@text",
                "search_author": "@css:.author@text",
                "search_book_url": "@css:a@href",
                "toc_list": "@css:.chapter-list li",
                "toc_name": "@css:a@text",
                "toc_chapter_url": "@css:a@href",
                "content_items": "@css:#content@textNodes",
            }
        }


class NovelRuleImportResult(BaseModel):
    """书源导入结果"""
    success: bool
    total: int = 0
    imported: int = 0
    failed: int = 0
    errors: list[str] = Field(default_factory=list)
    rule_ids: list[str] = Field(default_factory=list)


class NovelRuleSearchResult(BaseModel):
    """单条搜索结果"""
    title: str = ""
    author: str = ""
    url: str = ""
    cover: str = ""
    intro: str = ""
    latest_chapter: str = ""
    source_name: str = ""


class NovelRuleChapterItem(BaseModel):
    """单条章节目录"""
    title: str = ""
    url: str = ""
