// The page as ok-sp itself serves it, in any browser: it talks to the PC directly. The key stays in this browser and goes
// into a header of every request, so no other page can use it.
const KEPT = 'oksp-paired', DEVICE = 'oksp-device', ID = 'here';
const NEWS_MS = 40000, WORK_MS = 75000, LOOK_MS = 12000;

const read = name => { try { return JSON.parse(localStorage.getItem(name)); } catch { return null; } };
const write = (name, value) => { try { value === null ? localStorage.removeItem(name) : localStorage.setItem(name, JSON.stringify(value)); } catch { /* Then it lasts until the page is closed. */ paired = value; } };
let paired = null; // For a browser that keeps nothing.
const current = () => read(KEPT) ?? paired;

/** What the PC lists this browser as. */
export function browserName(agent = navigator.userAgent) {
  const system = /iPhone/.test(agent) ? 'iPhone' : /iPad/.test(agent) ? 'iPad' : /Android/.test(agent) ? 'Android' : /Windows/.test(agent) ? 'Windows' : /Mac OS/.test(agent) ? 'Mac' : 'Linux';
  const browser = /Edg/.test(agent) ? 'Edge' : /Firefox|FxiOS/.test(agent) ? 'Firefox' : /Chrome|CriOS/.test(agent) ? 'Chrome' : 'Safari';
  return `${browser} · ${system}`;
}

/** So that pairing again replaces the old entry on the PC. */
function device() {
  let own = read(DEVICE);
  if (!own) write(DEVICE, own = [...crypto.getRandomValues(new Uint8Array(12))].map(n => n.toString(16).padStart(2, '0')).join(''));
  return own;
}

async function call(method, path, body, patience) {
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), patience), key = current()?.key;
  try {
    const response = await fetch(path, {
      method, cache: 'no-store', signal: stop.signal, body: body && JSON.stringify(body),
      headers: { ...(body && { 'Content-Type': 'application/json' }), ...(key && { Authorization: `Bearer ${key}` }) }
    });
    return await response.json();
  } catch { return { ok: false, why: stop.signal.aborted ? 'silent' : 'refused' }; } finally { clearTimeout(timer); }
}

const here = () => ({ id: ID, name: current().name, label: '', address: location.host });

/** Whether ok-sp serves this page, and not somebody who only shows the demo. */
export const isServed = async () => !!(await fetch('/v1/web', { cache: 'no-store' }).then(response => response.ok && response.json()).catch(() => null))?.web;

/** The same questions as the Android app answers, as far as a browser can. */
export async function askWeb(what, body) {
  switch (what) {
    case 'who': return { ok: true, web: true, pc: ID, pcs: current() ? [here()] : [] };
    case 'pair': {
      const reply = await call('POST', '/v1/pair', { code: body.code, name: browserName(), phone: device() }, LOOK_MS);
      if (!reply.ok) return reply;
      write(KEPT, { key: reply.key, name: reply.name });
      return { ok: true, pc: here() };
    }
    case 'state': return call('GET', `/v1/state?after=${encodeURIComponent(body.after)}`, null, NEWS_MS);
    case 'command': return call('POST', '/v1/command', body.command, WORK_MS);
    case 'forget': { const reply = await call('POST', '/v1/leave', {}, LOOK_MS); write(KEPT, null); paired = null; return reply; }
    case 'edit': { if (body.name) write(KEPT, { ...current(), name: body.name }); return { ok: true, pc: here() }; }
    default: return { ok: true };
  }
}
