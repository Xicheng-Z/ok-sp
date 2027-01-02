// The few shapes everything is made of.
import { h, icon } from '../core/dom.js';
import { reasonLines, stepRows } from '../logic/view.js';

export const plate = (...rows) => h('div', { class: 'plate' }, rows);
export const title = (text, end = null) => h('div', { class: 'title' }, h('h3', {}, text), end ? h('small', {}, end) : null);
export const badge = (name, on = false) => h('span', { class: `badge${on ? ' on' : ''}` }, icon(name));
export const words = (name, line, tone = '') => h('span', { class: 'words' }, h('b', {}, name), line ? h('small', { 'data-tone': tone }, line) : null);
export const row = ({ key, icon: symbol, on, name, line, tone, end }) => h('div', { key, class: 'row' }, symbol ? badge(symbol, on) : null, words(name, line, tone), end ? h('em', {}, end) : null);
/** A row that opens something. */
export const link = ({ key, to, name, line, tone, end }) => h('a', { key, class: 'row', href: to }, words(name, line, tone), end ? h('em', {}, end) : null, icon('next'));
export const big = (text, act, { key, kind = '', glyph = null, disabled = false } = {}) => h('button', { key, class: `big ${kind}`, type: 'button', onclick: act, disabled }, glyph ? icon(glyph) : null, text);
export const round = ({ key, glyph, act, label, disabled }) => h('button', { key, class: 'round', type: 'button', 'aria-label': label, disabled: !!disabled, onclick: act }, icon(glyph));
export const pair = (...buttons) => h('div', { class: 'two' }, buttons);
export const screen = (src, when, why) => h('div', { class: 'picture' }, src ? h('img', { src, alt: '游戏画面' }) : h('span', { class: 'wait' }, why), when ? h('time', {}, when) : null);
export const reason = text => h('div', { class: 'plate padded say-lines' }, reasonLines(text).map((line, i) => h('p', { key: String(i) }, line)));
export function steps(list) {
  const rows = stepRows(list), over = rows.filter(one => one.state === 'done' || one.state === 'skip').length;
  return rows.length ? h('section', { key: 'steps' }, title(`${over} / ${rows.length} 项`), plate(rows.map(one => row({ key: one.key, icon: one.icon, on: one.state === 'now', name: one.name, line: one.text, tone: one.tone, end: one.time })))) : null;
}
export const note = (text, tone = '') => text ? h('p', { class: `note ${tone}` }, text) : null;
