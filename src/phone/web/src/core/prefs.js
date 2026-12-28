// The app's own settings. In the app the Android side keeps them, in a browser the browser does.
import { ask } from '../pc/link.js';

/**
 * notify: tell how a run ended. awake: keep the screen on during a run. sparing: small and fewer pictures on mobile data.
 * asked: the user has been asked about notify once.
 */
export const prefs = { theme: 'system', notify: false, awake: false, sparing: true, asked: false };
const KEPT = 'ok-sp-mobile';
let inApp = false;

function apply() {
  // In the app the theme comes from Android, which has to colour the system bars as well.
  if (inApp) return;
  if (prefs.theme === 'system') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = prefs.theme;
}

const take = saved => { for (const key of Object.keys(prefs)) if (typeof saved?.[key] === typeof prefs[key]) prefs[key] = saved[key]; };

/** @param saved What the app around the page has kept; undefined in a browser. */
export function readPrefs(saved) {
  inApp = saved !== undefined;
  if (inApp) take(saved);
  else try { take(JSON.parse(localStorage.getItem(KEPT))); } catch { /* A browser that keeps nothing. */ }
  apply();
}

/** Answers what stood in the way, or null. */
export async function setPref(key, value) {
  const before = prefs[key];
  prefs[key] = value;
  apply();
  if (!inApp) {
    try { localStorage.setItem(KEPT, JSON.stringify(prefs)); } catch { /* It lasts until the page is closed. */ }
    return null;
  }
  const reply = await ask('set', { [key]: value }).catch(error => ({ ok: false, error: error.message }));
  if (reply.ok) return null;
  prefs[key] = before;
  apply();
  return reply.error;
}
