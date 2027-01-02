"""Isolated test builds only. No arbitrary AppModel targets or actual sign-in."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time

PREFIX = r'Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData'
FAMILY = re.compile(r'OkSpLab\.Probe\.C([0-9a-f]{32})_[a-z0-9]{13}')


def sample(family):
    match = FAMILY.fullmatch(family)
    if not match:
        raise ValueError('only disposable C packages')
    root = Path(os.environ['LOCALAPPDATA']) / ('oksp-pair-' + match[1])
    manifest = root / 'C' / 'unpacked' / 'AppxManifest.xml'
    if any(p.is_symlink() or p.is_junction() for p in (root, root/'C', manifest.parent, manifest)):
        raise ValueError('redirected sample')
    return root, manifest


def identity(family):
    from xml.etree import ElementTree as ET
    _, manifest = sample(family)
    data = manifest.read_bytes()
    doc = ET.fromstring(data)
    if (doc.find('{*}Identity').get('Name') != family.split('_')[0] or
            doc.find('.//{*}StartupTask').get('TaskId') != 'Sample'):
        raise ValueError('manifest mismatch')
    return dict(family=family, task='Sample', digest=hashlib.sha256(data).hexdigest())


def read(key):
    import winreg
    count, stamp = winreg.QueryInfoKey(key)[1:]
    values = {name: [value, kind] for name, value, kind in
              (winreg.EnumValue(key, i) for i in range(count))}
    if winreg.QueryInfoKey(key)[1:] != (count, stamp):
        raise ValueError('concurrent edit')
    return dict(values=values, stamp=stamp)


def save(path, data):
    from ok.child_session import protocol
    protocol.write_json(path, data)
    if protocol.read_json(path) != data:
        raise OSError('journal readback failed')


def shortcut_paths(root):
    folder = root / 'SampleStartup'
    if folder.is_symlink() or folder.is_junction():
        raise ValueError('redirected sample startup folder')
    return folder / 'Clash-Sample.lnk', root / 'shortcut.held'


def fingerprint(path):
    import stat
    before = path.lstat()
    if (before.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1 or before.st_size > 1024 * 1024):
        raise ValueError('unsafe shortcut')
    data = path.read_bytes()
    if not data.startswith(bytes.fromhex('4c0000000114020000000000c000000000000046')):
        raise ValueError('invalid shortcut')
    after = path.lstat()
    if not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns:
        raise ValueError('concurrent shortcut edit')
    return dict(file=before.st_ino, volume=before.st_dev, modified=before.st_mtime_ns,
                digest=hashlib.sha256(data).hexdigest())


def move_shortcut(root, expected, restore=False):
    source, target = shortcut_paths(root)
    if restore:
        source, target = target, source
        if not os.path.lexists(source):
            return 'unchanged' if fingerprint(target) == expected else 'conflict'
    if os.path.lexists(target) or fingerprint(source) != expected:
        return 'conflict'
    # Windows rename never replaces an existing destination. Keep the original file and streams.
    source.rename(target)
    if fingerprint(target) != expected or os.path.lexists(source):
        return 'conflict'
    return 'restored' if restore else 'disabled'


def fixture_rows(root):
    # Only inert Run and task records under the disposable package root.
    from ok.child_session import protocol
    path = root/'SampleEntries.json'
    if not path.exists():
        return None
    if path.is_symlink() or path.is_junction():
        raise ValueError('redirected sample')
    data = protocol.read_json(path)
    if (not isinstance(data, dict) or set(data) != {'Run', '登录任务'}
            or not all(isinstance(value, str) and value for value in data.values())):
        raise ValueError('invalid sample records')
    return data


def change(family, journal, restore=False, shortcut=False):
    import winreg
    from ok.child_session import protocol
    info = identity(family)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PREFIX + '\\' + family + r'\Sample',
                        0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        current = read(key)
        if restore:
            record = protocol.read_json(journal)
            if not record or record['identity'] != info:
                return 'conflict'
            original = record['original']['values']
            if current['values'] == original:
                return 'unchanged'
            if (current != record.get('applied') or original.get('State') != [2, 4]
                    or current['values'] != dict(original, State=[0, 4])):
                return 'conflict'
            target = original
        else:
            values = current['values']
            if journal.exists() or values.get('State') != [2, 4] or values.get('UserEnabledStartupOnce') != [1, 4]:
                raise ValueError('not eligible')
            record = dict(identity=info, original=current, owner=str(Path(__file__).resolve()))
            if shortcut:
                source, held = shortcut_paths(journal.parent)
                if os.path.lexists(held):
                    raise FileExistsError('pending shortcut')
                record['shortcut'] = fingerprint(source)
                entries = fixture_rows(journal.parent)
                if entries:
                    record['fixtures'] = entries
            save(journal, record)
            target = dict(values, State=[0, 4])
        if read(key) != current or identity(family) != info:
            return 'conflict'
        winreg.SetValueEx(key, 'State', 0, winreg.REG_DWORD, target['State'][0])
        result = read(key)
        if result['values'] != target:
            return 'conflict'
        if restore:
            return 'restored'
        record['applied'] = result
        save(journal, record)
        if shortcut:
            if move_shortcut(journal.parent, record['shortcut']) != 'disabled':
                return 'conflict'
            if entries:
                if fixture_rows(journal.parent) != entries:
                    return 'conflict'
                save(journal.parent/'SampleEntries.json', {})
        return 'disabled'


def verify_disabled(family, journal, shortcut):
    import winreg
    from ok.child_session import protocol
    record = protocol.read_json(journal)
    if not record or record['identity'] != identity(family):
        return False
    if record.get('fixtures') and protocol.read_json(journal.parent/'SampleEntries.json') != {}:
        return False
    if shortcut:
        source, held = shortcut_paths(journal.parent)
        if os.path.lexists(source) or fingerprint(held) != record['shortcut']:
            return False
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PREFIX + chr(92) + family + r'\Sample') as key:
        snapshot = read(key)
    return snapshot == record.get('applied') and snapshot['values']['State'] == [0, 4]


def finish(family, journal):
    from ok.child_session import protocol
    record = protocol.read_json(journal)
    results = {}
    if not isinstance(record, dict) or record.get('identity', {}).get('family') != family:
        raise ValueError('unverified journal')
    if 'fixtures' in record:
        path = journal.parent/'SampleEntries.json'
        try:
            current = protocol.read_json(path)
            if current == {} and not path.is_symlink() and not path.is_junction():
                save(path, record['fixtures'])
                results['fixtures'] = 'restored'
            else:
                results['fixtures'] = 'unchanged' if current == record['fixtures'] else 'conflict'
        except (OSError, ValueError):
            results['fixtures'] = 'conflict'
    if 'shortcut' in record:
        try:
            results['shortcut'] = move_shortcut(journal.parent, record['shortcut'], restore=True)
        except (ValueError, OSError):
            results['shortcut'] = 'conflict'
    try:
        results['msix'] = change(family, journal, restore=True)
    except (KeyError, TypeError, ValueError, OSError):
        results['msix'] = 'conflict'
    status = 'conflict' if 'conflict' in results.values() else results['msix']
    save(journal.parent/'result.json', dict(status=status, entries=results))
    if status != 'conflict':
        journal.unlink()


def idle():
    from ok.child_session import win_api
    import win32ts
    console = win_api.current_session_id()
    return (console == win32ts.WTSGetActiveConsoleSessionId() and console > 0
            and win_api.child_session_id() is None
            and all(row['SessionId'] in (0, console) or row['State'] == 6
                    for row in win32ts.WTSEnumerateSessions()))


def supervise(family, parent, recovery, shortcut=False):
    from ok.child_session import win_api
    import msvcrt
    import win32api
    import win32event
    root, _ = sample(family)
    journal = root/'msix-journal.json'
    with (root/'msix.lock').open('a+b') as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        if recovery and (not journal.exists() or (root/'result.json').exists()):
            return
        if not recovery:
            owner = win32api.OpenProcess(0x100000, False, parent)
            if not idle() or (root/'release').exists() or journal.exists():
                raise RuntimeError('unsafe baseline')
            try:
                if change(family, journal, shortcut=shortcut) != 'disabled' or not verify_disabled(family, journal, shortcut):
                    raise RuntimeError('disable failed')
                (root/'ready').touch(exist_ok=False)
                observed = False
                while not (root/'release').exists() and win32event.WaitForSingleObject(owner, 200) == 258:
                    if win_api.child_session_id() is not None:
                        observed = True
                    elif observed and idle():
                        break
            except BaseException:
                if journal.exists() and idle():
                    finish(family, journal)
                raise
            finally:
                owner.Close()
        # Disconnect is not logoff. Keep the lease until WTS confirms absence.
        while not idle():
            time.sleep(1)
        finish(family, journal)


def worker(family, recovery=False, shortcut=False):
    root, _ = sample(family)
    with (root/'guard.log').open('ab') as log:
        return subprocess.Popen([sys.executable, '-E', '-s', '-B', '-m', 'src.child_msix_lab',
                                 family, str(os.getpid()), str(int(recovery)), str(int(shortcut))],
                                cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)


class Trial:
    """The fixture supplies a non-RDP callback. The regular lab login block stays in place."""
    def __init__(self, family, simulate, *, shortcut=False):
        self.shortcut = shortcut
        self.family = family
        self.root, _ = sample(family)
        self.simulate = simulate
        self.process = None

    def start(self):
        if self.process is not None or any((self.root/name).exists() for name in
                ('ready','release','result.json','msix-journal.json')):
            raise RuntimeError('sample already used')
        self.process = worker(self.family, shortcut=self.shortcut)
        try:
            deadline = time.monotonic()+15
            while not (self.root/'ready').exists():
                if self.process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError('guard not ready')
                time.sleep(.05)
            if self.process.poll() is not None or not idle():
                raise RuntimeError('session changed')
            if not verify_disabled(self.family, self.root/'msix-journal.json', self.shortcut):
                raise RuntimeError('startup settings changed before connection')
            return self.simulate()
        except BaseException:
            self.release()
            raise

    def release(self):
        (self.root/'release').touch()


if __name__ == '__main__':
    supervise(sys.argv[1], int(sys.argv[2]), bool(int(sys.argv[3])), bool(int(sys.argv[4])))

def pending():
    from ok.child_session import protocol
    base = Path(os.environ['LOCALAPPDATA'])
    for journal in base.glob('oksp-pair-*/msix-journal.json'):
        record = protocol.read_json(journal)
        if not isinstance(record, dict) or not isinstance(record.get('identity'), dict):
            continue
        family = record['identity'].get('family')
        if not isinstance(family, str) or not FAMILY.fullmatch(family):
            continue
        if record.get('owner') != str(Path(__file__).resolve()):
            continue
        try:
            root, _ = sample(family)
        except (ValueError, OSError):
            continue
        if root == journal.parent:
            yield family, journal.parent, record


def recover_pending():
    """Only resume journals belonging to this test installation."""
    for family, root, _ in pending():
        if not (root/'result.json').exists():
            try:
                worker(family, recovery=True)
            except OSError:
                import logging
                logging.getLogger(__name__).exception('MSIX sample recovery unavailable')


def restore_samples():
    if not idle():
        raise RuntimeError('请先注销子会话，确认主桌面空闲后再恢复')
    roots = []
    for family, root, record in pending():
        if not (root/'result.json').exists():
            if identity(family) != record['identity']:
                raise ValueError('实验包身份已变化，已保留备份')
            (root/'release').touch()
            # If the previous guard died after signalling readiness, reclaim the orphan.
            import msvcrt
            with (root/'msix.lock').open('a+b') as lock:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    pass
                else:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                    worker(family, recovery=True)
        roots.append(root)
    return roots
