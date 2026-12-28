import { h, icon } from '../core/dom.js';
import { keep, onLeave, render, request, toast } from '../core/store.js';
import { isPicture } from '../logic/view.js';
import { act, askText, openSheet } from '../parts/sheets.js';
import { big, copy, empty, note, pair, plate, row, searchBox, segments, title, waiting } from '../parts/ui.js';

let tab = 'all', code = null, kind = 'any', sought = '';
const works = keep(() => code ? { cmd: 'getWorks', tab: 'all', code } : { cmd: 'getWorks', tab }, 60000), login = keep(() => ({ cmd: 'getLogin' })), plugins = keep(() => ({ cmd: 'getPlugins' }));
const covers = new Map(), details = new Map();
onLeave(() => { tab = 'all'; code = null; covers.clear(); details.clear(); });
const KIND = { plugin: '插件', axis: '战斗轴', other: '其他' };
const day = seconds => seconds ? new Date(seconds * 1000).toISOString().slice(0, 10) : '';

function fetchOnce(store, one, cmd, read) {
  if (!store.has(one.number)) { store.set(one.number, null); void request({ cmd, number: one.number }, 60000).then(reply => { store.set(one.number, reply.ok ? read(reply) : false); render(); }); }
  return store.get(one.number);
}

function openWork(number) {
  openSheet(() => {
    const one = works.value?.works.find(work => work.number === number), member = login.value?.done;
    if (!one) return null;
    const vote = async (key, value) => { if ((await act({ cmd: 'voteWork', number, key, value })).ok) { Object.assign(one, key === 'stars' ? { stars: value } : { [key]: value }); if (key === 'liked') one.likes += value ? 1 : -1; render(); } };
    const cover = one.cover ? fetchOnce(covers, one, 'getCover', reply => isPicture(reply.image) && reply.image) : null, text = one.kind === 'axis' ? fetchOnce(details, one, 'getWork', reply => reply.text) : null;
    const install = async () => { const reply = await act({ cmd: 'installWork', number }, { patience: 60000 }); if (reply.ok) toast(`装进打轴了，叫「${reply.name}」。`); };
    return {
      title: one.name, about: [KIND[one.kind], one.author, `版本 ${one.version}`, one.code].filter(Boolean).join(' · '), tall: true, body: [
        cover ? h('div', { class: 'picture whole', key: 'cover' }, h('img', { src: cover, alt: '封面' })) : null,
        h('div', { class: 'say-lines', key: 'about' }, one.about.split('\n').map((line, i) => h('p', { key: i }, line))), one.tags.length ? h('div', { class: 'chips', key: 'tags' }, one.tags.map(tag => h('span', { class: 'chip', key: tag }, tag))) : null,
        h('div', { class: 'plate padded', key: 'facts' }, h('dl', {}, h('dt', {}, '下载'), h('dd', {}, `${one.downloads} 次`), h('dt', {}, '喜欢'), h('dd', {}, `${one.likes} 人`), h('dt', {}, '评分'), h('dd', {}, one.ratings ? `${one.rating.toFixed(1)}，${one.ratings} 人评过` : '还没人评'), h('dt', {}, '更新'), h('dd', {}, day(one.updated)),
          one.open ? null : [h('dt', {}, '状态'), h('dd', {}, one.status)])),
        one.notes ? h('details', { key: 'notes' }, h('summary', {}, '更新说明'), h('div', { class: 'say-lines' }, one.notes.split('\n').map((line, i) => h('p', { key: i }, line)))) : null,
        text ? h('details', { key: 'axis' }, h('summary', {}, '看这套轴'), h('pre', { class: 'plain' }, text)) : null,
        one.fits ? null : note(`要助手 ${one.needs} 以上才能用。`, 'bad'),
        member ? h('section', { key: 'votes' }, title('你的看法'), plate(...[['liked', '喜欢'], ['saved', '收藏'], ['follow', '有新版时提醒']].map(([key, name]) => h('button', { key, class: 'row', type: 'button', role: 'switch', 'aria-checked': String(!!one[key]), onclick: () => void vote(key, !one[key]) }, h('span', { class: 'words' }, h('b', {}, name)), h('i', { class: 'knob' })))),
          h('div', { class: 'stars', role: 'group', 'aria-label': '评分' }, [1, 2, 3, 4, 5].map(n => h('button', { key: n, class: `round${n <= one.stars ? ' lit' : ''}`, type: 'button', 'aria-label': `${n} 星`, 'aria-pressed': String(n === one.stars), onclick: () => void vote('stars', n === one.stars ? 0 : n) }, icon('star'))))) : note('登录工坊以后，可以在这里喜欢、收藏和评分。')],
      foot: one.kind === 'axis' && one.open && one.fits ? big('装进打轴', () => void install()) : one.kind === 'plugin' ? note('插件会在电脑上执行代码，请到电脑的工坊页查看后安装。', 'warm') : null
    };
  }, { name: 'work' });
}

function signIn() {
  void act({ cmd: 'loginWorks' }).then(reply => {
    if (!reply.ok) return;
    let done = false, closed = false;
    const sheet = openSheet(() => ({ title: '登录工坊', about: '在任何一台设备上打开这个网页，用 GitHub 登录，再填下面的码。', onClose: () => { closed = true; }, body: [h('div', { class: 'count', key: 'code' }, reply.code), h('p', { class: 'say-lines', key: 'url' }, h('a', { href: reply.url, target: '_blank', rel: 'noopener noreferrer' }, reply.url)), note('登录好以后，这里会自己关上。')],
      foot: pair(big('复制网址', () => void copy(reply.url).then(ok => toast(ok ? '复制好了。' : '这里不能复制，请长按网址。')), { kind: 'soft' }), big('复制码', () => void copy(reply.code).then(ok => toast(ok ? '复制好了。' : '这里不能复制，请记下来。')), { kind: 'soft' })) }), { name: 'login' });
    const poll = async () => {
      while (!done && !closed) { await new Promise(go => setTimeout(go, 3000)); const now = await request({ cmd: 'getLogin' }); done = now.ok && now.done; }
      if (!done) return;
      login.take({ ok: true, done: true }); works.drop(); if (!closed) sheet.close(); toast('工坊登录好了。');
    };
    void poll();
  });
}

export const worksPage = {
  id: 'works', name: '工坊', icon: 'box',
  enter() { works.drop(); login.drop(); plugins.drop(); },
  draw() {
    const found = works.look(`${tab} ${code ?? ''}`), member = login.look()?.done, own = plugins.look()?.plugins ?? [], fresh = found && !works.error;
    const fits = one => (kind === 'any' || one.kind === kind) && [one.name, one.author, one.category, one.code, ...one.tags].join('\n').toLowerCase().includes(sought.trim().toLowerCase());
    const shown = (found?.works ?? []).filter(fits);
    return [
      h('div', { class: 'chips', key: 'acts' }, h('button', { class: 'chip', type: 'button', onclick: () => askText({ title: '用分享码找', placeholder: 'SP-12', value: code ?? '', yes: '找', most: 14 }, typed => { code = typed || null; works.drop(); render(); return null; }) }, code ? `分享码 ${code}` : '用分享码找'), code ? h('button', { class: 'chip', type: 'button', onclick: () => { code = null; works.drop(); render(); } }, '看全部') : null,
        member ? h('button', { class: 'chip', type: 'button', onclick: async () => { if ((await act({ cmd: 'logoutWorks' })).ok) { login.take({ ok: true, done: false }); tab = 'all'; works.drop(); render(); } } }, `${found?.user || '已登录'}，退出`) : h('button', { class: 'chip', type: 'button', onclick: signIn }, '登录')),
      member && !code ? segments([['all', '全部'], ['saved', '收藏'], ['follow', '关注'], ['mine', '我的']], tab, key => { tab = key; works.drop(); render(); }) : null,
      searchBox('找名字、作者或标签', sought, typed => { sought = typed; render(); }),
      h('div', { class: 'chips', key: 'kinds' }, [['any', '不限'], ['axis', '战斗轴'], ['plugin', '插件']].map(([key, name]) => h('button', { key, class: 'chip', type: 'button', 'aria-pressed': String(kind === key), onclick: () => { kind = key; render(); } }, name))),
      !fresh ? waiting(works) : shown.length ? h('div', { class: 'cards', key: 'list' }, shown.map(one => h('button', { key: one.number, class: 'card', type: 'button', onclick: () => openWork(one.number) }, h('b', {}, one.name), h('small', {}, [KIND[one.kind], one.author, one.open ? '' : one.status].filter(Boolean).join(' · ')), h('p', {}, one.about.split('\n')[0]), h('small', {}, `${one.downloads} 次下载 · ${one.likes} 人喜欢`)))) : empty(sought ? '没有找到。' : '这里还没有作品。'),
      own.length ? h('section', { key: 'own' }, title('电脑上装了的插件'), plate(own.map(one => row({ key: one.id, icon: 'box', name: one.name, tone: one.errors.length ? 'bad' : '', line: one.errors[0] ?? (one.waiting ? '下次启动助手时生效' : one.version && `版本 ${one.version}`), end: '删除', act: async () => { const reply = await act({ cmd: 'deletePlugin', id: one.id }); if (reply.ok) plugins.take(reply); } })))) : null
    ];
  }
};
