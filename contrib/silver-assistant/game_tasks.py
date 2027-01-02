"""Bounded actions for the background worker."""
from client import Stop
from vision import Page,words,exploring,combat_hud,hp_bar
from daily_survey import checked,points,red_tiers
from growth import ensure

def daily(c,collect=False):
    a,p=c.open_list()
    p.guard()
    count=points(p)
    if count is None:count=points(Page(words(a,(235,288,462,858),1.75)))
    ensure(count is not None,'无法验证足迹数值，未领取')
    gifts=red_tiers(a)
    current=f'足迹 {count}/100，亮起档位 {gifts}'
    if not collect or (count>=100 and not gifts):return current+'，未领取'
    c.log(current)
    return c.claim_available()

def fight(c,steps=24):
    def active(a):
        return not exploring(a) and hp_bar(a) and combat_hud(a)
    if not all(active(c.grab()) for _ in range(2)):raise Stop('未读到稳定的战斗界面和敌方血条')
    for i in range(steps):
        if not active(c.grab()):return '已停止输出，血条或战斗界面变化。未判定胜负'
        if i%4==0:c.tap('Q',.065)
        if i%3==0:c.tap('E',.075)
        if not active(c.grab()):return '已停止输出，战斗画面发生变化'
        c.button('L',True)
        try:c.hold(.54)
        finally:c.button('L',False)
        c.hold(.15)
    return '达到单次战斗动作上限，未继续追击'
