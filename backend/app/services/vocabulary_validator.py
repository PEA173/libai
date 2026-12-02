"""
V20.2: 词汇级解密验证器

只检测书名（不检测作者名，因为作者名不需要遵循词汇逻辑）。

核心原理：
1. 对书名进行 jieba 分词
2. 检查每个多字词是否为合法汉语词汇（在 jieba 词典 + 网文词汇表中）
3. 不合法的词 → 逐字尝试替换，找到能形成合法词汇的修正
4. 混淆字符对表是修正候选来源之一，不是唯一的触发条件

例如：
  "护十" → 不是合法词汇 → 尝试替换 "十"→"士" → "护士" ✓ 合法 → 标记
  "骑十" → 不是合法词汇 → 尝试替换 "十"→"士" → "骑士" ✓ 合法 → 标记
"""

import logging
import re
from typing import List, Dict, Set, Tuple, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models import BookInfo

logger = logging.getLogger(__name__)

# ============================================================
# 易混淆字符对表（PUA字体容易映射错误的字符对）
# 这是修正候选来源，不是触发条件
# ============================================================

_CONFUSABLE_PAIRS: List[Tuple[str, str]] = [
    # === 笔画差异极小，PUA字体最易混淆 ===
    ("十", "士"),
    ("十", "尸"),   # 僵尸↔僵十
    ("干", "于"),
    ("干", "千"),   # 千万↔干万
    ("已", "己"),
    ("人", "入"),
    ("大", "太"),
    ("日", "目"),
    ("土", "士"),
    ("土", "士"),   # 重复，保留
    ("未", "末"),
    ("王", "玉"),
    ("午", "牛"),
    ("鸟", "乌"),
    ("刀", "刁"),
    ("天", "夫"),   # 夫人↔天人
    ("天", "无"),   # 无敌↔天敌
    ("开", "关"),   # 开关
    ("贝", "见"),   # 看见↔看贝
    ("厂", "广"),   # 广大↔厂大
    ("九", "丸"),   # 丸子↔九子
    ("尤", "龙"),   # 龙↔尤
    ("犬", "大"),   # 犬↔大
    ("古", "占"),   # 占据↔古据
    ("石", "右"),   # 右边↔石边
    ("左", "在"),   # 存在↔存左
    # === 笔画差异稍大，但在特定字体中仍可能混淆 ===
    ("问", "间"),
    ("名", "各"),
    ("处", "外"),
    ("全", "金"),
    ("由", "申"),
    ("旦", "且"),
    ("侯", "候"),
    ("历", "厉"),
    ("拨", "拔"),
    ("折", "拆"),
    ("崇", "祟"),
    ("暑", "署"),
    ("辩", "辨"),
    ("壁", "璧"),
    ("避", "僻"),
    ("傅", "博"),
    ("裁", "载"),
    ("竞", "竟"),
    ("蓝", "篮"),
    ("洛", "落"),
    ("摩", "磨"),
    ("梁", "粱"),
    ("粟", "栗"),
    ("籍", "藉"),
    ("蓬", "篷"),
    ("晴", "睛"),
    ("狠", "狼"),
    ("很", "恨"),
    ("旧", "归"),
    ("园", "圆"),
    ("厉", "励"),
    ("竿", "竽"),
    ("格", "革"),
    ("药", "约"),
    ("坐", "座"),
    ("做", "作"),
    ("像", "象"),
    ("带", "戴"),
    ("度", "渡"),
    ("慢", "漫"),
    ("燥", "躁"),
    ("燥", "澡"),
    # === 扩展：更多易混淆字符 ===
    ("千", "干"),   # 干万↔千万
    ("万", "方"),   # 方向↔万向
    ("白", "百"),   # 百万↔白万
    ("白", "自"),   # 自己↔白己
    ("目", "自"),   # 自己↔目己
    ("见", "贝"),   # 宝贝↔宝见
    ("贝", "见"),   # 看见↔看贝
    ("尸", "户"),   # 户口↔尸口
    ("尸", "十"),   # 僵尸↔僵十
    ("几", "凡"),   # 凡人↔几人
    ("丸", "九"),   # 九子↔丸子
    ("风", "凤"),   # 凤凰↔风凰
    ("爪", "瓜"),   # 西瓜↔西爪
    ("甲", "申"),   # 申请↔甲请
    ("由", "甲"),   # 甲↔由
    ("田", "由"),   # 自由↔自田
    ("电", "申"),   # 申请↔电请
    ("用", "甩"),   # 甩开↔用开
    ("生", "主"),   # 主人↔生人
    ("失", "矢"),   # 矢志↔失志
    ("令", "今"),   # 今天↔令天
    ("去", "丢"),   # 丢失↔去失
    ("可", "叮"),   # 叮咛↔可咛
    ("右", "石"),   # 石头↔右头
    ("占", "古"),   # 古代↔占代
    ("帅", "师"),   # 师父↔帅父
    ("归", "旧"),   # 旧↔归
    ("叶", "吐"),   # 吐↔叶
    ("号", "另"),   # 另外↔号外
    ("只", "兄"),   # 兄弟↔只弟
    ("叨", "叼"),   # 叼↔叨
    ("叫", "纠"),   # 纠结↔叫结
    ("叹", "汉"),   # 汉↔叹
    ("吓", "虾"),   # 虾↔吓
    ("吐", "叶"),   # 叶↔吐
    ("吕", "品"),   # 品↔吕
    ("回", "四"),   # 四↔回
    ("因", "回"),   # 回↔因
    ("团", "困"),   # 困难↔团难
    ("困", "团"),   # 团队↔困队
    ("园", "因"),   # 因为↔园为
    ("坐", "巫"),   # 巫↔坐
    ("壮", "状"),   # 状态↔壮态
    ("备", "各"),   # 各个↔备个
    ("复", "夏"),   # 夏天↔复天
    ("外", "处"),   # 处理↔外理
    ("失", "先"),   # 先生↔失生
    ("好", "如"),   # 如果↔好果
    ("字", "子"),   # 孩子↔孩字
    ("完", "玩"),   # 玩耍↔完耍
    ("实", "卖"),   # 买卖↔买实
    ("容", "客"),   # 客人↔容人
    ("实", "安"),   # 安全↔实全
    ("宫", "官"),   # 官员↔宫员
    ("家", "象"),   # 大象↔大家
    ("导", "异"),   # 异常↔导常
    ("少", "小"),   # 大小↔大多
    ("尺", "尽"),   # 尽管↔尺管
    ("山", "出"),   # 出现↔山现
    ("川", "州"),   # 州↔川
    ("工", "王"),   # 王↔工
    ("已", "己"),   # 自己↔自已
    ("巾", "币"),   # 货币↔货巾
    ("干", "午"),   # 下午↔下干
    ("年", "车"),   # 车辆↔年辆
    ("并", "开"),   # 开始↔并始
    ("广", "厂"),   # 工厂↔工广
    ("往", "住"),   # 住↔往
    ("很", "得"),   # 得到↔很到
    ("得", "很"),   # 很好↔得好
    ("微", "徽"),   # 徽章↔微章
    ("必", "心"),   # 心里↔必里
    ("忙", "忘"),   # 忘记↔忙记
    ("快", "块"),   # 一块↔一快
    ("态", "忠"),   # 忠诚↔态诚
    ("急", "忽"),   # 忽然↔急然
    ("总", "兑"),   # 兑现↔总现
    ("思", "恩"),   # 恩情↔思情
    ("怨", "怒"),   # 怒火↔怨火
    ("恨", "狠"),   # 狠↔恨
    ("息", "媳"),   # 媳妇↔息妇
    ("您", "你"),   # 你好↔您好
    ("悬", "恳"),   # 恳求↔恳求
    ("情", "清"),   # 清楚↔情楚
    ("惊", "掠"),   # 掠夺↔惊夺
    ("想", "相"),   # 相信↔想信
    ("意", "竟"),   # 竟然↔意然
    ("感", "惑"),   # 迷惑↔迷感
    ("愿", "原"),   # 原来↔愿来
    ("懂", "董"),   # 姓董↔姓懂
    ("成", "或"),   # 或者↔成者
    ("我", "找"),   # 找到↔我到
    ("或", "成"),   # 成功↔或功
    ("战", "站"),   # 站立↔战立
    ("所", "听"),   # 听见↔听见
    ("手", "毛"),   # 毛↔手
    ("打", "扔"),   # 扔↔打
    ("扶", "抹"),   # 抹↔扶
    ("找", "我"),   # 我们↔找们
    ("把", "吧"),   # 吧↔把
    ("持", "特"),   # 特别↔持别
    ("排", "非"),   # 非常↔排常
    ("接", "按"),   # 按照↔接照
    ("提", "捉"),   # 捉↔提
    ("换", "唤"),   # 呼唤↔互换
    ("握", "屋"),   # 房屋↔房握
    ("摆", "罢"),   # 罢工↔摆工
    ("摸", "模"),   # 模样↔摸样
    ("操", "澡"),   # 洗澡↔洗操
    ("支", "枝"),   # 树枝↔树支
    ("故", "敌"),   # 敌人↔故人
    ("教", "救"),   # 救命↔教命
    ("数", "楼"),   # 楼↔数
    ("文", "又"),   # 又↔文
    ("断", "继"),   # 继续↔断续
    ("新", "斩"),   # 斩↔新
    ("方", "万"),   # 万一↔方一
    ("无", "元"),   # 元↔无
    ("日", "曰"),   # 曰↔日
    ("早", "旱"),   # 旱↔早
    ("时", "对"),   # 对于↔时于
    ("明", "朋"),   # 朋友↔明友
    ("星", "是"),   # 是非↔星非
    ("春", "看"),   # 看见↔春见
    ("昨", "咋"),   # 咋↔昨
    ("是", "星"),   # 星光↔是光
    ("晒", "洒"),   # 洒↔晒
    ("晚", "挽"),   # 挽↔晚
    ("景", "影"),   # 影响↔景响
    ("暖", "缓"),   # 缓慢↔温暖
    ("曜", "耀"),   # 耀眼↔曜眼
    ("更", "便"),   # 方便↔方更
    ("最", "敢"),   # 勇敢↔勇最
    ("有", "月"),   # 月↔有
    ("服", "报"),   # 报告↔服告
    ("望", "塑"),   # 塑料↔塑料
    ("朝", "潮"),   # 潮流↔朝流
    ("木", "术"),   # 技术↔技木
    ("本", "木"),   # 木头↔本头
    ("机", "枕"),   # 枕头↔机头
    ("李", "季"),   # 季节↔李节
    ("条", "各"),   # 各种↔条种
    ("来", "米"),   # 米↔来
    ("果", "里"),   # 里面↔果面
    ("查", "香"),   # 香↔查
    ("格", "洛"),   # 洛阳↔格阳
    ("梁", "粱"),   # 高粱↔高梁
    ("梦", "楚"),   # 清楚↔清梦
    ("楼", "数"),   # 数字↔楼字
    ("模", "摸"),   # 摸↔模
    ("次", "吹"),   # 吹↔次
    ("止", "正"),   # 正确↔止确
    ("段", "断"),   # 断↔段
    ("每", "海"),   # 海洋↔每洋
    ("比", "此"),   # 因此↔因比
    ("毛", "手"),   # 手指↔毛指
    ("气", "汽"),   # 汽车↔气车
    ("水", "冰"),   # 冰↔水
    ("江", "汪"),   # 汪洋↔汪洋
    ("池", "也"),   # 也↔池
    ("求", "球"),   # 球↔求
    ("汉", "仅"),   # 仅仅↔汉仅
    ("汗", "汉"),   # 汉字↔汗字
    ("江", "红"),   # 红色↔江色
    ("污", "亏"),   # 亏损↔污损
    ("汤", "场"),   # 场地↔汤地
    ("汽", "气"),   # 气体↔液体
    ("没", "设"),   # 设计↔没计
    ("油", "抽"),   # 抽↔油
    ("治", "冶"),   # 冶炼↔治炼
    ("沿", "没"),   # 没有↔沿有
    ("注", "住"),   # 居住↔居注
    ("测", "侧"),   # 侧边↔测边
    ("活", "话"),   # 说话↔说活
    ("海", "梅"),   # 梅花↔海花
    ("消", "悄"),   # 悄悄↔消消
    ("深", "探"),   # 探↔深
    ("清", "请"),   # 请求↔清求
    ("温", "湿"),   # 湿↔温
    ("游", "激"),   # 激动↔游动
    ("演", "寅"),   # 寅↔演
    ("漠", "莫"),   # 莫↔漠
    ("火", "灭"),   # 灭↔火
    ("灯", "盯"),   # 盯↔灯
    ("灵", "灭"),   # 灭↔灵
    ("点", "热"),   # 热↔点
    ("热", "熟"),   # 熟悉↔热悉
    ("然", "燃"),   # 燃烧↔然烧
    ("照", "黑"),   # 黑↔照
    ("爱", "爰"),   # 爰↔爱
    ("父", "文"),   # 文字↔父字
    ("牛", "生"),   # 生活↔牛活
    ("特", "持"),   # 持续↔特续
    ("犯", "狂"),   # 狂↔犯
    ("独", "犹"),   # 犹豫↔独豫
    ("王", "玉"),   # 玉↔王
    ("现", "观"),   # 观察↔现察
    ("班", "斑"),   # 斑↔班
    ("理", "埋"),   # 埋↔理
    ("生", "先"),   # 先生↔先生
    ("用", "甩"),   # 甩开↔用开
    ("界", "男"),   # 男性↔界性
    ("留", "苗"),   # 苗↔留
    ("疑", "颖"),   # 新颖↔新疑
    ("疼", "病"),   # 病↔疼
    ("痛", "疼"),   # 疼痛↔痛痛
    ("白", "百"),   # 百↔白
    ("的", "白"),   # 白色↔底色
    ("目", "日"),   # 日子↔目子
    ("直", "真"),   # 真实↔直实
    ("相", "想"),   # 想法↔相法
    ("看", "着"),   # 看着↔看看
    ("真", "直"),   # 直接↔真接
    ("眼", "眠"),   # 睡眠↔睡眼
    ("着", "看"),   # 看见↔着见
    ("知", "和"),   # 和平↔知平
    ("码", "蚂"),   # 蚂蚁↔码蚁
    ("确", "触"),   # 接触↔接确
    ("示", "元"),   # 元↔示
    ("神", "袖"),   # 袖子↔神子
    ("离", "禽"),   # 禽兽↔离兽
    ("种", "和"),   # 和平↔种平
    ("科", "料"),   # 材料↔科料
    ("称", "秤"),   # 秤↔称
    ("程", "和"),   # 和平↔程平
    ("空", "窗"),   # 窗户↔空户
    ("立", "位"),   # 位置↔立置
    ("童", "重"),   # 重要↔童要
    ("第", "弟"),   # 弟弟↔第第
    ("等", "笔"),   # 笔↔等
    ("答", "签"),   # 签字↔答字
    ("管", "营"),   # 营养↔管养
    ("米", "来"),   # 来到↔米到
    ("类", "粪"),   # 粪↔类
    ("粉", "纷"),   # 纷↔粉
    ("精", "猜"),   # 猜↔精
    ("系", "索"),   # 索↔系
    ("约", "纪"),   # 纪念↔约念
    ("级", "极"),   # 极↔级
    ("纪", "记"),   # 记忆↔纪忆
    ("纳", "呐"),   # 呐喊↔纳喊
    ("纸", "纹"),   # 纹↔纸
    ("线", "浅"),   # 浅↔线
    ("组", "姐"),   # 姐姐↔组组
    ("终", "经"),   # 经过↔终过
    ("结", "给"),   # 给予↔结予
    ("给", "给"),   # 给予↔给给
    ("统", "流"),   # 流↔统
    ("续", "读"),   # 阅读↔续读
    ("维", "唯"),   # 唯一↔维一
    ("绿", "缘"),   # 缘分↔绿分
    ("编", "偏"),   # 偏↔编
    ("网", "冈"),   # 冈↔网
    ("美", "养"),   # 养↔美
    ("群", "郡"),   # 郡↔群
    ("老", "考"),   # 考试↔老试
    ("者", "都"),   # 都是↔者是
    ("而", "面"),   # 面对↔而对
    ("耳", "且"),   # 而且↔耳且
    ("联", "取"),   # 取↔联
    ("背", "脊"),   # 脊梁↔背梁
    ("能", "熊"),   # 熊↔能
    ("自", "白"),   # 白色↔自色
    ("至", "到"),   # 到达↔至达
    ("与", "兴"),   # 兴趣↔与趣
    ("举", "奉"),   # 奉献↔举献
    ("旧", "归"),   # 归来↔旧来
    ("舍", "会"),   # 会议↔舍议
    ("良", "艮"),   # 艮↔良
    ("色", "包"),   # 包↔色
    ("花", "华"),   # 华丽↔花丽
    ("若", "苦"),   # 苦↔若
    ("苦", "若"),   # 若干↔吉干
    ("英", "芙"),   # 芙蓉↔英蓉
    ("草", "早"),   # 早上↔草上
    ("菜", "莱"),   # 莱↔菜
    ("落", "洛"),   # 洛阳↔落阳
    ("蓝", "篮"),   # 篮球↔蓝球
    ("虎", "虑"),   # 考虑↔考虎
    ("虚", "虑"),   # 考虑↔考虚
    ("虫", "虽"),   # 虽然↔虫然
    ("行", "得"),   # 得到↔行到
    ("衣", "哀"),   # 悲哀↔悲衣
    ("表", "麦"),   # 麦↔表
    ("被", "彼"),   # 彼此↔被此
    ("装", "袋"),   # 袋↔装
    ("西", "四"),   # 四↔西
    ("要", "耍"),   # 玩耍↔耍要
    ("见", "贝"),   # 宝贝↔见贝
    ("观", "现"),   # 现在↔观在
    ("规", "归"),   # 规则↔归则
    ("视", "现"),   # 现实↔视实
    ("觉", "学"),   # 学习↔觉习
    ("解", "触"),   # 触摸↔解摸
    ("言", "信"),   # 信↔言
    ("计", "讨"),   # 讨论↔计论
    ("认", "让"),   # 让↔认
    ("记", "纪"),   # 纪律↔记律
    ("讲", "进"),   # 进入↔讲入
    ("许", "浒"),   # 水浒↔水许
    ("论", "伦"),   # 伦理↔论理
    ("设", "没"),   # 没有↔设有
    ("识", "织"),   # 织↔识
    ("诉", "拆"),   # 拆↔诉
    ("词", "司"),   # 司↔词
    ("译", "择"),   # 选择↔译择
    ("试", "拭"),   # 拭↔试
    ("话", "活"),   # 活动↔活动
    ("该", "孩"),   # 孩子↔该子
    ("说", "设"),   # 设计↔说计
    ("请", "清"),   # 清楚↔请楚
    ("读", "续"),   # 继续↔继读
    ("谁", "难"),   # 难↔谁
    ("调", "调"),   # 调查↔调查
    ("谈", "淡"),   # 淡↔谈
    ("谋", "媒"),   # 媒↔谋
    ("象", "像"),   # 好像↔好象
    ("负", "员"),   # 员工↔负工
    ("财", "材"),   # 材料↔财料
    ("责", "贵"),   # 贵↔责
    ("贫", "贵"),   # 富贵↔富贫
    ("货", "贷"),   # 贷款↔货款
    ("费", "废"),   # 废↔费
    ("资", "姿"),   # 姿态↔资态
    ("赌", "堵"),   # 堵↔赌
    ("赖", "懒"),   # 懒↔赖
    ("赢", "羸"),   # 羸↔赢
    ("走", "起"),   # 起来↔走来
    ("起", "走"),   # 走路↔起路
    ("超", "赶"),   # 赶↔超
    ("越", "赶"),   # 赶↔越
    ("足", "是"),   # 是否↔足否
    ("跟", "根"),   # 根本↔跟本
    ("路", "跑"),   # 跑步↔路步
    ("跳", "挑"),   # 挑↔跳
    ("身", "射"),   # 射↔身
    ("转", "传"),   # 传说↔转说
    ("轻", "经"),   # 经过↔轻过
    ("较", "校"),   # 学校↔学较
    ("输", "轮"),   # 轮↔输
    ("边", "过"),   # 过来↔边来
    ("过", "边"),   # 边界↔过界
    ("运", "远"),   # 远↔运
    ("近", "听"),   # 听见↔近见
    ("返", "还"),   # 还是↔返是
    ("这", "过"),   # 过往↔这往
    ("进", "讲"),   # 讲话↔进话
    ("远", "运"),   # 运动↔远动
    ("连", "车"),   # 车辆↔连辆
    ("迫", "追"),   # 追↔迫
    ("逃", "桃"),   # 桃↔逃
    ("逆", "逊"),   # 逊↔逆
    ("选", "先"),   # 先生↔选生
    ("通", "道"),   # 道路↔通路
    ("速", "连"),   # 连接↔连接
    ("造", "告"),   # 告诉↔造诉
    ("逢", "缝"),   # 缝↔逢
    ("遍", "编"),   # 编↔遍
    ("道", "通"),   # 通过↔通过
    ("达", "运"),   # 运动↔达动
    ("违", "远"),   # 远↔违
    ("邀", "激"),   # 激动↔邀动
    ("那", "哪"),   # 哪↔那
    ("都", "部"),   # 部门↔都门
    ("释", "译"),   # 翻译↔翻释
    ("量", "是"),   # 是否↔量否
    ("金", "全"),   # 全部↔金部
    ("针", "钉"),   # 钉子↔针子
    ("钟", "铜"),   # 铜↔钟
    ("铁", "跌"),   # 跌倒↔铁倒
    ("银", "钱"),   # 钱↔银
    ("门", "们"),   # 我们↔我门
    ("闭", "闲"),   # 闲↔闭
    ("问", "间"),   # 时间↔时问
    ("闯", "闪"),   # 闪↔闯
    ("间", "问"),   # 问题↔间题
    ("队", "对"),   # 对手↔队手
    ("阳", "阴"),   # 阴↔阳
    ("际", "标"),   # 标准↔际准
    ("陆", "陈"),   # 陈↔陆
    ("陈", "陆"),   # 大陆↔大陈
    ("降", "隆"),   # 隆重↔降重
    ("限", "很"),   # 很多↔限多
    ("院", "完"),   # 完成↔院成
    ("除", "际"),   # 国际↔国除
    ("难", "谁"),   # 谁↔难
    ("需", "雷"),   # 雷↔需
    ("青", "责"),   # 责任↔青任
    ("非", "排"),   # 排列↔非列
    ("面", "而"),   # 而且↔面且
    ("革", "格"),   # 格式↔革式
    ("音", "暗"),   # 暗↔音
    ("顶", "项"),   # 项目↔项目
    ("顺", "须"),   # 须↔顺
    ("须", "顺"),   # 顺利↔须利
    ("顾", "愿"),   # 愿望↔顾望
    ("顿", "吨"),   # 吨↔顿
    ("领", "邻"),   # 邻居↔领居
    ("题", "提"),   # 提供↔题供
    ("风", "讽"),   # 讽刺↔风刺
    ("飞", "乙"),   # 乙↔飞
    ("食", "蚀"),   # 腐蚀↔饰蚀
    ("饰", "蚀"),   # 腐蚀↔腐饰
    ("首", "自"),   # 自己↔首己
    ("香", "查"),   # 检查↔检香
    ("马", "冯"),   # 姓冯↔姓马
    ("验", "检"),   # 检查↔验查
    ("高", "亮"),   # 亮↔高
    ("鱼", "鲁"),   # 鲁↔鱼
    ("鸟", "乌"),   # 乌鸦↔鸟鸦
    ("鸭", "鸦"),   # 乌鸦↔鸟鸭
    ("黄", "簧"),   # 弹簧↔弹黄
    ("黑", "照"),   # 照片↔黑片
    ("鼓", "敲"),   # 敲↔鼓
    ("鼻", "算"),   # 计算↔计鼻
    ("齐", "文"),   # 文字↔齐字
    ("齿", "龄"),   # 年龄↔年齿
    ("龙", "尤"),   # 尤↔龙
]

# 构建双向查找表
_CONFUSABLE_MAP: Dict[str, str] = {}
for a, b in _CONFUSABLE_PAIRS:
    _CONFUSABLE_MAP[a] = b
    _CONFUSABLE_MAP[b] = a

# 所有混淆字符的集合
_CONFUSABLE_CHARS: Set[str] = set(_CONFUSABLE_MAP.keys())


# ============================================================
# 中文→ASCII 易混淆映射表（PUA 字体下汉字被映射为数字/字母）
# 数据来源：scan_result.json 实测 562 本书中 14 个 ASCII 错误案例
# 方向：DB 中的汉字 → 实际应该的 ASCII 字符
# ============================================================

_CJK_TO_ASCII_MAP: Dict[str, str] = {
    # === 数字映射（书名中出现，最常见） ===
    # 数据来源：scan_result.json 实测 562 本书
    "世": "1",   # "中奖世年个亿" → "中奖10个亿"
    "从": "2",   # "世从年" → "123"
    "年": "0",   # "分年年" → "50年", "世年" → "10"
    "猝": "6",   # "重生猝年" → "重生60"
    "分": "5",   # "分年年" → "50年"
    # === 字母映射（书名中出现） ===
    "金": "O",   # "金需需" → "BOSS" (金↔O)
    "需": "S",   # "金需需" → "BOSS" (需↔S)
    # === 注意：以下字符的 ASCII 错误只出现在作者名中，书名中不检测 ===
    # "钓"→"X", "上"→"L", "不"→"Y", "之"→"Z", "级"→"A", "玩"→"i"
    # === 扩展预测（基于视觉相似性，暂未在扫描中命中） ===
    "了": "3",   # 了↔3（视觉相似）
    "牛": "4",   # 牛↔4（视觉相似）
    "干": "7",   # 干↔7（视觉相似）
    "又": "8",   # 又↔8（视觉相似）
    "大": "9",   # 大↔9（视觉相似）
    "工": "E",   # 工↔E（视觉相似）
    "王": "F",   # 王↔F（视觉相似）
    "山": "H",   # 山↔H（视觉相似）
    "入": "K",   # 入↔K（视觉相似）
    "巾": "M",   # 巾↔M（视觉相似）
    "口": "N",   # 口↔N（视觉相似）
    "日": "P",   # 日↔P（视觉相似）
    "占": "R",   # 占↔R（视觉相似）
    "干": "T",   # 干↔T（视觉相似）
    "人": "V",   # 人↔V（视觉相似）
    "刀": "W",   # 刀↔W（视觉相似）
    "又": "Z",   # 又↔Z（视觉相似）
}

# 反向映射：ASCII → 中文
_ASCII_TO_CJK_MAP: Dict[str, str] = {
    v: k for k, v in _CJK_TO_ASCII_MAP.items()
}

# 需要检查的 ASCII 映射字符集合
_CJK_ASCII_CHARS: Set[str] = set(_CJK_TO_ASCII_MAP.keys())


# ============================================================
# 通用汉语词汇表（jieba 内置词典 + 网文补充词汇）
# 用于判断一个词是否为合法汉语词汇
# ============================================================

# 网文领域补充词汇（jieba 默认词典不包含的）
_WEB_NOVEL_EXTRA: Set[str] = {
    # 骑士系
    "骑士", "龙骑士", "圣骑士", "黑骑士", "白骑士", "银骑士",
    "重装骑士", "死亡骑士", "暗黑骑士", "天启骑士", "圆桌骑士",
    "老骑士", "落魄骑士", "圣域骑士", "骑士先生", "骑士小姐",
    "骑士腰带", "开拓骑士",
    # 道士系
    "道士", "小道士", "妖道", "仙道", "神道", "魔道", "诡道", "天道",
    "茅山道士", "龙虎山道士", "骗子道士", "道士序列",
    # 博士系
    "博士", "博士生", "博士后", "双料博士", "经济学博士",
    # 院士系
    "院士", "科学院院士", "工程院院士",
    # 护士系
    "护士", "护士长", "男护士", "女护士",
    # 女士系
    "女士", "女士们", "黑塔女士",
    # 战士/谋士系（含所有"-士"变体）
    "战士", "勇士", "谋士", "卫士", "术士", "隐士", "居士",
    "壮士", "烈士", "绅士", "学士", "硕士", "名士", "高士",
    "奇士", "义士", "猛士", "死士", "力士", "国士", "侠士",
    "武士", "文士", "志士", "方士", "羽士", "真士", "贤士",
    "豪士", "策士", "辩士", "说士", "游士", "处士", "贡士",
    "进士", "举士", "秀士", "毒士", "鬼士", "妖士", "魔士",
    "仙士", "神士", "灵士", "元士", "圣士", "尊士", "皇士",
    "帝士", "王士",
    # 士兵系
    "士兵", "士兵突击",
    # 网文高频词
    "开局", "穿越", "重生", "系统", "签到", "抽奖", "模拟",
    "副本", "末世", "末日", "废土", "末世求生",
    "修仙", "修真", "玄幻", "奇幻", "科幻", "仙侠", "武侠",
    "都市", "悬疑", "灵异", "恐怖", "惊悚", "推理",
    "无限", "网游", "电竞", "游戏", "虚拟", "全息",
    "女主", "男主", "反派", "配角", "龙套", "炮灰",
    "甜宠", "虐恋", "追妻", "追夫", "替身", "白月光",
    "团宠", "青梅", "竹马", "暗恋", "单恋", "双向",
    "攻略", "养成", "夺舍", "魂穿", "身穿", "胎穿",
    "异能", "超能", "进化", "变异", "觉醒", "升级",
    "打脸", "逆袭", "翻身", "崛起", "称霸", "无敌",
    "扮猪", "吃虎", "扮猪吃虎",
    "爽文", "虐文", "甜文", "种田", "随身",
    "金手指", "外挂", "作弊", "修改器",
    "四合院", "盗墓", "摸金", "发丘", "搬山", "卸岭",
    "许三多", "许三发",
    "躺平", "下岗", "小姐", "先生", "腰带", "海归",
    "霸主", "领主",
    # 复姓（书名中可能出现）
    "慕容", "上官", "司徒", "诸葛", "司马", "夏侯",
    "尉迟", "独孤", "皇甫", "轩辕", "令狐", "东方",
    "西门", "南宫", "北堂", "东郭", "西郭", "南郭", "北郭",
    # 常见英文缩写
    "BUFF", "BOSS", "MC", "NPC",
}


class VocabularyValidator:
    """
    词汇级解密验证器（V20.4 全类型覆盖版）

    四层检测体系：
    1. 词汇合法性：jieba 分词后检查每个多字词是否在词典中（CJK→CJK）
    2. 单字上下文回退：当 jieba 把错误组合拆开时，逐字检查混淆字符
    3. 搭配一致性：修正后整体文本不能引入新的不合法词（collocation guard）
    4. 中文→ASCII 映射：检测 PUA 字体下汉字被错误映射为数字/字母（CJK→ASCII）

    核心原则：不只看"两个字像不像"，更要检查"文字搭配起来的词或句是否正确"
    """

    def __init__(self):
        self._jieba_loaded = False
        self._known_words: Set[str] = set()
        self._ensure_jieba()

    def _ensure_jieba(self):
        """确保 jieba 已加载并构建已知词汇集合"""
        if self._jieba_loaded:
            return
        try:
            import jieba

            # 添加网文词汇到 jieba 词典
            for word in _WEB_NOVEL_EXTRA:
                jieba.add_word(word)

            # 构建已知词汇集合：jieba 内置词典 + 网文补充
            # jieba.dt.FREQ 是 {word: (log_freq, tag)} 的字典
            self._known_words = set(jieba.dt.FREQ.keys())
            self._known_words.update(_WEB_NOVEL_EXTRA)

            self._jieba_loaded = True
            logger.info(
                f"[V20.2] jieba 已加载，已知词汇 {len(self._known_words)} 个"
                f"（含 {len(_WEB_NOVEL_EXTRA)} 个网文补充）"
            )
        except ImportError:
            logger.warning("[V20.2] jieba 未安装，词汇验证器不可用")

    def _is_valid_word(self, word: str) -> bool:
        """判断一个词是否为合法汉语词汇"""
        if len(word) <= 1:
            # 单字不需要检查
            return True
        # 含非CJK字符（英文、数字、标点）的混合词，不做词汇检查
        has_non_cjk = any(not ('\u4e00' <= c <= '\u9fff') for c in word)
        if has_non_cjk:
            return True
        return word in self._known_words

    def _get_correction_candidates(self, char: str) -> List[str]:
        """
        获取一个字符的所有修正候选。

        候选来源：
        1. 混淆字符对表（最可靠的候选）
        2. 同部首/同偏旁的字符（扩展候选）
        """
        candidates = []

        # 来源1：混淆字符对
        partner = _CONFUSABLE_MAP.get(char)
        if partner:
            candidates.append(partner)

        # 来源2：同部首的混淆字符（扩展候选）
        # 对于"-士"系，也尝试其他同部首字符
        if char in _CONFUSABLE_CHARS:
            # 查找所有与当前字符配对的字符
            for a, b in _CONFUSABLE_PAIRS:
                if a == char and b not in candidates:
                    candidates.append(b)
                elif b == char and a not in candidates:
                    candidates.append(a)

        return candidates

    def _get_word_freq(self, word: str) -> float:
        """
        获取词频（原始计数），未登录词返回 0。

        jieba 内置词典 FREQ 存储的是原始词频计数（int），值越大词越常见。
        """
        if len(word) <= 1:
            return 0.0
        import jieba
        freq_val = jieba.dt.FREQ.get(word, 0)
        # jieba 不同版本可能返回 int 或 (log_freq, tag) 元组
        if isinstance(freq_val, tuple):
            return float(freq_val[0])
        return float(freq_val)

    def _calculate_fluency(self, text: str) -> float:
        """
        计算文本流畅度分数。

        原理：基于 jieba 词频，高频词组合 = 更自然的汉语表达。
        分数越高，文本越"像正常中文"。

        返回: 平均每多字词的 log 频率
        """
        import jieba
        segments = list(jieba.cut(text))
        total_freq = 0.0
        word_count = 0
        for seg in segments:
            if len(seg) <= 1:
                continue
            freq = self._get_word_freq(seg)
            # 未登录词给最低分 0.5，合法词贡献实际频率
            total_freq += max(freq, 0.5)
            word_count += 1
        if word_count == 0:
            return 0.0
        return total_freq / word_count

    def _count_invalid_words(self, text: str) -> int:
        """统计文本中不合法多字词的数量"""
        import jieba
        segments = list(jieba.cut(text))
        return sum(1 for s in segments if not self._is_valid_word(s))

    def _check_collocation_improvement(
        self, original_title: str, modified_title: str
    ) -> Tuple[bool, float]:
        """
        验证修正是否改善了整体文本质量。

        核心约束：修正不能引入新的不合法词（搭配破坏）。
        流畅度提升幅度用于置信度调整，不作为硬性拒绝条件。

        返回:
            (是否通过搭配检查, 流畅度提升幅度)
        """
        original_invalid = self._count_invalid_words(original_title)
        corrected_invalid = self._count_invalid_words(modified_title)

        # 唯一硬性约束：修正不能引入更多不合法词
        if corrected_invalid > original_invalid:
            return False, 0.0

        # 流畅度对比（用于置信度调整，不拒绝）
        original_fluency = self._calculate_fluency(original_title)
        corrected_fluency = self._calculate_fluency(modified_title)
        fluency_gain = corrected_fluency - original_fluency

        return True, fluency_gain

    def validate_title(self, title: str) -> List[Dict]:
        """
        验证书名中的词汇合法性。

        两层检测：
        1. 多字词合法性：分词后每个多字词是否在词典中，不在则尝试修正
        2. 单字上下文回退：当 jieba 把错误组合拆开时（如"说道"+"十"而非"道十"），
           检查单字混淆字符替换后是否产生合法词

        参数:
            title: 解密后的书名

        返回:
            可疑映射列表
        """
        if not title or not self._jieba_loaded:
            return []

        import jieba

        warnings = []

        # ===== 第一层：多字词合法性检查 =====
        segments = list(jieba.cut(title))
        invalid_words = []
        pos = 0
        for seg in segments:
            if not self._is_valid_word(seg):
                invalid_words.append((pos, seg))
            pos += len(seg)

        # 对每个不合法多字词，尝试找修正
        for seg_pos, seg in invalid_words:
            valid_before = set(
                s for s in segments if len(s) > 1 and self._is_valid_word(s)
            )

            for i, ch in enumerate(seg):
                char_pos = seg_pos + i
                candidates = self._get_correction_candidates(ch)

                for candidate in candidates:
                    modified_title = (
                        title[:char_pos] + candidate + title[char_pos + 1:]
                    )
                    modified_segments = list(jieba.cut(modified_title))
                    valid_after = set(
                        s for s in modified_segments
                        if len(s) > 1 and self._is_valid_word(s)
                    )
                    new_valid = valid_after - valid_before

                    if not new_valid:
                        continue

                    # 防误报：原始受影响词是否本身合法
                    affected_original = self._get_affected_words(
                        segments, char_pos
                    )
                    if affected_original & self._known_words:
                        continue

                    # 搭配一致性检查：修正后整体文本质量是否改善
                    coll_ok, fluency_gain = self._check_collocation_improvement(
                        title, modified_title
                    )
                    if not coll_ok:
                        continue

                    warnings.append(
                        self._build_warning(
                            title, modified_title, char_pos, ch, candidate,
                            new_valid, seg, fluency_gain
                        )
                    )

        # ===== 第二层：单字上下文回退检查 =====
        # 当 jieba 把错误组合拆开时（如"说道"+"十"代替"道十"），
        # 单字"十"不会被第一层检测到。这里逐字检查混淆字符。
        warned_positions = {w["position"] for w in warnings}

        for char_pos, ch in enumerate(title):
            if char_pos in warned_positions:
                continue
            if ch not in _CONFUSABLE_CHARS:
                continue

            candidates = self._get_correction_candidates(ch)
            for candidate in candidates:
                modified_title = (
                    title[:char_pos] + candidate + title[char_pos + 1:]
                )
                modified_segments = list(jieba.cut(modified_title))

                # 检查替换后是否产生了新的合法词汇
                valid_before = set(
                    s for s in segments if len(s) > 1 and self._is_valid_word(s)
                )
                valid_after = set(
                    s for s in modified_segments
                    if len(s) > 1 and self._is_valid_word(s)
                )
                new_valid = valid_after - valid_before

                if not new_valid:
                    continue

                # 防误报：只检查多字词，单字总是合法的不需要跳过
                affected_original = self._get_affected_words(
                    segments, char_pos
                )
                affected_multi = {
                    s for s in affected_original
                    if len(s) > 1 and s in self._known_words
                }
                if affected_multi:
                    # 原始受影响词是合法词汇，但需检查是否替换产生了更合理的词
                    # 例如 "自已"(263)→"自己"(90933)、"时侯"(10)→"时候"(31521)
                    # 只当原词罕见且替换词非常常见时才标记
                    still_suspect = False
                    for affected_word in affected_multi:
                        orig_freq = self._get_word_freq(affected_word)
                        # 原词频率 >= 500 → 是常见合法词，不做替换
                        if orig_freq >= 500:
                            continue
                        for new_word in new_valid:
                            if len(new_word) <= 1:
                                continue
                            new_freq = self._get_word_freq(new_word)
                            # 原词频率为 0（未登录词）且替换词存在 → 高度可疑
                            if orig_freq == 0 and new_freq > 100:
                                still_suspect = True
                                break
                            # 替换后词频提升 100 倍以上 → 原词是罕见变形
                            if new_freq > 0 and new_freq > orig_freq * 100:
                                still_suspect = True
                                break
                        if still_suspect:
                            break
                    if not still_suspect:
                        # 原始词是高频合法词，替换反而是错的
                        continue

                # 搭配一致性检查
                coll_ok, fluency_gain = self._check_collocation_improvement(
                    title, modified_title
                )
                if not coll_ok:
                    continue

                warnings.append(
                    self._build_warning(
                        title, modified_title, char_pos, ch, candidate,
                        new_valid, title[char_pos:char_pos+1], fluency_gain
                    )
                )

        # ===== 第三层：中文→ASCII 映射检测 =====
        # PUA 字体下数字/字母被渲染为形似汉字，导致书名中出现异常汉字
        # 例如 "分年年" 本应是 "50年"、"世从年" 本应是 "123"
        # 关键约束：只在数字/字母上下文（相邻多字词不合法）中触发，
        # 避免将 "十年之约" 中的 "之" 误报为 "Z"
        for char_pos, ch in enumerate(title):
            if ch not in _CJK_ASCII_CHARS:
                continue
            if char_pos in warned_positions:
                continue

            ascii_char = _CJK_TO_ASCII_MAP[ch]

            # 上下文检查：ASCII 映射错误的核心特征是
            # 该字符处于不合法词中（与相邻字符无法组成合法词汇）
            # 如果该字符所在的词本身就是合法词，说明不是映射错误
            affected_original = self._get_affected_words(
                segments, char_pos
            )
            affected_multi = {
                s for s in affected_original
                if len(s) > 1 and s in self._known_words
            }
            if affected_multi:
                # 该字符所在的多字词是合法词汇 → 不太可能是 ASCII 映射
                continue

            # 额外检查：该字符前后是否有其他 ASCII 映射字符
            # ASCII 错误通常成串出现（如 "世从年" = "123"）
            adjacent_ascii = False
            for offset in [-1, 1]:
                adj_pos = char_pos + offset
                if 0 <= adj_pos < len(title):
                    if title[adj_pos] in _CJK_ASCII_CHARS:
                        adjacent_ascii = True
                        break

            modified_title = (
                title[:char_pos] + ascii_char + title[char_pos + 1:]
            )

            # 检查替换后是否减少了不合法词数量
            original_invalid = self._count_invalid_words(title)
            corrected_invalid = self._count_invalid_words(modified_title)

            # 必须有不合法词减少，或者有相邻 ASCII 映射字符
            if corrected_invalid >= original_invalid and not adjacent_ascii:
                continue

            coll_ok, fluency_gain = self._check_collocation_improvement(
                title, modified_title
            )
            if not coll_ok:
                continue

            import jieba
            modified_segments = list(jieba.cut(modified_title))
            valid_before = set(
                s for s in segments if len(s) > 1 and self._is_valid_word(s)
            )
            valid_after = set(
                s for s in modified_segments
                if len(s) > 1 and self._is_valid_word(s)
            )
            new_valid = valid_after - valid_before

            warnings.append(
                self._build_warning(
                    title, modified_title, char_pos, ch, ascii_char,
                    new_valid if new_valid else {"[ASCII修正]"},
                    title[char_pos:char_pos+1],
                    fluency_gain
                )
            )

        # 去重
        seen = set()
        unique_warnings = []
        for w in warnings:
            key = (w["position"], w["char"], w["suggested"])
            if key not in seen:
                seen.add(key)
                unique_warnings.append(w)

        return unique_warnings

    def _get_affected_words(
        self, segments: List[str], char_pos: int
    ) -> Set[str]:
        """获取在 char_pos 位置受影响的原始分词片段"""
        affected = set()
        p = 0
        for s in segments:
            s_end = p + len(s)
            if p <= char_pos < s_end:
                affected.add(s)
            p = s_end
        return affected

    def _build_warning(
        self, title: str, modified_title: str, char_pos: int,
        ch: str, candidate: str, new_valid: Set[str], invalid_word: str,
        fluency_gain: float = 0.0
    ) -> Dict:
        """构建警告字典"""
        confidence = min(0.7 + 0.1 * len(new_valid), 0.95)
        if new_valid & _WEB_NOVEL_EXTRA:
            confidence = min(confidence + 0.15, 1.0)

        # 流畅度提升加分（修正后的词搭配更自然）
        if fluency_gain > 0:
            confidence = min(confidence + fluency_gain * 0.05, 1.0)

        context = title[max(0, char_pos - 1):char_pos + 2]
        modified_context = (
            modified_title[max(0, char_pos - 1):char_pos + 2]
        )

        reason = (
            f"'{ch}'({context})→'{candidate}'({modified_context})"
            f" 命中词汇: {', '.join(sorted(new_valid)[:3])}"
        )

        return {
            "position": char_pos,
            "char": ch,
            "suggested": candidate,
            "confidence": round(confidence, 2),
            "reason": reason,
            "new_words": sorted(new_valid),
            "invalid_word": invalid_word,
        }

    def validate_books(self, books: list) -> Dict[str, List[Dict]]:
        """
        批量验证书名（仅书名，不验证作者名）

        参数:
            books: BookInfo 列表

        返回:
            {book_id: [warnings]}  只包含有问题的书名
        """
        if not self._jieba_loaded:
            return {}

        results = {}
        for book in books:
            if not book.name:
                continue

            title = book.name.strip()
            # 清理：去掉可能残留的元数据后缀
            title = re.sub(r'完整版在线免费阅读.*$', '', title)
            title = re.sub(r'_番茄.*$', '', title)
            title = title.strip()

            if not title:
                continue

            warnings = self.validate_title(title)
            if warnings:
                results[book.id] = warnings

        return results

    def log_warnings(self, results: Dict[str, List[Dict]]):
        """记录验证警告"""
        if not results:
            return

        logger.warning(
            f"[V20.2] 词汇验证发现 {len(results)} 本书名可疑:"
        )
        for book_id, warnings in results.items():
            for w in warnings:
                logger.warning(
                    f"  [{book_id}] pos={w['position']} "
                    f"'{w['char']}'→'{w['suggested']}' "
                    f"(置信度={w['confidence']:.0%}) "
                    f"不合法词='{w['invalid_word']}' "
                    f"{w['reason']}"
                )


# 全局单例
_validator: Optional[VocabularyValidator] = None


def get_vocabulary_validator() -> VocabularyValidator:
    """获取词汇验证器单例"""
    global _validator
    if _validator is None:
        _validator = VocabularyValidator()
    return _validator