import { h, icon } from '../core/dom.js';
import { busy, keep, onLeave, render, state, toast } from '../core/store.js';
import { act, choose } from '../parts/sheets.js';
import { big, empty, note, plate, segments, title, waiting } from '../parts/ui.js';
import { saveCard } from '../parts/card.js';

let uid = null, pool = 'all', more = false;
const gacha = keep(() => ({ cmd: 'getGacha', uid }));
onLeave(() => { uid = null; pool = 'all'; });

const HIDDEN = id => id.length > 5 ? `${id.slice(0, 3)}…${id.slice(-3)}` : id;
/** How far a pool is on the way to its next sure five-star. Colour never stands alone: the number is beside it. */
const pityRow = one => h('div', { class: 'pity', key: one.id }, h('p', {}, h('span', {}, h('b', {}, one.name), h('small', {}, one.ended ? '已经结束' : one.status)), h('strong', {}, String(one.pity), h('small', {}, ` / ${one.hard}`))),
  h('div', { class: 'meter' }, h('i', { style: { width: `${Math.min(100, one.pity / one.hard * 100)}%` } })),
  h('small', {}, [`共 ${one.total} 抽`, `${one.golds} 个五星`, one.average && `平均 ${one.average} 抽`, one.limited && one.perUp && one.perUp !== '—' && `每个 UP ${one.perUp} 抽`].filter(Boolean).join(' · ')));
const goldRow = (one, i) => h('div', { class: 'gold', key: `${one.time} ${one.name} ${i}` }, h('p', {}, h('b', {}, one.name), one.up ? h('span', { class: 'tag' }, 'UP') : null, one.off ? h('span', { class: 'tag off' }, '歪了') : null, one.full ? h('span', { class: 'tag off' }, '抽满') : null, h('strong', {}, `${one.count} 抽`)),
  h('div', { class: 'meter' }, h('i', { class: one.tone, style: { width: `${Math.max(3, one.share * 100)}%` } })), h('small', {}, `${one.poolName} · ${one.time}`), one.cycle.length ? h('small', {}, one.cycle.join('，')) : null);

export const gachaPage = {
  id: 'gacha', name: '抽卡', icon: 'star',
  draw(snapshot) {
    const found = gacha.look(`${snapshot.gachaRev} ${uid ?? ''}`), { running, text } = snapshot.gacha, sum = found?.summary;
    const start = () => void act({ cmd: 'importGacha' });
    const importing = h('section', { key: 'import' }, running ? h('div', { class: 'warm' }, h('div', {}, h('b', {}, '正在导入'), h('p', {}, text)), h('button', { class: 'small', type: 'button', onclick: () => void act({ cmd: 'cancelImport' }) }, '停下'))
      : [text ? note(text) : null, big(sum ? '导入新的记录' : '导入抽卡记录', start, { kind: sum ? 'soft' : '', disabled: busy('importGacha') }), note('会在游戏里打开破幕记录，一页一页读。先把游戏打开，停在主界面。')]);
    if (!found) return [waiting(gacha), importing];
    if (!sum) return [h('section', { class: 'hero' }, h('h1', {}, '还没有抽卡记录'), h('p', {}, '导入一次以后，记录存在电脑上，这里随时能看。')), importing];
    const golds = sum.golds.filter(one => pool === 'all' || one.pool === pool), shown = more ? golds : golds.slice(0, 30);
    return [
      h('section', { class: 'hero', key: 'hero' }, h('h1', {}, sum.title), sum.note ? h('p', {}, sum.note) : null,
        h('div', { class: 'scores' }, sum.scores.map(one => h('div', { key: one.name }, h('strong', {}, one.value, one.unit ? h('small', {}, one.unit) : null), h('span', {}, one.name)))),
        h('details', {}, h('summary', {}, '这些数怎么算的'), h('div', { class: 'say-lines' }, h('p', {}, '限定池 UP 占比包含保底。平均每个 UP 的抽数计入歪掉的抽数，不含当前未完成的保底。'), h('p', {}, `按每抽 ${sum.total ? sum.crystals / sum.total : 160} 算，一共 ${sum.crystals.toLocaleString('zh-CN')} 水晶。`)))),
      h('div', { class: 'cols' },
        h('div', { class: 'col' }, h('section', {}, title('离保底还有多远'), h('div', { class: 'plate padded' }, sum.pools.map(pityRow))), importing,
          h('div', { class: 'after' }, found.accounts.length > 1 ? h('button', { class: 'link', type: 'button', onclick: () => choose({ title: '看哪个账号', options: found.accounts.map(one => ({ key: one, label: HIDDEN(one) })), selected: found.uid }, key => { uid = key; render(); }) }, `账号 ${HIDDEN(found.uid)}，换一个`) : null,
            h('button', { class: 'link', type: 'button', onclick: () => void saveCard(sum).then(toast) }, '存成图片'),
            h('button', { class: 'link bad', type: 'button', onclick: async () => { if ((await act({ cmd: 'deleteGacha', uid: found.uid })).ok) { uid = null; render(); } } }, '删除这个账号的记录'))),
        h('div', { class: 'col' }, h('section', {}, title(`五星，${sum.golds.length} 个`), segments([['all', '全部'], ...sum.pools.filter(one => one.golds).map(one => [one.id, one.name])], pool, key => { pool = key; more = false; render(); }),
          shown.length ? h('div', { class: 'plate padded' }, shown.map(goldRow)) : empty('这个池子里还没有五星。'), golds.length > shown.length ? big(`还有 ${golds.length - shown.length} 个`, () => { more = true; render(); }, { kind: 'soft' }) : null)))
    ];
  }
};
export { icon, state };
