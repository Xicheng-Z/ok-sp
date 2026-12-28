import { h } from '../core/dom.js';
import { busy, now, today as day } from '../core/store.js';
import { DAILY, chosen, countdown, groupsOf, progressRows, stopWord, todayView } from '../logic/view.js';
import { drawPicture, openPicture } from '../parts/pictures.js';
import { act } from '../parts/sheets.js';
import { badge, big, double, knob, note, pair, plate, row, title, words } from '../parts/ui.js';
import { openItem, openOrder, openPresets, openResume, openRunSettings, setItem } from '../sheets/daily.js';
import { openRun, pendingRow, runs } from './runs.js';
import { stopAll } from './tasks.js';

const startDaily = () => act({ cmd: 'run', id: DAILY }, { key: `run ${DAILY}` });

function buttons(snapshot, view) {
  const { game, daily } = snapshot, stop = kind => big(stopWord(snapshot), () => void stopAll(), { kind, glyph: 'stop', disabled: busy('stop') });
  if (view.mode === 'paused') return pair(big('继续', () => void act({ cmd: 'resume' }), { glyph: 'play' }), stop('soft bad'));
  if (view.mode === 'live' || view.mode === 'need') return snapshot.run ? pair(stop('danger'), big('暂停', () => void act({ cmd: 'pause' }), { kind: 'soft', glyph: 'pause' })) : stop('danger');
  if (view.mode === 'starting') return stop('soft');
  const none = daily && !chosen(daily).length;
  return [daily ? big(view.last && view.last.state === 'done' ? '再跑一遍日常' : '开始日常', () => void startDaily(), { glyph: 'play', disabled: none || busy(`run ${DAILY}`) }) : null, none ? note('先在下面选要做的。') : null,
    game.state === 'closed' ? big('只打开游戏', () => void act({ cmd: 'openGame' }), { kind: 'soft', disabled: busy('openGame') }) : null];
}

const costs = daily => h('div', { class: 'costs' }, daily.costs.length ? [h('b', {}, '这一轮会消耗'), daily.costs.map(line => h('p', { key: line }, line))] : h('b', {}, '按现在的设置，不会消耗精力和行程'));

function progress(daily) {
  const rows = progressRows(daily);
  return rows.length ? h('section', { key: 'progress' }, title(`${rows.filter(one => one.state === 'done' || one.state === 'skip').length} / ${rows.length} 项`), plate(rows.map(one => h('button', { class: `row ${one.state}`, key: one.key, type: 'button', onclick: () => openItem(one.key) },
    badge(one.icon, one.state === 'now'), words(one.name, one.text, one.tone), one.time ? h('em', {}, one.time) : null)))) : null;
}

function list(daily) {
  const on = chosen(daily).length;
  return h('section', { key: 'list' }, title(`一键日常，选了 ${on} 项`),
    h('div', { class: 'chips' }, daily.canOrder ? h('button', { class: 'chip', type: 'button', onclick: openOrder }, '调先后') : null, h('button', { class: 'chip', type: 'button', onclick: openPresets }, daily.preset ? `方案：${daily.preset}` : '日常方案'),
      h('button', { class: 'chip', type: 'button', onclick: openResume }, '上轮进度'), h('button', { class: 'chip', type: 'button', onclick: openRunSettings }, '怎么跑')),
    groupsOf(daily.items).map(group => h('div', { key: group.name }, title(group.name), plate(group.items.map(item => double({ key: item.key, icon: item.icon, on: item.on, name: item.name, line: item.about, act: () => openItem(item.key),
      side: knob({ on: item.on, label: `做${item.name}`, disabled: daily.busy, act: () => void setItem(item.key, !item.on) }) }))))), daily.canOrder ? null : note('电脑用的是原版界面，先后固定，不能调整。'));
}

const said = run => h('section', { key: 'said' }, title('刚才在做'), plate(h('div', { class: 'log' }, run.lines.map(line => h('p', { key: `${line.at} ${line.text}` }, h('time', {}, line.at), h('span', { 'data-tone': line.tone }, line.text))))));

export const today = {
  id: 'today', name: '今日', icon: 'home', count: snapshot => snapshot.needs ? 1 : 0,
  draw(snapshot) {
    const view = todayView(snapshot, runs.look(snapshot.runsRev)?.runs, now(), day()), { run, daily, game, notice, blocked, pc } = snapshot, idle = view.mode === 'idle';
    return [
      h('div', { class: 'cols' },
        h('div', { class: 'col lead-col' },
          h('section', { class: `hero ${view.mode}`, key: 'hero' }, h('h1', {}, view.title), view.text ? h('p', {}, view.text) : null, view.left !== null && view.left !== undefined ? h('div', { class: 'count', role: 'timer' }, countdown(view.left)) : null,
            h('div', { class: 'go' }, buttons(snapshot, view))),
          pc.locked && idle ? h('div', { class: 'warm', key: 'locked' }, h('div', {}, h('b', {}, '电脑锁屏或者断开了远程桌面'), h('p', {}, '这时候点不了游戏。解锁或者重新连上，再开始任务。'))) : null,
          notice && idle ? h('div', { class: 'warm', key: 'notice' }, h('div', {}, h('b', {}, '没能开始'), h('p', {}, notice.text))) : null,
          blocked ? h('div', { class: 'warm', key: 'blocked' }, h('div', {}, h('b', {}, '有任务停在待核验记录'), h('p', {}, blocked.text))) : null,
          pendingRow(snapshot),
          view.last && idle && view.last.state !== 'done' ? h('div', { key: 'last' }, plate(row({ name: '看看停在哪', line: view.last.text, act: () => openRun(view.last.id) }))) : null,
          !idle && game.state === 'open' ? drawPicture() : null,
          idle && daily ? costs(daily) : null,
          game.state === 'open' ? h('div', { key: 'game' }, pair(idle ? big('看画面', openPicture, { kind: 'soft' }) : null, big('关闭游戏', () => void act({ cmd: 'closeGame' }), { kind: 'soft' }))) : null),
        h('div', { class: 'col' }, !idle && run ? [daily && run.id === DAILY ? progress(daily) : null, run.info.length ? h('section', { key: 'info' }, title('进度'), h('div', { class: 'plate padded' }, h('dl', {}, run.info.map(([name, value]) => [h('dt', { key: name }, name), h('dd', { key: `${name} value` }, value)])))) : null, said(run)] : null,
          daily && (idle || run?.id !== DAILY) ? list(daily) : null))
    ];
  }
};
