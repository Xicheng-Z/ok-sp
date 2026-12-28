"""创意工坊：浏览、收藏评分、把战斗轴装进打轴。插件会执行代码，这里只能看和删，不能安装或更新。"""
from src.phone.asking import confirm
from src.phone.picture import data_uri

TABS = ('all', 'mine', 'saved', 'follow')
VOTES = {'liked': bool, 'saved': bool, 'follow': bool, 'stars': int}
STATUS = {'published': '已发布', 'pending': '待审核', 'rejected': '已退回', 'withdrawn': '已下架'}


class Works:
    actions = ('getWorks', 'getCover', 'getWork', 'installWork', 'voteWork', 'loginWorks', 'getLogin', 'logoutWorks', 'getPlugins', 'deletePlugin')

    def __init__(self, service):
        self.service, self._items, self._secret, self._pairing = service, {}, None, None

    @staticmethod
    def _client():
        """每次重新读一遍登录状态，在电脑上登录或退出后这里也跟着变。"""
        from src import workshop_axis
        from src.workshop_cloud import Client
        return Client(previews={('axis', schema): workshop_axis.preview for schema in (workshop_axis.SCHEMA, workshop_axis.EXTENDED)})

    @staticmethod
    def _online(work):
        import requests
        try:
            return work()
        except requests.RequestException:
            raise ValueError('连不上创意工坊，请检查电脑的网络。') from None
        except (KeyError, TypeError):
            raise ValueError('工坊的回答看不懂，请稍后再试。') from None

    def _row(self, item):
        self._items[item.number] = item
        kind = 'plugin' if item.is_plugin else 'axis' if item.kind == 'axis' else 'other'
        return {'number': item.number, 'code': item.code, 'name': item.name, 'version': item.version, 'kind': kind, 'author': item.author,
                'about': item.description, 'category': item.category, 'tags': list(item.tags), 'downloads': item.downloads, 'likes': item.likes,
                'rating': item.rating, 'ratings': item.ratings, 'liked': item.liked, 'saved': item.saved, 'follow': item.follow, 'stars': item.stars,
                'updated': item.updated, 'notes': item.notes, 'cover': item.cover, 'status': STATUS.get(item.status, item.status),
                'open': item.status == 'published', 'fits': item.compatible, 'needs': item.minimum}

    def getWorks(self, command):
        tab = command.get('tab')
        if tab not in TABS:
            raise ValueError('没有这一栏。')
        code = command.get('code')
        if code is not None:
            digits = str(code).upper().removeprefix('SP-').strip()
            if not digits.isdecimal() or len(digits) > 9:
                raise ValueError('分享码是 SP- 加数字。')
            return {'works': [self._row(self._online(lambda: self._client().by_code(int(digits))))]}
        items, user = self._online(lambda: self._client().listing(tab))
        return {'works': [self._row(one) for one in items], 'user': user}

    def _item(self, command):
        item = self._items.get(command.get('number'))
        if item is None:
            raise ValueError('请先刷新工坊。')
        return item

    def getCover(self, command):
        data = self._online(lambda: self._client().cover(self._item(command)))
        if not data.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('封面打不开。')
        return {'image': data_uri(data, 'png')}

    def getWork(self, command):
        """战斗轴的内容。只是文字，不执行。"""
        item, client = self._item(command), self._client()
        if not client.supports_preview(item):
            return {'text': ''}
        return {'text': self._online(lambda: client.preview(item))}

    def installWork(self, command):
        from src import workshop_axis, workshop_installed
        item, client = self._item(command), self._client()
        if item.kind != 'axis' or not client.supports_preview(item):
            raise ValueError('插件会在电脑上执行代码，请到电脑的工坊页查看后安装。')
        payload = self._online(lambda: workshop_installed.download(client, item))

        def work():
            name, _ = workshop_axis.install(payload, client.origin, item)
            self.service.hooks.refresh('axis')
            return name
        return {'name': self.service.hooks.ui(work)}

    def voteWork(self, command):
        item, key, value = self._item(command), command.get('key'), command.get('value')
        if key not in VOTES or type(value) is not VOTES[key] or key == 'stars' and not 0 <= value <= 5:
            raise ValueError('不认识的操作。')
        client = self._client()
        if not client.token:
            raise ValueError('先登录工坊。')
        self._online(lambda: client.vote(item, key, value))

    def loginWorks(self, _command):
        self._pairing = self._client()
        self._secret, code, url = self._pairing.pairing()
        return {'code': code, 'url': url}

    def getLogin(self, _command):
        if self._pairing is None:
            return {'done': bool(self._client().token)}
        done = self._online(lambda: self._pairing.poll(self._secret))
        if done:
            self._pairing = self._secret = None
        return {'done': bool(done)}

    def logoutWorks(self, command):
        confirm(command, '退出工坊？', ['这台电脑上的工坊登录会一起退出。'], '退出')
        self._online(lambda: self._client().logout())

    # ---- 已安装的插件 ----
    def getPlugins(self, _command):
        from ok import og
        from ok.core.plugin_staging import pending_plugin_changes
        from ok.core.script_packager import scan_import_folders
        waiting, loaded = pending_plugin_changes(), getattr(og.task_manager, 'imported_scripts', {})
        return {'plugins': [{'id': one['file_name'], 'name': one['script_name'], 'version': str(one.get('version') or ''),
                             'waiting': one['file_name'] in waiting, 'errors': [str(text)[:300] for text in (loaded.get(one['file_name']) or {}).get('errors', ())]}
                            for one in scan_import_folders()]}

    def deletePlugin(self, command):
        name = next((one['id'] for one in self.getPlugins({})['plugins'] if one['id'] == command.get('id')), None)
        if name is None:
            raise ValueError('没有这个插件。')
        confirm(command, f'删除插件「{name}」？', ['下次启动助手时生效。'], '删除')
        self.service.hooks.ui(lambda: self.service.hooks.delete_plugin(name))
        return self.getPlugins({})
