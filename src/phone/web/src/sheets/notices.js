// The sheet that helps when notifications do not come, or do not pop up. What it says is worked out in logic/view-notices.js.
import { h } from '../core/dom.js';
import { render, toast } from '../core/store.js';
import { popView, stayView, toldView } from '../logic/view-notices.js';
import { openSheet } from '../parts/sheets.js';
import { big, empty, note, pair, plate, row, title } from '../parts/ui.js';
import { ask as askApp } from '../pc/link.js';

let phone = null; // What the app knows about the phone.
let tried = null; // What became of the one that was sent to see whether it pops up.
let open = false;

async function act(what) {
  try {
    if (what === 'seen' || what === 'unseen') { tried = what; render(); return; }
    if (what === 'try') { tried = 'sent'; await askApp('try'); await look(); return; }
    if (what === 'pop' && tried) tried = 'opened'; // Seen when the user comes back.
    await askApp('permissions', { for: what });
  } catch (error) { toast(error.message); }
}
async function look() {
  const reply = await askApp('notices');
  if (reply.ok) { phone = reply; render(); }
}

export async function openNotices() {
  tried = null;
  try { await look(); } catch { return; } // There is no app around the page.
  if (open || !phone) return;
  open = true;
  openSheet(() => {
    const now = Date.now(), pop = popView(phone, tried), stay = stayView(phone, now), told = toldView(phone, now);
    return { title: '通知收不到？', tall: true, onClose: () => { open = false; }, body: [
      title('会不会弹出来'), h('p', { class: 'lead', 'data-tone': pop.tone }, pop.text), pair(...pop.buttons.map(one => big(one.label, () => void act(one.act), { kind: one.main ? '' : 'soft' }))),
      title('离开以后还能不能通知'), note(stay.text), note(stay.held, 'warm'),
      plate(stay.steps.map(step => row({ key: step.act, name: step.label, line: step.hint, end: step.state, act: step.state ? null : () => void act(step.act) }))),
      title('最近发过的'), told.length ? plate(told.map(one => row({ key: one.key, name: one.title, end: one.when }))) : empty('还没有发过。')] };
  }, { name: 'notices' });
}
/** The user is back from the settings of the phone, where something may have changed. */
export function lookAgain() { if (open) void look().catch(() => {}); }
