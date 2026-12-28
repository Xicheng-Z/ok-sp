import { $, h, icon, paint } from './core/dom.js';
import { currentName, link, now, onLeave, onRender, render, start, state, toast, today, turnTo } from './core/store.js';
import { clockTime } from './logic/time.js';
import { endedLine, isRunning, todayView } from './logic/view.js';
import { axesPage } from './pages/axes.js';
import { gachaPage } from './pages/gacha.js';
import { assistantPage, checkPage, logPage, shotsPage, updatePage } from './pages/pc.js';
import { runs, runsPage } from './pages/runs.js';
import { cutOff, offerToTell, setupPage } from './pages/setup.js';
import { tasks } from './pages/tasks.js';
import { today as todayPage } from './pages/today.js';
import { worksPage } from './pages/works.js';
import { keepLooking } from './parts/pictures.js';
import { forgetPages } from './parts/settings.js';
import { closeAll, closeTop } from './parts/sheets.js';
import { ask as askApp } from './pc/link.js';
import { lookAgain } from './sheets/notices.js';
import { noPc, openLink } from './sheets/pcs.js';

const REST = [axesPage, worksPage, checkPage, logPage, shotsPage, assistantPage, updatePage, setupPage];
axesPage.about = '写输出顺序，打的时候提醒或替你按'; worksPage.about = '看作品，把战斗轴装进打轴';
/** Behind the last tab on a narrow screen. A wide one has all of them at its side. */
const more = { id: 'more', name: '更多', icon: 'dots', alone: true, draw: () => h('div', { class: 'plate' }, REST.map(page => h('button', { key: page.id, class: 'row', type: 'button', onclick: () => show(page.id) }, h('span', { class: 'badge' }, icon(page.icon)), h('span', { class: 'words' }, h('b', {}, page.name), h('small', {}, page.about)), icon('next')))) };
const MAIN = [todayPage, tasks, runsPage, gachaPage], PAGES = new Map([...MAIN, more, ...REST].map(page => [page.id, page]));

export function show(tab) {
  if (state.tab === tab) { PAGES.get(tab).back?.(); scrollTo({ top: 0, behavior: 'smooth' }); return; }
  state.tab = tab;
  scrollTo(0, 0);
  if (state.web) history.replaceState(history.state, '', `#${tab}`); // So the page is the same after a reload.
  if (state.snapshot || PAGES.get(tab).alone) PAGES.get(tab).enter?.();
  render();
}

const WIDE = matchMedia('(min-width: 900px)');
const narrowTab = tab => MAIN.some(page => page.id === tab) ? tab : 'more';
function navItem(page, at, kind = '') {
  const count = state.snapshot && page.count?.(state.snapshot);
  return h('button', { key: page.id, class: `nav ${kind}`, type: 'button', 'data-tab': page.id, 'aria-current': at ? 'page' : null, onclick: () => show(page.id) }, icon(page.icon), h('span', {}, page.name), count ? h('u', {}, String(count)) : page.id === 'today' && isRunning(state.snapshot) ? h('i', { class: 'live-dot' }) : null);
}

onRender(({ status, snapshot, tab }) => {
  const page = PAGES.get(tab), sub = narrowTab(tab) === 'more' && tab !== 'more', root = document.documentElement;
  if (root.dataset.link !== status) root.dataset.link = status;
  const name = (link?.demo ? '演示模式' : currentName()) || '电脑', said = { online: name, connecting: '正在连接', offline: '未连接', new: '未连接' }[status];
  paint($('app'), [
    h('nav', { key: 'nav', 'aria-label': '页面' }, h('strong', { class: 'brand' }, '白银之城'), MAIN.map(one => navItem(one, tab === one.id)), navItem(more, narrowTab(tab) === 'more', 'narrow'), h('span', { class: 'gap' }), REST.map(one => navItem(one, tab === one.id, 'wide'))),
    h('header', { key: 'top' }, sub ? h('button', { class: 'round narrow', type: 'button', 'aria-label': '返回', onclick: () => { if (!page.back?.()) show('more'); } }, icon('back')) : null, h('strong', { class: 'page-name' }, page.name),
      h('button', { class: 'pill', type: 'button', onclick: openLink }, h('i', { class: 'dot' }), h('span', {}, said), icon('down'))),
    h('main', { key: `page ${tab}`, 'data-page': tab }, cutOff(), status !== 'online' && snapshot && !page.alone ? h('p', { class: 'stale', role: 'status', key: 'stale' }, `连不上电脑。下面是 ${clockTime(snapshot.time)} 时的样子。`) : null, page.alone || snapshot ? page.draw(snapshot) : noPc())
  ]);
  keepLooking();
});
onLeave(() => { forgetPages(); });

// The app around the page keeps the screen on during a run, and goes on watching it when the user leaves the app.
let told = '', seen = 0;
onRender(({ status, snapshot }) => {
  if (!state.app) return;
  const runs = status === 'online' && isRunning(snapshot);
  if (runs) {
    seen = state.startedAt;
    if (!link.demo && Date.now() - state.startedAt < 15000) offerToTell();
  }
  // Somebody may start a run and put the phone away before the PC has reported that it runs.
  const on = runs || status === 'online' && state.startedAt !== seen && Date.now() - state.startedAt < 10000, real = status === 'online' && !link.demo;
  const news = { pc: link?.demo ? null : link?.id ?? null, on: on && !link.demo, offset: real ? Math.round(state.offset / 1000) * 1000 : null };
  const now = JSON.stringify([news.pc, news.on, news.offset === null]);
  if (now === told) return;
  told = now;
  void askApp('busy', news).catch(() => { told = ''; });
});

/** The app asks for a page when a notification was tapped. */
window.okShow = (tab, pc) => {
  closeAll();
  const other = state.pcs.find(known => known.id === pc);
  if (other && other.id !== link?.id) turnTo(other);
  if (state.tab !== tab && PAGES.has(tab)) show(tab);
};
/** The app is in front again. `cutOff`: meanwhile the phone had stopped it for so long that something was told late. */
window.okHere = late => {
  if (late) { state.cutOff = true; render(); }
  lookAgain();
  return true;
};
/** What Back does: closes what is open, or returns to the page before. False when there is nothing left but to leave. */
window.okBack = () => {
  if (closeTop() || PAGES.get(state.tab).back?.()) return true;
  if (state.tab === 'today') return false;
  show(narrowTab(state.tab) === 'more' && state.tab !== 'more' && !WIDE.matches ? 'more' : 'today');
  return true;
};
// A browser goes back in its history. One entry more than needed is kept there, so the page hears of it and is not left at once.
const keepOne = () => history.pushState({ kept: true }, '', `#${state.tab}`);
addEventListener('popstate', event => {
  if (!state.web) return;
  if (event.state?.kept) return; // Forward again.
  if (window.okBack()) keepOne(); else history.back();
});

// A run has ended: said once on the page, and on the tab of the browser until somebody looks. The game is left as it is.
let known = null, unseen = '';
onRender(({ status, snapshot }) => {
  if (status !== 'online') return;
  const last = runs.look(snapshot.runsRev)?.runs[0];
  if (!runs.value || known === null) { if (runs.value) known = last?.id ?? ''; return; }
  if (!last || last.id === known) return;
  known = last.id;
  if (last.state === 'stopped') return;
  const said = endedLine(last);
  toast(`${said}。${snapshot.game.state === 'open' ? '游戏还开着。' : ''}`, 9000);
  if (document.hidden) unseen = said;
});
onLeave(() => { known = null; unseen = ''; });

/** What the browser shows on its tab, for whoever is looking at another one. */
onRender(({ status, snapshot }) => {
  const view = snapshot && status === 'online' ? todayView(snapshot, null, now(), today()) : null;
  const title = !view || view.mode === 'idle' ? unseen || 'OK-SP' : `${view.mode === 'need' ? '要你帮忙：' : ''}${view.title}`;
  if (document.title !== title) document.title = title;
});

setInterval(() => { if (!document.hidden && isRunning(state.snapshot)) render(); }, 1000); // Clocks.
document.addEventListener('visibilitychange', () => { if (!document.hidden) { unseen = ''; render(); } });
void start().then(() => {
  if (!state.web) return;
  const last = location.hash.slice(1);
  if (PAGES.has(last)) show(last);
  keepOne();
});
