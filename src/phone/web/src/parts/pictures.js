// The game's picture: asked for again and again while somebody looks at it. It is only looked at, never tapped into the game.
import { h, icon } from '../core/dom.js';
import { prefs } from '../core/prefs.js';
import { online, onLeave, render, request, state } from '../core/store.js';
import { isPicture, isRunning } from '../logic/view.js';
import { clockTime } from '../logic/time.js';
import { ask } from '../pc/link.js';
import { anySheet, openSheet } from './sheets.js';

export const latest = { src: null, at: null, error: null }; // The last picture, and why there is no newer one.
let looking = false, viewing = false, network = { at: 0, metered: false };

async function onMobileData() {
  if (Date.now() - network.at > 15000) network = { at: Date.now(), metered: !!(await ask('network').catch(() => null))?.metered };
  return network.metered;
}

const wanted = () => online() && !document.hidden && state.snapshot?.game.state === 'open' && (viewing || state.tab === 'today' && isRunning(state.snapshot) && !anySheet());

/** Runs while a picture is on the screen. The next one is asked for after the last has come, so a slow line is never crowded. */
async function look() {
  if (looking) return;
  looking = true;
  try {
    while (wanted()) {
      const small = prefs.sparing && !!state.app && await onMobileData(), began = Date.now();
      const reply = await request({ cmd: 'getPicture', size: small ? 'small' : 'normal' });
      if (reply.ok && isPicture(reply.image)) Object.assign(latest, { src: reply.image, at: reply.at, error: null });
      else latest.error = reply.error ?? null;
      render();
      const pace = (viewing ? 900 : 2500) * (small ? 3 : 1) * (latest.error ? 3 : 1);
      await new Promise(done => setTimeout(done, Math.max(150, pace - (Date.now() - began))));
    }
  } finally { looking = false; }
}
export const keepLooking = () => { if (wanted()) void look(); };
onLeave(() => Object.assign(latest, { src: null, at: null, error: null }));

const inside = () => latest.src ? h('img', { src: latest.src, alt: '游戏画面' }) : h('span', { class: 'wait' }, latest.error ?? '正在取画面…');
export const drawPicture = () => h('button', { class: 'picture', type: 'button', 'aria-label': '放大游戏画面', onclick: openPicture, key: 'picture' }, inside(), latest.at ? h('time', {}, clockTime(latest.at)) : null);

export function openPicture() {
  viewing = true;
  void look();
  openSheet(() => state.snapshot ? {
    title: '游戏画面', about: latest.at ? `${clockTime(latest.at)}，左下角的 UID 已经遮住` : null, tall: true, onClose: () => { viewing = false; },
    body: [h('div', { class: 'picture whole' }, inside()), latest.error && latest.src ? h('p', { class: 'note bad' }, latest.error) : null]
  } : null, { name: 'picture' });
}
export { icon };
