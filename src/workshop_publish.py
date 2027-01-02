"""把作者确认过的纯数据作品提交审核。路线和战斗轴共用核对、额度和结果判断，不依赖界面。"""
from dataclasses import dataclass
from hashlib import sha256
import re

from src import workshop
from src.workshop_cloud import Expired, Refused, UPLOADS, parse


class Unavailable(ValueError):
    """只包含本地生成的提示，可直接展示。"""


class Uncertain(ValueError):
    """请求可能已经送达。不能再次提交，先让作者核对「我的投稿」。"""


@dataclass(frozen=True)
class Format:
    kind: str
    name: str       # 提示里怎么称呼
    slug: str       # 作品标识的开头
    quota: str      # 投稿额度接口里的大小上限字段
    strict: bool = False    # 原作标识必须是「开头-16 位十六进制」


ROUTE = Format('gather_route', '采集路线', 'route', 'routeLimit', strict=True)
AXIS = Format('axis', '战斗轴', 'axis', 'axisLimit')
MINIMUM = '0.0.42'


def share_code(value):
    text = str(value).strip().upper().removeprefix('SP-')
    if not re.fullmatch('[1-9][0-9]{0,11}', text):
        raise Unavailable('请输入有效分享码，例如 SP-123')
    return 'SP-' + text


def next_version(current):
    parts = list(workshop.version(current))
    for i in (2, 1, 0):
        if parts[i] < 999999:
            parts[i] += 1
            return '.'.join(map(str, parts))
        parts[i] = 0
    raise Unavailable('版本号已到上限，无法继续更新')


def original(client, code, form):
    """必须是本账号的同码、同类作品。退回和已下架版本也占用版本号。"""
    if not client.token:
        raise Unavailable('请先到创意工坊登录 GitHub')
    code = share_code(code)
    doc = client.request('works/' + code[3:])
    if isinstance(doc, dict) and doc.get('user', '') is None:
        raise Expired
    try:
        rows = doc['versions']
        if (not isinstance(rows, list) or not rows or not doc['user']['login']
                or any(row.get('mine') != 1 for row in rows)):
            raise ValueError
        works = tuple(map(parse, rows))
        if any(w.code != code or w.id != works[0].id or w.kind != form.kind
               or w.author != doc['user']['login']
               or form.strict and not re.fullmatch(form.slug + '-[a-f0-9]{16}', w.id)
               for w in works):
            raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        raise Unavailable(f'只能更新当前账号在此工坊投稿的{form.name}，请核对分享码') from None
    if any(item.status == 'pending' for item in works):
        raise Unavailable('这个分享码已有待审版本，请先查看我的投稿')
    return max(works, key=lambda item: workshop.version(item.version))


def submit(client, form, raw, description, *, title, category, tags='', code='', version='', notes='', name=''):
    """raw 为已校验的 JSON。只发送一次，返回分享码。送达结果不明时抛 Uncertain。"""
    label = UPLOADS[form.kind].label
    if not isinstance(description, str) or not 1 <= len(description.strip()) <= 1600:
        raise ValueError(f'请填写{label}说明，最多 1600 字')
    if not isinstance(notes, str) or len(notes.strip()) > 500:
        raise Unavailable('更新说明最多 500 字')
    if not isinstance(version, str) or not isinstance(code, (int, str)) or type(code) is bool:
        raise Unavailable('请核对分享码和版本号')
    prior = original(client, code, form) if code != '' else None
    if not isinstance(name, str):
        raise Unavailable(f'请核对{label}标题')
    name = name.strip() or (prior.name if prior else title)
    if not name.isprintable() or len(name) > 48 or '<' in name or '>' in name:
        raise Unavailable('标题最多 48 个字，不能包含尖括号或控制字符')
    version = version.strip() or (next_version(prior.version) if prior else '1.0.0')
    if not re.fullmatch(r'(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}', version):
        raise Unavailable('请填写三段数字的版本号，例如 1.0.1')
    if prior and workshop.version(version) <= workshop.version(prior.version):
        raise Unavailable('版本号必须高于原作的 ' + prior.version)
    quota = client.request('publish/quota')
    if (not isinstance(quota, dict) or type(quota.get(form.quota)) is not int
            or quota[form.quota] < len(raw)):
        raise ValueError(f'当前工坊还不支持这份{form.name}，请先导出 JSON')
    if type(quota.get('remaining')) is not int or quota['remaining'] < 0:
        raise ValueError(f'无法确认剩余投稿次数，未提交{label}')
    if quota['remaining'] == 0:
        raise ValueError('本轮投稿次数已用完，请稍后再试')
    minimum = max(MINIMUM, prior.minimum, key=workshop.version) if prior and not form.strict else MINIMUM
    info = dict(title=name, description=description.strip(), category=category, tags=tags,
                notes=notes.strip(), minimum=minimum, version=version,
                slug=prior.id if prior else f'{form.slug}-{sha256(raw).hexdigest()[:16]}')
    if prior:
        info['expected'] = prior.id
    try:
        response = client.request('publish', info, upload=raw, kind=form.kind)
    except Refused:
        raise
    except (OSError, ValueError) as error:
        raise Uncertain('没有收到工坊确认，请先在「我的投稿」中核对结果，不要重复提交。') from error
    code = response.get('code') if isinstance(response, dict) else None
    if (not isinstance(code, str) or not re.fullmatch(r'SP-[1-9][0-9]{0,11}', code)
            or prior and code != prior.code):
        raise Uncertain('未收到有效分享码，请先查看我的投稿，勿重复提交')
    return code
