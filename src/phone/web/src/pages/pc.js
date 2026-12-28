// The pages about the PC's side: whether it can see the game, its log, its screenshots, its own settings and its version.
import { h, icon } from '../core/dom.js';
import { keep, onLeave, online, render, request, state, toast, today as day } from '../core/store.js';
import { dayName, dayOf, hourMinute } from '../logic/time.js';
import { isPicture } from '../logic/view.js';
import { openSettings } from '../parts/settings.js';
import { act, choose, openSheet } from '../parts/sheets.js';
import { big, copy, empty, note, plate, row, save, searchBox, segments, title, waiting } from '../parts/ui.js';

// ---- 连接自检 ----
const checks = keep(() => ({ cmd: 'getCheck' }), 40000), devices = keep(() => ({ cmd: 'getDevices' }));
const TONE = { 通过: 'good', 异常: 'bad', 注意: 'bad' };
function pick(kind, name, options, selected) {
  choose({ title: name, options, selected }, async value => { const reply = await act({ cmd: 'setDevice', kind, value }); if (reply.ok) devices.take(reply); });
}
export const checkPage = {
  id: 'check', name: '连接自检', icon: 'shield', about: '电脑看不看得到游戏，截图方式',
  enter() { checks.drop(); devices.drop(); },
  draw(snapshot) {
    const found = checks.look(), kinds = devices.look(`${snapshot.paused}`), one = kinds?.devices.find(device => device.key === kinds.device);
    return [found ? h('h1', { key: 'said' }, found.overall) : null, h('div', { class: 'cols', key: 'cols' }, h('div', { class: 'col' }, !found ? waiting(checks) : plate(found.items.map(item => h('div', { class: 'row', key: item.name }, h('span', { class: 'words' }, h('b', {}, item.name), h('small', {}, item.text), item.advice ? h('small', { class: 'advice' }, item.advice) : null), h('em', { 'data-tone': TONE[item.status] ?? '' }, item.status)))),
      found ? [big('再检查一次', () => { void checks.again(); }, { kind: 'soft' }), h('div', { class: 'after' }, h('button', { class: 'link', type: 'button', onclick: () => void copy(found.summary).then(done => toast(done ? '复制好了。' : '这里不能复制。')) }, '复制结果'))] : null),
    h('div', { class: 'col' }, h('section', {}, title('怎么看游戏画面'), !kinds ? waiting(devices) : [kinds.editable ? null : note('助手正在看画面，先在「任务」里关掉「看游戏画面」才能改。'), plate(
      row({ name: '游戏窗口', end: one?.label ?? '没有找到', disabled: !kinds.editable, act: () => pick('device', '游戏窗口', kinds.devices.map(device => ({ key: device.key, label: device.label, hint: device.here ? '开着' : '没开' })), kinds.device) }),
      row({ name: '截图方式', end: kinds.capture, disabled: !kinds.editable, act: () => pick('capture', '截图方式', kinds.captures.map(key => ({ key, label: key })), kinds.capture) }),
      row({ name: '操作方式', end: kinds.interaction, disabled: !kinds.editable, act: () => pick('interaction', '操作方式', kinds.interactions.map(key => ({ key, label: key })), kinds.interaction) })), note(kinds.child)])))];
  }
};

// ---- 日志 ----
let lines = [], after = 0, brief = true, reading = false, problem = null, sought = '', wrong = false;
const startOver = () => { lines = []; after = 0; problem = null; };
onLeave(startOver);
async function read() {
  if (reading || !online() || state.tab !== 'log') return;
  reading = true;
  const mine = brief, reply = await request({ cmd: 'getLog', after, brief });
  reading = false;
  if (mine === brief) { problem = reply.ok ? null : reply.error; if (reply.ok) { if (reply.after < after) lines = []; lines = [...lines, ...reply.lines].slice(-800); after = reply.after; } }
  render();
  if (state.tab === 'log' && !document.hidden) setTimeout(() => void read(), mine === brief ? 2000 : 0);
}
async function exportLogs() {
  const reply = await act({ cmd: 'exportLogs', ...(state.app && { to: 'pc' }) }, { patience: 60000 });
  if (!reply.ok) return;
  if (reply.text) { toast(reply.text, 9000); return; }
  toast('正在下载…', 60000);
  const parts = [];
  for (let at = 0; at < reply.size;) {
    const part = await request({ cmd: 'getExport', file: reply.file, at }, 30000);
    if (!part.ok) { toast(part.error); return; }
    parts.push(Uint8Array.from(atob(part.data), char => char.charCodeAt(0)));
    at = part.next;
  }
  save(reply.name, new Blob(parts, { type: 'application/zip' }));
  toast('下载好了。');
}
export const logPage = {
  id: 'log', name: '日志', icon: 'log', about: '助手刚才做了什么，导出给别人看',
  enter() { startOver(); void read(); },
  draw() {
    const shown = lines.filter(line => (!wrong || line.tone === 'warn' || line.tone === 'bad') && line.text.toLowerCase().includes(sought.trim().toLowerCase()));
    return [segments([[true, '简单说'], [false, '全部']], brief, key => { brief = key; startOver(); void read(); render(); }), searchBox('在日志里找', sought, typed => { sought = typed; render(); }),
      h('div', { class: 'chips', key: 'only' }, h('button', { class: 'chip', type: 'button', 'aria-pressed': String(wrong), onclick: () => { wrong = !wrong; render(); } }, '只看提醒和出错')), problem ? note(problem, 'bad') : null,
      shown.length ? h('div', { class: 'plate log full' }, [...shown].reverse().slice(0, 300).map((line, i) => h('p', { key: `${shown.length - i}` }, h('time', {}, line.at), h('span', { 'data-tone': line.tone }, line.text)))) : empty(lines.length ? '没有找到。' : brief ? '助手还没做过什么。想看细节，点「全部」。' : '还没有日志。'),
      big('导出最近一天的日志和截图', () => void exportLogs(), { kind: 'soft' })];
  }
};

// ---- 截图 ----
const shots = keep(() => ({ cmd: 'getShots' })), images = new Map();
onLeave(() => images.clear());
let only = 'all', many = 40;
function openShot(id) {
  if (!images.has(id)) { images.set(id, null); void request({ cmd: 'getShot', id }).then(reply => { images.set(id, reply.ok && isPicture(reply.image) ? reply.image : false); render(); }); }
  openSheet(() => {
    const one = shots.value?.shots.find(shot => shot.id === id), src = images.get(id);
    return one && { title: one.wrong ? '出错时的画面' : '截图', about: `${dayName(dayOf(one.at), day())} ${hourMinute(one.at)}`, tall: true, body: h('div', { class: 'picture whole' }, src ? h('img', { src, alt: '截图' }) : h('span', { class: 'wait' }, src === false ? '这张截图打不开。' : '正在取…')) };
  }, { name: 'shot' });
}
export const shotsPage = {
  id: 'shots', name: '截图', icon: 'poster', about: '助手存下来的画面',
  enter() { shots.drop(); },
  draw() {
    const found = shots.look()?.shots, list = (found ?? []).filter(one => only === 'all' || one.wrong);
    return [segments([['all', '全部'], ['wrong', '出错时的']], only, key => { only = key; render(); }), !found ? waiting(shots) : !list.length ? empty('没有截图。') : plate(list.slice(0, many).map(one => row({ key: one.id, icon: one.wrong ? 'bang' : 'poster', name: one.id.replace(/^error\//, '').replace(/\.png$/, ''), line: one.wrong ? '出错时存的' : '', end: `${dayName(dayOf(one.at), day())} ${hourMinute(one.at)}`, act: () => openShot(one.id) }))),
      list.length > many ? big('再看一些', () => { many += 40; render(); }, { kind: 'soft' }) : null, found?.length ? note('左下角的 UID 存下来时就遮住了。', 'end') : null];
  }
};

// ---- 助手设置 ----
export const assistantPage = {
  id: 'assistant', name: '助手设置', icon: 'gear', about: '通知、界面、热键这些',
  draw: snapshot => [note('这些是电脑上 ok-sp 自己的设置。', 'top'), plate(snapshot.pages.map(page => row({ key: page.id, name: page.name, line: page.about, act: () => openSettings(page.id, page.name, page.about) })))]
};

// ---- 更新 ----
const update = keep(() => ({ cmd: 'getUpdate' }), 60000);
const plainNotes = text => text.replace(/<[^>]*>/g, '').replace(/^#+\s*/gm, '').replace(/\*\*/g, '').trim();
export const updatePage = {
  id: 'update', name: '更新助手', icon: 'reset', about: '看新版本，换到新版本',
  enter() { update.drop(); },
  draw() {
    const found = update.look();
    if (!found) return waiting(update);
    const newer = found.versions.filter(one => one.newer);
    return [h('h1', { key: 'said' }, newer.length ? `有新版本 ${newer[0].version}` : found.installed ? '已经是最新的' : `现在是 ${found.version}`), note(found.text ?? `现在是 ${found.version}。`),
      found.versions.map(one => h('section', { class: 'plate padded', key: one.version }, h('h3', {}, one.version, one.version.replace(/^v/, '') === found.version.replace(/^v/, '') ? h('span', { class: 'tag' }, '现在用的') : null), h('div', { class: 'say-lines' }, plainNotes(one.notes).split('\n').filter(Boolean).map((line, i) => h('p', { key: i }, line))),
        one.version.replace(/^v/, '') === found.version.replace(/^v/, '') ? null : big(one.newer ? `更新到 ${one.version}` : `退回 ${one.version}`, () => void act({ cmd: 'installUpdate', version: one.version }).then(reply => { if (reply.ok) toast('助手正在更新，几分钟后会自己连上。', 9000); }), { kind: one.newer ? '' : 'soft' })))];
  }
};
export { icon };
