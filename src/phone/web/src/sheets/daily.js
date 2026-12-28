// Everything around the daily that is not needed every day: one part of it, the order, the presets, the list for training.
import { h, icon } from '../core/dom.js';
import { keep, render, state, toast } from '../core/store.js';
import { DAILY, chosen } from '../logic/view.js';
import { dragKeys, dragRow } from '../parts/drag.js';
import { drawReset, drawSettings, forgetPages, pageOf } from '../parts/settings.js';
import { act, askText, choose, openSheet } from '../parts/sheets.js';
import { big, empty, note, pair, plate, row, segments, title, toggle, waiting } from '../parts/ui.js';
import { openTask, showText, weeklyExtras } from '../pages/tasks.js';

const daily = () => state.snapshot?.daily;
export const setItem = (key, on) => act({ cmd: 'setDaily', items: { [key]: on } }, { key: `daily ${key}` });
const TRAINING = '自动历练', REVIEW = '自动重案回顾';

export function openItem(key) {
  const page = daily()?.items.find(item => item.key === key)?.page;
  if (page) pageOf(page).drop();
  openSheet(close => {
    const item = daily()?.items.find(one => one.key === key), now = daily()?.progress[key];
    if (!item) return null;
    const task = item.page && !item.page.includes('/') ? state.snapshot.tasks.find(one => one.id === item.page) : null;
    return {
      title: item.name, about: [now?.text, item.about].filter(Boolean).join(' · '), tall: !!item.page, body: [
        h('div', { key: 'on' }, plate(toggle({ name: '加进一键日常', line: daily().busy ? '日常正在跑，停下来才能改' : item.on ? `第 ${chosen(daily()).indexOf(item) + 1} 个做` : '现在不做', on: item.on, disabled: daily().busy, act: () => void setItem(key, !item.on) }))),
        key === TRAINING ? h('div', { key: 'training' }, plate(row({ name: '历练清单', line: '每天打哪些副本、各用多少精力', act: openTraining }))) : null,
        key === REVIEW ? weeklyExtras() : null,
        item.page ? h('div', { key: 'page' }, title('设置'), drawSettings(item.page, { skip: [key] })) : null],
      foot: task ? big(`单独跑${item.name}`, () => { close(); openTask(task.id); }, { kind: 'soft' }) : null
    };
  }, { name: 'item' });
}

export function openRunSettings() {
  for (const id of [DAILY, `${DAILY}/运行`]) pageOf(id).drop();
  openSheet(() => { pageOf(DAILY).look(); return { title: '日常怎么跑', about: '不属于哪一项的设置', body: [drawSettings(`${DAILY}/运行`), drawReset(DAILY, '整个一键日常恢复默认')] }; }, { name: 'run-settings' });
}

// ---- The order ----

export function openOrder() {
  let list = [...daily().items].sort((a, b) => a.place - b.place).map(item => item.key), all = false;
  const save = () => act({ cmd: 'setOrder', order: list });
  const shown = () => list.filter(key => all || daily().items.find(item => item.key === key)?.on);
  const move = (key, to) => {
    const seen = shown(), target = seen[Math.max(0, Math.min(seen.length - 1, to))];
    if (target === key) return;
    const later = seen.indexOf(target) > seen.indexOf(key);
    list = list.filter(one => one !== key);
    list.splice(list.indexOf(target) + (later ? 1 : 0), 0, key);
    render();
    void save();
  };
  openSheet(() => daily() && {
    title: '先做哪个', about: '按住右边的横线拖动。改完马上生效。', tall: true, body: [
      note(daily().busy ? '日常正在跑，停下来才能改。' : null, 'bad'),
      h('div', { class: 'plate sortable' }, shown().map((key, i) => {
        const item = daily().items.find(one => one.key === key);
        return h('div', { class: `row${item.on ? '' : ' faint'}`, key }, h('span', { class: 'badge' }, icon(item.icon)), h('span', { class: 'words' }, h('b', {}, item.name), item.on ? null : h('small', {}, '现在不做')),
          h('button', { class: 'round grip', type: 'button', disabled: daily().busy, 'aria-label': `移动${item.name}，现在第 ${i + 1} 个`,
            onpointerdown: event => dragRow(event, event.currentTarget.closest('.row'), { scroller: event.currentTarget.closest('.body'), drop: to => move(key, to) }),
            onkeydown: dragKeys(step => move(key, i + step)) }, icon('grip')));
      })),
      h('div', { class: 'after' }, h('button', { class: 'link', type: 'button', onclick: () => { all = !all; render(); } }, all ? '只看要做的' : '没选的也显示'))]
  }, { name: 'sort' });
}

// ---- Presets ----

const presets = keep(() => ({ cmd: 'getPresets' }));
export function openPresets() {
  presets.drop();
  const edit = async cmd => { const reply = await act({ cmd: 'editPreset', ...cmd }); if (reply.ok) presets.take(reply); return reply; };
  const save = () => askText({ title: '把现在的设置存成方案', about: '存下选了哪些、先后和消耗。', placeholder: '比如 工作日', most: 20 }, async name => (await edit({ do: 'save', name })).error);
  const manage = one => choose({ title: one.name, options: [{ key: 'rename', label: '改名' }, { key: 'overwrite', label: '用现在的设置覆盖' }, { key: 'delete', label: '删除' }] }, what => what === 'rename'
    ? askText({ title: '改名', value: one.name, most: 20 }, async name => (await edit({ do: 'rename', name: one.name, new: name })).error) : void edit({ do: what, name: one.name }));
  openSheet(close => {
    const found = presets.look();
    return {
      title: '日常方案', about: '把几套日常存下来，点一下就换。', tall: true, body: !found ? waiting(presets) : found.presets.length ? found.presets.map(one => h('section', { class: 'plate', key: one.name },
        h('div', { class: 'row double' }, h('button', { class: 'main', type: 'button', disabled: one.current, onclick: async () => { if ((await act({ cmd: 'applyPreset', name: one.name })).ok) { forgetPages(); close(); toast(`换成「${one.name}」了。`); } } },
          h('span', { class: 'words' }, h('b', {}, one.name), h('small', { 'data-tone': one.current ? 'good' : '' }, one.current ? '现在用的就是它' : '点一下换成这套'))),
          h('button', { class: 'round', type: 'button', 'aria-label': `管理${one.name}`, onclick: () => manage(one) }, icon('dots'))),
        h('details', {}, h('summary', {}, '看内容'), h('div', { class: 'say-lines' }, one.text.map(line => h('p', {}, line)))))) : empty('还没有方案。先把日常设成想要的样子，再存一套。'),
      foot: big('把现在的设置存成方案', save, { kind: found?.presets.length ? 'soft' : '', glyph: 'plus' })
    };
  }, { name: 'presets' });
}

// ---- What to train, and with how much ----

const training = keep(() => ({ cmd: 'getTraining' }));
const COUNT = '次数消耗', ALL = '全部消耗';
export function openTraining() {
  training.drop();
  let mode = null, rows = {}, trial = null;
  const take = reply => { training.take(reply); mode = null; trial = null; render(); };
  const write = async () => { const reply = await act({ cmd: 'setTraining', mode, rows: rows[mode] }); if (reply.ok) { pageOf(`${DAILY}/${TRAINING}`).drop(); take(reply); toast('清单存好了。'); } };
  const add = found => choose({ title: '打哪个', options: found.groups.flatMap(group => group.targets.filter(target => !rows[mode].some(one => one.target === target)).map(target => ({ key: target, label: target, group: group.name }))) },
    target => { rows[mode].push(mode === COUNT ? { target, energy: found.unit } : { target }); render(); });
  const move = (i, by) => { const list = rows[mode]; [list[i], list[i + by]] = [list[i + by], list[i]]; render(); };
  openSheet(() => {
    const found = training.look()?.training;
    if (!found) return { title: '历练清单', body: waiting(training) };
    if (!mode) { mode = found.mode === ALL ? ALL : COUNT; rows = { [COUNT]: found.counted.map(one => ({ ...one })), [ALL]: found.all.map(one => ({ ...one })) }; }
    const list = rows[mode], sum = list.reduce((all, one) => all + (one.energy ?? 0), 0), saved = mode === COUNT ? found.counted : found.all, changed = JSON.stringify(list) !== JSON.stringify(saved);
    const used = !found.goal && found.mode === mode;
    return {
      title: '历练清单', tall: true, body: [
        note(found.goal ? '现在是「按培养目标选副本」，这份清单先不用。要用它，到自动历练的设置里关掉那一项。' : used ? '自动历练正在按这份清单打。' : `现在的消耗方式是「${found.mode}」，到自动历练的设置里选「${mode}」才会用这份清单。`, found.goal || !used ? 'warm' : ''),
        found.broken ? note('原来存的清单读不出来，保存后会换成下面这份。', 'bad') : null,
        segments([[COUNT, '每个定好精力'], [ALL, '把精力用完']], mode, key => { mode = key; render(); }),
        list.length ? plate(list.map((one, i) => h('div', { class: 'row', key: one.target }, h('span', { class: 'words' }, h('b', {}, `${i + 1}. ${one.target}`), mode === COUNT ? h('small', {}, `${one.energy} 精力`) : null),
          mode === COUNT ? [h('button', { class: 'round', type: 'button', 'aria-label': `${one.target}少用一点`, disabled: one.energy <= found.unit, onclick: () => { one.energy -= found.unit; render(); } }, icon('minus')),
            h('button', { class: 'round', type: 'button', 'aria-label': `${one.target}多用一点`, disabled: one.energy + found.unit > found.most, onclick: () => { one.energy += found.unit; render(); } }, icon('plus'))]
            : h('button', { class: 'round', type: 'button', 'aria-label': `${one.target}往前`, disabled: !i, onclick: () => move(i, -1) }, h('span', { class: 'up' }, icon('down'))),
          h('button', { class: 'round', type: 'button', 'aria-label': `去掉${one.target}`, onclick: () => { list.splice(i, 1); render(); } }, h('span', { class: 'cross' }, icon('plus')))))) : empty('清单是空的。'),
        big('加一个副本', () => add(found), { kind: 'soft', glyph: 'plus' }),
        mode === COUNT && list.length ? note(`一共 ${sum} 精力。`) : null,
        title('试算'), plate(row({ name: '按现在存的设置，会怎么打', line: trial ?? '填现在的精力，只算，不会消耗', act: () => askText({ title: '现在有多少精力', about: '0 到 480。', value: '180', most: 3, keys: 'numeric' }, async typed => {
          const energy = Number(typed), reply = await act({ cmd: 'getTrial', kind: 'training', energy });
          if (!reply.ok) return reply.error;
          trial = reply.text; render();
          return null;
        }) }))],
      foot: changed ? pair(big('保存', () => void write()), big('不改了', () => { mode = null; render(); }, { kind: 'soft' })) : null
    };
  }, { stays: true, name: 'training' });
}

// ---- Where the last round stopped ----

const resume = keep(() => ({ cmd: 'getResume' }));
export function openResume() {
  resume.drop();
  openSheet(() => {
    const found = resume.look()?.resume;
    return { title: '上轮进度', about: found?.headline, body: !found ? waiting(resume) : [
      found.savedAt ? note(`保存在 ${found.savedAt}${found.stopped ? `，停下的原因：${found.stopped}` : ''}`) : null,
      found.rows.map(part => h('section', { key: part.name }, title(part.name), h('div', { class: 'chips' }, part.items.map(item => h('span', { class: 'chip', key: item }, item)))))],
    foot: found?.has ? [big('看一眼游戏，核对账号', async () => { const reply = await act({ cmd: 'getIdentity' }, { patience: 40000 }); if (reply.ok) { resume.take(reply); toast(reply.resume.checked ? '核对过了。' : '没能看清，进度先不动。'); } }, { kind: 'soft' }),
      big('清除上轮进度', async () => { const reply = await act({ cmd: 'clearResume' }); if (reply.ok) resume.take(reply); }, { kind: 'soft bad' })] : null };
  }, { name: 'resume' });
}
