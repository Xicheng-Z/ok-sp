// 网页在换了配对以后，不理会旧配对迟到的回答。由 test_phone_access.py 运行：node phone_web.mjs <网页脚本的副本>
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

const src = pathToFileURL(`${process.argv[2]}/src/`).href, kept = new Map(), real = setTimeout;
const asked = [], waiting = new Set(); // 测试还没拿走的请求，和还没回答的请求。
const put = (name, value) => Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
let changed;
put('addEventListener', (name, callback) => { if (name === 'storage') changed = callback; });
put('setTimeout', (run, ms) => real(run, Math.min(ms, 5)));
put('localStorage', { getItem: name => kept.get(name) ?? null, setItem: (name, value) => kept.set(name, value), removeItem: name => kept.delete(name) });
const line = { textContent: '', classList: { add() {}, remove() {} } };
put('document', { hidden: false, getElementById: () => line, documentElement: { dataset: {} } });
/** 每个请求都停在这里，由测试决定什么时候回答、回答什么。 */
put('fetch', (path, { headers }) => new Promise((done, fail) => {
  const one = { what: `${path.split('?')[0]} ${headers.Authorization?.slice(7) ?? ''}`, path };
  one.reply = value => { waiting.delete(one); done({ json: async () => value }); };
  one.lose = () => { waiting.delete(one); fail(new Error('断线')); };
  asked.push(one); waiting.add(one);
}));
const [store, link, pictures, { runs }, { tasks }, { today }, { ask }] = await Promise.all([
  'core/store.js', 'pc/link.js', 'parts/pictures.js', 'pages/runs.js', 'pages/tasks.js', 'pages/today.js', 'parts/ask.js'
].map(name => import(src + name)));

const settle = () => new Promise(done => real(done, 20));
const pairedWith = () => link.current()?.key, pairInAnotherTab = key => kept.set('oksp-paired', JSON.stringify({ key, name: '电脑' }));
/** 等到有这样一个请求，拿走它。 */
async function next(what) {
  for (let i = 0; i < 100; i++) { const at = asked.findIndex(one => one.what === what); if (at >= 0) return asked.splice(at, 1)[0]; await settle(); }
  assert.fail(`没有等到 ${what}，只有 ${asked.map(one => one.what)}`);
}
const TIME = '2026-12-28T10:00:00+09:00', view = name => ({ time: TIME, game: 'open', run: { name }, queue: [], launching: false });
const state = name => ({ ok: true, rev: name, time: TIME, snapshot: view(name) }), image = name => ({ ok: true, at: TIME, image: `data:image/jpeg;base64,${name}` });
const FORGOTTEN = { ok: false, forgotten: true, error: '不认识' };
const drawn = () => JSON.stringify(pictures.drawPicture(view('x'))), running = () => store.state.snapshot?.run.name;
/** 一个标签页用 key 连上，看得到进度和画面，下一次的请求已经发出去了。 */
async function online(key) {
  for (let i = 0; i < 20 && waiting.size; i++) { for (const one of waiting) one.reply(FORGOTTEN); await settle(); } // 先回到没有配对的样子。
  asked.length = 0;
  assert.equal(pairedWith(), undefined); pairInAnotherTab(key); store.connect();
  (await next(`/v1/state ${key}`)).reply(state('SEEN')); (await next(`/v1/picture ${key}`)).reply(image('SEEN')); await settle();
  assert.equal(running(), 'SEEN'); assert.match(drawn(), /SEEN/);
  return { state: await next(`/v1/state ${key}`), picture: await next(`/v1/picture ${key}`) };
}

test('另一个标签页重新配对以后，旧画面和旧状态迟到了不显示', async () => {
  const late = await online('a'); pairInAnotherTab('b');
  late.picture.reply(image('LATE')); await settle(); assert.doesNotMatch(drawn(), /LATE/);
  late.state.reply(state('LATE')); const fresh = await next('/v1/state b');
  assert.equal(store.state.snapshot, null); assert.doesNotMatch(drawn(), /SEEN|LATE/); // 已经显示的也清掉。
  assert.equal(fresh.path, '/v1/state?after='); fresh.reply(state('NEW'));
  for (let i = 0; i < 3 && !/NEW/.test(drawn()); i++) { (await next('/v1/picture b')).reply(image('NEW')); await settle(); } // 换配对那一刻问的不算，会再问一次。
  assert.equal(running(), 'NEW'); assert.match(drawn(), /NEW/); assert.equal(store.state.status, 'online');
});
test('旧的「不认识」不会删掉新的配对，新的才会', async () => {
  const late = await online('c'); pairInAnotherTab('d');
  late.state.reply(FORGOTTEN); const fresh = await next('/v1/state d'); assert.equal(pairedWith(), 'd');
  fresh.reply(FORGOTTEN); await settle(); assert.equal(pairedWith(), undefined); assert.equal(store.state.status, 'new'); assert.doesNotMatch(drawn(), /SEEN/);
});
test('电脑没有回答时，取消配对不算数，可以再试', async () => {
  await online('e'); let ending = store.forget(); (await next('/v1/leave e')).lose(); await ending; assert.equal(pairedWith(), 'e');
  ending = store.forget(); (await next('/v1/leave e')).reply({ ok: true }); await ending; assert.equal(pairedWith(), undefined); assert.equal(store.state.status, 'new');
});
test('取消配对以后再配对，以前问的画面不显示', async () => {
  const late = await online('f'), ending = store.forget(); (await next('/v1/leave f')).reply({ ok: true }); await ending;
  const entering = store.enter('246810'); (await next('/v1/pair ')).reply({ ok: true, key: 'g', name: '电脑' }); assert.equal(await entering, null);
  late.picture.reply(image('LATE')); late.state.reply(state('LATE')); await settle();
  assert.doesNotMatch(drawn(), /SEEN|LATE/); assert.equal(store.state.snapshot, null); assert.equal(pairedWith(), 'g');
});
test('正在取消时另一个标签页重新配对，新的配对留着', async () => {
  await online('h'); const ending = store.forget(), leaving = await next('/v1/leave h'); pairInAnotherTab('i');
  leaving.reply({ ok: true }); await ending; assert.equal(pairedWith(), 'i'); assert.equal(store.state.snapshot, null); await next('/v1/state i');
});
test('本页配对，另一页换配对后清除，迟到的画面和进度都不再显示', async () => {
  const late = await online('j');
  const entering = store.enter('246810');
  (await next('/v1/pair j')).reply({ ok: true, key: 'k', name: '电脑' });
  await entering;
  late.picture.reply(FORGOTTEN); late.state.reply(FORGOTTEN);
  (await next('/v1/state k')).reply(state('SEEN'));
  (await next('/v1/picture k')).reply(image('SEEN'));
  const picture = await next('/v1/picture k'), status = await next('/v1/state k');
  assert.match(drawn(), /SEEN/);
  pairInAnotherTab('l');
  kept.delete('oksp-paired');
  assert.equal(pairedWith(), undefined);
  changed({ key: 'oksp-paired' });
  assert.equal(store.state.snapshot, null);
  assert.doesNotMatch(drawn(), /SEEN/);
  picture.reply(image('LATE')); status.reply(state('LATE')); await settle();
  assert.doesNotMatch(drawn(), /LATE/);
  assert.equal(running(), undefined);
  assert.equal(store.state.status, 'new');
});
test('浏览器禁用存储时仍能在本页临时配对，取消即清除', async () => {
  const saved = globalThis.localStorage;
  const denied = () => { throw new Error('禁止存储'); };
  try {
    put('localStorage', { getItem: denied, setItem: denied, removeItem: denied });
    const pairing = link.pair('246810');
    (await next('/v1/pair ')).reply({ ok: true, key: 'm', name: '电脑' });
    await pairing;
    assert.equal(pairedWith(), 'm');
    const leaving = link.leave();
    (await next('/v1/leave m')).reply({ ok: true });
    await leaving;
    assert.equal(pairedWith(), undefined);
  } finally { put('localStorage', saved); }
});
test('浏览器能看不能存时，配对在关掉这一页以前有效', async () => {
  const saved = globalThis.localStorage;
  try {
    put('localStorage', { ...saved, setItem: () => { throw new Error('存不下'); } });
    const pairing = link.pair('246810');
    (await next('/v1/pair ')).reply({ ok: true, key: 'n', name: '电脑' });
    await pairing;
    assert.equal(pairedWith(), 'n');
    const leaving = link.leave();
    (await next('/v1/leave n')).reply({ ok: true });
    await leaving;
    assert.equal(pairedWith(), undefined);
  } finally { put('localStorage', saved); }
});
test('记录里的画面因断线没取到，连上以后会再取', async () => {
  await online('p');
  const last = { id: 'r', name: '一键日常', startedAt: TIME, endedAt: TIME, state: 'done', text: '做完了。', steps: [], picture: true };
  const page = () => JSON.stringify(runs.draw({ ...view('x'), last }, 'r')), now = Date.now;
  const asks = async () => { const one = await next('/v1/picture p'); assert.match(one.path, /run=r$/); return one; };
  page(); (await next('/v1/runs p')).reply({ ok: true, runs: [last] }); await settle();
  try {
    page(); (await asks()).lose(); await settle();
    assert.match(page(), /电脑没有回答/); assert.equal(asked.length, 0); // 不会一直问。
    Date.now = () => now() + 5000; store.state.status = 'offline';
    page(); assert.equal(asked.length, 0); // 还没连上，问了也没用。
    store.state.status = 'online';
    page(); (await asks()).reply(image('SHOT')); await settle(); assert.match(page(), /SHOT/);
    Date.now = () => now() + 60000; page(); assert.equal(asked.length, 0); // 取到了就不再取。
  } finally { Date.now = now; }
});

const buttonsIn = node => !node || typeof node !== 'object' ? []
  : Array.isArray(node) ? node.flatMap(buttonsIn)
    : [...(node.tag === 'button' ? [node] : []), ...buttonsIn(node.kids)];

test('任务页同一行的开始和停止用不同的 key', () => {
  const rowButton = state => buttonsIn(tasks.draw({
    run: null, queue: [], launching: false,
    tasks: [{ id: 'HotelTask', name: '希尔伯特旅馆', group: '玩法', icon: 'dots', state }]
  }))[0];
  const start = rowButton('idle'), stop = rowButton('running'), queued = rowButton('queued');
  assert.ok(start.props.key && stop.props.key);
  assert.notEqual(start.props.key, stop.props.key);
  assert.equal(stop.props.key, queued.props.key);
});
test('进度页的停止在运行和暂停时位置不变，且各动作的 key 不同', () => {
  const heroButtons = run => {
    const tree = today.draw({
      time: TIME, pc: { name: '电脑', version: '1', locked: false }, game: 'closed', launching: false, launch: null,
      needs: null, queue: [], last: null, run,
      tasks: [{ id: 'DailyUnifiedTask', name: '一键日常', group: '日常', icon: 'dots', state: run ? (run.paused ? 'paused' : 'running') : 'idle' }]
    });
    const hero = tree.kids[0].kids.find(one => one.props?.key === 'hero');
    return buttonsIn(hero);
  };
  const running = heroButtons({ name: '一键日常', paused: false, startedAt: TIME, info: [], lines: [], steps: [] });
  const paused = heroButtons({ name: '一键日常', paused: true, startedAt: TIME, info: [], lines: [], steps: [] });
  const idle = heroButtons(null);
  assert.equal(running.length, 2);
  assert.equal(paused.length, 2);
  assert.equal(running[0].kids.at(-1), '停止任务');
  assert.equal(paused[0].kids.at(-1), '停止任务');
  assert.equal(running[1].kids.at(-1), '暂停');
  assert.equal(paused[1].kids.at(-1), '继续');
  const keys = [running[0].props.key, running[1].props.key, paused[1].props.key, idle[0].props.key];
  assert.ok(keys.every(Boolean));
  assert.equal(running[0].props.key, paused[0].props.key);
  assert.equal(new Set(keys).size, 4);
});

/** 只够确认框用的 DOM。 */
class Box {
  nodeType = 1; childNodes = []; heard = []; open = false;
  constructor(name) { this.localName = name; }
  setAttribute() {} remove() {}
  insertBefore(node) { this.childNodes.push(node); }
  addEventListener(name, run, first = false) { this.heard.push({ name, run, first }); }
  showModal() { this.open = true; }
  close() { this.open = false; }
  tap(target) {
    let stopped = false;
    const event = { target, stopPropagation() { stopped = true; } }, hear = first => { for (const one of this.heard) if (!stopped && one.name === 'click' && one.first === first) one.run(event); };
    hear(true); if (!stopped) target.onclick?.(event); hear(false);
  }
}
test('连点两下「开始」，第二下落在确认框上不算，看过再点才算', () => {
  const savedDocument = globalThis.document, savedClock = globalThis.performance;
  let box, clock = 1000, done = 0;
  try {
    put('performance', { now: () => clock });
    put('document', { createElement: name => new Box(name), createTextNode: data => ({ nodeType: 3, data }), body: { append: node => { box = node; } } });
    ask({ title: '开始希尔伯特旅馆？', yes: '开始' }, () => { done++; });
    const [yes] = box.childNodes.filter(one => one.localName === 'button');
    for (const late of [0, 120, 350]) { clock = 1000 + late; box.tap(yes); box.tap(box); assert.equal(done, 0); assert.ok(box.open); }
    clock = 1450; box.tap(yes); assert.equal(done, 1); assert.ok(!box.open);
  } finally { put('document', savedDocument); put('performance', savedClock); }
});
