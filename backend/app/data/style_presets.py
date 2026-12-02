"""
风格预设包 - 从 Novel-Forge 移植
19种网络文学风格的叙事特征、语言特征、允许模式和禁用模式
"""

from typing import Dict, Any, List


# ========== 风格预设数据 ==========

STYLE_PRESETS: Dict[str, Dict[str, Any]] = {
    "minimalist": {
        "name": "极简",
        "description": "简洁有力，留白意境",
        "narrative_features": [
            "短句为主",
            "信息密度高",
            "留白给读者想象",
            "动作推进情节",
        ],
        "language_features": [
            "句子简短",
            "词汇精准",
            "少用形容词",
            "对话简洁",
        ],
        "allowed_patterns": [
            "短句",
            "留白",
            "动作描写",
            "简洁对话",
        ],
        "forbidden_patterns": [
            "长段心理描写",
            "冗长环境描写",
            "过度修辞",
            "解释性旁白",
        ],
        "keywords": ["简洁", "留白", "短句", "精准"],
    },
    
    "stream_of_consciousness": {
        "name": "意识流",
        "description": "内心独白，思维流动",
        "narrative_features": [
            "内心独白为主",
            "时间跳跃",
            "思维联想",
            "感官细节丰富",
        ],
        "language_features": [
            "长句",
            "断句",
            "省略号",
            "问句",
        ],
        "allowed_patterns": [
            "内心独白",
            "时间跳跃",
            "感官描写",
            "思维联想",
        ],
        "forbidden_patterns": [
            "线性叙事",
            "动作推进",
            "对话驱动",
            "清晰逻辑",
        ],
        "keywords": ["内心", "独白", "思维", "联想"],
    },
    
    "web_novel": {
        "name": "网文",
        "description": "节奏快，爽点密，钩子多",
        "narrative_features": [
            "节奏紧凑",
            "爽点密集",
            "钩子不断",
            "冲突直接",
        ],
        "language_features": [
            "句子短",
            "段落短",
            "对话多",
            "节奏快",
        ],
        "allowed_patterns": [
            "打脸逆袭",
            "扮猪吃虎",
            "金手指",
            "爽文套路",
        ],
        "forbidden_patterns": [
            "慢热",
            "心理描写过多",
            "环境描写过多",
            "节奏拖沓",
        ],
        "keywords": ["爽", "快", "逆袭", "打脸"],
    },
    
    "literary": {
        "name": "文学",
        "description": "语言优美，意境深远",
        "narrative_features": [
            "语言优美",
            "意境深远",
            "主题深刻",
            "人物立体",
        ],
        "language_features": [
            "修辞丰富",
            "意象独特",
            "节奏舒缓",
            "留白有致",
        ],
        "allowed_patterns": [
            "优美修辞",
            "意象描写",
            "主题探讨",
            "人物心理",
        ],
        "forbidden_patterns": [
            "套路化",
            "脸谱化",
            "快餐化",
            "商业化",
        ],
        "keywords": ["优美", "意境", "深刻", "文学"],
    },
    
    "suspense": {
        "name": "悬疑",
        "description": "悬念迭起，步步惊心",
        "narrative_features": [
            "悬念设置",
            "信息控制",
            "节奏把控",
            "反转设计",
        ],
        "language_features": [
            "短句",
            "断句",
            "省略号",
            "问句",
        ],
        "allowed_patterns": [
            "悬念",
            "伏笔",
            "反转",
            "误导",
        ],
        "forbidden_patterns": [
            "信息全透",
            "节奏平淡",
            "结局仓促",
            "线索隐藏",
        ],
        "keywords": ["悬念", "反转", "伏笔", "惊心"],
    },
    
    "romantic": {
        "name": "浪漫",
        "description": "情感细腻，唯美动人",
        "narrative_features": [
            "情感细腻",
            "氛围营造",
            "细节描写",
            "节奏舒缓",
        ],
        "language_features": [
            "修辞优美",
            "意象浪漫",
            "对话温柔",
            "情感丰富",
        ],
        "allowed_patterns": [
            "情感描写",
            "氛围营造",
            "细节刻画",
            "唯美场景",
        ],
        "forbidden_patterns": [
            "粗暴直接",
            "节奏过快",
            "情感堆砌",
            "俗套情节",
        ],
        "keywords": ["浪漫", "唯美", "细腻", "情感"],
    },
    
    "dark_humor": {
        "name": "黑色幽默",
        "description": "荒诞反差，笑中带泪",
        "narrative_features": [
            "荒诞反差",
            "严肃与滑稽并存",
            "讽刺意味",
            "悲喜交错",
        ],
        "language_features": [
            "冷静叙述荒诞",
            "反差性比喻",
            "轻描淡写严重事件",
            "黑色笑话",
        ],
        "allowed_patterns": [
            "荒诞反差",
            "冷幽默",
            "讽刺",
            "悲喜交错",
        ],
        "forbidden_patterns": [
            "纯搞笑不黑色",
            "只靠网络梗",
            "严肃死亡场景硬抖包袱",
            "低俗笑话",
        ],
        "keywords": ["荒诞", "反差", "讽刺", "黑色"],
    },
    
    "children": {
        "name": "儿童文学",
        "description": "简单纯净，寓教于乐",
        "narrative_features": [
            "主线简单清晰",
            "因果关系明确",
            "主题积极向上",
            "想象力丰富",
        ],
        "language_features": [
            "句子简短",
            "词汇简单",
            "避免抽象概念",
            "对话生动",
        ],
        "allowed_patterns": [
            "重复结构",
            "幻想元素",
            "动物/拟人角色",
            "教育意义",
        ],
        "forbidden_patterns": [
            "暴力血腥",
            "复杂政治隐喻",
            "过度黑暗",
            "说教味太重",
        ],
        "keywords": ["简单", "纯净", "想象", "教育"],
    },
    
    "classical_chinese": {
        "name": "古文",
        "description": "文言雅韵，古风盎然",
        "narrative_features": [
            "文言句式",
            "典故引用",
            "意境营造",
            "节奏舒缓",
        ],
        "language_features": [
            "文言词汇",
            "四字成语",
            "对仗工整",
            "意境深远",
        ],
        "allowed_patterns": [
            "文言句式",
            "典故引用",
            "对仗",
            "排比",
        ],
        "forbidden_patterns": [
            "现代网络用语",
            "口语化",
            "粗俗用语",
            "西化句式",
        ],
        "keywords": ["文言", "古风", "典雅", "意境"],
    },
    
    "scifi_hard": {
        "name": "硬科幻",
        "description": "科技严谨，逻辑自洽",
        "narrative_features": [
            "科技设定严谨",
            "逻辑自洽",
            "细节丰富",
            "思辨性强",
        ],
        "language_features": [
            "术语准确",
            "描写细致",
            "逻辑清晰",
            "论证充分",
        ],
        "allowed_patterns": [
            "科技描写",
            "逻辑论证",
            "细节刻画",
            "思辨探讨",
        ],
        "forbidden_patterns": [
            "科技万能",
            "设定崩坏",
            "逻辑跳跃",
            "情感泛滥",
        ],
        "keywords": ["科技", "严谨", "逻辑", "硬核"],
    },
    
    "scifi_soft": {
        "name": "软科幻",
        "description": "人文关怀，科技背景",
        "narrative_features": [
            "人文关怀",
            "科技为背景",
            "情感驱动",
            "主题深刻",
        ],
        "language_features": [
            "情感丰富",
            "描写细腻",
            "对话深刻",
            "意境深远",
        ],
        "allowed_patterns": [
            "情感描写",
            "人文探讨",
            "科技背景",
            "主题升华",
        ],
        "forbidden_patterns": [
            "科技堆砌",
            "设定复杂",
            "逻辑硬伤",
            "情感空洞",
        ],
        "keywords": ["人文", "情感", "科技", "深刻"],
    },
    
    "action": {
        "name": "动作",
        "description": "打斗精彩，节奏紧凑",
        "narrative_features": [
            "动作描写精彩",
            "节奏紧凑",
            "场面宏大",
            "细节丰富",
        ],
        "language_features": [
            "短句",
            "动词精准",
            "画面感强",
            "节奏快",
        ],
        "allowed_patterns": [
            "动作描写",
            "战斗场面",
            "紧张氛围",
            "细节刻画",
        ],
        "forbidden_patterns": [
            "动作模糊",
            "节奏拖沓",
            "心理描写过多",
            "对话过多",
        ],
        "keywords": ["动作", "战斗", "精彩", "紧凑"],
    },
    
    "slice_of_life": {
        "name": "日常",
        "description": "平淡真实，温暖治愈",
        "narrative_features": [
            "生活细节真实",
            "节奏舒缓",
            "情感温暖",
            "治愈系",
        ],
        "language_features": [
            "语言平实",
            "对话自然",
            "细节丰富",
            "情感细腻",
        ],
        "allowed_patterns": [
            "生活细节",
            "日常对话",
            "情感描写",
            "温暖场景",
        ],
        "forbidden_patterns": [
            "情节夸张",
            "冲突激烈",
            "节奏过快",
            "情感堆砌",
        ],
        "keywords": ["日常", "真实", "温暖", "治愈"],
    },
    
    "gothic": {
        "name": "哥特",
        "description": "阴暗神秘，恐怖浪漫",
        "narrative_features": [
            "氛围阴暗",
            "神秘感强",
            "恐怖与浪漫并存",
            "象征丰富",
        ],
        "language_features": [
            "修辞华丽",
            "意象阴暗",
            "节奏舒缓",
            "对话神秘",
        ],
        "allowed_patterns": [
            "氛围营造",
            "恐怖描写",
            "浪漫元素",
            "象征手法",
        ],
        "forbidden_patterns": [
            "明亮欢快",
            "轻松幽默",
            "现代感强",
            "逻辑清晰",
        ],
        "keywords": ["哥特", "阴暗", "神秘", "恐怖"],
    },
    
    "cyberpunk": {
        "name": "赛博朋克",
        "description": "高科技低生活，反乌托邦",
        "narrative_features": [
            "高科技低生活",
            "反乌托邦",
            "社会批判",
            "身份认同",
        ],
        "language_features": [
            "术语混搭",
            "句式碎片",
            "节奏快",
            "意象独特",
        ],
        "allowed_patterns": [
            "科技描写",
            "社会批判",
            "身份探讨",
            "赛博美学",
        ],
        "forbidden_patterns": [
            "乌托邦",
            "科技万能",
            "社会和谐",
            "结局圆满",
        ],
        "keywords": ["赛博", "朋克", "反乌托邦", "科技"],
    },
    
    "noir": {
        "name": "黑色电影",
        "description": "阴郁氛围，道德灰色",
        "narrative_features": [
            "阴郁氛围",
            "道德灰色",
            "命运无常",
            "城市阴暗面",
        ],
        "language_features": [
            "硬汉派",
            "比喻独特",
            "节奏舒缓",
            "内心独白",
        ],
        "allowed_patterns": [
            "氛围营造",
            "道德探讨",
            "命运思考",
            "城市描写",
        ],
        "forbidden_patterns": [
            "明亮欢快",
            "正义必胜",
            "善恶分明",
            "结局圆满",
        ],
        "keywords": ["黑色", "阴郁", "命运", "城市"],
    },
    
    "epistolary": {
        "name": "书信体",
        "description": "书信往来，情感真挚",
        "narrative_features": [
            "书信形式",
            "多视角",
            "情感真挚",
            "时间跨度大",
        ],
        "language_features": [
            "书信格式",
            "口语化",
            "情感丰富",
            "细节真实",
        ],
        "allowed_patterns": [
            "书信往来",
            "多视角",
            "情感表达",
            "时间跳跃",
        ],
        "forbidden_patterns": [
            "第三人称全知",
            "动作描写过多",
            "场景描写过多",
            "节奏过快",
        ],
        "keywords": ["书信", "信件", "情感", "真挚"],
    },
    
    "meta_fiction": {
        "name": "元小说",
        "description": "打破第四面墙，自我指涉",
        "narrative_features": [
            "打破第四面墙",
            "自我指涉",
            "虚构与现实交织",
            "实验性",
        ],
        "language_features": [
            "自反性",
            "戏谑",
            "解构",
            "创新",
        ],
        "allowed_patterns": [
            "第四面墙",
            "自我指涉",
            "虚构讨论",
            "实验叙事",
        ],
        "forbidden_patterns": [
            "传统叙事",
            "沉浸感",
            "角色真实",
            "情节连贯",
        ],
        "keywords": ["元小说", "自我", "指涉", "实验"],
    },
    
    "magical_realism": {
        "name": "魔幻现实主义",
        "description": "现实与魔幻交织，亦真亦幻",
        "narrative_features": [
            "现实与魔幻交织",
            "象征丰富",
            "时间循环",
            "记忆与遗忘",
        ],
        "language_features": [
            "描写细腻",
            "意象独特",
            "节奏舒缓",
            "诗意语言",
        ],
        "allowed_patterns": [
            "魔幻元素",
            "象征手法",
            "时间跳跃",
            "记忆描写",
        ],
        "forbidden_patterns": [
            "纯幻想",
            "硬科幻",
            "逻辑严谨",
            "节奏快",
        ],
        "keywords": ["魔幻", "现实", "象征", "魔幻现实"],
    },
}


def get_style_preset(style_key: str) -> Dict[str, Any]:
    """
    获取风格预设
    
    Args:
        style_key: 风格键名
        
    Returns:
        预设数据字典
    """
    return STYLE_PRESETS.get(style_key, {})


def list_all_styles() -> List[Dict[str, str]]:
    """
    列出所有风格预设
    
    Returns:
        预设列表 [{key, name, description}]
    """
    return [
        {
            "key": key,
            "name": preset["name"],
            "description": preset["description"]
        }
        for key, preset in STYLE_PRESETS.items()
    ]


def get_style_keywords(style_key: str) -> List[str]:
    """
    获取风格关键词
    
    Args:
        style_key: 风格键名
        
    Returns:
        关键词列表
    """
    preset = STYLE_PRESETS.get(style_key, {})
    return preset.get("keywords", [])
