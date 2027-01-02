// Asks once more before something is done.
import { h, paint } from '../core/dom.js';

const READ_MS = 400; // The second tap of a quick double tap would land on a button here, before anybody has read the question.

export function ask({ title, lines = [], yes, danger = false }, act) {
  const box = document.createElement('dialog'), opened = performance.now();
  const button = (text, kind, then) => h('button', { class: `big ${kind}`, type: 'button', onclick: () => { box.close(); then?.(); } }, text);
  box.setAttribute('aria-label', title);
  paint(box, [h('h2', {}, title), lines.map(line => h('p', {}, line)), button(yes, danger ? 'danger' : '', act), button('取消', 'soft')]);
  box.addEventListener('click', event => { if (performance.now() - opened < READ_MS) event.stopPropagation(); }, true);
  box.addEventListener('close', () => box.remove());
  box.addEventListener('click', event => { if (event.target === box) box.close(); }); // Beside it.
  document.body.append(box);
  box.showModal();
}
