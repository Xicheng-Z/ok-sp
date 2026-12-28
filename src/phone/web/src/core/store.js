import { $ } from './dom.js';
import { ask, createPcLink, whoIsThere } from '../pc/link.js';
import { readPrefs } from './prefs.js';
import { clockOffset } from '../logic/time.js';

const NO_ANSWER_AFTER = 15000;
const STARTS = ['run', 'openGame', 'importGacha'];

export let link = null; // Changes when the user turns to another PC, so always read it from here.
export const state = {
  status: 'connecting', reason: null, lost: false, snapshot: null, offset: 0, tab: 'today',
  canConnect: false, // In the app, and where ok-sp itself serves the page. Anywhere else there is only the demo.
  web: false,        // ok-sp serves the page to a browser: there is this one PC, and nothing of the phone's own.
  app: null,         // { version } of the Android app.
  cutOff: false,     // The phone stopped the app while it was watching a run, so that was not told in time.
  pcs: [],           // The paired PCs: { id, name, label, address }. The label is the user's own name for it.
  startedAt: 0,      // When this device last started something.
  pending: new Set() // Commands on their way, so none is sent twice.
};

const painters = [];
export const onRender = paint => { painters.push(paint); };
export const render = () => { for (const paint of painters) paint(state); };
export const online = () => state.status === 'online';
export const now = () => Date.now() + state.offset;
/** The PC's day, whatever the clock of this device says. */
export const today = () => (state.snapshot?.time ?? new Date().toISOString()).slice(0, 10);

/** Sends and answers { ok, error, ... }; never throws. */
export function request(command, patience = NO_ANSWER_AFTER) {
  let timer;
  const silence = new Promise(done => { timer = setTimeout(done, patience, { ok: false, error: '电脑没有响应，请再试一次。' }); });
  if (!link) return Promise.resolve({ ok: false, error: '还没有连接电脑。' });
  return Promise.race([link.send(command).catch(error => ({ ok: false, error: error.message })), silence]).finally(() => clearTimeout(timer));
}

export const busy = cmd => state.pending.has(cmd);

/** Something the user asked for. The screen changes when the PC reports it, not when the button is pressed. `key` names it for busy(). */
export async function command(cmd, { key = cmd.cmd, patience } = {}) {
  if (state.pending.has(key)) return { ok: false, twice: true };
  const before = state.startedAt;
  if (STARTS.includes(cmd.cmd)) state.startedAt = Date.now();
  state.pending.add(key);
  render();
  const reply = await request(cmd, patience);
  if (!reply.ok) state.startedAt = before;
  state.pending.delete(key);
  render();
  return reply;
}

let toastTimer;
export function toast(message, stays = 4500) {
  if (!message) return;
  // An open sheet covers the page, so the message goes inside it.
  ([...document.querySelectorAll('dialog[open]')].pop() ?? document.body).append($('toast'));
  $('toast').textContent = message;
  $('toast').classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('toast').classList.remove('on'), stays);
}

const leaving = [];
/** Called when another PC takes over, to drop what belonged to the last one. */
export const onLeave = act => { leaving.push(act); };

function leave() {
  link?.close();
  link = null;
  for (const act of leaving) act();
  state.pending.clear();
}

export function use(next) {
  leave();
  link = next;
  link.subscribe(({ status, snapshot, reason = null, lost = false }) => {
    if (link !== next) return;
    Object.assign(state, { status, snapshot, reason, lost });
    const known = state.pcs.find(pc => pc.id === next.id);
    if (known && snapshot && snapshot.pc.name !== known.name) {
      known.name = snapshot.pc.name;
      void ask('edit', { pc: known.id, name: known.name }).catch(() => {});
    }
    if (snapshot && status === 'online') state.offset = clockOffset(snapshot.time, Date.now());
    render();
  });
  link.open();
}

/** The demo is hardly ever needed, so it is only loaded when it is. ok-sp does not serve it at all. */
export const useDemo = async () => use((await import('../demo/demo-pc.js')).createDemoPc());

export const nameOf = pc => pc.label || pc.name || pc.address;
/** What the user calls the PC the page is turned to; empty without one. */
export const currentName = () => { const pc = state.pcs.find(known => known.id === link?.id); return pc ? nameOf(pc) : link?.name ?? ''; };

/** Turns to one of the paired PCs, and comes back to it the next time the app is opened. */
export function turnTo(pc) {
  void ask('use', { pc: pc.id }).catch(() => {});
  use(createPcLink(pc));
}

/** Nothing connected yet: the first page asks for a PC. */
export function useNothing() {
  leave();
  Object.assign(state, { status: 'new', snapshot: null, reason: null, lost: false });
  render();
}

export async function start() {
  const found = await whoIsThere();
  readPrefs(found?.prefs);
  Object.assign(state, { canConnect: found !== null, app: found?.app ?? null, cutOff: !!found?.cutOff, web: !!found?.web, pcs: found?.pcs ?? [] });
  const last = state.pcs.find(pc => pc.id === found?.pc) ?? state.pcs[0];
  if (!found) await useDemo();
  else if (last) use(createPcLink(last));
  else useNothing();
  document.documentElement.classList.remove('starting');
}

/** Things the PC keeps that are only asked for when somebody looks: runs, axes, settings... `rev` changes when they do. */
export function keep(ask, patience) {
  let rev, asking = null;
  const kept = {
    value: null, error: null,
    /** @param wanted What the PC says its number is now; without one, `again()` is the only way to a new answer. */
    look(wanted = 0) {
      if (!online() || asking || rev === wanted && (kept.value || kept.error)) return kept.value;
      const from = link;
      asking = request(ask(), patience).then(reply => {
        asking = null;
        if (from !== link) return;
        rev = wanted;
        if (reply.ok) { kept.value = reply; kept.error = null; } else { kept.error = reply.error; }
        render();
      });
      return kept.value;
    },
    again() { rev = undefined; return kept.look(); },
    take(reply) { kept.value = reply; kept.error = null; render(); },
    drop() { rev = undefined; kept.value = kept.error = null; }
  };
  onLeave(kept.drop);
  return kept;
}
