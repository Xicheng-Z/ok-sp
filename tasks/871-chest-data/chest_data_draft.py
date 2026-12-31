"""由本机解包资料生成精简宝箱数据：python chest_data_draft.py <资料根目录> <输出.json>。草稿，未按仓库规范整理。"""
import json,math,sys
from pathlib import Path
nav=Path(sys.argv[1])  # 本机解包资料根目录
def tables(c,n):
    fs=sorted(nav.glob(f'{c}_*/configs/{n}__*_0.json'));assert fs,n
    for f in fs:yield json.loads(f.read_bytes().decode('utf-8-sig'))['Rows']
def one(c,n):
    a,=tables(c,n);return a
W=one('12','p_worldcollectobjtable');C=one('12','c_worldcollectclientdata');const=one('12','c_collectsystemconst')['1'];D=list(tables('12','p_collectiontable'))
R=one('14','c_mapregioninfo_sp');M=list(tables('14','p_mapdatatable'));G=one('14','c_maptable')['1'];T=one('14','c_maptile_sp')
E=one('13','c_interactingobjectentrytable');A=one('13','c_interactingactortypetable');Y=one('13','c_interactingobjecttypetable')
assert len(W)==len(C)==3531 and W.keys()==C.keys() and len(D)==3 and len(M)==4 and all(d['200']==D[0]['200'] for d in D)
e=E[str(D[0]['200']['UUID'])];assert 'ChestSmall' in Y[str(e['StateLoaderTypeID'])]['StateLoaderPath'] and 'ChestSmall' in A[str(e['InteractingActorTypeID'])]['TargetActorPath']
small=[r for r in W.values() if r['TemplateID']==200 and r['CollectType']==1]
inmain=[r for r in small if r['BlockID'] in R]
lock=lambda r:bool(r.get('CollectUnlockType') or r.get('UnlockParam'))
init=lambda r:C[str(r['ID'])]['InitialState']
worlds=lambda r:sorted({(x[r['ClientBlockID']]['WorldID'],x[r['ClientBlockID']]['WorldType']) for x in M})
tiles={(int(t['ID']),int(k[3:])) for t in T.values() for k,v in t.items() if k.startswith('ID_') and v}
x0,y0,_=map(float,G['MapCenterPosInWorld'][1:]);tw,th=map(int,G['TileSize'][1:]);fr=min(a for a,b in tiles);fc=min(b for a,b in tiles);s=G['PixelSizeRate']
ux,vy=(G['TileColNum']/2-fc)*tw,(G['TileRowNum']/2-fr)*th;assert (ux,vy,s)==(3072,2048,39.0625)
allp=[(r['ID'],r['PosX'],r['PosY']) for r in W.values()]
out=[]
for r in sorted(inmain,key=lambda r:r['ID']):
    w=worlds(r);assert len(w)==1
    near=min(math.hypot(r['PosX']-x,r['PosY']-y) for i,x,y in allp if i!=r['ID'])
    ground=r['BlockID']==r['ClientBlockID'] and w==[(100,1)]
    out.append(dict(id=r['ID'],xyz=[r['PosX'],r['PosY'],r['PosZ']],dir=r['Direction'],region=r['BlockID'],layer=r['ClientBlockID'],world=list(w[0]),kind='ChestSmall',locked=lock(r),state=init(r),near=round(near,1),candidate=ground and not lock(r) and init(r)==const['ServerUnlockedStateID']))
cand=[o for o in out if o['candidate']]
c=dict(small_all=len(small),small_main=len(inmain),main_unlisted=sum(not o['locked'] and o['state']==const['ServerUnlockedStateID'] for o in out),candidates=len(cand),other_layer=sum(o['region']!=o['layer'] for o in out))
print(c);assert c['candidates']==163
doc=dict(format=1,data_version='20261230',game_version=None,note='只是候选，不能证明免费、同层或未开过。near 为到最近其他收集物的平面距离，未计入机关。',coordinates=dict(world_units_per_px=s,center_world=[x0,y0],center_uv=[ux,vy],size_px=[6144,4096],axis='u=center_u+(x-center_x)/k, v=center_v+(y-center_y)/k'),counts=c,chests=out)
p=Path(sys.argv[2]);p.write_text(json.dumps(doc,ensure_ascii=False,separators=(',',':'))+'\n',encoding='utf-8',newline='\n');print(p.stat().st_size,'字节')
