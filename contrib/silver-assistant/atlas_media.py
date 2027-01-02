"""Read only a local reference from the active map's profile."""
from atlas_store import WORLD
from PIL import Image
import re

def reference(m):
    if not re.fullmatch('[A-Z0-9_-]{3,24}',m.id):raise ValueError('目标编号异常')
    path=WORLD/'点位实景'/(m.id+'.webp')
    if not path.is_file():raise ValueError('该点尚无本机实景图')
    if path.stat().st_size>4_000_000:raise ValueError('实景文件过大')
    with Image.open(path,formats=['WEBP']) as im:
        if im.width*im.height>12_000_000:raise ValueError('实景图过大')
        return im.convert('RGB')
