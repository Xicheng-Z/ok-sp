// Sheets lie on top of the page, the newest one on top. Each is a function that says what is on it right now, like the pages.
import { $, h, icon, paint } from '../core/dom.js';
import { command, onLeave, onRender, render, toast } from '../core/store.js';

const open = []; // { dialog, draw, closed, stays }

/**
 * @param draw Answers { title, about, body, foot, tall, onClose }, or null to close the sheet: what it showed is gone.
 * @param options.stays A tap beside the sheet does not close it: something is being put together there.
 */
export function openSheet(draw, { stays = false, name = '' } = {}) {
  const dialog = document.createElement('dialog'), entry = { dialog, draw, stays };
  dialog.className = 'sheet';
  dialog.dataset.name = name;
  document.body.insertBefore(dialog, $('toast'));
  open.push(entry);
  dialog.addEventListener('close', () => {
    open.splice(open.indexOf(entry), 1);
    if (dialog.contains($('toast'))) document.body.append($('toast'));
    dialog.remove();
    entry.closed?.();
    render();
  });
  dialog.addEventListener('click', event => {
    if (event.target !== dialog || entry.stays) return;
    const box = dialog.getBoundingClientRect();
    if (event.clientY < box.top || event.clientY > box.bottom || event.clientX < box.left || event.clientX > box.right) dialog.close();
  });
  show(entry);
  if (open.includes(entry)) dialog.showModal();
  return { close: () => dialog.close(), element: dialog };
}

function show(entry) {
  const { dialog } = entry, now = entry.draw(() => dialog.close());
  if (!now) { if (dialog.open) dialog.close(); else { open.splice(open.indexOf(entry), 1); dialog.remove(); } return; }
  entry.closed = now.onClose;
  dialog.classList.toggle('tall', !!now.tall);
  dialog.setAttribute('aria-label', now.title);
  const toastHere = dialog.contains($('toast')) ? $('toast') : null;
  toastHere?.remove();
  paint(dialog, [
    h('div', { class: 'head', key: 'head' }, h('div', {}, h('h2', {}, now.title), now.about ? h('p', {}, now.about) : null),
      h('button', { class: 'round', type: 'button', 'aria-label': '关闭', onclick: () => dialog.close() }, icon('plus'))),
    h('div', { class: 'body', key: 'body' }, now.body), now.foot ? h('div', { class: 'foot', key: 'foot' }, now.foot) : null
  ]);
  if (toastHere) dialog.append(toastHere);
}

onRender(() => { for (const entry of [...open]) show(entry); });
onLeave(() => { for (const { dialog } of [...open]) dialog.close(); });

/** Phone's Back key: closes what is on top. */
export function closeTop() {
  const top = open.at(-1);
  top?.dialog.close();
  return !!top;
}
export const closeAll = () => { while (closeTop()); };
export const anySheet = () => open.length > 0;

/** Asks before something is done on this device. `yes` and `no` are what the buttons say; both hear when they are pressed. */
export function ask({ title, lines = [], yes, no = '取消', danger = false }, act, otherwise = () => {}) {
  let answered = false;
  openSheet(close => ({
    title, body: h('div', { class: 'say-lines' }, lines.map(line => h('p', {}, line))), onClose: () => { if (!answered) otherwise(); },
    foot: [h('button', { class: `big${danger ? ' danger' : ''}`, type: 'button', onclick: () => { answered = true; close(); act(); } }, yes),
      h('button', { class: 'big soft', type: 'button', onclick: close }, no)]
  }), { name: 'ask' });
}

const FINAL = /^(关闭|删除|清除|全部恢复|退出|用现在的设置覆盖)/;
/**
 * Has the PC do something. When it wants to be sure first, it sends the words for that: they are shown as they are, and the command
 * goes back with their number. Anything else that stands in the way is said in a line at the bottom.
 */
export async function act(cmd, options = {}) {
  const reply = await command(cmd, options);
  if (reply.confirm) {
    const { id, title, lines, yes, no } = reply.confirm;
    return new Promise(done => ask({ title, lines, yes, no, danger: FINAL.test(title) }, () => done(act({ ...cmd, confirm: id }, options)), () => done({ ok: false, cancelled: true })));
  }
  if (!reply.ok && !reply.twice) toast(reply.error ?? '电脑没有做成。');
  return reply;
}

const optionRows = (options, draw) => options.flatMap((option, i) => [
  option.group && option.group !== options[i - 1]?.group ? h('h3', { key: `group ${option.group}` }, option.group) : null, draw(option)]);

/** One of several choices. */
export function choose({ title, about, options, selected }, pick) {
  openSheet(close => ({
    title, about, body: h('div', { class: 'plate', role: 'radiogroup' }, optionRows(options, option => h('button', {
      key: String(option.key), class: 'row option', type: 'button', role: 'radio', 'aria-checked': String(option.key === selected), onclick: () => { close(); if (option.key !== selected) pick(option.key); }
    }, h('span', { class: 'words' }, h('b', {}, option.label), option.hint ? h('small', {}, option.hint) : null), h('i', { class: 'dot-mark' }))))
  }), { name: 'choose' });
}

/** Any number of the choices. `done` hears them in the order of the options. */
export function chooseSeveral({ title, about, options, selected }, done) {
  const chosen = new Set(selected);
  openSheet(close => ({
    title, about, body: [
      h('div', { class: 'pair' }, h('button', { type: 'button', onclick: () => { for (const { key } of options) chosen.add(key); render(); } }, '全选'), h('button', { type: 'button', onclick: () => { chosen.clear(); render(); } }, '清空')),
      h('div', { class: 'plate' }, optionRows(options, option => h('button', {
        key: String(option.key), class: 'row option', type: 'button', role: 'checkbox', 'aria-checked': String(chosen.has(option.key)), onclick: () => { if (!chosen.delete(option.key)) chosen.add(option.key); render(); }
      }, h('span', { class: 'words' }, h('b', {}, option.label)), h('i', { class: 'tick-mark' }))))],
    foot: h('button', { class: 'big', type: 'button', onclick: () => { close(); done(options.map(one => one.key).filter(key => chosen.has(key))); } }, `完成，选了 ${chosen.size} 个`)
  }), { stays: true, name: 'several' });
}

/** One line of text. `done` answers a reason to stay open, or nothing. */
export function askText({ title, about, value = '', placeholder = '', yes = '保存', most = 40, long = false, keys = 'text' }, done) {
  let typed = value, problem = null, waiting = false;
  openSheet(close => ({
    title, about, body: h('form', { onsubmit: event => { event.preventDefault(); void go(close); } },
      h(long ? 'textarea' : 'input', { class: 'type', value: typed, placeholder, maxLength: most, ...(long ? { rows: 8 } : { type: 'text', inputMode: keys }), 'aria-label': title, autocomplete: 'off', oninput: event => { typed = event.target.value; } }),
      problem ? h('p', { class: 'note bad', role: 'alert' }, problem) : null),
    foot: h('button', { class: 'big', type: 'button', disabled: waiting, onclick: () => void go(close) }, yes)
  }), { stays: true, name: 'text' });
  async function go(close) {
    waiting = true; render();
    problem = await done(typed.trim()) ?? null;
    waiting = false;
    if (problem) render(); else close();
  }
}
