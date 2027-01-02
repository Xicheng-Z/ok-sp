"""Windows RDP 首次登录失败的诊断。只查询当前状态，不改凭据、服务或系统设置。"""
from __future__ import annotations

import time


def _service_state():
    try:
        import win32service
        from win32serviceutil import QueryServiceStatus
        state = QueryServiceStatus('TermService')[1]
        return {win32service.SERVICE_RUNNING: 'running',
                win32service.SERVICE_STOPPED: 'stopped'}.get(state, 'transition')
    except Exception:
        # 便携环境可能没有服务查询模块，或当前账户无权查询。
        return 'unknown'


def _advice(code, elevated, service):
    # IMsTscAxEvents.OnDisconnected 的 reason，不是 OnLogonError 或扩展错误码。
    # https://learn.microsoft.com/windows/win32/termserv/imstscaxevents-ondisconnected
    if code in (516, 264, 1796, 772, 1028, 2308):
        problem = ('连接失败' if code == 516 else '连接超时' if code in (264, 1796) else '连接中断')
        if service == 'stopped':
            action = '远程桌面服务（TermService）已停止，请在 Windows 服务中检查运行状态。'
        elif elevated:
            action = '助手已提权，请检查远程桌面服务（TermService）和安全软件对本机连接的限制。'
        else:
            action = '请完全退出助手，右键选择“以管理员身份运行”后重试。仍失败请检查远程桌面服务（TermService）。'
        return 'transport', f'本机远程桌面{problem}。{action}'
    if code in (260, 520, 776, 1288, 1540, 2052):
        return 'address', '无法解析或使用本机地址。请检查 localhost 是否能解析到 127.0.0.1 或 ::1。'
    if code in (1030, 1286, 1542, 1798, 2310, 2566, 2822, 3078, 6919):
        return 'security', '远程桌面安全协商失败。请核对系统时间和远程桌面证书，必要时联系管理员。'
    if code in (262, 518, 774):
        return 'memory', '远程桌面客户端内存不足。请关闭不需要的程序后重试。'
    if code in (2056, 2312):
        return 'licensing', '远程桌面授权失败或超时。请联系管理员检查远程桌面授权配置。'
    if code in (5639, 5895):
        return 'policy', '远程桌面身份验证策略不允许当前登录方式，请联系管理员核对凭据委派和身份验证策略。'
    if code == 6151:
        return 'authority', '无法联系身份验证服务。请检查网络或域连接，必要时联系管理员。'
    if code in (2567, 2823, 3079, 3335, 3591):
        return 'account', '请检查 Windows 账户是否存在、被禁用、被锁定、已过期或受登录限制，避免反复尝试。'
    if code in (3847, 4615):
        return 'expired', 'Windows 要求更改密码。请先在 Windows 中修改密码，再更新助手保存的凭据。'
    if code in (2055, 8455):
        return 'credentials', '请使用 Windows 账户密码登录，不能使用 PIN。密码已更改时请先忘记已保存的密码。'
    return 'other', '请导出助手日志，并附上错误代码和发生时间。'


def connection_failure(code, saved, started):
    from ok.child_session import win_api
    from ok.util.logger import Logger

    elevated = win_api.is_elevated()
    service = _service_state()
    category, advice = _advice(code, elevated, service)
    elapsed = round((time.monotonic() - started) * 1000) if started is not None else 'unknown'
    Logger.get_logger(__name__).warning(
        f'child RDP before login: reason={code} category={category} elapsed_ms={elapsed} '
        f'host_elevated={elevated} TermService={service} saved_credentials={bool(saved)}')
    # 认证失败及未知状态继续使用框架原有的输入/忘记密码操作。
    return f'子会话未连接（代码 {code}）。{advice}', category not in ('credentials', 'other')
