"""独立验证版的登录前检查。未接管的系统入口不能通过跳过代理调用来隔离。"""
import json
import subprocess
from pathlib import Path

LAB = Path(__file__).resolve().parent.parent.joinpath('.isolation-lab').is_file()
MANUAL = LAB and Path(__file__).resolve().parent.parent.joinpath('.manual-child-test').is_file()
NOTICE = '启动前隔离验证版未开放真实登录。请在子会话设置中查看未接管的启动项。'

# Only the calling user's package manifests. No application activation or task state changes.
_SCAN = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$partial=$false
foreach($pkg in Get-AppxPackage -PackageTypeFilter Main){
    try{
        $xml=Get-AppxPackageManifest -Package $pkg.PackageFullName
        foreach($node in $xml.SelectNodes("//*[local-name()='Extension' and @Category='windows.startupTask']/*[local-name()='StartupTask']")){
            $exe=$node.ParentNode.GetAttribute('Executable')
            if(!$exe){$exe=$node.ParentNode.ParentNode.ParentNode.GetAttribute('Executable')}
            [ordered]@{package=$pkg.Name;family=$pkg.PackageFamilyName;full=$pkg.PackageFullName;id=$node.GetAttribute('TaskId');exe=$exe} | ConvertTo-Json -Compress
        }
    }catch{$partial=$true}
}
if($partial){exit 2}
"""


def package_records():
    from win32api import GetSystemDirectory

    shell = Path(GetSystemDirectory()) / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    result = subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-Command', _SCAN],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=25,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    for line in result.stdout.decode('utf-8-sig').splitlines():
        yield json.loads(line)
    if result.returncode:
        raise OSError('MSIX inventory incomplete')


def packages():
    yield from package_rows(package_records())


def parse_packages(output):
    yield from package_rows(map(json.loads, output.splitlines()))


def package_rows(records):
    for item in records:
        if not item['package'] or not item['id']:
            raise ValueError('missing package identity')
        yield f"{item['package']} / {item['id']}", item['exe']


def scheduled(entries, origin, current, allowed, elapsed, pending, running=()):
    """仅返回受管样本 ID。来源记录不符、登录已结束时连延迟项一起丢弃。"""
    if type(origin) is not int or type(current) is not int or origin <= 0 or origin != current or origin not in allowed:
        pending.clear()
        return []
    ready = []
    for key, delay in entries.items():
        if key in pending and elapsed >= delay:
            pending.remove(key)
            if key not in running:
                ready.append(key)
    return ready


def login_history():
    from xml.etree import ElementTree as ET

    import win32evtlog as ev
    import win32ts
    from ok.child_session import win_api

    sid = win_api.current_session_id()
    if sid != win32ts.WTSGetActiveConsoleSessionId():
        raise ValueError('not console')
    channel = 'Microsoft-Windows-TerminalServices-LocalSessionManager/Operational'
    flags = ev.EvtQueryChannelPath | ev.EvtQueryReverseDirection

    def records(xpath):
        query = ev.EvtQuery(channel, flags, xpath)
        for event in ev.EvtNext(query, 64):
            xml = ET.fromstring(ev.EvtRender(event, ev.EvtRenderEventXml))
            yield (int(xml.findtext('./{*}System/{*}EventRecordID')), int(xml.findtext('.//{*}SessionID')),
                   xml.findtext('.//{*}User', ''), xml.findtext('.//{*}Address', ''))

    rows = list(records('*[System[EventID=21]]'))
    main, _, user, local = next(row for row in rows if row[1] == sid)
    if not user or not local or "'" in user + local:
        raise ValueError('ambiguous console origin')
    xpath = f"*[System[EventID=21] and UserData[EventXML[User='{user}' and Address='{local}']]]"
    allowed = {row[0] for row in records(xpath)}
    others = [rid for rid, session, name, addr in rows
              if rid > main and session != sid and name == user and not addr]
    if main not in allowed or allowed.intersection(others):
        raise ValueError('inconsistent login evidence')
    return main, others, allowed


def sample_summary(main, others, allowed):
    entries = {'Run': 0, '启动文件夹': 0, '登录任务': 3, 'MSIX': 0}

    def simulate(record):
        pending = set(entries)
        calls = []
        for elapsed in (0, 3, 4):
            _dispatch(entries, record, elapsed, pending, calls.append, (), lambda: (main, others, allowed))
        return len(calls)

    count = sum(simulate(record) for record in others)
    detail = f'其他会话 {count}/{4 * len(others)}' if others else '暂无其他会话记录'
    return f'历史回放（样本）  本机 {simulate(main)}/4，{detail}'

def dispatch_managed(entries, origin, elapsed, pending, launch, running=()):
    """仅用于已停用原生入口的受管项。每次实际启动前重新核对当前控制台登录。"""
    return _dispatch(entries, origin, elapsed, pending, launch, running, login_history)


def _dispatch(entries, origin, elapsed, pending, launch, running, history):
    launched = []
    for key, delay in entries.items():
        if key not in pending:
            continue
        try:
            main, _, allowed = history()
        except Exception:
            pending.clear()
            raise
        ready = scheduled({key: delay}, origin, main, allowed, elapsed, pending, running)
        if ready:
            launch(key)
            launched.append(key)
        if not pending:
            break
    return launched
TAKEOVER = MANUAL and Path(__file__).resolve().parent.parent.joinpath('.startup-takeover').is_file()
