"""校验 GitHub Release 的 PyAppify 索引和公开包，不读取个人配置。"""
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
import sys
from zipfile import ZipFile
from tempfile import TemporaryDirectory


TEMPLATE_MANIFEST = '5292210af353f38c9f40fb4bfeeb9a46bdf731ad2eb0d1c3817ea7b93a1384ee'


def verify_admin_launcher(data):
    """读取 Windows 原生启动器的 UAC 清单，不执行启动器。"""
    if sys.platform != 'win32':
        raise ValueError('启动器权限清单须在 Windows 校验')
    import ctypes
    import xml.etree.ElementTree as ET
    from ctypes import wintypes
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.LoadLibraryExW.argtypes = (wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD)
    api.LoadLibraryExW.restype = wintypes.HMODULE
    api.FindResourceW.argtypes = (wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p)
    api.FindResourceW.restype = ctypes.c_void_p
    api.LoadResource.argtypes = (wintypes.HMODULE, ctypes.c_void_p)
    api.LoadResource.restype = ctypes.c_void_p
    api.LockResource.argtypes = (ctypes.c_void_p,)
    api.LockResource.restype = ctypes.c_void_p
    api.SizeofResource.argtypes = (wintypes.HMODULE, ctypes.c_void_p)
    api.SizeofResource.restype = wintypes.DWORD
    api.FreeLibrary.argtypes = (wintypes.HMODULE,)
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/'verify-launcher.exe'
        path.write_bytes(data)
        handle = api.LoadLibraryExW(str(path), None, 2)
        if not handle:
            raise ValueError('无法以数据方式读取原生 EXE')
        try:
            resource = api.FindResourceW(handle, 1, 24)
            if not resource:
                raise ValueError('缺少 Windows 应用清单')
            size = api.SizeofResource(handle, resource)
            pointer = api.LockResource(api.LoadResource(handle, resource))
            if not size or not pointer:
                raise ValueError('无法读取 Windows 应用清单')
            manifest = ET.fromstring(ctypes.string_at(pointer, size))
            level = manifest.find('.//{urn:schemas-microsoft-com:asm.v3}requestedExecutionLevel')
            if level is None or level.get('level') != 'requireAdministrator' or level.get('uiAccess') != 'false':
                raise ValueError('启动器未声明管理员权限')
        finally:
            api.FreeLibrary(handle)


def approved_templates(manifest):
    """从已核对摘要的清单读取所有模板，按识别名去重。"""
    if hashlib.sha256(manifest).hexdigest() != TEMPLATE_MANIFEST:
        raise ValueError('模板清单与审核版本不符')
    approved = {}
    keys = set()
    for row in manifest.decode('ascii').splitlines():
        if not row.strip():
            continue
        digest, name = row.split('  ')
        if not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('非法模板摘要')
        match = re.fullmatch(r'(sp_auto_[a-zA-Z0-9_]+)_1920x1080_\d+_\d+\.png', name)
        if not match:
            raise ValueError('非法模板名')
        key = match[1].casefold()
        if key in keys:
            raise ValueError('模板识别名重复')
        keys.add(key)
        approved[name] = digest
    if not approved:
        raise ValueError('模板清单为空')
    return approved


def verify_templates(bundle, base):
    """只允许逐张复核、获准随包分发的识别裁图。"""
    prefix = base + 'working/assets/templates/'
    manifest = bundle.read(base + 'working/assets/templates.sha256')
    approved = {prefix + name: digest for name, digest in approved_templates(manifest).items()}
    present = [name for name in bundle.namelist()
               if name.replace(chr(92), '/').lower().startswith(prefix) and not name.endswith('/')]
    if len(present) != len(approved) or set(present) != set(approved):
        raise ValueError('发布包识别模板缺失或混入未授权文件')
    for name, digest in approved.items():
        if hashlib.sha256(bundle.read(name)).hexdigest() != digest:
            raise ValueError('模板内容与审核版本不符')
    managed = json.loads(bundle.read(base+'pyappify-package.json'))['files']
    if any(managed.get(name[len(base):], {}).get('sha256') != digest for name,digest in approved.items()):
        raise ValueError('自动更新清单未完整收录授权模板')


def verify_character_assets(bundle, base, managed):
    """核对旅馆角色图与发布提交一致，便携包和自动更新不可漏图。"""
    root = Path(__file__).resolve().parents[1]
    sources = sorted((root / 'assets' / 'chars').rglob('*.png'))
    if not sources:
        raise ValueError('缺少旅馆角色识别图')
    for source in sources:
        key = 'working/' + source.relative_to(root).as_posix()
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        if (managed.get(key, {}).get('sha256') != digest
                or hashlib.sha256(bundle.read(base + key)).hexdigest() != digest):
            raise ValueError(f'旅馆角色图或更新清单不符 {key}')


def check(folder, version):
    index_path = folder / 'ok-sp-win32-Windows-update.json'
    archive = folder / f'ok-sp-win32-Windows-full-{version}.zip'
    index = json.loads(index_path.read_text(encoding='utf8'))
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if (index['version'] != version or index['full']['file'] != archive.name
            or index['full']['sha256'] != digest or index['full']['size'] != archive.stat().st_size):
        raise ValueError('更新索引与 ZIP 不符')
    base = 'ok-sp/data/apps/ok-sp/'
    with ZipFile(archive) as bundle:
        names = set(bundle.namelist())
        if len(names) != len(bundle.namelist()) or bundle.testzip():
            raise ValueError('压缩包校验失败')
        for path in ('ok-sp/ok-sp.exe', base+'pyappify-launcher.exe', base+'python/pythonw.exe',
                     base+'working/main.py', base+'working/licenses/ok-script.txt'):
            if path not in names:
                raise ValueError(f'缺少 {path}')
        meta = json.loads(bundle.read(base+'pyappify-package.json'))
        launcher = bundle.read('ok-sp/ok-sp.exe')
        verify_admin_launcher(launcher)
        config = bundle.read(base+'working/pyappify.yml').decode('utf8').replace('\r\n', '\n')
        if not re.search(r'(?m)^uac: true$', config) or not re.search(r'(?m)^    admin: true$', config):
            raise ValueError('启动器或 Windows 配置未启用管理员运行')
        if (not launcher.startswith(b'MZ') or launcher != bundle.read(base+'pyappify-launcher.exe')
                or hashlib.sha256(launcher).hexdigest() != meta['files']['pyappify-launcher.exe']['sha256']):
            raise ValueError('原生启动器和受管副本不匹配')
        if meta['version'] != version or meta['index_name'] != index_path.name:
            raise ValueError('包版本或更新索引名无效')
        if {'type': 'github', 'repo': 'Xicheng-Z/ok-sp'} not in meta['update']['sources']:
            raise ValueError('未启用项目 GitHub 源')
        verify_templates(bundle, base)
        verify_character_assets(bundle, base, meta['files'])
        for name in names:
            path = name.replace(chr(92), '/').lower()
            if '..' in path.split('/') or path.endswith(('.mp4', '.log', '/update-settings.json')):
                raise ValueError('含非发布文件')
            if path.startswith((base+'working/configs/', base+'working/logs/', base+'working/reports/',
                                base+'working/screenshots/')) and not path.endswith('/'):
                raise ValueError('含本地配置、日志或私有模板')
    # 只移除上游在受管目录以外额外生成的两个脚本。原始清单与数据目录保持不变。
    scripts = {'ok-sp/ok-sp.cmd', 'ok-sp/ok-sp-updater.cmd'}
    if names & scripts:
        temporary = archive.with_suffix('.tmp')
        with ZipFile(archive) as original, ZipFile(temporary, 'w') as clean:
            for item in original.infolist():
                if item.filename not in scripts:
                    with original.open(item) as src, clean.open(item, 'w') as dst:
                        shutil.copyfileobj(src, dst, 1024*1024)
        with ZipFile(temporary) as final:
            if set(final.namelist()) != names-scripts or final.testzip():
                raise ValueError('EXE 便携包完整性校验失败')
        temporary.replace(archive)
        with archive.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        index['full'].update(size=archive.stat().st_size, sha256=digest)
        index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding='utf8')
    setup_line = ''
    if os.getenv('RELEASE_CHANNEL', 'stable') == 'stable':
        hashes = set()
        for suffix in ('', '-http-update'):
            installer = folder / f"ok-sp-win32-Windows-setup-{version.removeprefix('v')}{suffix}.exe"
            with installer.open('rb') as stream:
                if stream.read(2) != b'MZ':
                    raise ValueError(f'安装程序格式错误 {installer.name}')
                stream.seek(0x3c)
                stream.seek(int.from_bytes(stream.read(4), 'little'))
                if stream.read(4) != b'PE\0\0':
                    raise ValueError(f'缺少 PE 文件头 {installer.name}')
                stream.seek(0)
                installer_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
            hashes.add(installer_hash)
            setup_line += f'{installer_hash}  {installer.name}\n'
        if len(hashes) != 2:
            raise ValueError('两个安装包内容相同，无法区分更新方式')
    index_hash = hashlib.sha256(index_path.read_bytes()).hexdigest()
    (folder / 'SHA256SUMS.txt').write_text(
        f'{setup_line}{digest}  {archive.name}\n{index_hash}  {index_path.name}\n',
        encoding='ascii')


if __name__ == '__main__':
    check(Path(sys.argv[1]), os.environ['GITHUB_REF_NAME'])
