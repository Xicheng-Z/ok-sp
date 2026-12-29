"""Personal local cache. Only data, no JS evaluation, no installers."""
import hashlib,json,urllib.request,concurrent.futures
from pathlib import Path
REV='dcf0e7e87e89793ce8ba7c2fa4d2e11be8b2d69c'
SOURCE='https://github.com/Mercynuonuo/gucia-library-map'
FILES={
 "LICENSE": [
  8908,
  "8d8fae95114c21547d2fe35b07673afb602a884c"
 ],
 "README.md": [
  4917,
  "9c46991b2aa40e995f3642e45efac46107e001d3"
 ],
 "THIRD_PARTY_NOTICES.md": [
  1417,
  "17884e9a39f9a8133a2a3e9ecaa4e2b0ca4c84a8"
 ],
 "assets/floors/floor_11601.webp": [
  170236,
  "743cb1521e3273625c5f5da5b1e67dcb77114cc6"
 ],
 "assets/floors/floor_11602.webp": [
  171030,
  "b8838ee8fdfd4ce91e43038c55af90e2770ac8d9"
 ],
 "assets/floors/floor_11603.webp": [
  167164,
  "48621a0215bcd10972175b476859a6dcf426b090"
 ],
 "assets/floors/floor_11604.webp": [
  166712,
  "b0e89f13e63c49003f56966b1edd9c28e880a28b"
 ],
 "assets/floors/floor_11701.webp": [
  19230,
  "0ba54f5fe7e91d881f6bb877bee3e74ada826364"
 ],
 "assets/floors/floor_11801.webp": [
  38456,
  "83ea5154dac1876533d50e44ad4d7e5463890ecc"
 ],
 "assets/floors/floor_11901.webp": [
  56764,
  "566bb86f8280c5ba529fe793e41d352eaa7bb569"
 ],
 "assets/map.webp": [
  4794766,
  "a1a9af3c6b985c5ddc0a703403d902a2ccdf444b"
 ],
 "data.js": [
  309660,
  "888b248dbcbbbf90147aaa19bbdce5c665643417"
 ],
 "indoor-data.js": [
  2487,
  "a3851e979b8ea2143e540da0904012bdb8a3e9a2"
 ],
 "surface-routes.js": [
  15271,
  "fb0ff8837ecf9c8c64cc452bd622f8aff4e1627c"
 ]
}
BASE=Path(__file__).resolve().parent/'local_maps'/REV
def fetch(path):
    n,expected=FILES[path]
    def valid(data):
        return len(data)==n and hashlib.sha1(b'blob '+str(n).encode()+b'\0'+data).hexdigest()==expected
    f=BASE/path
    if f.is_file() and valid(f.read_bytes()):return
    f.parent.mkdir(exist_ok=True,parents=True)
    url='https://raw.githubusercontent.com/Mercynuonuo/gucia-library-map/'+REV+'/'+path
    req=urllib.request.Request(url,headers={'User-Agent':'Silver-LocalMap/1.0'})
    with urllib.request.urlopen(req,timeout=22) as s:data=s.read(n+1)
    if not valid(data):raise ValueError(path+' 内容不匹配')
    tmp=f.with_suffix(f.suffix+'.tmp')
    tmp.write_bytes(data)
    tmp.replace(f)
if __name__=='__main__':
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch,FILES))
    print('Gucia Library / Hyperlayer',REV,len(FILES),sum(s for s,h in FILES.values()))
