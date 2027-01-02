import { h } from '../core/dom.js';
import { act, busy } from '../core/store.js';
import { TASK_STATE, groupsOf, inLine, shortName } from '../logic/view.js';
import { badge, note, plate, round, title, words } from '../parts/ui.js';
import { start } from './today.js';

function row(task, snapshot) {
  const name = shortName(task.name), idle = task.state === 'idle';
  return h('div', { class: 'row', key: task.id }, badge(task.icon, !idle), words(name, TASK_STATE[task.state], 'live'),
    // Each has a key of its own: a tap that begins on one never ends on the other when the state changes under the finger.
    idle ? round({ key: 'start', glyph: 'play', label: `开始${name}`, disabled: busy('run', task.id), act: () => start(task, snapshot) })
      : round({ key: 'stop', glyph: 'stop', label: `停止${name}`, disabled: busy('cancel', task.id), act: () => void act('cancel', task.id) }));
}

export const tasks = {
  id: 'tasks', name: '任务', icon: 'grid',
  // The first line is always there: without it the page would jump when a run ends, just as somebody taps a button.
  draw: snapshot => [note(inLine(snapshot) ? '再开始别的任务，会排到后面。' : '按电脑上现在的设置运行。'),
    h('div', { class: 'groups' }, groupsOf(snapshot.tasks).map(group => h('section', { key: group.name }, title(group.name), plate(group.tasks.map(task => row(task, snapshot))))))]
};
