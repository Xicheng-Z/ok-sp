"""One foreground run. Loading is passive; never sign in or operate payment dialogs."""
from tasks import (Stop, ROOT, Page, words, exploring, hp_bar, combat_hud, battle, daily,
                   score, readimg, check_role, train, BOOK)
import cv2
from time import monotonic

session=ROOT/'session_label.png'
def ready(a):
    if score(a[446:510,1810:1900],session)<.75: return False
    phrase=''.join(w.s for w in words(a,(661,707,1259,819),1.6) if w.score>=.53).upper()
    return phrase=='CLICKTOSTART'

def guarded(p):
    p.guard()
    if p.any('验证码','登录账号','扫码登录','账号登录','点击登录','用户协议','请登录','确认','确定','是否','重试','网络错误','断开连接','服务器维护'):
        raise Stop('检测到登录、确认或连接提示，已停止，不会代为确认')


def once(c,seconds=90,rotate=False,amount=1,wait=180):
    """Operate only on known states. One title click, one encounter and one reward pass."""
    entered=False
    deadline=monotonic()+wait
    c.log('正在识别游戏状态。遇到登录、购买和升级确认时会停止。')
    while True:
        c.check()
        if monotonic()>deadline: raise Stop('等待可识别画面超时，已停止。')
        try:
            a=c.grab()
        except Stop as err:
            if '画面不可读' not in str(err): raise
            c.sleep(1)
            continue
        if ready(a):
            guarded(Page(words(a)))
            if entered: raise Stop('游戏仍停在标题页，未重复点击。请检查游戏是否接收输入。')
            if c.preview: return '已识别开始页。实际运行将进入游戏并检查日常。'
            c.sleep(.45)
            if not ready(c.grab()): continue
            c.log('开始按钮和已登录标识均已确认，尝试进入游戏。')
            c.fire('左键',xy=(960,762))
            entered=True
            c.sleep(6)
            continue
        if exploring(a):
            c.sleep(.45)
            if not exploring(c.grab()): continue
            c.log('已进入探索，接下来检查城中漫游。')
            return daily(c)
        if hp_bar(a) and combat_hud(a):
            c.sleep(.25)
            b=c.grab()
            if hp_bar(b) and combat_hud(b):
                return battle(c,seconds,True,rotate,True)
            continue
        p=Page(words(a))
        c.check()
        guarded(p)
        if p.daily or p.daily_button(a):
            return daily(c)
        if p.any('角色身份','潜质突破','角色升级','搭档升级','升级材料'):
            check_role(a,p)
            if not BOOK.exists(): raise Stop('尚无普通材料样本，未操作角色。')
            return train(c,amount)
        if p.any('角色','商城','充值','编队','背包','设置菜单','退出副本','重试','主菜单','委托列表'):
            raise Stop('当前菜单不属于本轮任务，未操作。')
        if c.preview: return '未发现可执行任务。若仍在启动，请等待标题页出现 CLICK TO START。'
        c.sleep(1.3)
