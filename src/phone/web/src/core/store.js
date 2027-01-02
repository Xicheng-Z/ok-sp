import { command, current, follow, leave, onPairingChange, pair } from '../pc/link.js';
import { $ } from './dom.js';
import { clockOffset, dayAt } from '../logic/time.js';

/** status: new (not paired), connecting, online, offline. offset: how far the clock of this device is behind the PC's, in ms. */
export const state = { status: 'new', snapshot: null, reason: null, offset: 0 };

const painters = [];
export const onRender = paint => { painters.push(paint); };
export const render = () => { for (const paint of painters) paint(state); };
export const now = () => Date.now() + state.offset;
/** The PC's day, whatever the clock of this device says. It goes on when nothing changes over midnight. */
export const today = () => dayAt(now(), state.snapshot?.time ?? '');

let toastTimer;
export function toast(message) {
  $('toast').textContent = message;
  $('toast').classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('toast').classList.remove('on'), 6000);
}

const asked = new Set(); // Commands on their way, so none is sent twice.
export const busy = (cmd, id = '') => asked.has(cmd + id);
/** The screen changes when the PC reports it, not when the button is pressed. What stood in the way is said in a line at the bottom. */
export async function act(cmd, id = '') {
  if (busy(cmd, id)) return;
  asked.add(cmd + id);
  render();
  const reply = await command(cmd, id);
  asked.delete(cmd + id);
  if (!reply.ok) toast(reply.error ?? '电脑没有做成。');
  render();
}

let stop = () => {}, shown; // shown: the key of the pairing that the snapshot came with.
onPairingChange(connect);
export function connect() {
  stop();
  const key = current()?.key;
  if (key !== shown) { shown = key; state.snapshot = null; } // What another pairing showed does not stay.
  if (!key) { Object.assign(state, { status: 'new', snapshot: null, reason: null }); render(); return; }
  Object.assign(state, { status: 'connecting', reason: null });
  render();
  stop = follow(news => {
    Object.assign(state, news);
    if (news.snapshot) state.offset = clockOffset(news.snapshot.time, Date.now());
    render();
  }, connect);
}

/** Answers what stood in the way, or null. */
export async function enter(code) {
  const reply = await pair(code);
  if (!reply.ok) return reply.error ?? '电脑没有回答。';
  connect();
  return null;
}
export async function forget() {
  stop();
  const reply = await leave();
  if (!reply.ok && !reply.forgotten) toast(`电脑还没有确认取消配对。${reply.error ?? '电脑没有回答。'}`);
  connect();
}
