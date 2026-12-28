// The settings of one page of ok-sp, drawn from what the PC says about each: what it is, its limits and choices.
import { h, icon } from '../core/dom.js';
import { keep, render, toast } from '../core/store.js';
import { limits, readTyped, settingGroups, shownSettings, valueText } from '../logic/view.js';
import { act, askText, choose, chooseSeveral, openSheet } from './sheets.js';
import { empty, note, plate, row, title, toggle, waiting } from './ui.js';

const pages = new Map();
export const pageOf = id => { if (!pages.has(id)) pages.set(id, keep(() => ({ cmd: 'getPage', page: id }))); return pages.get(id); };
/** Something may have changed them elsewhere: on the PC, with a preset. */
export const forgetPages = () => { for (const page of pages.values()) page.drop(); };

async function change(id, one, value) {
  const reply = await act({ cmd: 'setSetting', page: id, key: one.key, value }, { key: `${id} ${one.key}` });
  if (reply.ok) pageOf(id).take(reply);
  return reply;
}

function edit(id, one) {
  const about = one.about, put = value => void change(id, one, value);
  if (one.kind === 'choice') return choose({ title: one.label, about, options: one.options, selected: one.value }, put);
  if (one.kind === 'choices') return chooseSeveral({ title: one.label, about, options: one.options, selected: one.value }, put);
  if (one.kind === 'order') return openOrder(id, one);
  const number = one.kind === 'whole' || one.kind === 'number', range = limits(one);
  askText({
    title: one.label, about: [about, one.kind === 'secret' ? '填了以后，这里也不会再显示出来。留空保存就是清掉。' : '', range && `可以填 ${range}。`].filter(Boolean).join(' '),
    value: one.kind === 'secret' ? '' : String(one.value ?? ''), most: number ? 9 : 2000, long: one.kind === 'lines', keys: one.kind === 'whole' ? 'numeric' : number ? 'decimal' : 'text'
  }, async typed => {
    const value = readTyped(one, typed);
    if (value === undefined) return range ? `请填 ${range} 的数。` : `请填不小于 ${one.min} 的数。`;
    if (value === one.value) return null;
    const reply = await change(id, one, value);
    return reply.ok || reply.cancelled ? null : reply.error;
  });
}

/** A list where the order counts, such as who gets a present first. */
function openOrder(id, one) {
  let chosen = [...one.value];
  const name = key => one.options.find(option => option.key === key)?.label ?? key;
  const move = (i, by) => { [chosen[i], chosen[i + by]] = [chosen[i + by], chosen[i]]; render(); };
  openSheet(close => ({
    title: one.label, about: one.about, tall: true, body: [
      title(chosen.length ? `按这个先后，${chosen.length} 个` : '还没有选'),
      chosen.length ? plate(chosen.map((key, i) => h('div', { class: 'row', key: `${key} ${chosen.slice(0, i).filter(other => other === key).length}` }, h('span', { class: 'words' }, h('b', {}, `${i + 1}. ${name(key)}`)),
        h('button', { class: 'round', type: 'button', 'aria-label': `${name(key)}往前`, disabled: !i, onclick: () => move(i, -1) }, h('span', { class: 'up' }, icon('down'))),
        h('button', { class: 'round', type: 'button', 'aria-label': `${name(key)}往后`, disabled: i === chosen.length - 1, onclick: () => move(i, 1) }, icon('down')),
        h('button', { class: 'round', type: 'button', 'aria-label': `去掉${name(key)}`, onclick: () => { chosen.splice(i, 1); render(); } }, icon('minus'))))) : null,
      title('点一下加上'),
      h('div', { class: 'chips' }, one.options.filter(option => one.repeat || !chosen.includes(option.key)).map(option => h('button', {
        key: option.key, class: 'chip', type: 'button', disabled: chosen.length >= one.most, onclick: () => { chosen.push(option.key); render(); } }, option.label)))],
    foot: h('button', { class: 'big', type: 'button', onclick: async () => { const reply = await change(id, one, chosen); if (reply.ok) close(); } }, '保存')
  }), { stays: true, name: 'order' });
}

const line = (id, one) => one.kind === 'switch'
  ? toggle({ key: one.key, name: one.label, line: [one.about, one.spend && !one.about.includes('消耗') ? `会消耗${one.spend}。` : ''].filter(Boolean).join(' '), on: one.value, act: () => void change(id, one, !one.value) })
  : row({ key: one.key, name: one.label, line: one.about, end: valueText(one), act: () => edit(id, one) });

const open = new Set(); // The folded part of a page, once the user has opened it.
export function drawSettings(id, { skip = [] } = {}) {
  const kept = pageOf(id), found = kept.look();
  if (!found) return waiting(kept);
  const shown = shownSettings(found.page.settings).filter(one => !skip.includes(one.key)), groups = settingGroups(shown);
  if (!shown.length) return empty('这一项没有别的设置。');
  return groups.map(({ name, rows }) => {
    const folded = name === '更多' && groups.length > 1 && !open.has(id);
    return h('div', { key: name || 'main' }, name ? title(name) : null,
      folded ? plate(row({ name: '更多设置', line: `还有 ${rows.length} 项`, act: () => { open.add(id); render(); } })) : plate(rows.map(one => line(id, one))));
  });
}

/** Below the settings of a whole task: back to how they came, and back again. @param words What the button says. */
export function drawReset(id, words = '全部恢复默认') {
  const page = pageOf(id).value?.page;
  if (!page || id.includes('/')) return null;
  return h('div', { class: 'after' }, h('button', { class: 'link', type: 'button', onclick: async () => {
    const reply = await act({ cmd: page.undo ? 'undoReset' : 'resetPage', page: id });
    if (reply.ok) { for (const [name, other] of pages) if (name.startsWith(`${id}/`)) other.drop(); pageOf(id).take(reply); toast(page.undo ? '已经改回来了。' : '已经恢复默认，可以撤销。'); }
  } }, page.undo ? '撤销恢复默认' : words));
}

export function openSettings(id, name, about = '') {
  pageOf(id).drop();
  openSheet(() => ({ title: name, about, tall: true, body: [drawSettings(id), drawReset(id)] }), { name: 'settings' });
}
export { note };
