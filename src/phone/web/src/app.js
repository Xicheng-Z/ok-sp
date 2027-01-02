import { $, h, icon, paint } from './core/dom.js';
import { connect, now, onRender, render, state, toast } from './core/store.js';
import { clockTime } from './logic/time.js';
import { isRunning, resultOf, shortName, topView } from './logic/view.js';
import { connectPage } from './pages/connect.js';
import { runs } from './pages/runs.js';
import { tasks } from './pages/tasks.js';
import { today } from './pages/today.js';

const PAGES = [today, tasks, runs];
/** The page and what is open on it are in the address, so Back and reloading do what they always do. */
const where = () => { const [tab, id] = location.hash.slice(1).split('/'); return { page: PAGES.find(one => one.id === tab) ?? today, id }; };

onRender(({ status, snapshot }) => {
  document.documentElement.dataset.link = status;
  const said = { online: snapshot?.pc.name, connecting: '正在连接', offline: '连不上', new: '未连接' }[status], { page, id } = where();
  paint($('app'), [
    h('header', { key: 'top' }, id ? h('a', { class: 'back', href: `#${page.id}`, 'aria-label': '返回' }, icon('back')) : null, h('strong', {}, snapshot && id ? page.name : '白银之城'),
      h('span', { class: 'pill' }, h('i', { class: 'dot' }), h('span', {}, said))),
    snapshot ? h('nav', { key: 'nav', 'aria-label': '页面' }, PAGES.map(one => h('a', { key: one.id, class: 'nav', href: `#${one.id}`, 'aria-current': one === page ? 'page' : null }, icon(one.icon), h('span', {}, one.name)))) : null,
    h('main', { key: `${page.id} ${id ?? ''}` }, status !== 'online' && snapshot ? h('p', { class: 'stale', role: 'status', key: 'stale' }, `连不上电脑。下面是 ${clockTime(snapshot.time)} 时的样子。`) : null,
      snapshot ? page.draw(snapshot, id) : connectPage(state))
  ]);
});

// A run has ended: said once on the page, and on the tab of the browser until somebody looks. The game is left as it is.
let known, unseen = '';
onRender(({ status, snapshot }) => {
  if (status === 'new') known = undefined;
  if (status !== 'online') return;
  const last = snapshot.last, first = known === undefined;
  if (known === (last?.id ?? null)) return;
  known = last?.id ?? null;
  if (first || !last || last.state === 'stopped') return;
  const said = `${shortName(last.name)}${resultOf(last).word}`;
  toast(`${said}。${snapshot.game === 'open' ? '游戏还开着。' : ''}`);
  if (document.hidden) unseen = said;
});

/** What the browser shows on its tab, for whoever is looking at another one. */
onRender(({ status, snapshot }) => {
  const view = snapshot && status === 'online' ? topView(snapshot, now()) : null;
  const title = !view || view.mode === 'idle' ? unseen || 'OK-SP' : `${view.mode === 'need' ? '要你帮忙：' : ''}${view.title}`;
  if (document.title !== title) document.title = title;
});

setInterval(() => { if (!document.hidden && isRunning(state.snapshot)) render(); }, 1000); // Clocks.
addEventListener('hashchange', () => { scrollTo(0, 0); render(); });
document.addEventListener('visibilitychange', () => { if (document.hidden) return; unseen = ''; state.status === 'offline' ? connect() : render(); });
connect();
document.documentElement.classList.remove('starting');
