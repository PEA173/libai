"""
题材预设包 - 从 Novel-Forge 移植
25种网络文学题材的核心要素、读者期待、常见冲突、角色原型和禁用模式
"""

from typing import Dict, Any, List


# ========== 题材预设数据 ==========

GENRE_PRESETS: Dict[str, Dict[str, Any]] = {
    "xianxia": {
        "name": "仙侠",
        "description": "修仙炼道，飞升成仙",
        "core_promises": [
            "修炼体系清晰有层次",
            "功法/法宝/丹药有代价和限制",
            "境界提升有合理铺垫",
            "宗门/势力有独特文化",
        ],
        "reader_expectations": [
            "前3章建立修炼体系",
            "每10-15章有境界提升",
            "战斗场面有策略性",
            "主角有独特优势但非无敌",
        ],
        "common_conflicts": [
            "修炼资源争夺",
            "宗门恩怨",
            "正邪对立",
            "天劫/心魔",
            "秘境探索",
        ],
        "character_archetypes": [
            "废柴逆袭",
            "天才陨落",
            "宗门弃徒",
            "散修独行",
            "转世重修",
        ],
        "genre_protections": [
            "防境界提升过快",
            "防功法万能化",
            "防主角无敌",
            "防配角工具人",
        ],
        "forbidden_patterns": [
            "无代价突破境界",
            "功法突然觉醒",
            "反派智商下线",
            "女主花瓶化",
        ],
        "keywords": ["修炼", "境界", "丹药", "法宝", "宗门", "飞升", "渡劫", "灵气"],
    },
    
    "wuxia": {
        "name": "武侠",
        "description": "江湖恩怨，侠义柔情",
        "core_promises": [
            "武功招式有来路",
            "江湖规则有逻辑",
            "侠义精神有体现",
            "门派特色鲜明",
        ],
        "reader_expectations": [
            "前5章建立江湖格局",
            "武功描写有画面感",
            "恩怨情仇有层次",
            "主角成长有过程",
        ],
        "common_conflicts": [
            "门派争斗",
            "武林秘籍争夺",
            "江湖恩怨",
            "正邪对决",
            "情义两难",
        ],
        "character_archetypes": [
            "侠之大者",
            "江湖浪子",
            "门派叛逆",
            "隐世高手",
            "亦正亦邪",
        ],
        "genre_protections": [
            "防武功玄幻化",
            "防江湖规则崩坏",
            "防侠义精神空洞",
            "防女性角色刻板",
        ],
        "forbidden_patterns": [
            "内力无限",
            "轻功飞行",
            "主角秒杀一切",
            "反派脸谱化",
        ],
        "keywords": ["江湖", "门派", "武功", "内力", "轻功", "侠义", "恩怨"],
    },
    
    "urban": {
        "name": "都市",
        "description": "现代都市，人间烟火",
        "core_promises": [
            "贴近现实的生活场景",
            "角色有真实的烦恼和追求",
            "社会关系有逻辑",
            "金手指有代价和限制",
        ],
        "reader_expectations": [
            "前3章建立主角处境",
            "情节有现实代入感",
            "角色有成长弧光",
            "节奏张弛有度",
        ],
        "common_conflicts": [
            "职场竞争",
            "家庭矛盾",
            "感情纠葛",
            "阶层冲突",
            "理想与现实",
        ],
        "character_archetypes": [
            "普通人的逆袭",
            "都市精英",
            "草根创业者",
            "职场新人",
            "家庭主妇/主夫",
        ],
        "genre_protections": [
            "防脱离现实",
            "防金手指过强",
            "防三观扭曲",
            "防狗血堆砌",
        ],
        "forbidden_patterns": [
            "无脑打脸",
            "后宫成群",
            "炫富无度",
            "暴力解决一切",
        ],
        "keywords": ["公司", "职场", "家庭", "房子", "车子", "股票", "创业"],
    },
    
    "romance": {
        "name": "言情",
        "description": "情感细腻，双向奔赴",
        "core_promises": [
            "感情发展有层次",
            "角色有独立人格",
            "冲突有现实基础",
            "HE/BE有铺垫",
        ],
        "reader_expectations": [
            "前5章建立CP感",
            "感情升温有过程",
            "虐心情节有度",
            "结局令人满意",
        ],
        "common_conflicts": [
            "误会与信任",
            "家庭反对",
            "第三者介入",
            "异地分离",
            "身份差距",
        ],
        "character_archetypes": [
            "温柔男主",
            "独立女主",
            "霸道总裁",
            "青梅竹马",
            "破镜重圆",
        ],
        "genre_protections": [
            "防圣母白莲",
            "防渣男洗白",
            "防为虐而虐",
            "防女性物化",
        ],
        "forbidden_patterns": [
            "强奸洗白",
            "女主无脑",
            "男主渣",
            "强行HE",
        ],
        "keywords": ["爱情", "喜欢", "心动", "告白", "婚礼", "分手", "复合"],
    },
    
    "scifi": {
        "name": "科幻",
        "description": "未来想象，科技探索",
        "core_promises": [
            "科技设定有逻辑",
            "世界观有深度",
            "硬核与故事平衡",
            "人性探讨有层次",
        ],
        "reader_expectations": [
            "前5章建立世界观",
            "科技描写有质感",
            "情节有思辨性",
            "结局有回味",
        ],
        "common_conflicts": [
            "人类vs外星",
            "AI觉醒",
            "资源争夺",
            "文明冲突",
            "伦理困境",
        ],
        "character_archetypes": [
            "科学家",
            "宇航员",
            "反抗者",
            "AI个体",
            "末日幸存者",
        ],
        "genre_protections": [
            "防设定崩坏",
            "防硬核过头",
            "防科技万能",
            "防人性探讨空洞",
        ],
        "forbidden_patterns": [
            "魔法冒充科技",
            "设定自相矛盾",
            "科技无代价",
            "外星人脸谱化",
        ],
        "keywords": ["科技", "宇宙", "星际", "AI", "基因", "量子", "时空"],
    },
    
    "apocalypse": {
        "name": "末世",
        "description": "生存挣扎，人性考验",
        "core_promises": [
            "资源稀缺性",
            "环境威胁真实",
            "人性考验深刻",
            "据点管理有逻辑",
        ],
        "reader_expectations": [
            "前3章建立规则",
            "每10-15章安全环境变化",
            "生存压力持续",
            "角色有真实反应",
        ],
        "common_conflicts": [
            "人物vs环境",
            "人物vs人物",
            "人物vs群体",
            "人物vs自我",
            "据点vs据点",
        ],
        "character_archetypes": [
            "普通幸存者",
            "末世老兵",
            "人性守护者",
            "暴君",
            "背叛者",
        ],
        "genre_protections": [
            "防资源松弛",
            "防末世日常化",
            "防安全堡垒永固",
            "防人性脸谱化",
        ],
        "forbidden_patterns": [
            "无限资源基地",
            "配角批量死亡",
            "反派单一化",
            "女性角色刻板化",
        ],
        "keywords": ["丧尸", "变异", "资源", "据点", "幸存者", "避难所"],
    },
    
    "game": {
        "name": "游戏/系统",
        "description": "虚拟世界，数据人生",
        "core_promises": [
            "系统规则清晰",
            "数值平衡合理",
            "游戏世界有深度",
            "现实与虚拟有交织",
        ],
        "reader_expectations": [
            "前3章建立系统规则",
            "升级有成就感",
            "PVP/PVE有策略",
            "主角有独特玩法",
        ],
        "common_conflicts": [
            "玩家vs玩家",
            "公会争霸",
            "副本挑战",
            "系统bug",
            "现实与游戏冲突",
        ],
        "character_archetypes": [
            "技术流大神",
            "运气型玩家",
            "商人型玩家",
            "PK狂人",
            "生活玩家",
        ],
        "genre_protections": [
            "防数值崩坏",
            "防系统万能",
            "防游戏无脑",
            "防现实线拖沓",
        ],
        "forbidden_patterns": [
            "主角永远第一",
            "系统开挂",
            "反派弱智",
            "游戏无代价",
        ],
        "keywords": ["等级", "技能", "装备", "副本", "公会", "系统", "任务"],
    },
    
    "history": {
        "name": "历史",
        "description": "朝堂江湖，历史风云",
        "core_promises": [
            "历史背景有考据",
            "人物有历史感",
            "权谋有逻辑",
            "时代氛围有还原",
        ],
        "reader_expectations": [
            "前5章建立时代背景",
            "人物言行符合时代",
            "权谋斗争有层次",
            "历史事件有融入",
        ],
        "common_conflicts": [
            "朝堂争斗",
            "战场厮杀",
            "宫廷阴谋",
            "江湖与庙堂",
            "改革与保守",
        ],
        "character_archetypes": [
            "帝王",
            "谋士",
            "武将",
            "江湖侠客",
            "商贾",
        ],
        "genre_protections": [
            "防历史虚无",
            "防人物穿越感",
            "防权谋儿戏",
            "防现代词汇",
        ],
        "forbidden_patterns": [
            "主角光环过强",
            "历史人物丑化",
            "穿越者万能",
            "时代错乱",
        ],
        "keywords": ["朝廷", "皇帝", "大臣", "将军", "江湖", "江湖", "武林"],
    },
    
    "detective": {
        "name": "悬疑/推理",
        "description": "迷雾重重，真相只有一个",
        "core_promises": [
            "线索公平呈现",
            "推理有逻辑",
            "真相有意外性",
            "氛围有代入感",
        ],
        "reader_expectations": [
            "前3章建立谜题",
            "线索不藏不掖",
            "推理有参与感",
            "结局有反转",
        ],
        "common_conflicts": [
            "侦探vs凶手",
            "真相vs谎言",
            "正义vs法律",
            "记忆vs现实",
            "信任vs背叛",
        ],
        "character_archetypes": [
            "天才侦探",
            "糊涂警察",
            "完美罪犯",
            "关键证人",
            "幕后黑手",
        ],
        "genre_protections": [
            "防线索隐藏",
            "防推理跳跃",
            "防凶手脸谱化",
            "防真相强塞",
        ],
        "forbidden_patterns": [
            "凶手随机",
            "线索后加",
            "推理开挂",
            "真相无逻辑",
        ],
        "keywords": ["线索", "推理", "真相", "嫌疑人", "证据", "动机", "不在场证明"],
    },
    
    "horror": {
        "name": "恐怖/惊悚",
        "description": "恐惧蔓延，心跳加速",
        "core_promises": [
            "恐惧氛围有层次",
            "威胁有真实感",
            "角色有真实反应",
            "结局有余韵",
        ],
        "reader_expectations": [
            "前3章建立恐惧源",
            "恐惧有递进",
            "角色有成长",
            "结局有解脱或绝望",
        ],
        "common_conflicts": [
            "人物vs恐怖源",
            "人物vs恐惧",
            "人物vs人性",
            "人物vs命运",
            "人物vs未知",
        ],
        "character_archetypes": [
            "普通幸存者",
            "恐惧克服者",
            "真相探索者",
            "恐怖源头",
            "旁观者",
        ],
        "genre_protections": [
            "防恐惧廉价化",
            "防jump scare堆砌",
            "防人性探讨空洞",
            "防结局烂尾",
        ],
        "forbidden_patterns": [
            "恐惧无逻辑",
            "角色降智",
            "结局强行解释",
            "恐怖元素堆砌",
        ],
        "keywords": ["恐惧", "黑暗", "诡异", "噩梦", "鬼魂", "诅咒", "灵异"],
    },
    
    "comedy": {
        "name": "搞笑/轻松",
        "description": "笑料不断，轻松愉快",
        "core_promises": [
            "幽默是驱动力而非点缀",
            "笑料源于角色和情境",
            "角色有可爱之处",
            "轻松但不无脑",
        ],
        "reader_expectations": [
            "第一个有效笑点在3章内",
            "喜剧基调明确",
            "笑点有创意",
            "角色有成长",
        ],
        "common_conflicts": [
            "角色与情境错位",
            "预期与现实反差",
            "角色相互吐槽",
            "误会与巧合",
        ],
        "character_archetypes": [
            "倒霉主角",
            "吐槽役",
            "天然呆",
            "傲娇",
            "靠谱/不靠谱长辈",
        ],
        "genre_protections": [
            "防笑料复制网络段子",
            "防笑点密度失调",
            "防为笑牺牲角色",
            "防低俗下流",
        ],
        "forbidden_patterns": [
            "复制网络段子",
            "搞笑桥段即插即用",
            "角色降智",
            "同一梗无限重复",
        ],
        "keywords": ["搞笑", "吐槽", "段子", "梗", "沙雕", "欢乐"],
    },
    
    "xuanhuan": {
        "name": "玄幻",
        "description": "东方玄幻，热血战斗",
        "core_promises": [
            "修炼体系有创意",
            "战斗场面有画面感",
            "世界观有深度",
            "主角成长有弧光",
        ],
        "reader_expectations": [
            "前3章建立修炼体系",
            "战斗有策略性",
            "反派有智商",
            "主角有独特优势",
        ],
        "common_conflicts": [
            "资源争夺",
            "势力对抗",
            "种族冲突",
            "天道压制",
            "心魔考验",
        ],
        "character_archetypes": [
            "废柴逆袭",
            "天才少年",
            "老怪物",
            "反派Boss",
            "忠犬伙伴",
        ],
        "genre_protections": [
            "防境界崩坏",
            "防战斗无脑",
            "防配角工具人",
            "防剧情套路",
        ],
        "forbidden_patterns": [
            "主角无敌",
            "反派弱智",
            "境界跳跃",
            "战斗描写水",
        ],
        "keywords": ["修炼", "境界", "功法", "血脉", "天赋", "战斗", "突破"],
    },
    
    "tuanai": {
        "name": "团宠",
        "description": "全员宠爱，温暖治愈",
        "core_promises": [
            "宠爱有层次不重复",
            "角色有独立人格",
            "冲突有现实基础",
            "温暖但不圣母",
        ],
        "reader_expectations": [
            "前3章建立被宠原因",
            "宠爱方式有创意",
            "角色有成长",
            "结局圆满",
        ],
        "common_conflicts": [
            "外部威胁",
            "误会与信任",
            "成长与独立",
            "家庭矛盾",
        ],
        "character_archetypes": [
            "团宠主角",
            "霸道哥哥",
            "温柔姐姐",
            "护短长辈",
            "忠犬伙伴",
        ],
        "genre_protections": [
            "防宠爱过度",
            "防角色扁平",
            "防冲突无脑",
            "防三观歪曲",
        ],
        "forbidden_patterns": [
            "主角无脑",
            "宠爱无逻辑",
            "反派脸谱化",
            "结局强行HE",
        ],
        "keywords": ["宠爱", "保护", "家人", "温暖", "治愈", "团宠"],
    },
    
    "fan_writing": {
        "name": "同人",
        "description": "二次创作，角色衍生",
        "core_promises": [
            "尊重原作角色",
            "世界观有延续",
            "新剧情有逻辑",
            "OOC有度",
        ],
        "reader_expectations": [
            "角色性格符合原作",
            "新剧情有创意",
            "原作元素有呼应",
            "不崩原作设定",
        ],
        "common_conflicts": [
            "原作角色vs原创角色",
            "原作剧情vs新剧情",
            "OOC争议",
            "CP争议",
        ],
        "character_archetypes": [
            "原作主角",
            "原作配角",
            "原创角色",
            "反派",
            "路人",
        ],
        "genre_protections": [
            "防角色OOC",
            "防设定崩坏",
            "防抄袭争议",
            "防CP强拆",
        ],
        "forbidden_patterns": [
            "角色完全OOC",
            "设定自相矛盾",
            "抄袭原作",
            "强行拆CP",
        ],
        "keywords": ["原作", "角色", "OOC", "CP", "二次创作", "同人"],
    },
    
    "short_video": {
        "name": "短剧/短视频",
        "description": "节奏快，冲突强，反转多",
        "core_promises": [
            "节奏紧凑不拖沓",
            "冲突直接不绕弯",
            "反转有意外性",
            "爽感有层次",
        ],
        "reader_expectations": [
            "前1分钟建立冲突",
            "每30秒有钩子",
            "反转有逻辑",
            "结局有爽感",
        ],
        "common_conflicts": [
            "身份反转",
            "打脸逆袭",
            "误会与真相",
            "复仇与原谅",
        ],
        "character_archetypes": [
            "隐藏大佬",
            "扮猪吃虎",
            "恶毒配角",
            "忠犬跟班",
            "路人甲",
        ],
        "genre_protections": [
            "防节奏拖沓",
            "防反转无逻辑",
            "防角色工具化",
            "防三观歪曲",
        ],
        "forbidden_patterns": [
            "节奏慢热",
            "反转强行",
            "角色降智",
            "结局烂尾",
        ],
        "keywords": ["反转", "打脸", "逆袭", "隐藏", "身份", "复仇"],
    },
    
    "mecha": {
        "name": "机甲/军事",
        "description": "钢铁洪流，热血战场",
        "core_promises": [
            "机甲设定有逻辑",
            "战斗有策略性",
            "军事规则有依据",
            "角色有成长",
        ],
        "reader_expectations": [
            "前3章建立世界观",
            "机甲战斗有画面感",
            "战术有深度",
            "角色有成长弧光",
        ],
        "common_conflicts": [
            "国家间战争",
            "种族冲突",
            "资源争夺",
            "内部叛乱",
            "外部威胁",
        ],
        "character_archetypes": [
            "王牌机师",
            "战术天才",
            "后勤专家",
            "政治家",
            "普通士兵",
        ],
        "genre_protections": [
            "防机甲万能",
            "防战斗无脑",
            "防政治儿戏",
            "防角色脸谱化",
        ],
        "forbidden_patterns": [
            "主角光环过强",
            "反派弱智",
            "战斗无代价",
            "政治无逻辑",
        ],
        "keywords": ["机甲", "战斗", "战场", "战术", "舰队", "机师"],
    },
    
    "sports": {
        "name": "体育/竞技",
        "description": "赛场拼搏，荣耀之路",
        "core_promises": [
            "竞技规则真实",
            "训练有过程",
            "比赛有悬念",
            "团队有默契",
        ],
        "reader_expectations": [
            "前3章建立目标",
            "训练有细节",
            "比赛有画面感",
            "结局有荣耀",
        ],
        "common_conflicts": [
            "个人vs团队",
            "伤病与康复",
            "对手与朋友",
            "退役与坚持",
            "荣誉与代价",
        ],
        "character_archetypes": [
            "天才新人",
            "老将",
            "教练",
            "对手",
            "经纪人",
        ],
        "genre_protections": [
            "防比赛无悬念",
            "防训练一笔带过",
            "防伤病无代价",
            "防结局烂尾",
        ],
        "forbidden_patterns": [
            "主角永远赢",
            "反派无脑",
            "训练无细节",
            "比赛无策略",
        ],
        "keywords": ["比赛", "训练", "冠军", "对手", "团队", "伤病"],
    },
    
    "daily_life": {
        "name": "日常/生活",
        "description": "平凡生活，温暖治愈",
        "core_promises": [
            "生活细节真实",
            "角色有温度",
            "节奏舒缓不拖沓",
            "治愈但不圣母",
        ],
        "reader_expectations": [
            "前3章建立生活场景",
            "角色有真实感",
            "情节有温暖感",
            "结局有希望",
        ],
        "common_conflicts": [
            "生活琐事",
            "人际关系",
            "成长烦恼",
            "家庭矛盾",
            "工作压力",
        ],
        "character_archetypes": [
            "普通人",
            "邻家女孩/男孩",
            "暖心朋友",
            "唠叨长辈",
            "治愈系角色",
        ],
        "genre_protections": [
            "防情节拖沓",
            "防角色无趣",
            "防冲突无意义",
            "防结局烂尾",
        ],
        "forbidden_patterns": [
            "情节无聊",
            "角色无特色",
            "冲突无逻辑",
            "结局强行HE",
        ],
        "keywords": ["生活", "日常", "温暖", "治愈", "朋友", "家人"],
    },
    
    "martial_arts_fantasy": {
        "name": "高武",
        "description": "高武世界，热血战斗",
        "core_promises": [
            "武力体系清晰",
            "战斗有画面感",
            "势力格局有逻辑",
            "主角成长有弧光",
        ],
        "reader_expectations": [
            "前3章建立武力体系",
            "战斗有策略性",
            "反派有智商",
            "主角有独特优势",
        ],
        "common_conflicts": [
            "势力争夺",
            "资源竞争",
            "种族冲突",
            "天道压制",
            "心魔考验",
        ],
        "character_archetypes": [
            "废柴逆袭",
            "天才少年",
            "武道宗师",
            "反派Boss",
            "忠犬伙伴",
        ],
        "genre_protections": [
            "防武力崩坏",
            "防战斗无脑",
            "防配角工具人",
            "防剧情套路",
        ],
        "forbidden_patterns": [
            "主角无敌",
            "反派弱智",
            "武力跳跃",
            "战斗描写水",
        ],
        "keywords": ["武力", "战斗", "修炼", "突破", "强者", "宗师"],
    },
    
    "infinite_flow": {
        "name": "无限流",
        "description": "副本闯关，生死考验",
        "core_promises": [
            "副本设计有创意",
            "规则清晰有逻辑",
            "角色有真实反应",
            "团队配合有策略",
        ],
        "reader_expectations": [
            "前3章建立规则",
            "副本有新意",
            "角色有成长",
            "结局有反转",
        ],
        "common_conflicts": [
            "玩家vs副本",
            "玩家vs玩家",
            "玩家vs系统",
            "信任与背叛",
            "生存与道德",
        ],
        "character_archetypes": [
            "智谋型主角",
            "武力型队友",
            "辅助型队友",
            "反派玩家",
            "NPC",
        ],
        "genre_protections": [
            "防副本重复",
            "防规则崩坏",
            "防角色工具化",
            "防结局烂尾",
        ],
        "forbidden_patterns": [
            "主角永远赢",
            "副本无新意",
            "角色无个性",
            "结局强行解释",
        ],
        "keywords": ["副本", "规则", "闯关", "玩家", "系统", "奖励"],
    },
    
    "rebirth": {
        "name": "重生/穿越",
        "description": "时光倒流，逆袭人生",
        "core_promises": [
            "重生优势有代价",
            "蝴蝶效应有逻辑",
            "角色有成长",
            "历史/未来有延续",
        ],
        "reader_expectations": [
            "前3章建立重生设定",
            "重生优势有体现",
            "蝴蝶效应有发展",
            "结局有满足感",
        ],
        "common_conflicts": [
            "前世vs今生",
            "复仇vs原谅",
            "爱情vs利益",
            "命运vs选择",
        ],
        "character_archetypes": [
            "重生者",
            "前世仇人",
            "今世爱人",
            "忠犬跟班",
            "幕后黑手",
        ],
        "genre_protections": [
            "防重生万能",
            "防蝴蝶效应失控",
            "防角色OOC",
            "防历史虚无",
        ],
        "forbidden_patterns": [
            "主角无敌",
            "反派弱智",
            "历史随意改",
            "结局烂尾",
        ],
        "keywords": ["重生", "穿越", "前世", "今生", "逆袭", "复仇"],
    },
    
    "system": {
        "name": "系统文",
        "description": "系统在手，天下我有",
        "core_promises": [
            "系统规则清晰",
            "任务有逻辑",
            "奖励有层次",
            "系统有代价",
        ],
        "reader_expectations": [
            "前3章建立系统规则",
            "任务有创意",
            "奖励有吸引力",
            "系统有反转",
        ],
        "common_conflicts": [
            "主角vs系统",
            "主角vs任务",
            "主角vs其他系统者",
            "系统bug",
            "系统阴谋",
        ],
        "character_archetypes": [
            "系统宿主",
            "系统精灵",
            "其他系统者",
            "反派",
            "路人",
        ],
        "genre_protections": [
            "防系统万能",
            "防任务重复",
            "防奖励崩坏",
            "防系统无脑",
        ],
        "forbidden_patterns": [
            "主角无敌",
            "系统开挂",
            "任务无难度",
            "结局烂尾",
        ],
        "keywords": ["系统", "任务", "奖励", "升级", "签到", "抽奖"],
    },
    
    "cultivation_female": {
        "name": "女频修仙",
        "description": "女修仙途，独立自强",
        "core_promises": [
            "女主有独立人格",
            "修炼有代价",
            "感情线有层次",
            "女性友谊有体现",
        ],
        "reader_expectations": [
            "前3章建立女主处境",
            "女主有成长",
            "感情有铺垫",
            "结局有满足感",
        ],
        "common_conflicts": [
            "修炼资源争夺",
            "宗门恩怨",
            "感情纠葛",
            "性别歧视",
            "天劫考验",
        ],
        "character_archetypes": [
            "独立女修",
            "天才女主",
            "宗门弃徒",
            "散修独行",
            "转世重修",
        ],
        "genre_protections": [
            "防女主花瓶",
            "防感情线拖沓",
            "防女性刻板化",
            "防修炼无代价",
        ],
        "forbidden_patterns": [
            "女主无脑",
            "男主万能",
            "女性互撕",
            "结局强行HE",
        ],
        "keywords": ["修仙", "女修", "宗门", "灵根", "功法", "丹药"],
    },
    
    "military": {
        "name": "军事",
        "description": "铁血军魂，保家卫国",
        "core_promises": [
            "军事规则真实",
            "战斗有策略性",
            "角色有血性",
            "团队有默契",
        ],
        "reader_expectations": [
            "前3章建立背景",
            "战斗有画面感",
            "角色有成长",
            "结局有荣耀",
        ],
        "common_conflicts": [
            "国家间战争",
            "内部叛乱",
            "恐怖袭击",
            "间谍战",
            "军阀割据",
        ],
        "character_archetypes": [
            "特种兵",
            "指挥官",
            "情报员",
            "新兵",
            "老兵",
        ],
        "genre_protections": [
            "防战斗无脑",
            "防武器万能",
            "防角色脸谱化",
            "防政治儿戏",
        ],
        "forbidden_patterns": [
            "主角无敌",
            "反派弱智",
            "战斗无代价",
            "政治无逻辑",
        ],
        "keywords": ["军队", "战斗", "战术", "武器", "战场", "军衔"],
    },
    
    "supernatural": {
        "name": "灵异/超自然",
        "description": "灵异事件，超自然力量",
        "core_promises": [
            "灵异设定有逻辑",
            "恐惧氛围有层次",
            "角色有真实反应",
            "真相有意外性",
        ],
        "reader_expectations": [
            "前3章建立恐惧源",
            "恐惧有递进",
            "角色有成长",
            "结局有余韵",
        ],
        "common_conflicts": [
            "人物vs灵异",
            "人物vs超自然",
            "人物vs恐惧",
            "人物vs真相",
            "人物vs命运",
        ],
        "character_archetypes": [
            "灵异爱好者",
            "恐惧克服者",
            "真相探索者",
            "灵异源头",
            "旁观者",
        ],
        "genre_protections": [
            "防恐惧廉价化",
            "防灵异无逻辑",
            "防角色降智",
            "防结局烂尾",
        ],
        "forbidden_patterns": [
            "恐惧无逻辑",
            "角色降智",
            "结局强行解释",
            "灵异元素堆砌",
        ],
        "keywords": ["灵异", "鬼魂", "诅咒", "噩梦", "超自然", "灵媒"],
    },
    
    "time_travel": {
        "name": "时空旅行",
        "description": "穿越时空，改变命运",
        "core_promises": [
            "时间规则清晰",
            "蝴蝶效应有逻辑",
            "历史/未来有延续",
            "角色有成长",
        ],
        "reader_expectations": [
            "前3章建立时间规则",
            "蝴蝶效应有发展",
            "历史/未来有细节",
            "结局有满足感",
        ],
        "common_conflicts": [
            "时间悖论",
            "历史改变",
            "未来危机",
            "身份认同",
            "命运vs选择",
        ],
        "character_archetypes": [
            "时间旅行者",
            "历史人物",
            "未来人",
            "时间警察",
            "幕后黑手",
        ],
        "genre_protections": [
            "防时间线混乱",
            "防蝴蝶效应失控",
            "防历史虚无",
            "防角色OOC",
        ],
        "forbidden_patterns": [
            "时间规则随意改",
            "历史随意改",
            "角色无成长",
            "结局烂尾",
        ],
        "keywords": ["时间", "穿越", "时空", "历史", "未来", "悖论"],
    },
}


def get_genre_preset(genre_key: str) -> Dict[str, Any]:
    """
    获取题材预设
    
    Args:
        genre_key: 题材键名
        
    Returns:
        预设数据字典
    """
    return GENRE_PRESETS.get(genre_key, {})


def list_all_genres() -> List[Dict[str, str]]:
    """
    列出所有题材预设
    
    Returns:
        预设列表 [{key, name, description}]
    """
    return [
        {
            "key": key,
            "name": preset["name"],
            "description": preset["description"]
        }
        for key, preset in GENRE_PRESETS.items()
    ]


def get_genre_keywords(genre_key: str) -> List[str]:
    """
    获取题材关键词
    
    Args:
        genre_key: 题材键名
        
    Returns:
        关键词列表
    """
    preset = GENRE_PRESETS.get(genre_key, {})
    return preset.get("keywords", [])
