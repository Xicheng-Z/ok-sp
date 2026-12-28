"""从哪些地址能打开：这台电脑自己、Tailscale，另外打开后才有局域网。公网地址从不监听。"""
import ipaddress

LOCAL, TAILSCALE, LAN = '这台电脑', 'Tailscale', '局域网'
_TAILNET = ipaddress.ip_network('100.64.0.0/10')
_PRIVATE = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
_VIRTUAL = ('vethernet', 'vmware', 'virtualbox', 'wsl', 'hyper-v', 'loopback', 'docker')


def _ip(text):
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    return address if address.version == 4 else address.ipv4_mapped


def kind_of(text):
    address = _ip(text)
    if address is None:
        return ''
    if address.is_loopback:
        return LOCAL
    if address in _TAILNET:
        return TAILSCALE
    return LAN if any(address in network for network in _PRIVATE) else ''


def allowed(own, client):
    """只回答同一范围里的设备：从 Tailscale 地址进来的，对方也得是 Tailscale 里的。"""
    kind = kind_of(own)
    return bool(kind) and kind_of(client) == kind


def find(lan=False, adapters=None):
    """[(哪一种, 地址)]。按网卡名再核对一次 Tailscale：有的运营商也给用户发这一段地址。"""
    found = [(LOCAL, '127.0.0.1')]
    for name, address in adapters if adapters is not None else _adapters():
        kind, lower = kind_of(address), name.casefold()
        if kind == TAILSCALE and 'tailscale' in lower:
            found.append((TAILSCALE, address))
        elif kind == LAN and lan and not any(word in lower for word in _VIRTUAL):
            found.append((LAN, address))
    return found


def _adapters():
    import psutil
    up = {name for name, stats in psutil.net_if_stats().items() if stats.isup}
    return [(name, one.address) for name, addresses in psutil.net_if_addrs().items() if name in up
            for one in addresses if '.' in one.address]
