"""希尔伯特旅馆选卡词库（78 催化剂 / 140 个礼宾卡显示名 / 28 纪念品）。

纯静态结构化数据，供 hotel_strategy.py 按角色属性、流派标签与专属礼宾卡做三选一打分。
"""
from __future__ import annotations

from dataclasses import dataclass
import difflib
import re
from unicodedata import normalize

_CLEAN_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]+")


@dataclass(frozen=True)
class CatalystInfo:
    name: str
    tier: int                  # 1=基础催化剂, 2=强化催化剂
    element: str | None        # 对应 7 潜质之一，None 表示泛用/真伤
    tags: tuple[str, ...]
    trigger: str               # normal | skill | crit | side | break | any


@dataclass(frozen=True)
class PrivilegeCardInfo:
    name: str
    rarity: int                # 内部评分档：蓝2、紫3、金4
    tags: tuple[str, ...]
    element: str | None
    exclusive_char: str | None # 角色专属礼宾卡 canonical slug
    universal: bool            # 通用高收益增伤/暴击/减防类


@dataclass(frozen=True)
class CurioInfo:
    name: str
    rarity: int                # 1=灰, 2=绿, 3=蓝, 4=紫
    base_score: float          # 通用净收益分（负面纪念品为强负分）
    synergy_tags: tuple[str, ...]
    avoid_tags: tuple[str, ...]


CATALYSTS: tuple[CatalystInfo, ...] = (
    CatalystInfo('发烟硫', 1, 'ignis', ('高频', '直伤'), 'normal'),
    CatalystInfo('斜长晶', 1, 'glacies', ('高频', '直伤'), 'skill'),
    CatalystInfo('绿铜矿', 1, 'fulmen', ('高频', '直伤'), 'normal'),
    CatalystInfo('云母铀', 1, 'radiatio', ('高频', '异常'), 'normal'),
    CatalystInfo('生水银', 1, 'alba', ('高频', '异常'), 'skill'),
    CatalystInfo('猫眼晶', 1, None, ('高频', '真伤'), 'normal'),
    CatalystInfo('沸腾矾', 1, 'ignis', ('低频', '直伤'), 'normal'),
    CatalystInfo('寒水方', 1, 'glacies', ('低频', '直伤'), 'skill'),
    CatalystInfo('斑铜矿', 1, 'fulmen', ('低频', '异常'), 'normal'),
    CatalystInfo('振钴华', 1, 'radiatio', ('低频', '异常'), 'skill'),
    CatalystInfo('变色钴', 1, 'ferrugo', ('低频', '异常'), 'normal'),
    CatalystInfo('火彩晶', 1, None, ('低频', '直伤'), 'normal'),
    CatalystInfo('烟黄晶', 1, None, ('低频', '真伤'), 'normal'),
    CatalystInfo('橘硫磺', 1, 'ignis', ('破韧', '直伤'), 'skill'),
    CatalystInfo('浸水蓝', 1, 'glacies', ('破韧', '直伤'), 'skill'),
    CatalystInfo('焦化铜', 1, 'fulmen', ('破韧', '异常'), 'skill'),
    CatalystInfo('射气泉', 1, 'radiatio', ('破韧', '异常'), 'skill'),
    CatalystInfo('千层山', 1, None, ('破韧', '真伤'), 'normal'),
    CatalystInfo('淡红银', 1, 'ignis', ('持续', '直伤'), 'normal'),
    CatalystInfo('钴华晶', 1, 'glacies', ('持续', '直伤'), 'normal'),
    CatalystInfo('透绿柱', 1, 'gravitas', ('持续', '直伤'), 'skill'),
    CatalystInfo('萃取钴', 1, 'radiatio', ('持续', '异常'), 'normal'),
    CatalystInfo('暗淡蓝', 1, 'alba', ('持续', '异常'), 'normal'),
    CatalystInfo('溶蚀盐', 1, 'ferrugo', ('持续', '异常'), 'skill'),
    CatalystInfo('斑驳金', 1, 'ferrugo', ('持续', '异常'), 'any'),
    CatalystInfo('幽影晶', 1, None, ('持续', '真伤'), 'normal'),
    CatalystInfo('紫金砂', 1, 'ferrugo', ('协战', '直伤'), 'skill'),
    CatalystInfo('白柱盐', 1, 'gravitas', ('协战', '异常'), 'skill'),
    CatalystInfo('水坦桑', 1, 'fulmen', ('协战', '直伤'), 'skill'),
    CatalystInfo('水绿矾', 1, 'radiatio', ('协战', '异常'), 'skill'),
    CatalystInfo('红玛瑙', 1, 'ignis', ('协战', '直伤'), 'skill'),
    CatalystInfo('雾凇晶', 1, 'glacies', ('协战', '异常'), 'skill'),
    CatalystInfo('硫黄华', 1, None, ('协战', '增益'), 'skill'),
    CatalystInfo('红石髓', 1, None, ('协战', '生存'), 'skill'),
    CatalystInfo('猛火油', 1, None, ('协战', '增益'), 'skill'),
    CatalystInfo('蛇石灰', 1, None, ('协战', '生存'), 'skill'),
    CatalystInfo('日出红', 1, None, ('协战', '生存'), 'skill'),
    CatalystInfo('水蓝贝', 1, None, ('协战', '增益'), 'skill'),
    CatalystInfo('火欧珀', 1, None, ('协战', '生存'), 'any'),
    CatalystInfo('熔融硫', 2, 'ignis', ('高频', '直伤'), 'normal'),
    CatalystInfo('簇生晶', 2, 'glacies', ('高频', '直伤'), 'skill'),
    CatalystInfo('翠绿铜', 2, 'fulmen', ('高频', '直伤'), 'normal'),
    CatalystInfo('粒子碳', 2, 'radiatio', ('高频', '异常'), 'normal'),
    CatalystInfo('熟水银', 2, 'alba', ('高频', '异常'), 'skill'),
    CatalystInfo('星光晶', 2, None, ('高频', '真伤'), 'normal'),
    CatalystInfo('炽热矾', 2, 'ignis', ('低频', '直伤'), 'normal'),
    CatalystInfo('棱冰方', 2, 'glacies', ('低频', '直伤'), 'skill'),
    CatalystInfo('雷击铜', 2, 'fulmen', ('低频', '异常'), 'normal'),
    CatalystInfo('交响钴', 2, 'radiatio', ('低频', '异常'), 'skill'),
    CatalystInfo('律钴华', 2, 'ferrugo', ('低频', '异常'), 'normal'),
    CatalystInfo('榴尖晶', 2, None, ('低频', '直伤', '真伤'), 'normal'),
    CatalystInfo('金晶硫', 2, None, ('低频', '真伤'), 'normal'),
    CatalystInfo('绯硫磺', 2, 'ignis', ('破韧', '直伤'), 'skill'),
    CatalystInfo('冰海纹', 2, 'glacies', ('破韧', '直伤'), 'skill'),
    CatalystInfo('雷击灰', 2, 'fulmen', ('破韧', '异常'), 'skill'),
    CatalystInfo('沉枢铁', 2, 'radiatio', ('破韧', '异常'), 'skill'),
    CatalystInfo('四季石', 2, None, ('破韧', '真伤'), 'normal'),
    CatalystInfo('深红银', 2, 'ignis', ('持续', '直伤'), 'normal'),
    CatalystInfo('钴华簇', 2, 'glacies', ('持续', '直伤'), 'normal'),
    CatalystInfo('金绿柱', 2, 'gravitas', ('持续', '直伤'), 'skill'),
    CatalystInfo('极钴华', 2, 'radiatio', ('持续', '异常'), 'normal'),
    CatalystInfo('昏星粉', 2, 'alba', ('持续', '异常'), 'normal'),
    CatalystInfo('消溶盐', 2, 'ferrugo', ('持续', '异常'), 'skill'),
    CatalystInfo('钝光金', 2, 'ferrugo', ('持续', '异常'), 'any'),
    CatalystInfo('彩蝶晶', 2, None, ('持续', '真伤'), 'normal'),
    CatalystInfo('流银方', 2, 'ferrugo', ('协战', '直伤'), 'skill'),
    CatalystInfo('金辉盐', 2, 'gravitas', ('协战', '异常'), 'skill'),
    CatalystInfo('泪坦桑', 2, 'fulmen', ('协战', '直伤'), 'skill'),
    CatalystInfo('玫瑰矾', 2, 'radiatio', ('协战', '异常'), 'skill'),
    CatalystInfo('南红石', 2, 'ignis', ('协战', '直伤'), 'skill'),
    CatalystInfo('南极水', 2, 'glacies', ('协战', '异常'), 'skill'),
    CatalystInfo('爆裂硝', 2, None, ('协战', '增益'), 'skill'),
    CatalystInfo('红碧玺', 2, None, ('协战', '生存'), 'skill'),
    CatalystInfo('橘火石', 2, None, ('协战', '增益'), 'skill'),
    CatalystInfo('蛇杖石', 2, None, ('协战', '生存'), 'skill'),
    CatalystInfo('暖阳石', 2, None, ('协战', '生存'), 'skill'),
    CatalystInfo('车渠贝', 2, None, ('协战', '增益'), 'skill'),
    CatalystInfo('焰中影', 2, None, ('协战', '生存'), 'any'),
)

PRIVILEGE_CARDS: tuple[PrivilegeCardInfo, ...] = (
    PrivilegeCardInfo('午后秘话', 2, ('高频',), None, None, False),
    PrivilegeCardInfo('同频回响', 2, ('高频',), 'ignis', None, False),
    PrivilegeCardInfo('聚光灯下', 2, ('高频', '持续'), None, None, False),
    PrivilegeCardInfo('灵性增幅', 3, ('高频',), None, None, False),
    PrivilegeCardInfo('延音踏板', 3, ('高频',), None, None, False),
    PrivilegeCardInfo('甲胄洞穿', 4, ('持续', '直伤'), None, None, True),
    PrivilegeCardInfo('刻录唱片', 4, ('高频',), None, None, False),
    PrivilegeCardInfo('落日海滩', 2, ('低频',), None, None, False),
    PrivilegeCardInfo('狩猎季节', 2, ('低频', '持续'), None, None, False),
    PrivilegeCardInfo('猎场谣言', 3, ('低频',), None, None, False),
    PrivilegeCardInfo('齿轮咬合', 3, (), None, None, False),
    PrivilegeCardInfo('齿轮旋转', 4, ('低频',), None, None, False),
    PrivilegeCardInfo('宫廷舞蹈', 4, ('低频',), None, None, False),
    PrivilegeCardInfo('弱点识破', 2, ('破韧',), None, None, False),
    PrivilegeCardInfo('深夜舞厅', 2, ('破韧',), None, None, False),
    PrivilegeCardInfo('暮霭昏沉', 2, ('破韧', '持续'), None, None, False),
    PrivilegeCardInfo('玻璃人偶', 3, (), None, None, False),
    PrivilegeCardInfo('银色舞鞋', 3, ('破韧', '持续'), None, None, True),
    PrivilegeCardInfo('舞曲的回声', 3, ('大招', '破韧'), None, None, True),
    PrivilegeCardInfo('双重奇袭', 4, (), None, None, True),
    PrivilegeCardInfo('追猎的印记', 4, ('破韧',), None, None, False),
    PrivilegeCardInfo('独舞之人', 4, ('破韧',), None, None, False),
    PrivilegeCardInfo('破晓金星', 2, ('持续',), None, None, False),
    PrivilegeCardInfo('血酒之吻', 2, ('持续',), None, None, False),
    PrivilegeCardInfo('诞生的星', 2, ('持续',), 'ignis', None, False),
    PrivilegeCardInfo('纸醉金迷', 3, ('持续',), None, None, False),
    PrivilegeCardInfo('盛血酒杯', 3, ('持续',), None, None, False),
    PrivilegeCardInfo('指数增长', 3, ('持续',), None, None, False),
    PrivilegeCardInfo('带翅的流言', 3, ('持续',), None, None, False),
    PrivilegeCardInfo('指数爆炸', 3, ('持续', '直伤'), None, None, True),
    PrivilegeCardInfo('晚宴的毒汤', 4, ('持续',), None, None, False),
    PrivilegeCardInfo('红色假面', 4, ('持续',), None, None, False),
    PrivilegeCardInfo('黑色蜂蜜', 4, ('持续',), None, None, False),
    PrivilegeCardInfo('开幕鸣铳', 2, ('持续', '直伤'), None, None, True),
    PrivilegeCardInfo('地窖陈酿', 2, ('直伤',), None, None, True),
    PrivilegeCardInfo('地窖新酒', 2, ('直伤',), None, None, True),
    PrivilegeCardInfo('开幕示威', 3, ('持续', '直伤'), None, None, True),
    PrivilegeCardInfo('酩酊大醉', 3, ('生存', '直伤'), None, None, True),
    PrivilegeCardInfo('香槟喷涌', 3, ('持续', '直伤'), None, None, True),
    PrivilegeCardInfo('点燃苦艾', 4, ('直伤',), None, None, True),
    PrivilegeCardInfo('手抄本·直击', 4, (), None, None, False),
    PrivilegeCardInfo('狩猎的骑士', 4, ('直伤',), None, None, True),
    PrivilegeCardInfo('吟游诗人之弓', 2, ('异常', '直伤'), None, None, True),
    PrivilegeCardInfo('吟游诗人之琴', 2, ('异常', '直伤'), None, None, True),
    PrivilegeCardInfo('梦乡的共鸣', 3, ('异常',), None, None, False),
    PrivilegeCardInfo('升华的共鸣', 3, ('异常',), None, None, False),
    PrivilegeCardInfo('弹奏竖琴', 4, ('异常', '直伤'), None, None, True),
    PrivilegeCardInfo('手抄本·异常', 4, (), None, None, False),
    PrivilegeCardInfo('狩猎的弓箭手', 4, ('异常', '直伤'), None, None, True),
    PrivilegeCardInfo('万物低语', 4, ('异常', '直伤'), None, None, True),
    PrivilegeCardInfo('高声合唱', 4, ('异常', '高频'), None, None, False),
    PrivilegeCardInfo('万物喝彩', 4, ('异常',), None, None, False),
    PrivilegeCardInfo('授勋仪式', 2, ('直伤',), None, None, True),
    PrivilegeCardInfo('无血的加护', 2, ('直伤',), None, None, True),
    PrivilegeCardInfo('缺血的加护', 3, ('生存', '直伤'), None, None, True),
    PrivilegeCardInfo('行进的号角', 3, ('持续', '直伤'), None, None, True),
    PrivilegeCardInfo('至死方休', 3, ('持续', '生存', '直伤'), None, None, True),
    PrivilegeCardInfo('以身化盾', 4, ('生存',), None, None, False),
    PrivilegeCardInfo('炼金药·攻击', 4, ('直伤',), None, None, True),
    PrivilegeCardInfo('处刑之王', 4, ('直伤',), None, None, True),
    PrivilegeCardInfo('密信的指引', 2, ('生存',), None, None, True),
    PrivilegeCardInfo('药用铃兰', 2, ('生存',), None, None, False),
    PrivilegeCardInfo('安神的草药', 2, ('生存',), None, None, True),
    PrivilegeCardInfo('无垢锋芒', 3, ('生存',), None, None, True),
    PrivilegeCardInfo('零值收敛', 3, ('生存',), None, None, False),
    PrivilegeCardInfo('开幕游行', 3, ('生存',), None, None, False),
    PrivilegeCardInfo('过度保护', 4, ('持续', '生存'), None, None, False),
    PrivilegeCardInfo('炼金药·生命', 4, ('生存',), None, None, False),
    PrivilegeCardInfo('生长祝福', 4, ('生存',), None, None, False),
    PrivilegeCardInfo('虔诚的祈祷', 2, ('直伤',), None, None, True),
    PrivilegeCardInfo('加护之盾', 2, ('生存',), None, None, False),
    PrivilegeCardInfo('青铜圆盾', 2, ('持续', '生存'), None, None, False),
    PrivilegeCardInfo('苦难与奇迹', 3, (), None, None, False),
    PrivilegeCardInfo('奖励小圆饼', 3, ('持续', '生存', '直伤'), None, None, True),
    PrivilegeCardInfo('以残躯铸盾', 3, ('生存',), None, None, False),
    PrivilegeCardInfo('炼金药·防御', 3, ('直伤',), None, None, True),
    PrivilegeCardInfo('盾与意志', 4, ('生存', '直伤'), None, None, True),
    PrivilegeCardInfo('盾上家徽', 4, ('生存',), None, None, False),
    PrivilegeCardInfo('挑战之猎物', 2, ('破韧',), None, None, True),
    PrivilegeCardInfo('奇袭的回声', 2, (), None, None, False),
    PrivilegeCardInfo('短暂的终结', 2, (), None, None, False),
    PrivilegeCardInfo('开始与终结', 2, (), None, None, False),
    PrivilegeCardInfo('印记之猎物', 3, ('破韧',), None, None, True),
    PrivilegeCardInfo('背负枷锁之人', 3, (), None, None, False),
    PrivilegeCardInfo('开幕准备', 3, (), None, None, False),
    PrivilegeCardInfo('鸢盾与骑枪', 3, ('生存',), None, None, False),
    PrivilegeCardInfo('秘银鸢盾', 3, ('真伤', '生存'), None, None, False),
    PrivilegeCardInfo('须臾繁华', 4, ('高频', '低频'), None, None, False),
    PrivilegeCardInfo('挥金如土', 4, ('直伤',), None, None, True),
    PrivilegeCardInfo('秘银重盾', 4, ('真伤',), None, None, False),
    PrivilegeCardInfo('马车冲撞', 4, ('低频',), None, None, False),
    PrivilegeCardInfo('等价交易', 4, ('生存',), None, None, False),
    PrivilegeCardInfo('赏金猎人', 4, (), None, None, False),
    PrivilegeCardInfo('隐秘的成长', 4, (), None, None, False),
    PrivilegeCardInfo('锋利的兵刃', 2, (), None, None, True),
    PrivilegeCardInfo('手抄本·击打', 3, (), None, None, False),
    PrivilegeCardInfo('高塔的泣声', 4, (), None, None, False),
    PrivilegeCardInfo('淬火的箭矢', 2, (), None, None, True),
    PrivilegeCardInfo('巷尾悬案', 3, ('生存',), None, None, False),
    PrivilegeCardInfo('手抄本·秘术', 3, (), None, None, False),
    PrivilegeCardInfo('荣誉的决斗', 2, (), None, None, True),
    PrivilegeCardInfo('演出安可', 3, (), None, None, False),
    PrivilegeCardInfo('手抄本·终结', 3, (), None, None, False),
    PrivilegeCardInfo('追猎的狂喜', 3, (), None, None, False),
    PrivilegeCardInfo('冰镇潘趣', 4, ('直伤',), None, None, True),
    PrivilegeCardInfo('游骑兵的慷慨', 4, (), None, None, False),
    PrivilegeCardInfo('再看一次烟火', 4, (), None, 'alf', False),
    PrivilegeCardInfo('女仆的尝试', 4, (), None, 'alf', False),
    PrivilegeCardInfo('血橙与琴蕾', 4, (), None, 'argos', False),
    PrivilegeCardInfo('冰块切割', 4, ('持续',), 'glacies', 'argos', False),
    PrivilegeCardInfo('日程空闲', 4, (), None, 'bentham', False),
    PrivilegeCardInfo('多线程工作', 4, (), None, 'bentham', False),
    PrivilegeCardInfo('拧动扳手', 4, (), None, 'captain-kaboom', False),
    PrivilegeCardInfo('连环爆破熊', 4, (), None, 'captain-kaboom', False),
    PrivilegeCardInfo('火海流淌', 4, (), None, 'cinderella', False),
    PrivilegeCardInfo('火中锻剑', 4, ('持续', '真伤'), None, 'cinderella', False),
    PrivilegeCardInfo('香料与甜甜圈', 4, (), None, 'cynthia-ii', False),
    PrivilegeCardInfo('美好砂糖', 4, (), None, 'cynthia-ii', False),
    PrivilegeCardInfo('猎鹿时节', 4, (), 'gravitas', 'detective-muninn', False),
    PrivilegeCardInfo('猎狼时节', 4, (), None, 'detective-muninn', False),
    PrivilegeCardInfo('薄荷与迷迭香', 4, (), None, 'firtho', False),
    PrivilegeCardInfo('药草浸润', 4, ('生存',), None, 'firtho', False),
    PrivilegeCardInfo('英勇与怜悯', 4, ('生存',), None, 'gratia', False),
    PrivilegeCardInfo('荣誉与谦卑', 4, (), None, 'gratia', False),
    PrivilegeCardInfo('拍摄取证', 4, (), None, 'grimm', False),
    PrivilegeCardInfo('深入调查', 4, (), None, 'grimm', False),
    PrivilegeCardInfo('介入研究', 4, (), None, 'gucia', False),
    PrivilegeCardInfo('博闻深思', 4, (), None, 'gucia', False),
    PrivilegeCardInfo('闪电与雷鸣', 4, (), None, 'lorin', False),
    PrivilegeCardInfo('再来一杯', 4, (), None, 'lorin', False),
    PrivilegeCardInfo('欢宴时刻', 4, (), None, 'red-rose', False),
    PrivilegeCardInfo('咏爱之人', 4, (), None, 'red-rose', False),
    PrivilegeCardInfo('公正裁决', 4, (), None, 'rex', False),
    PrivilegeCardInfo('雨夜追凶', 4, (), None, 'rex', False),
    # 本地现行表中可识别的补录，是否掉落以实机画面为准。
    PrivilegeCardInfo('爵士大调', 3, ('高频',), None, None, False),
    PrivilegeCardInfo('双重升华', 2, ('低频',), None, None, False),
    PrivilegeCardInfo('摸奖轮盘', 3, ('低频',), None, None, False),
    PrivilegeCardInfo('满载而归', 4, (), None, None, False),
    PrivilegeCardInfo('快马加鞭', 2, (), None, None, False),
    PrivilegeCardInfo('开幕礼花', 4, ('高频', '低频', '破韧', '持续'), None, None, False),
)

CURIOS: tuple[CurioInfo, ...] = (
    CurioInfo('祈梦之罟', 3, 16.0, (), ()),
    CurioInfo('守护吊坠', 3, 18.0, (), ()),
    CurioInfo('警用餐盒', 3, 20.0, (), ()),
    CurioInfo('启动资金', 2, 20.0, (), ()),
    CurioInfo('公正之秤', 4, 18.0, (), ()),
    CurioInfo('贪婪之口', 1, -75.0, (), ()),
    CurioInfo('黄金壶', 2, 24.0, (), ()),
    CurioInfo('促销优惠券', 2, 16.0, (), ()),
    CurioInfo('贵宾服务礼单', 1, -80.0, (), ()),
    CurioInfo('下行债券', 1, -85.0, (), ()),
    CurioInfo('上行债券', 2, 18.0, (), ()),
    CurioInfo('翻倍的筹码', 3, 22.0, (), ()),
    CurioInfo('奥古利亚纪念币', 4, 22.0, (), ()),
    CurioInfo('秘密雪克杯', 2, 34.0, (), ()),
    CurioInfo('金枝之剪', 4, 12.0, ('生存', '直伤'), ()),
    CurioInfo('藏匿的尖刺', 4, 8.0, ('生存', '直伤'), ()),
    CurioInfo('饮鸩之鞭', 4, 38.0, ('高频', '直伤'), ()),
    CurioInfo('损坏的时间', 4, -45.0, (), ()),
    CurioInfo('强运纸牌', 4, 35.0, ('高频', '异常', '持续'), ()),
    CurioInfo('隐忍与爆发', 4, 14.0, ('低频',), ('高频',)),
    CurioInfo('训练的基础', 4, 22.0, ('高频', '低频', '直伤'), ('异常',)),
    CurioInfo('异常药剂测试', 4, 18.0, ('异常',), ('直伤',)),
    CurioInfo('双重灼烧', 4, 42.0, ('直伤', '高频', '低频'), ()),
    CurioInfo('噩梦侵蚀', 4, 16.0, ('持续',), ()),
    CurioInfo('苦修之路', 4, 15.0, (), ()),
    CurioInfo('追猎', 4, 30.0, (), ()),
    CurioInfo('加护勋章', 4, 24.0, ('生存',), ()),
    CurioInfo('幸运吊坠', 4, 26.0, ('高频', '大招'), ()),
)

CATALYSTS_BY_NAME: dict[str, CatalystInfo] = {c.name: c for c in CATALYSTS}
PRIVILEGE_BY_NAME: dict[str, PrivilegeCardInfo] = {c.name: c for c in PRIVILEGE_CARDS}
CURIOS_BY_NAME: dict[str, CurioInfo] = {c.name: c for c in CURIOS}

# 本地资料基于同编号核对的旧显示名。保留旧偏好和不同版本 OCR。
_PRIVILEGE_ALIASES = {
    '烧录唱片': '刻录唱片',
    '齿轮啮合': '齿轮咬合',
    '默默成长': '隐秘的成长',
    '多工作业': '多线程工作',
    '转动扳手': '拧动扳手',
}
# 后五个是文字识别常认成的形近字、繁体字：雾淞晶、甲冑洞穿、荣誉的決斗、奧古利亚纪念币、黃金壶。牌名里没有它们。
_TITLE_DOTS = str.maketrans('淞冑決奧黃', '凇胄决奥黄', '·・•‧')


def _title_key(raw: str | None) -> str:
    if not isinstance(raw, str):
        return ''
    return ''.join(normalize('NFKC', raw).split()).strip('【】「」[]()').translate(_TITLE_DOTS)


def _title_index(table, aliases=None):
    index = {}
    extra = ((alias, table[name]) for alias, name in (aliases or {}).items())
    for title, item in (*table.items(), *extra):
        key = _title_key(title)
        # 规范化后若对应不同条目，不能拿先后顺序猜测。
        index[key] = item if key not in index or index[key] == item else None
    return index


_EXACT_TITLES = {
    '催化剂': _title_index(CATALYSTS_BY_NAME),
    '礼宾卡': _title_index(PRIVILEGE_BY_NAME, _PRIVILEGE_ALIASES),
    '纪念品': _title_index(CURIOS_BY_NAME),
}


def exact_item(kind: str, name: str | None) -> CatalystInfo | PrivilegeCardInfo | CurioInfo | None:
    """自动选卡只用规范化后的精确名字，不用相似字符串猜牌。"""
    return _EXACT_TITLES.get(kind, {}).get(_title_key(name))


def _clean_name(raw: str | None) -> str:
    if not raw or not isinstance(raw, str):
        return ""
    return _CLEAN_RE.sub("", raw)


def _lookup(raw: str | None, table: dict, *, cutoff: float = 0.66):
    key = _clean_name(raw)
    if not key:
        return None
    if key in table:
        return table[key]
    # OCR 偶发前后夹带多余字时，优先匹配最长包含词条
    contained = [name for name in table if len(name) >= 2 and name in key]
    if contained:
        return table[max(contained, key=len)]
    # OCR 单字错别字模糊容错
    matches = difflib.get_close_matches(key, table.keys(), n=1, cutoff=cutoff)
    return table[matches[0]] if matches else None


def resolve_catalyst(name: str | None) -> CatalystInfo | None:
    return exact_item('催化剂', name) or _lookup(name, CATALYSTS_BY_NAME)


def resolve_privilege_card(name: str | None) -> PrivilegeCardInfo | None:
    return exact_item('礼宾卡', name) or _lookup(name, PRIVILEGE_BY_NAME)


def resolve_curio(name: str | None) -> CurioInfo | None:
    return exact_item('纪念品', name) or _lookup(name, CURIOS_BY_NAME)
