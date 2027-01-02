"""启动项选择规则和保存格式。"""
ACTIONS = {
    'Run': '备份原值、类型与参数，临时移出 Run',
    '启动文件夹': '移出快捷方式，按原路径及文件指纹恢复',
    '登录任务': '备份任务 XML，按控制台登录事件筛选，保留延迟',
    'MSIX': '核实包身份与状态，临时禁用，恢复前比对用户更改',
}


def eligible(row):
    from src.child_startup_preview import _exe, protected_entry
    source, label, exe = row
    return bool(source in ACTIONS and label and _exe(exe) and not protected_entry(label, exe)
                and (source != '启动文件夹' or label.lower().endswith('.lnk')))


def load_plan(path):
    from ok.child_session import protocol
    if not path.exists():
        return set()
    data = protocol.read_json(path)
    if (not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('rows'), list)
            or not all(isinstance(r, list) and len(r) == 3 and all(isinstance(x, str) for x in r)
                       for r in data['rows'])):
        raise ValueError('方案损坏')
    return {tuple(row) for row in data['rows']}
