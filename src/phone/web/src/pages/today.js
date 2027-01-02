import { h } from '../core/dom.js';
import { act, busy, forget, now, today as day } from '../core/store.js';
import { dayAndTime } from '../logic/time.js';
import { DAILY, inLine, shortName, topView } from '../logic/view.js';
import { ask } from '../parts/ask.js';
import { drawPicture } from '../parts/pictures.js';
import { big, note, pair, plate, reason, steps, title } from '../parts/ui.js';

/** Starts a task the way it is set on the PC. Said before it runs, because a finger slips easily on a phone. */
export function start(task, snapshot) {
  const later = inLine(snapshot);
  ask({ title: `${later ? '排上' : '开始'}${shortName(task.name)}？`, yes: later ? '排到后面' : '开始',
    lines: ['按电脑上现在的设置运行。设置里允许消耗的，也会照常消耗。', later ? '前面的做完以后，接着跑它。' : snapshot.launching ? '游戏正在打开，打开以后就跑。' : snapshot.game === 'open' ? '' : '会先打开游戏。'].filter(Boolean) }, () => void act('run', task.id));
}

function buttons(snapshot) {
  const { run, queue, launching, tasks } = snapshot, daily = tasks.find(one => one.id === DAILY);
  const stop = kind => big(queue.length && run ? '全部停止' : '停止任务', () => void act('stop'), { key: 'stop', kind, glyph: 'stop', disabled: busy('stop') });
  // Stop keeps its place, and each button has a key of its own: a tap that begins on one never ends on another.
  if (run?.paused) return pair(stop('soft bad'), big('继续', () => void act('resume'), { key: 'resume', glyph: 'play', disabled: busy('resume') }));
  if (run) return pair(stop('danger'), big('暂停', () => void act('pause'), { key: 'pause', kind: 'soft', glyph: 'pause', disabled: busy('pause') }));
  if (launching || queue.length) return stop('danger');
  return daily ? big(`开始${shortName(daily.name)}`, () => start(daily, snapshot), { key: 'start', glyph: 'play', disabled: busy('run', DAILY) }) : null;
}

const info = run => run.info.length ? h('section', { key: 'info' }, title('进度'), h('div', { class: 'plate padded' }, h('dl', {}, run.info.map(([name, value]) => [h('dt', { key: name }, name), h('dd', { key: `${name} value` }, value)])))) : null;
const said = run => run.lines.length ? h('section', { key: 'said' }, title('刚才在做'), plate(h('div', { class: 'log' }, run.lines.map(line => h('p', { key: `${line.at} ${line.text}` }, h('time', {}, line.at), h('span', { 'data-tone': line.tone }, line.text)))))) : null;
const last = one => h('section', { key: 'last' }, title(`上一次：${shortName(one.name)}`, dayAndTime(one.endedAt, day())), reason(one.text));
const leave = () => ask({ title: '取消配对？', lines: ['这个浏览器以后要再用，需要重新填配对码。'], yes: '取消配对', danger: true }, () => void forget());

export const today = {
  id: 'today', name: '进度', icon: 'home',
  draw(snapshot) {
    const view = topView(snapshot, now()), { run, queue, pc } = snapshot, before = view.mode === 'idle' && snapshot.last;
    return h('div', { class: 'cols' },
      h('div', { class: 'col' },
        h('section', { class: 'hero', key: 'hero' }, h('h1', {}, view.title), view.text ? h('p', {}, view.text) : null, buttons(snapshot)),
        pc.locked && view.mode === 'idle' ? note('电脑锁屏或者断开了远程桌面，现在不能开始任务。', 'warm') : null,
        before ? last(before) : null,
        drawPicture(snapshot),
        (run || snapshot.launching) && queue.length ? note(`后面还有：${queue.map(shortName).join('、')}`) : null),
      h('div', { class: 'col' },
        run ? [steps(run.steps), info(run), said(run)] : before ? steps(before.steps) : null,
        h('section', { class: 'end', key: 'end' }, note('改设置请在电脑上做。'), big('取消配对', leave, { kind: 'plain' }))));
  }
};
