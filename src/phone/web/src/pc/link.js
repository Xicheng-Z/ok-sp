// A real PC. In the Android app the page cannot reach it by itself: the app around it answers these addresses (PcLink.java),
// goes to the PC over Tailscale, and keeps the PCs' addresses and keys to itself.
import { askWeb, isServed } from './web.js';

const RETRY = 4000;
const QUICK = 300;
const CATCH_UP = 1500;

/** What went wrong before the PC could say anything. */
const WHY = {
  vpn: () => `手机上的 Tailscale 没有打开。请先打开它。`,
  refused: () => `请确认电脑开着，Tailscale 和 ok-sp 都在运行，ok-sp 的「手机远程」是打开的。`,
  silent: () => `电脑没有回答。请确认它开着，Tailscale 和 ok-sp 都在运行，ok-sp 的「手机远程」是打开的。`,
  address: () => `地址不对。请填电脑上显示的地址，它以 100 开头。`,
  stranger: () => `这个地址上的电脑不认识这部手机。如果是另一台电脑，请用「添加电脑」。`,
  denied: () => `手机没有允许 OK-SP-Mobile 发通知。请在系统设置里打开。`,
  browser: () => `这部手机上没有可以打开网页的浏览器。`
};

/** The address Android gives to pages that come with an app. */
const inApp = () => globalThis.location?.hostname === 'appassets.androidplatform.net';

async function askApp(what, body) {
  const response = await fetch(`/pc/${what}`, {
    cache: 'no-store', headers: body ? { 'X-Body': encodeURIComponent(JSON.stringify(body)) } : {}
  });
  if (!response.ok) throw new Error(`这里连不了电脑。`);
  return response.json();
}

let way = askApp;

/** Always answers { ok, error, ... }; throws only when there is no way to a PC from here. */
export async function ask(what, body = null) {
  const reply = await way(what, body);
  if (reply.why) reply.error = WHY[reply.why]?.() ?? reply.why;
  return reply;
}

/** Finds out what is around the page: the Android app, ok-sp itself, or nothing (null), where only the demo is left. */
export async function whoIsThere() {
  if (!inApp()) {
    if (!await isServed()) return null;
    way = askWeb;
  }
  return ask('who').catch(() => null);
}

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

/** @returns {import('./protocol.js').Link} */
export function createPcLink({ id, name, label, address }, { say = ask, wait = pause, page = globalThis.document } = {}) {
  const listeners = new Set();
  let event = { status: 'connecting', snapshot: null, reason: null, lost: false };
  let turn = 0; // Raised to end the loop that is running.
  let seen = ''; // The newest state the page has got: the start of the PC's program, a dot, and a number that grows.
  let caughtUp = [];
  const tell = change => { event = { ...event, ...change }; for (const listener of listeners) listener(event); };

  /** Asks for the next state again and again. The PC answers when something changes, or after 25 seconds. */
  async function follow() {
    const mine = ++turn;
    let after = '', misses = 0;
    // A browser tab goes on behind others, so its title can tell when a run ends. The app has its own watch for that.
    while (mine === turn && (way === askWeb || !page?.hidden)) {
      const reply = await say('state', { pc: id, after }).catch(error => ({ ok: false, error: error.message }));
      if (mine !== turn) return;
      if (reply.ok) {
        misses = 0;
        after = seen = reply.rev;
        if (reply.snapshot) tell({ status: 'online', snapshot: reply.snapshot, reason: null });
        for (const go of caughtUp.splice(0)) go();
        continue;
      }
      if (reply.forgotten) { tell({ status: 'offline', reason: reply.error, lost: true }); return; }
      after = '';
      // One miss is normal when the phone changes from Wi-Fi to mobile data.
      const first = ++misses === 1 && event.status === 'online';
      if (!first) tell({ status: 'offline', reason: reply.error });
      await wait(first ? QUICK : RETRY);
    }
  }

  function shows(rev) {
    const [start, n] = rev.split('.'), [now, m] = seen.split('.');
    return start === now && Number(m) >= Number(n);
  }

  /** Waits until the page has the state that a change is part of, so what was just chosen does not jump back for a moment. */
  async function send(command) {
    const reply = await say('command', { pc: id, command });
    if (!reply.rev || shows(reply.rev)) return reply;
    const late = wait(CATCH_UP).then(() => true);
    while (!shows(reply.rev)) if (await Promise.race([late, new Promise(go => { caughtUp.push(go); })])) break;
    return reply;
  }

  // Back in front of the user, the last answer may be hours old and the line it came on dead: start over.
  const wake = () => { if (!page.hidden && !event.lost) void follow(); };
  page?.addEventListener('visibilitychange', wake);

  return {
    demo: false, id, name: label || name, address,
    subscribe(listener) { listeners.add(listener); listener(event); },
    open() { tell({ status: 'connecting', reason: null, lost: false }); void follow(); },
    send,
    close() { turn++; listeners.clear(); page?.removeEventListener('visibilitychange', wake); }
  };
}
