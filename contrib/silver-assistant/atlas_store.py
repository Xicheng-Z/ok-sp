"""Read the user's private Gucia Library data without importing scripts."""
import json,math,re,os,tempfile
from dataclasses import dataclass,asdict
from pathlib import Path
from map_fetch import BASE,REV,SOURCE
ROOT=Path(__file__).resolve().parent
DATA=ROOT/'探索存档'
CHESTS={'chest_white','Chest_Medium','chest_gold','chest_safe','chest_sky'}
PUZZLES={'explore_'+s for s in ('grid','doorlock','scene','restart','repair','cell','wallgame','calibrate')}
SIMPLE={'chest_white','Chest_Medium','chest_gold'}
def write_json(path,obj):
    path=Path(path)
    path.parent.mkdir(exist_ok=True,parents=True)
    f=tempfile.NamedTemporaryFile('w',dir=path.parent,delete=False,encoding='utf-8')
    try:
        with f:json.dump(obj,f,ensure_ascii=False,indent=1,allow_nan=False)
        # Windows readers may briefly hold the previous version without delete sharing.
        import time
        for retry in range(9):
            try:
                os.replace(f.name,path)
                return
            except PermissionError:
                if retry==8:raise
                time.sleep(.01*(retry+1))
    finally:
        Path(f.name).unlink(missing_ok=True)
def datajs(name,token):
    s=(BASE/name).read_text(encoding='utf-8-sig')
    return json.JSONDecoder().raw_decode(s.split(token,1)[1].lstrip())[0]
@dataclass(frozen=True)
class Point:
    id:str
    item:str
    name:str
    zone:str
    x:float
    y:float
    z:int|None
    floor:str
    note:str
    code:str
    uncertain:bool
    pin:str
    seq:int
    photo:str
    @property
    def kind(self):
        if self.item in CHESTS:return '宝箱'
        if self.item in PUZZLES:return '解谜'
        if self.item=='explore_pin':return '图钉'
        return '其他'
    def dist(self,x,y):return math.hypot(x-self.x,y-self.y)
    @property
    def walkable(self):return self.floor=='surface' and not self.uncertain and self.kind in ('宝箱','解谜','图钉') and self.item!='chest_sky'
class Atlas:
    def __init__(self):
        self.layers={'surface':('地面',6144,4096,BASE/'assets/map.webp')}
        for area in datajs('indoor-data.js','window.INDOOR =')['scenes']:
            for f in area['floors']:
                i=f['id']
                if not re.fullmatch('floor_[0-9]+',i):raise ValueError('楼层编号错误')
                self.layers[i]=(area['name']+' '+f['label'],f['w'],f['h'],BASE/'assets/floors'/(i+'.webp'))
        self.types={v['id']:v['name'] for group in datajs('data.js','const categories =') for v in group['items']}
        self.routes=datajs('surface-routes.js','const SURFACE_ROUTES =')
        order={}
        for items in self.routes.values():
            for line in items:
                order[line['pin']]=(line['pin'],0,line['z'])
                for idx,(ident,z) in enumerate(line['stops'],1):order[ident]=(line['pin'],idx,z)
        self.db={}
        for fields,indices,rows in datajs('data.js','})('):
            for row in rows:
                m={k:row[j] for k,j in zip(fields,indices)}
                i=m['id']
                if i in self.db or not re.fullmatch('[A-Z0-9_-]{3,20}',i):raise ValueError('点位编号异常 '+i)
                indoor=m.get('indoor')
                if indoor:
                    layer,x,y=indoor['f'],indoor['x'],indoor['y']
                else:layer,x,y='surface',m['pos'][1],4096-m['pos'][0]
                _,w,h,_=self.layers[layer]
                if not (0<=x<w and 0<=y<h):raise ValueError('坐标越界 '+i)
                pin,n,z=order.get(i,('',0,None))
                kind=m['itemId']
                note=m.get('note','')
                num=re.search(r'密码[是为：: ]*([0-9]{4})(?![0-9])',note) if kind=='chest_safe' else None
                zone=m.get('region') or m['name'].rsplit('-',1)[-1]
                self.db[i]=Point(i,kind,self.types.get(kind,m['name'].split('-')[0]),zone,float(x),float(y),z,
                        layer,note,num[1] if num else '',bool(m.get('provisional')),pin,n,m.get('image',''))
    def around(self,x,y,kind='全部',zone='全部',layer='surface',hide=(),query='',route=False):
        rows=[m for m in self.db.values() if (layer in ('全部',m.floor)) and (zone in ('全部',m.zone)) and
            (kind in ('全部',m.kind,m.name) or (kind=='密码' and m.code) or (kind=='普通箱' and m.item in SIMPLE)) and
            m.id not in hide and query.lower() in (m.id+' '+m.name+' '+m.zone+' '+m.note+' '+m.pin).lower()]
        return sorted(rows,key=lambda m:(m.pin or 'ZZZZ',m.seq,m.id) if route else (m.dist(x,y),m.id))
def progress():
    f=DATA/'进度.json'
    if not f.exists():return {}
    obj=json.loads(f.read_text(encoding='utf-8-sig'))
    if not isinstance(obj,dict) or any(v not in ('已确认','待核验','到附近','受阻','操作待定') for v in obj.values()):
        raise ValueError('进度文件异常，未覆盖')
    return obj
def mark(ident,state):
    obj=progress()
    if state:obj[ident]=state
    else:obj.pop(ident,None)
    write_json(DATA/'进度.json',obj)
def import_done(path,db):
    if Path(path).stat().st_size>4_000_000:raise ValueError('进度文件过大')
    body=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(body,dict) or body.get('__idScheme')!='region-blocks-v1':
        raise ValueError('需要 Gucia 地图新版进度文件')
    done={i:'已确认' for i in db if body.get(i) is True}
    write_json(DATA/'进度.json',progress()|done)
    return len(done)
def export_done(path,db):
    write_json(path,{'__idScheme':'region-blocks-v1',**{k:True for k,v in progress().items() if v=='已确认' and k in db}})
if __name__=='__main__':
    from collections import Counter
    at=Atlas()
    print(len(at.db),Counter(p.kind for p in at.db.values()),len(at.around(0,0,'密码',layer='全部')),Counter(p.floor for p in at.db.values()))
    print(Counter(p.zone for p in at.db.values()).most_common(23))
    print('routes',sum(map(len,at.routes.values())),sum(bool(p.pin) for p in at.db.values()))
