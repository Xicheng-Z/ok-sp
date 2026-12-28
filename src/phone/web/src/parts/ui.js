// The few shapes everything is made of.
import { h, icon } from '../core/dom.js';

export const plate = (...rows) => h('div', { class: 'plate' }, rows);
export const title = (text, more = null, act = null) => h('div', { class: 'title' }, h('h3', {}, text), more ? h('button', { class: 'link', type: 'button', onclick: act }, more) : null);
export const badge = (name, on = false) => h('span', { class: `badge${on ? ' on' : ''}` }, icon(name));
export const words = (name, line, tone = '') => h('span', { class: 'words' }, h('b', {}, name), line ? h('small', { 'data-tone': tone }, line) : null);

/** A row that can be tapped as a whole, with something at its end that is no button of its own. */
export const row = ({ key, icon: symbol, on, name, line, tone, end, act, disabled }) => h(act ? 'button' : 'div', { key, class: 'row', ...(act && { type: 'button', onclick: act, disabled: !!disabled }) },
  symbol ? badge(symbol, on) : null, words(name, line, tone), end !== undefined && end !== null ? h('em', {}, end) : null, act ? icon('next') : null);

/** A row that opens something, and beside it a button that does something else. */
export const double = ({ key, icon: symbol, on, name, line, tone, act, side }) => h('div', { key, class: 'row double' },
  h('button', { class: 'main', type: 'button', onclick: act, disabled: !act }, symbol ? badge(symbol, on) : null, words(name, line, tone)), side);

export const knob = ({ on, act, label, disabled }) => h('button', { class: 'switch', type: 'button', role: 'switch', 'aria-checked': String(!!on), 'aria-label': label, disabled: !!disabled, onclick: act }, h('i', { class: 'knob' }));
export const toggle = ({ key, name, line, on, act, disabled }) => h('button', { key, class: 'row', type: 'button', role: 'switch', 'aria-checked': String(!!on), disabled: !!disabled, onclick: act }, words(name, line), h('i', { class: 'knob' }));
export const round = ({ glyph, act, label, disabled, kind = '' }) => h('button', { class: `round ${kind}`, type: 'button', 'aria-label': label, disabled: !!disabled, onclick: act }, icon(glyph));
export const big = (text, act, { kind = '', glyph = null, disabled = false } = {}) => h('button', { class: `big ${kind}`, type: 'button', onclick: act, disabled }, glyph ? icon(glyph) : null, text);
export const pair = (...buttons) => h('div', { class: 'two' }, buttons);
export const note = (text, tone = '') => text ? h('p', { class: `note ${tone}` }, text) : null;
export const empty = text => h('p', { class: 'nothing' }, text);
export const segments = (options, at, pick) => h('div', { class: 'segments', role: 'tablist' }, options.map(([key, label]) => h('button', { key, type: 'button', role: 'tab', 'aria-selected': String(key === at), onclick: () => pick(key) }, label)));
export const searchBox = (hint, value, act) => h('input', { class: 'type search', key: 'search', type: 'search', placeholder: hint, 'aria-label': hint, autocomplete: 'off', value, oninput: event => act(event.target.value) });
/** What is still being fetched, or why it could not be. */
export const waiting = (kept, again = kept.again) => kept.error ? h('div', { class: 'nothing' }, h('p', {}, kept.error), h('button', { class: 'link', type: 'button', onclick: again }, '再试一次')) : empty('正在读取…');

/** Copies text. Pages that did not come over https have no clipboard, so there the old way is tried, and the text can be marked by hand. */
export async function copy(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* Not here. */ }
  const box = document.createElement('textarea'), home = [...document.querySelectorAll('dialog[open]')].pop() ?? document.body;
  box.value = text;
  box.className = 'offscreen';
  home.append(box);
  box.select();
  const done = document.execCommand('copy');
  box.remove();
  return done;
}

/** Hands a file to the browser. The app has no downloads, it saves on the PC instead. */
export function save(name, content, type) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(content instanceof Blob ? content : new Blob([content], { type }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}
