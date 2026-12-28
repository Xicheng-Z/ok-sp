// The PCs this device is paired with, the sheet of one PC, and pairing with another one.
import { h, icon } from '../core/dom.js';
import { ask as askApp, createPcLink } from '../pc/link.js';
import { ask, openSheet } from '../parts/sheets.js';
import { big, note, pair as two, plate, words } from '../parts/ui.js';
import { cleanAddress, cleanCode } from '../logic/typed.js';
import { link, nameOf, render, state, toast, turnTo, use, useDemo, useNothing } from '../core/store.js';

const failed = error => ({ ok: false, error: error.message });

// ---- The list ----

const DEMO = 'demo';
const heard = new Map(); // id of a PC -> what came of asking it, for those that are not connected.

/** Asks the other PCs whether they could be turned to right now. */
export function lookAround() {
  if (!state.canConnect) return;
  for (const { id } of state.pcs.filter(pc => pc.id !== link?.id)) {
    void askApp('check', { pc: id }).catch(failed).then(reply => { heard.set(id, reply.ok ? 'here' : reply.forgotten ? 'forgotten' : 'away'); render(); });
  }
}

const isCurrent = pc => pc.id === (link?.demo ? DEMO : link?.id);
function stateOf(pc) {
  if (pc.id === DEMO) return '现在看到的是一台模拟电脑';
  const said = isCurrent(pc) ? { online: '已连接', connecting: '正在连接', offline: '连不上' }[state.status] : { here: '在线', away: '连不上', forgotten: '需要重新配对' }[heard.get(pc.id)];
  return [said, pc.address].filter(Boolean).join(' · ');
}

/** @param manage Also shows a button for changing each PC. */
export function drawPcs(manage, after = () => {}) {
  const all = [...state.pcs, ...(link?.demo ? [{ id: DEMO, name: '演示模式' }] : [])];
  return all.length ? plate(all.map(pc => h('div', { class: 'row double', key: pc.id },
    h('button', { class: 'main', type: 'button', role: 'radio', 'aria-checked': String(isCurrent(pc)), onclick: () => { after(); pickPc(pc); } }, words(nameOf(pc), stateOf(pc)), h('i', { class: 'dot-mark' })),
    manage && pc.id !== DEMO ? h('button', { class: 'round', type: 'button', 'aria-label': `管理 ${nameOf(pc)}`, onclick: () => openPc(pc) }, icon('dots')) : null))) : null;
}

/** A tap on a PC in the list: turns to it. The one that is connected already only tries again when it has to. */
export function pickPc(pc) {
  if (!isCurrent(pc)) { turnTo(pc); lookAround(); } else if (state.status === 'offline') state.lost ? pair(pc) : link.open();
}
export const tryAgain = () => { const pc = state.pcs.find(isCurrent); if (pc) pickPc(pc); else link?.open(); };

// ---- The sheet behind the connection at the top ----

export function openLink() {
  if (!link) { pair(); return; }
  lookAround();
  openSheet(close => link ? {
    title: state.pcs.length > 1 ? '切换电脑' : '连接', about: link.demo ? '所有按钮都可以放心点，不会动到真的电脑。' : state.status === 'offline' ? state.reason ?? '连不上电脑。' : null,
    body: drawPcs(false, close), foot: [
      !link.demo && state.status === 'offline' ? big(state.lost ? '重新配对' : '重新连接', () => { close(); tryAgain(); }) : null,
      state.canConnect && !state.web ? big(state.pcs.length ? '添加电脑' : '连接电脑', () => { close(); pair(); }, { kind: 'soft' }) : null]
  } : null, { name: 'link' });
}

// ---- Pairing ----

/** @param pc The PC to pair with again; without it another one is added. */
export function pair(pc = null) {
  const typed = { address: pc?.address ?? '', code: '' };
  let problem = null, busy = false;
  const go = async close => {
    const address = cleanAddress(typed.address), code = cleanCode(typed.code);
    problem = !address && !state.web ? '请填电脑地址。它在 ok-sp 的「手机远程」里，以 100 开头。' : code.length !== 6 ? '配对码是 6 位数字，在 ok-sp 的「手机远程」里。' : null;
    if (problem) { render(); return; }
    busy = true; render();
    const reply = await askApp('pair', { address, code }).catch(failed);
    busy = false; problem = reply.ok ? null : reply.error;
    if (!reply.ok) { render(); return; }
    close();
    // Pairing again with a PC that is there already gives it a new key, not a second place in the list.
    state.pcs = [...state.pcs.filter(other => other.id !== reply.pc.id), reply.pc];
    use(createPcLink(reply.pc));
    toast(`已连接 ${nameOf(reply.pc)}。`);
  };
  openSheet(close => ({
    title: '连接电脑', about: state.web ? '在电脑上打开 ok-sp，点左侧的「手机远程」，再点「显示配对码」。' : '手机和电脑都要登录同一个 Tailscale。在电脑上打开 ok-sp，点左侧的「手机远程」，就能看到地址和配对码。',
    body: h('form', { class: 'form', onsubmit: event => { event.preventDefault(); void go(close); } },
      state.web ? null : h('label', { key: 'address' }, '电脑地址', h('input', { class: 'type', name: 'address', type: 'text', inputMode: 'decimal', placeholder: '100.64.0.1', autocomplete: 'off', value: typed.address, oninput: event => { typed.address = event.target.value; } })),
      h('label', { key: 'code' }, '配对码', h('input', { class: 'type code', name: 'code', type: 'text', inputMode: 'numeric', placeholder: '6 位数字', autocomplete: 'off', maxLength: 12, value: typed.code, oninput: event => { typed.code = event.target.value; } })),
      problem ? h('p', { class: 'note bad', role: 'alert' }, problem) : null, h('button', { class: 'offscreen', type: 'submit', tabIndex: -1 }, '连接')),
    foot: big(busy ? '正在连接…' : '连接', () => void go(close), { disabled: busy })
  }), { stays: true, name: 'pair' });
}

// ---- One PC ----

export function openPc(pc) {
  const typed = { label: pc.label ?? '', address: pc.address };
  let problem = null, busy = '';
  const save = async close => {
    const label = typed.label.trim(), address = cleanAddress(typed.address), moved = address !== pc.address;
    if (!moved && label === pc.label) { close(); return; }
    busy = moved ? '正在检查新地址…' : '正在保存…'; problem = null; render(); // A wrong address is not kept: the PC has to answer there first.
    const reply = await askApp('edit', { pc: pc.id, label, ...(moved && { address }) }).catch(failed);
    busy = '';
    if (!reply.ok) { problem = reply.error; render(); return; }
    Object.assign(pc, reply.pc);
    close();
    if (moved && isCurrent(pc)) turnTo(pc);
    render();
  };
  const forget = close => ask({ title: `删除 ${nameOf(pc)}？`, lines: [state.web ? '这个浏览器会忘掉这台电脑。以后要再用，需要重新配对。' : '手机会忘掉这台电脑。以后要再用，需要重新配对。'], yes: '删除', no: '不删除', danger: true }, async () => {
    const current = isCurrent(pc);
    await askApp('forget', { pc: pc.id }).catch(() => {});
    state.pcs = state.pcs.filter(other => other !== pc);
    close();
    if (current) state.pcs.length ? turnTo(state.pcs[0]) : useNothing();
    render();
  });
  openSheet(close => ({
    title: nameOf(pc), about: stateOf(pc), body: state.web ? null : h('div', { class: 'form' },
      h('label', { key: 'label' }, '叫它什么', h('input', { class: 'type', type: 'text', maxLength: 30, placeholder: pc.name, value: typed.label, oninput: event => { typed.label = event.target.value; } })),
      h('label', { key: 'address' }, '电脑地址', h('input', { class: 'type', type: 'text', inputMode: 'decimal', value: typed.address, oninput: event => { typed.address = event.target.value; } })), note(problem, 'bad')),
    foot: [state.web ? null : big(busy || '保存', () => void save(close), { disabled: !!busy }),
      two(isCurrent(pc) && state.status !== 'offline' ? null : big(isCurrent(pc) ? '重新连接' : '切换到这台', () => { close(); pickPc(pc); }, { kind: 'soft' }), big('删除这台电脑', () => forget(close), { kind: 'soft bad' }))]
  }), { stays: true, name: 'pc' });
}

/** What a page shows while there is nothing from a PC. */
export function noPc() {
  if (state.status === 'connecting') return h('section', { class: 'hero' }, h('h1', {}, '正在连接电脑'), h('p', {}, '几秒就好。'));
  if (state.status === 'offline') return h('section', { class: 'hero' }, h('h1', {}, '连不上电脑'), h('p', {}, state.reason), h('div', { class: 'go' }, big(state.lost ? '重新配对' : '重新连接', tryAgain)));
  return h('section', { class: 'hero' }, h('h1', {}, '先连接电脑'), h('p', {}, '在这里看、开始和停下电脑上的 ok-sp，改它的设置。'),
    h('div', { class: 'go' }, state.canConnect ? big('连接电脑', () => pair()) : null, state.web ? null : big('先看看演示', () => void useDemo(), { kind: 'soft' })));
}
