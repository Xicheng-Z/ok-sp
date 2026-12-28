import { h } from '../core/dom.js';
import { keep, onLeave, request, render, state, toast, today as day } from '../core/store.js';
import { byDay, isPicture, resultOf, runLine, shortName, took } from '../logic/view.js';
import { hourMinute } from '../logic/time.js';
import { openSheet } from '../parts/sheets.js';
import { big, copy, empty, note, pair, plate, row, title, waiting, words } from '../parts/ui.js';
import { openPending } from '../sheets/pending.js';
import { openTask } from './tasks.js';

export const runs = keep(() => ({ cmd: 'getRuns' }));
const pictures = new Map(); // id of a run -> its last picture, or why there is none.
onLeave(() => pictures.clear());

function picture(run) {
  if (!run.picture) return null;
  if (!pictures.has(run.id)) {
    pictures.set(run.id, null);
    void request({ cmd: 'getRunPicture', run: run.id }).then(reply => { pictures.set(run.id, reply.ok && isPicture(reply.image) ? reply.image : false); render(); });
  }
  const found = pictures.get(run.id);
  return h('section', { key: 'picture' }, title('停下时的画面'), h('div', { class: 'picture whole' }, found ? h('img', { src: found, alt: '停下时的游戏画面' }) : h('span', { class: 'wait' }, found === false ? '画面没能取到。' : '正在取画面…')));
}

const TONE = { done: 'good', fail: 'bad' };
export function openRun(id) {
  openSheet(close => {
    const run = runs.value?.runs.find(one => one.id === id);
    if (!run) return null;
    const { tone, word } = resultOf(run), known = state.snapshot?.tasks.some(one => one.id === run.task);
    return {
      title: `${shortName(run.name)}${word === '做完了' || word === '停下了' ? word : ''}`, about: `${hourMinute(run.startedAt)} 开始，用了 ${took(run)}`, tall: true, body: [
        h('div', { class: 'say-lines', key: 'said' }, h('p', { class: 'lead', 'data-tone': tone }, run.text || word), run.advice ? h('p', {}, run.advice) : null),
        run.state === 'unclear' ? big('去看待核验记录', () => { close(); openPending(); }, { kind: 'soft' }) : null,
        run.items.length ? h('section', { key: 'items' }, title('每一项'), plate(run.items.map(one => h('div', { class: 'row', key: one.name }, words(one.name, one.text, TONE[one.state] ?? '')))) ) : null,
        picture(run), run.detail ? h('details', { key: 'detail' }, h('summary', {}, '完整报告'), h('pre', {}, run.detail)) : null],
      foot: pair(known ? big('打开这个任务', () => { close(); openTask(run.task); }, { kind: 'soft' }) : null, big('复制结果', () => void copy(run.detail || [run.name, word, run.text, run.advice].filter(Boolean).join('\n')).then(done => toast(done ? '复制好了。' : '这里不能复制，请长按文字选中。')), { kind: 'soft' }))
    };
  }, { name: 'run' });
}

export const pendingRow = snapshot => snapshot.pending ? h('div', { class: 'warm', key: 'pending' }, h('div', {}, h('b', {}, `${snapshot.pending} 笔要核对`), h('p', {}, '领取以后没看清结果。核对之前，相关的任务不会继续。')), h('button', { class: 'small', type: 'button', onclick: openPending }, '去核对')) : null;

export const runsPage = {
  id: 'runs', name: '记录', icon: 'log', count: snapshot => snapshot.pending,
  draw(snapshot) {
    const found = runs.look(snapshot.runsRev);
    return [pendingRow(snapshot), !found ? waiting(runs) : !found.runs.length ? empty('还没有运行记录。任务跑完一次，就会出现在这里。') : byDay(found.runs, day()).map(({ day: key, name, runs: all }) => h('section', { key }, title(name), plate(all.map(run => {
      const { tone, word } = resultOf(run);
      return row({ key: run.id, name: shortName(run.name), line: `${word}${runLine(run) && runLine(run) !== word ? ` · ${runLine(run)}` : ''}`, tone, end: hourMinute(run.endedAt), act: () => openRun(run.id) });
    })))), note('电脑上最近的运行，开始和停下都在这里留一条。', 'end')];
  }
};
