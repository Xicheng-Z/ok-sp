"""CPU-only minimap registration, no neural nets, OCR or external services."""
import cv2,numpy as np, math
from dataclasses import dataclass
from atlas_store import BASE,WORLD as DATA,REV
from client import Stop
from vision import exploring
@dataclass(frozen=True)
class Fix:
    x:float
    y:float
    angle:float
    scale:float
    count:int
    error:float
    def distance(self,b):return math.hypot(self.x-b.x,self.y-b.y)
    def direction(self,point):
        theta=math.atan2(point.y-self.y,point.x-self.x)-math.radians(self.angle)
        return ['D','SD','S','SA','A','WA','W','WD'][round(theta/(math.pi/4))%8]
class Locator:
    def __init__(self):
        cv2.setNumThreads(4)
        self.det=cv2.SIFT_create(contrastThreshold=.022)
        cache=DATA/('定位_'+REV[:10]+'.npz')
        if not cache.exists():
            a=cv2.imdecode(np.fromfile(BASE/'assets/map.png',dtype=np.uint8),0)
            if a is None or a.shape!=(4096,6144):raise ValueError('底图不匹配')
            kp,desc=self.det.detectAndCompute(cv2.resize(a,None,fx=.54,fy=.54),None)
            xy=np.float32([k.pt for k in kp])/.54
            cache.parent.mkdir(exist_ok=True,parents=True)
            import tempfile,os
            with tempfile.NamedTemporaryFile(dir=cache.parent,delete=False) as f:
                np.savez(f,xy=xy,des=desc.astype(np.uint8))
            os.replace(f.name,cache)
        with np.load(cache,allow_pickle=False) as b:
            self.xy=b['xy']
            desc=b['des'].astype(np.float32)
        self.matcher=cv2.FlannBasedMatcher(dict(algorithm=1,trees=5),dict(checks=90))
        self.matcher.add([desc])
        self.matcher.train()
        y,x=np.mgrid[:185,:185]
        r=np.hypot(x-92,y-92.5)
        self.mask=np.uint8((r<75)&(r>15))*255
    def solve(self,img,mini=True):
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        kp,d=self.det.detectAndCompute(g,self.mask if mini else None)
        if d is None:raise Stop('没有可定位的道路')
        hits=[m for m,n in self.matcher.knnMatch(d,k=2) if m.distance<.845*n.distance]
        need=7 if mini else 48
        if len(hits)<need:raise Stop('地标不足，停止走位')
        src=np.float32([kp[m.queryIdx].pt for m in hits])
        dest=self.xy[[m.trainIdx for m in hits]]
        m,keep=cv2.estimateAffinePartial2D(src,dest,ransacReprojThreshold=3.6,maxIters=3500)
        if m is None or keep.sum()<need:raise Stop('底图匹配不充分，停止走位')
        ok=keep.ravel().astype(bool)
        src=src[ok]; dest=dest[ok]
        hull=cv2.contourArea(cv2.convexHull(src))
        if hull<(630 if mini else 7100) or len(np.unique(np.rint(dest/5),axis=0))<6:raise Stop('地标过于集中')
        scale=float(np.linalg.norm(m[:,0]))
        theta=math.degrees(math.atan2(m[1,0],m[0,0]))
        err=float(np.median(np.linalg.norm(src@m[:,:2].T+m[:,2]-dest,axis=1)))
        if (mini and not 1.30<scale<1.44) or (not mini and abs(theta)>1) or err>2.2:
            raise Stop('比例或残差异常')
        center=(92,92.5) if mini else (g.shape[1]*.5,g.shape[0]*.5)
        x,y=m@np.array([*center,1.])
        if not (0<x<6144 and 0<y<4096):raise Stop('定位已超出底图')
        return Fix(round(float(x),2),round(float(y),2),round(theta,2),round(scale,4),len(src),round(err,2))
    def map_center(self,a):
        return self.solve(cv2.resize(a[115:965,260:1660],None,fx=.55,fy=.55),False)
    def fix(self,a):
        if not exploring(a):raise Stop('请保持游戏处于地面探索页')
        return self.solve(a[50:235,98:283])
    def stable(self,c):
        prior=None
        for _ in range(6):
            a=c.grab()
            try:current=self.fix(a)
            except Stop:
                c.sleep(.06)
                prior=None
                continue
            if prior and current.distance(prior)<3 and abs((current.angle-prior.angle+180)%360-180)<3.2:
                return current
            prior=current
        raise Stop('没有获得连续稳定的地面定位，未继续')
