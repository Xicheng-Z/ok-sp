"""Read a single public reference, only when the user clicks 实景. Never upload captures."""
from atlas_store import DATA,REV
import re,io,urllib.parse,urllib.request
from PIL import Image
def reference(m):
    if not m.photo: raise ValueError('社区未提供该点的实景图')
    valid=re.fullmatch(r'\./assets/screenshots/[A-Za-z ]+/([A-Z0-9_-]+)\.webp',m.photo)
    if not valid or valid[1]!=m.id:raise ValueError('图片地址与目标不匹配')
    folder=DATA/'点位实景'/REV[:10]
    f=folder/(m.id+'.webp')
    def decode(data):
        if len(data)>4_000_000:raise ValueError('实景文件过大')
        with Image.open(io.BytesIO(data),formats=['WEBP']) as im:
            if im.width*im.height>12_000_000:raise ValueError('实景图过大')
            return im.convert('RGB')
    if f.exists():return decode(f.read_bytes())
    root='https://raw.githubusercontent.com/Mercynuonuo/gucia-library-map/'+REV+'/'
    url=root+urllib.parse.quote(m.photo[2:])
    with urllib.request.urlopen(url,timeout=12) as s:
        if s.url!=url:raise ValueError('图片来源有变化，取消加载')
        data=s.read(4_000_001)
    pic=decode(data)
    folder.mkdir(parents=True,exist_ok=True)
    f.write_bytes(data)
    return pic
