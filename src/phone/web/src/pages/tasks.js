import { h, icon } from '../core/dom.js';
import { busy, render, state, toast } from '../core/store.js';
import { DAILY, TASK_STATE, groupsOf, isTrial, shortName, stopWord } from '../logic/view.js';
import { drawReset, drawSettings, pageOf } from '../parts/settings.js';
import { act, openSheet } from '../parts/sheets.js';
import { big, double, knob, note, pair, plate, round, row, title } from '../parts/ui.js';

const run = id => act({ cmd: 'run', id }, { key: `run ${id}` });
export const stopAll = () => act({ cmd: 'stop' });

/** What can be done with a task right now, as the buttons of its sheet. */
function buttons(task, close) {
  const start = () => void run(task.id).then(reply => { if (reply.ok) { close(); toast(state.snapshot.run || state.snapshot.queue.length > 1 ? `${shortName(task.name)}排上了。` : ''); } });
  if (task.state === 'running') return pair(big(stopWord(state.snapshot), () => void act({ cmd: 'cancel', id: task.id }), { kind: 'danger', glyph: 'stop' }), big('暂停', () => void act({ cmd: 'pause' }), { kind: 'soft', glyph: 'pause' }));
  if (task.state === 'paused') return pair(big('继续', () => void act({ cmd: 'resume' }), { glyph: 'play' }), big(stopWord(state.snapshot), () => void act({ cmd: 'cancel', id: task.id }), { kind: 'soft bad', glyph: 'stop' }));
  if (task.state !== 'idle') return big('不跑了', () => void act({ cmd: 'cancel', id: task.id }), { kind: 'soft' });
  return big(state.snapshot.run || state.snapshot.queue.length ? '排到后面' : '开始', start, { glyph: 'play', disabled: busy(`run ${task.id}`) });
}

const WEEKLY = 'WeeklyReviewTask';
export function openTask(id) {
  pageOf(id).drop();
  openSheet(close => {
    const task = state.snapshot?.tasks.find(one => one.id === id);
    if (!task) return null;
    return {
      title: shortName(task.name), about: [TASK_STATE[task.state], isTrial(task.name) ? '实验功能' : '', task.set].filter(Boolean).join(' · '), tall: true,
      body: [id === WEEKLY ? weeklyExtras() : null, drawSettings(id), drawReset(id)], foot: buttons(task, close)
    };
  }, { name: 'task' });
}
export const weeklyExtras = () => h('div', { key: 'weekly' }, plate(
  row({ name: '看看会怎么打', line: '只算，不会消耗', act: () => void showText('试算', { cmd: 'getTrial', kind: 'weekly', task: WEEKLY }) }),
  row({ name: '本周耗尽记录', line: '哪些副本这周已经打满', act: () => void showText('本周耗尽记录', { cmd: 'getLedger' }, { yes: '清除本周记录', cmd: { cmd: 'clearLedger' } }) })));

/** Words from the PC in a sheet of their own. */
export async function showText(name, cmd, more = null) {
  const reply = await act(cmd);
  if (!reply.ok) return;
  let text = reply.text;
  openSheet(() => ({ title: name, body: h('div', { class: 'say-lines' }, text.split('\n').map(line => h('p', {}, line))),
    foot: more ? big(more.yes, async () => { const now = await act(more.cmd); if (now.ok) { text = now.text; render(); } }, { kind: 'soft' }) : null }), { name: 'words' });
}

export function openAssist(id) {
  pageOf(id).drop();
  openSheet(() => {
    const one = state.snapshot?.assists.find(assist => assist.id === id);
    return one && { title: shortName(one.name), about: [one.on ? '开着' : '关着', isTrial(one.name) ? '实验功能' : '', one.status].filter(Boolean).join(' · '), tall: true,
      body: [drawSettings(id), drawReset(id)], foot: big(one.on ? '关掉' : '打开', () => void act({ cmd: 'setAssist', id, on: !one.on }), { kind: one.on ? 'soft' : '' }) };
  }, { name: 'assist' });
}

const side = task => task.state === 'idle' ? round({ glyph: 'play', kind: 'go', label: `开始${shortName(task.name)}`, disabled: busy(`run ${task.id}`), act: () => void run(task.id) })
  : round({ glyph: 'stop', kind: 'go', label: `停止${shortName(task.name)}`, act: () => void act({ cmd: 'cancel', id: task.id }) });
const taskRow = task => double({ key: task.id, icon: task.icon, on: task.state !== 'idle', name: shortName(task.name), tone: task.state === 'idle' ? '' : 'live',
  line: TASK_STATE[task.state] ?? [isTrial(task.name) ? '实验' : '', task.set].filter(Boolean).join(' · '), act: () => openTask(task.id), side: side(task) });

export const tasks = {
  id: 'tasks', name: '任务', icon: 'grid',
  draw(snapshot) {
    const { assists, paused, game } = snapshot, others = groupsOf(snapshot.tasks.filter(task => task.id !== DAILY)), anyOn = assists.some(one => one.on);
    return [
      // Always one line: without it the page would jump when a run ends, just as somebody taps a button.
      note(snapshot.run || snapshot.queue.length ? '再开始别的任务，会排到后面。' : '跑完以后，游戏会留着。', 'top'),
      h('div', { class: 'cols' },
        h('div', { class: 'col' }, others.map(group => h('section', { key: group.name }, title(group.name), plate(group.items.map(taskRow))))),
        h('div', { class: 'col' }, h('section', {}, title('你在玩的时候帮忙'), plate(assists.map(one => double({ key: one.id, icon: one.icon, on: one.on, name: shortName(one.name), tone: one.on && one.status ? 'live' : '',
          line: one.on && one.status || [isTrial(one.name) ? '实验' : '', one.set].filter(Boolean).join(' · '), act: () => openAssist(one.id),
          side: knob({ on: one.on, label: one.name, act: () => void act({ cmd: 'setAssist', id: one.id, on: !one.on }, { key: `assist ${one.id}` }) }) })))),
        h('section', {}, title('看画面'), plate(double({ icon: paused ? 'pause' : 'play', on: !paused, name: paused ? '助手没在看游戏画面' : '助手正在看游戏画面', tone: paused && anyOn ? 'bad' : '',
          line: paused ? anyOn ? '上面打开的帮忙，要打开这个才有用' : '要用上面的帮忙时打开' : game.state === 'open' ? '上面打开的帮忙正在起作用' : '等游戏打开',
          side: knob({ on: !paused, label: '看游戏画面', act: () => void act({ cmd: 'setWatching', on: paused }) }) }))))
      )];
  }
};
export { icon };
