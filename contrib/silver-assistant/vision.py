from client import *
from functools import lru_cache
from dataclasses import dataclass
import re

@dataclass(frozen=True)
class Word:
    s: str
    x: int
    y: int
    score: float=1
    @property
    def point(self): return self.x,self.y

engine=None
def words(img,region=(0,0,1920,1080),scale=1):
    global engine
    if engine is None:
        from rapidocr_onnxruntime import RapidOCR
        engine=RapidOCR(use_angle_cls=False)
    x,y,r,b=region
    a=img[y:b,x:r]
    if scale!=1: a=cv2.resize(a,None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC)
    result,_=engine(a,use_cls=False)
    out=[]
    for box,s,prob in result or []:
        if float(prob)<.51: continue
        cx,cy=np.mean(box,axis=0)/scale
        out.append(Word(re.sub(r'\s+','',s),x+round(float(cx)),y+round(float(cy)),float(prob)))
    return out

class Page:
    def __init__(self,items):
        self.items=items
        self.text=' | '.join(t.s for t in items)
    def any(self,*labels): return any(k in self.text for k in labels)
    def find(self,*labels,region=(0,0,1920,1080),minimum=.66):
        l,t,r,b=region
        return next((w for w in self.items if w.s in labels and w.score>=minimum
                     and l<=w.x<=r and t<=w.y<=b),None)
    def guard(self):
        if self.any('充值','支付','购买','消耗反应符','晶体兑换','精力不足','补充精力','恢复精力','体力不足','补充体力','恢复体力','兑换体力',
                    '是否消耗','确认消耗','次数不足','材料不足','是否花费','确认兑换','使用道具','确定使用','是否使用',
                    '确认分解','确认出售','是否退出','网络异常','连接失败','重新登录','实名认证'):
            raise Stop('发现消费、确认或异常提示，交给你处理')
    @property
    def daily(self):
        title=self.find('城中漫游',region=(45,20,320,125),minimum=.57)
        tab=self.find('城中漫游',region=(250,185,500,287),minimum=.57)
        return bool((title or tab) and self.any('进度','登录游戏','累计消耗','释放3次绝技','漫游任务','足迹'))

    def rows(self):
        for t in self.items:
            if not (510<=t.x<=870 and 320<=t.y<=850 and t.score>=.58): continue
            match=re.fullmatch(r'[·•]?进度[:：]?(\d{1,4})[/／](\d{1,4})',t.s)
            if not match: continue
            current,total=map(int,match.groups())
            if not (0<=current<=total and total>0): continue
            title=next((v.s for v in self.items if 510<=v.x<=1030 and 45<t.y-v.y<101 and v.score>=.56),'任务')
            yield title,current,total,t.y

    def daily_button(self,frame=None):
        self.guard()
        if self.any('确认','确定','是否','获得奖励','获得物品','奖励详情','恭喜获得','获得道具','登录账号','验证码'):
            return None
        if self.daily:
            for title,current,total,y in self.rows():
                if current!=total: continue
                zone=(1470,y-67,1615,y-16)
                if self.find('前往','已领取','进行中','已完成',region=zone,minimum=.51): continue
                button=self.find('领取',region=zone,minimum=.56)
                if not button: continue
                if frame is not None:
                    roi=frame[button.y-30:button.y+30,1480:1610]
                    if score(roi,CLAIM)<.72: continue
                return button
            if frame is not None: return tier_target(self,frame)
            return None
        if not self.find('城中漫游',region=(45,20,320,125),minimum=.55) and self.any('待办事项','历练','作战范式','假想实验'):
            return self.find('城中漫游',region=(250,185,500,287),minimum=.63)

@lru_cache(maxsize=12)
def template(path):
    if not path.is_file():raise Stop('缺少本地识别模板 '+path.name)
    t=readimg(path)
    if t is None:raise Stop('无法读取本地识别模板 '+path.name)
    return t

CLAIM=ROOT/'claim.png'

def score(a,t):
    if isinstance(t,Path):t=template(t)
    return float(cv2.matchTemplate(a,t,cv2.TM_CCOEFF_NORMED).max())
anchors=[(x,y,[(ROOT/(n+suffix+'.png')) for suffix in ('','_live')]) for n,x,y in [('menu',1742,1024),('chat',45,1014),('task',45,152)]]
def exploring(img):
    hits=[]
    for x,y,paths in anchors:
        templates=[template(path) for path in paths]
        h,w=templates[0].shape[:2]
        roi=img[y-13:y+h+13,x-13:x+w+13]
        hits.append(max(score(roi,t) for t in templates))
    return hits[0]>.63 and max(hits[1:])>.60

def same_spot(a,b,xy,w=55,h=18):
    x,y=xy
    if not (w<=x<1920-w and h<=y<1080-h): return False
    t=a[y-h:y+h,x-w:x+w]
    return t.std()>9 and score(b[y-h:y+h,x-w:x+w],t)>.82

def hp_bar(img):
    # Candidate enemy bars only. A combat HUD must also be present.
    a=img[25:747,150:1770].astype(np.int16)
    b,g,r=cv2.split(a)
    mask=((r>135)&(r>g*1.48)&(r>b*1.55)).astype(np.uint8)
    mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((2,21),np.uint8))
    for c in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h=cv2.boundingRect(c)
        if 3<=h<=23 and w>=max(52,h*9) and cv2.contourArea(c)>.45*w*h:
            return True
    return False

def combat_hud(img):
    if exploring(img): return False
    profile=ROOT/'battle.npz'
    if profile.exists():
        with np.load(profile,allow_pickle=False) as d:
            x,y=map(int,d['pos'])
            t=d['patch']
        return score(img[y-15:y+t.shape[0]+15,x-15:x+t.shape[1]+15],t)>.83
    p=Page(words(img,(1250,640,1920,1080),1.5))
    return ((p.find('E','技能',minimum=.54) is not None and
             p.find('Q','绝技',minimum=.54) is not None) or
            (p.any('普通攻击','普攻','化解') and p.any('技能','绝技','闪避')))

def learn_hud(img,x,y):
    x,y=int(x),int(y)
    if exploring(img) or not (1210<=x<=1840 and 610<=y<=1030):
        raise Stop('请选择战斗画面右下角固定的战斗专属按键标识')
    t=img[y-23:y+23,x-42:x+42]
    if t.std()<22: raise Stop('所选区域缺少特征，请点在清晰的按键图标上')
    np.savez(ROOT/'battle.npz',pos=[x-42,y-23],patch=t)






TIER=ROOT/'tier.png'
TIERS=((20,687),(40,601),(60,514),(80,428),(100,341))

def lit_gift(a,y):
    # The badge sits above and to the right of the luminous gift, not in the task list.
    b,g,r=cv2.split(a[y-31:y-10,341:363].astype(np.int16))
    if np.count_nonzero((r>175)&(r-g>85)&(r-b>90))<49: return False
    icon=a[y-23:y+24,304:351]
    return icon.mean()>127 and score(a[y-28:y+29,299:356],TIER)>.72

def tier_target(page,a):
    if not page.daily or not list(page.rows()): return None
    for level,y in TIERS:
        if not lit_gift(a,y): continue
        # Read only the left track at higher resolution if full-page OCR missed a number.
        for col in (page,None):
            if col is None: col=Page(words(a,(258,300,460,876),1.5))
            if not col.find(str(level),region=(385,y-12,423,y+12),minimum=.56): continue
            counts=[int(t.s) for t in col.items if 333<=t.x<=421 and 790<=t.y<=839
                    and t.score>=.55 and re.fullmatch(r'[1-9][0-9]|1[0-7]0',t.s)]
            # A task credited at 50 can take the displayed total past 100, e.g. 130.
            if len(counts)==1 and counts[0]>=level:
                return Word(f'{level}档礼包',327,y)
            if counts: return None
    return None
