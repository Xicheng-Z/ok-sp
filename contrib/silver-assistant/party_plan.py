"""Deterministic selection. Weights are editable preferences, not DPS estimates."""
import itertools,json
from atlas_store import DATA,write_json
# Fill the local roster in the team tab. No account data is bundled.
DEFAULT={}
BOOK={
'厄什栗':('技能','燃烧','战技输出，优先暴击和暴伤'),
'侦探':('技能','重力','主角输出，优先技能与暴击'),
'雷可司':('谐振','电激','谐振输出，优先谐振暴击'),
'边沁':('谐振','凝结','谐振输出，优先谐振暴击'),
'阿芙':('谐振','燃烧','谐振输出，优先谐振暴击'),
'考狄莱':('破势','燃烧','配合战技主攻，优先破势'),
'咯噔队长':('破势','辐射','负责打断，优先破势'),
'汀思黎':('破势','纯化','破势兼顾谐振暴击'),
'劳伦':('破势','电激','破势兼顾谐振暴击'),
'馨西亚二世':('辅助','纯化','先聚怪再切主攻，优先绝技准备'),
'摩戈':('辅助','腐化','配合谐振输出，优先绝技准备'),
'红蔷薇':('辅助','燃烧','配合战技输出，优先绝技准备'),
'古科':('辅助','纯化','谐振队起手，优先绝技准备'),
'格林':('辅助','电激','提供支援，兼顾破势'),
'尔阁':('辅助','凝结','先给队伍增益，优先绝技准备'),
'蓝舌':('辅助','辐射','辅助回转，优先绝技准备'),
'梭闪':('辅助','重力','提供支援，优先绝技准备'),
'库拉蒂':('生存','凝结','保护队伍，兼顾生命'),
'法索':('生存','辐射','治疗，兼顾生命和绝技准备'),
'菲斯':('生存','重力','提供防护，兼顾防御和绝技准备')}
MODES=('现有练度','日常清怪','首领破势','谐振队','双队不重复')
def validate(levels):
    if not isinstance(levels,dict) or any(k not in BOOK or type(v)!=int or not 0<=v<=99 for k,v in levels.items()):
        raise ValueError('等级填 1 至 99，没有该角色填 0')
    return {k:v for k,v in levels.items() if v}
def roster():
    p=DATA/'阵容.json'
    return validate(json.loads(p.read_text(encoding='utf8')) if p.exists() else DEFAULT)
def plans(levels,mode,core='不限'):
    levels=validate(levels)
    if mode not in MODES:raise ValueError('未知用途')
    if core!='不限' and core not in levels:raise ValueError('选择的搭档未拥有')
    by=lambda *roles:[n for n in levels if BOOK[n][0] in roles]
    result=[]
    for main in by('技能','谐振'):
        style=BOOK[main][0]
        if mode=='谐振队' and style!='谐振':continue
        for mates in itertools.combinations((s for s in levels if s!=main),3):
            roles=[BOOK[s][0] for s in mates]
            if '辅助' not in roles:continue
            if mode!='现有练度' and '生存' not in roles:continue
            if mode in ('首领破势','谐振队','双队不重复') and '破势' not in roles:continue
            if mode!='现有练度' and len(set(roles))<3:continue
            team=(main,)+tuple(sorted(mates,key=lambda s:('破势','辅助','生存','技能','谐振').index(BOOK[s][0])))
            score=(levels[main]*1.8+sum(levels[x] for x in mates))*(1 if mode=='现有练度' else .24)
            score+=('生存' in roles)*10+('破势' in roles)*9+('馨西亚二世' in mates)*(20 if mode=='日常清怪' else 6)
            score+=sum(2 for x in mates if BOOK[x][1]==BOOK[main][1])
            preferred=('摩戈','古科','劳伦','汀思黎') if style=='谐振' else ('考狄莱','红蔷薇','咯噔队长')
            score+=sum(8 for x in mates if x in preferred)
            if main=='厄什栗' and '考狄莱' in mates:score+=7
            if mode=='首领破势':score+=13*('红蔷薇' in mates)+8*('菲斯' in mates)
            if mode=='现有练度':score-=sum(max(0,20-levels[x])*1.6 for x in team)
            result.append((score,team))
    result.sort(key=lambda x:(-x[0],x[1]))
    filtered=[p for p in result if core=='不限' or core in p[1]]
    if mode=='双队不重复':
        best=-1; final=[]
        for a,t in filtered:
            for b,u in result:
                if a+b<=best:break
                if set(t).isdisjoint(u):
                    best=a+b;final=[t,u];break
        return final
    return [t for _,t in filtered[:3]]
def explain(levels,mode,core='不限'):
    rows=plans(levels,mode,core)
    if not rows:return '可用角色不足以满足该组合，请核对名单或更换用途。'
    out=[]
    for i,t in enumerate(rows):
        out.append(f'第 {i+1} 队    '+'   /   '.join(f'{s} Lv.{levels[s]}' for s in t))
        roles={BOOK[x][0]:x for x in t}
        order=[x for role in ('生存','辅助','破势') for x in t[1:] if BOOK[x][0]==role]
        extra=[x for x in t[1:] if x not in order]
        if extra:out.append('副输出    '+'、'.join(extra)+'，主攻技能空档时切换')
        out.append('出手参考    '+' → '.join(order+[t[0]]))
        if '生存' not in roles:out.append('没有治疗或防护，适合熟悉的低压关卡。')
        if '破势' not in roles:out.append('缺少专职破势角色。')
        priority=sorted([x for x in t if levels[x]<40],key=lambda x:0 if x==t[0] else ('生存','破势','辅助','技能','谐振').index(BOOK[x][0])+1)
        out.append('培养参考    '+(' → '.join(priority)+'，按当前可升上限停下' if priority else '先核查等级上限，保留经验书'))
        out.extend(gear_lines(t))
        out.append('')
    return '\n'.join(out)

# Gear suggestions are optional even for the first listed team. Never assume ownership.
GEAR={
 '厄什栗':('石中流火','火与烬'),'侦探':('镜中你我','天授君权'),
 '馨西亚二世':('午间梦','天生银汤匙'),'摩戈':('爱与死','天生银汤匙'),
 '考狄莱':('青春期','城市的螺丝'),'咯噔队长':('小大人','城市的螺丝'),
 '菲斯':('小聪明','侍从的准则'),'法索':('心跳率','医者的宣誓'),
 '古科':('白雪公主','天生银汤匙'),'梭闪':('无声雨','天生银汤匙'),
 '阿芙':('秩序与罚','生命伪像'),'边沁':('办公室','生命伪像'),
 '尔阁':('假真心','天生银汤匙'),'劳伦':('形式主义','精英主义'),
 '汀思黎':('隐秘齿轮','百年学术积累'),'雷可司':('秩序与罚','服务与保护'),
 '库拉蒂':('骑士精神','街头泥土联盟'),'格林':('睡美人','天生银汤匙'),
 '蓝舌':('异鳞漂泊','天生银汤匙'),'红蔷薇':('血洗礼','群花与命运')}
def gear_lines(t):
    supports=[s for s in t if GEAR[s][1]=='天生银汤匙']
    focus=('摩戈','古科','馨西亚二世') if BOOK[t[0]][0]=='谐振' else ('馨西亚二世','摩戈','古科')
    lead=next((s for s in focus if s in supports),supports[0] if supports else '')
    for x in t:
        motive,kit=GEAR[x]
        if x in supports and x!=lead:kit='散件堆绝技准备，整套留给'+lead
        yield f'  {x}  ·  {BOOK[x][2]}\n  动机 {motive}之谜    行装 {kit}'
def manual(levels,team):
    levels=validate(levels)
    if len(team)!=4 or len(set(team))!=4 or any(s not in levels for s in team):
        raise ValueError('自选队需要四名不同且已拥有的角色')
    roles=[BOOK[s][0] for s in team]
    tips=['•  自选队    '+'  /  '.join(f'{x} Lv.{levels[x]}' for x in team)]
    if roles[0] not in ('技能','谐振'):tips.append('首位通常承担输出，可把技能或谐振角色调到第一位。')
    if roles.count('技能')+roles.count('谐振')>1:tips.append('有多个输出位，建议明确主攻，把升级材料优先给主攻。')
    for k,text in [('生存','缺少生存位，长线战斗可考虑'),('破势','缺少破势位，对首领可考虑'),('辅助','缺少支援位，可考虑')]:
        if k not in roles:
            alts=sorted([s for s in levels if BOOK[s][0]==k],key=lambda n:-levels[n])
            tips.append(text+'、'.join(alts[:2]) if alts else '未录入可用的'+k+'角色。')
    tips.append('出手参考    '+' → '.join(sorted(team,key=lambda x:('生存','辅助','破势','技能','谐振').index(BOOK[x][0]) if x!=team[0] else 5)))
    priority=[x for x in team if levels[x]<40]
    tips.append('培养参考    '+(' → '.join(priority) if priority else '先检查当前上限，保留普通经验材料'))
    tips.extend(gear_lines(team))
    return '\n'.join(tips)
