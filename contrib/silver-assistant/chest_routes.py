"""Local ground path planning. The overhead map is guidance, not a collision mesh."""
import heapq,math,time,json
from functools import lru_cache
from client import Stop,cv2,np
from atlas_store import BASE,WORLD as DATA,write_json
from atlas_cv import Fix

STEP=8
WALLS=DATA/'受阻路段.json'
TTL=1800
def xy(p):return p.x,p.y
def node(x,y):return Fix(x,y,0,1,0,0)
def wall(f,goal):
    # Exclude the edge immediately in front of the player, not the whole starting tile.
    x,y=xy(f)
    dist=max(f.distance(goal),1)
    return round(x+(goal.x-x)*15/dist),round(y+(goal.y-y)*15/dist)

def failed(now=None):
    t=time.time() if now is None else now
    if not WALLS.exists():return []
    data=json.loads(WALLS.read_text('utf8'))
    return [p for p in data if 0<=t-p['at']<TTL][-80:]

def remember_wall(f,goal,ident):
    x,y=wall(f,goal)
    rows=failed()
    if not any(math.hypot(x-p['x'],y-p['y'])<7 for p in rows):
        rows.append(dict(x=x,y=y,at=time.time(),id=ident))
        write_json(WALLS,rows[-80:])
    return rows

def distance_to_line(p,a,b):
    dx,dy=b.x-a.x,b.y-a.y
    k=max(0,min(1,((p['x']-a.x)*dx+(p['y']-a.y)*dy)/max(1,dx*dx+dy*dy)))
    return math.hypot(a.x+k*dx-p['x'],a.y+k*dy-p['y'])

def obstructed(f,route,blocks):
    for b in route:
        if any(distance_to_line(p,f,b)<11 for p in blocks):return True
        f=b
    return False

@lru_cache(maxsize=1)
def cost_grid():
    a=cv2.imdecode(np.fromfile(BASE/'assets/map.png',np.uint8),1)
    if a is None or a.shape[:2]!=(4096,6144):raise Stop('地面底图异常')
    # Cobblestone tends to be smooth and grey. Roof edges, water and planting
    # have a higher travel cost. A lone colour never proves a tile is impassable.
    shape=(a.shape[1]//STEP,a.shape[0]//STEP)
    b,g,r=cv2.split(cv2.resize(a,shape,interpolation=cv2.INTER_AREA).astype(np.float32))
    grey=cv2.cvtColor(a,cv2.COLOR_BGR2GRAY)
    edge=cv2.resize(cv2.Canny(grey,62,115),shape,interpolation=cv2.INTER_AREA)/255.
    roof=(r-g>30)&(r>115)
    trees=(g>b+17)&(g>=r-5)
    water=(b>r+13)&(g<84)
    return 1.+np.minimum(3.,edge*9)+roof*6+trees*2.5+water*6+(r<38)*3

def trace(cost,src,end):
    w,h=cost.shape[1],cost.shape[0]
    def valid(x,y):return 0<=x<w and 0<=y<h and math.isfinite(cost[y,x])
    if not valid(*src) or not valid(*end):return []
    queue=[(math.dist(src,end),0.,src)]
    best={src:0.}
    came={}
    while queue:
        _,paid,(x,y)=heapq.heappop(queue)
        if paid>best[(x,y)]:continue
        if (x,y)==end:
            line=[end]
            while line[-1]!=src:line.append(came[line[-1]])
            return line[::-1]
        for dx,dy in ((1,0),(0,1),(-1,0),(0,-1),(-1,-1),(1,1),(-1,1),(1,-1)):
            nx,ny=x+dx,y+dy
            if not valid(nx,ny):continue
            if dx and dy and (not valid(x+dx,y) or not valid(x,y+dy)):continue
            new=paid+float(cost[ny,nx])*(math.sqrt(2) if dx and dy else 1.)
            if new>=best.get((nx,ny),math.inf):continue
            best[nx,ny]=new
            came[nx,ny]=(x,y)
            heapq.heappush(queue,(new+math.hypot(end[0]-nx,end[1]-ny),new,(nx,ny)))
    return []

def plan(f,m,blocks):
    weights=cost_grid()
    def cell(p):return int(p.x//STEP),int(p.y//STEP)
    a,b=cell(f),cell(m)
    x0=max(0,min(a[0],b[0])-22)
    y0=max(0,min(a[1],b[1])-22)
    cost=weights[y0:max(a[1],b[1])+23,x0:max(a[0],b[0])+23].copy()
    def local(pair):return pair[0]-x0,pair[1]-y0
    yy,xx=np.mgrid[:cost.shape[0],:cost.shape[1]]
    for p in blocks:
        dist=np.hypot((xx+x0+.5)*STEP-p['x'],(yy+y0+.5)*STEP-p['y'])
        cost[dist<25]+=7
        cost[dist<13]=np.inf
    src=local(a)
    cost[src[1],src[0]]=1.
    pts=trace(cost,src,local(b))
    if not pts:return []
    # Straighten short turns only when the proposed shortcut avoids all known obstructions.
    route=[]
    start=f
    i=1
    while i<len(pts):
        chosen=None
        for k in range(min(i+3,len(pts)-1),i-1,-1):
            x,y=pts[k]
            nxt=node((x+x0+.5)*STEP,(y+y0+.5)*STEP)
            if not obstructed(start,[nxt],blocks):
                chosen=(k,nxt)
                break
        if not chosen:return []
        k,start=chosen
        i=k+1
        route.append(start)
    if route and route[-1].distance(m)<=7:route.pop()
    route.append(m)
    if obstructed(f,route,blocks):return []
    return route

def saved(f,m):
    path=DATA/'途经点'/(m.id+'.json')
    if not path.exists():return []
    from atlas_actions import path_for
    line=path_for(m,json.loads(path.read_text('utf8')))
    if len(line)<2:return []
    dist,i=min((p.dist(f.x,f.y),i) for i,p in enumerate(line))
    if dist>60 or i==len(line)-1:return []
    route=line[i:]
    if any(p.dist(q.x,q.y)>250 for p,q in zip(route,route[1:])):return []
    return route


def alternate(f,m,entry,hints,blocks):
    """Pick a different incoming direction. Cap distance and never invent a height."""
    if f.distance(m)>14:return [],''
    earlier=math.atan2(entry[1]-m.y,entry[0]-m.x) if entry else None
    if earlier is None and not hints:return [],''
    choices=[]
    def run_length(line,start):
        return sum(math.hypot(a.x-b.x,a.y-b.y) for a,b in zip([start]+line,line))
    def compare(angle,origin,radius):
        if earlier is not None and math.cos(angle-earlier)>.34:return
        x,y=m.x+radius*math.cos(angle),m.y+radius*math.sin(angle)
        if not (4<=x<6140 and 4<=y<4092):return
        pivot=node(round(x),round(y))
        if f.distance(pivot)<15:return
        outward=plan(f,pivot,blocks)
        if not outward:return
        inward=plan(pivot,m,blocks)
        if not inward:return
        line=outward+inward
        length=run_length(line,f)
        if length>radius*3.3+12 or obstructed(f,line,blocks):return
        before=next((p for p in reversed([pivot]+inward[:-1]) if math.hypot(p.x-m.x,p.y-m.y)>12),None)
        if not before:return
        theta=math.atan2(before.y-m.y,before.x-m.x)
        if earlier is not None and math.cos(theta-earlier)>.45:return
        cost=cost_grid()
        score=length+sum(float(cost[int(p.y//STEP),int(p.x//STEP)])*2 for p in line[:-1])
        choices.append((score,line,origin))
    for ident,angle in hints:
        compare(angle,ident,44)
    if not choices and earlier is not None:
        for turn in (math.pi,-math.pi/2,math.pi/2):
            compare(earlier+turn,'侧向绕行',32)
    if not choices:return [],''
    _,line,origin=min(choices,key=lambda c:c[0])
    return line,origin
