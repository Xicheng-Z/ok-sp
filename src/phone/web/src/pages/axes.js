import { h, icon } from '../core/dom.js';
import { keep, onLeave, render, request, state, toast } from '../core/store.js';
import { moved, newStep, personOf, stepWords, turns } from '../logic/axis.js';
import { act, askText, choose, openSheet } from '../parts/sheets.js';
import { big, copy, double, empty, note, pair, plate, round, save, segments, title, toggle, waiting } from '../parts/ui.js';
import { openAssist } from './tasks.js';

const axes = keep(() => ({ cmd: 'getAxes' }));
let open = null, part = 'loop'; // open: { name, axis } of the rotation being changed.
let writing = Promise.resolve();
onLeave(() => { open = null; axes.drop(); });
const kinds = () => axes.value.kinds, EMPTY = person => !person || person === '？' || person === '空';

const take = reply => { if (reply.names) axes.take(reply); return reply; };
async function show(name) {
  const reply = await act({ cmd: 'getAxis', name });
  if (reply.ok) { open = { name, axis: reply.axis }; part = 'loop'; render(); scrollTo(0, 0); }
}
export const goBack = () => { if (!open) return false; open = null; render(); return true; };

/** Every change is kept at once, one after the other: each needs the mark that came with the last. */
function change(next) {
  const mine = open;
  mine.axis = { ...mine.axis, ...next };
  render();
  writing = writing.then(async () => {
    const { team, opening, loop, mark } = mine.axis;
    const reply = await request({ cmd: 'saveAxis', name: mine.name, mark, axis: { team, opening, loop } });
    if (reply.ok) mine.axis = { ...mine.axis, mark: reply.axis.mark, problems: reply.axis.problems, tips: reply.axis.tips };
    else { toast(reply.error); const back = await request({ cmd: 'getAxis', name: mine.name }); if (back.ok) mine.axis = back.axis; else if (open === mine) open = null; }
    render();
  });
}
const steps = () => open.axis[part];
const put = list => change({ [part]: list });

function pickPerson(slot) {
  const team = [...open.axis.team]; while (team.length < 4) team.push('');
  choose({ title: `${slot + 1} 号位`, options: [{ key: '', label: '空着' }, ...axes.value.people.map(name => ({ key: name, label: name }))], selected: EMPTY(team[slot]) ? '' : team[slot] }, name => { team[slot] = name; change({ team }); });
}
const slots = () => [1, 2, 3, 4].map(slot => ({ key: slot, label: `${slot} 号位${EMPTY(open.axis.team[slot - 1]) ? '' : ` · ${open.axis.team[slot - 1]}`}` }));

function addStep(at) {
  choose({ title: '加一步', options: kinds().map(kind => ({ key: kind.id, label: kind.name, hint: kind.label && `按 ${kind.label}` })) }, id => {
    const kind = kinds().find(one => one.id === id), add = slot => { const list = [...steps()]; list.splice(at, 0, newStep(kind, slot)); put(list); };
    if (kind.slot) choose({ title: `${kind.name}：谁`, options: slots() }, add); else add();
  });
}

function openStep(at) {
  let i = at;
  const set = more => put(steps().map((one, n) => n === i ? { ...one, ...more } : one));
  const move = by => { const list = moved(steps(), i, by); i = Math.max(0, Math.min(list.length - 1, i + by)); put(list); };
  openSheet(close => {
    const step = open && steps()[i], kind = step && kinds().find(one => one.id === step.kind);
    if (!kind) return null;
    return {
      title: `第 ${i + 1} 步：${stepWords(step, kinds(), open.axis).name}`, body: [
        plate(kind.slot ? h('button', { class: 'row', type: 'button', onclick: () => choose({ title: '谁', options: slots(), selected: step.slot }, slot => set({ slot })) }, h('span', { class: 'words' }, h('b', {}, '谁')), h('em', {}, personOf(open.axis, step.slot)), icon('next')) : null,
          kind.seconds ? h('button', { class: 'row', type: 'button', onclick: () => askText({ title: `${kind.name}多久`, about: `0.1 到 ${kind.longest} 秒。`, value: String(step.seconds), most: 5, keys: 'decimal' }, typed => {
            const seconds = Number(typed.replace('。', '.'));
            if (!(seconds >= .1 && seconds <= kind.longest)) return `请填 0.1 到 ${kind.longest}。`;
            set({ seconds }); return null;
          }) }, h('span', { class: 'words' }, h('b', {}, '多久')), h('em', {}, `${step.seconds} 秒`), icon('next')) : null,
          step.kind === 'attack' ? h('button', { class: 'row', type: 'button', onclick: () => askText({ title: '普攻几下', about: '填数字就按次数连点。留空或填 0 是自动，沿用游戏模式的打法。', value: step.taps ? String(step.taps) : '', placeholder: '自动', most: 4, keys: 'numeric' }, typed => {
            const taps = Number(typed || 0), most = Math.min(9000, Math.floor(step.seconds * 100));
            if (!Number.isInteger(taps) || taps < 0 || taps > most) return `这一步 ${step.seconds} 秒，最多填 ${most} 下。`;
            set({ taps }); return null;
          }) }, h('span', { class: 'words' }, h('b', {}, '几下')), h('em', {}, step.taps ? `${step.taps} 下` : '自动'), icon('next')) : null,
          kind.lit ? toggle({ name: '没亮就跳过', on: step.optional, act: () => set({ optional: !step.optional }) }) : null,
          i ? toggle({ name: '合轴', line: '紧跟上一步按，不等它放完', on: step.joined, act: () => set({ joined: !step.joined }) }) : null,
          h('button', { class: 'row', type: 'button', onclick: () => askText({ title: '备注', value: step.note, most: 40 }, note => { set({ note }); return null; }) }, h('span', { class: 'words' }, h('b', {}, '备注'), step.note ? h('small', {}, step.note) : null), icon('next'))),
        pair(big('往前挪', () => move(-1), { kind: 'soft', disabled: !i }), big('往后挪', () => move(1), { kind: 'soft', disabled: i === steps().length - 1 })),
        pair(big('后面加一步', () => { close(); addStep(i + 1); }, { kind: 'soft' }), big('删掉这一步', () => { close(); put(steps().filter((_, n) => n !== i)); }, { kind: 'soft bad' }))]
    };
  }, { name: 'step' });
}

async function suggest() {
  const reply = await act({ cmd: 'suggestAxis', team: open.axis.team });
  if (!reply.ok) return;
  openSheet(close => ({ title: '参考循环', about: '按这支队伍的打法排的，当作起点。', tall: true, body: drawTurns(reply.axis.loop, reply.axis, null),
    foot: big(open.axis.loop.length ? '换掉现在的循环' : '用它', () => { close(); part = 'loop'; change({ loop: reply.axis.loop }); }) }), { name: 'suggest' });
}

function menu(name) {
  const run = what => ({
    copy: async () => { const reply = await act({ cmd: 'newAxis', from: 'copy', name }); if (reply.ok) { take(reply); void show(reply.name); } },
    rename: () => askText({ title: '改名', value: name, most: 24 }, async typed => { const reply = await act({ cmd: 'renameAxis', name, new: typed }); if (!reply.ok) return reply.error; take(reply); if (open) open.name = reply.name; render(); return null; }),
    text: () => showText(name), file: () => showFile(name),
    delete: async () => { const reply = await act({ cmd: 'deleteAxis', name }); if (reply.ok) { take(reply); open = null; render(); } }
  })[what]();
  choose({ title: name, options: [{ key: 'copy', label: '复制一套' }, { key: 'rename', label: '改名' }, { key: 'text', label: '导出文字', hint: '发给别人，或者存起来' }, { key: 'file', label: '工坊投稿文件', hint: '拿到网页上投稿' }, { key: 'delete', label: '删除' }] }, what => void run(what));
}
const textSheet = (name, about, text, more = null) => openSheet(() => ({ title: name, about, tall: true, body: h('pre', { class: 'plain' }, text),
  foot: [big('复制', () => void copy(text).then(done => toast(done ? '复制好了。' : '这里不能复制，请长按文字选中。'))), more] }), { name: 'words' });
async function showText(name) { const reply = await act({ cmd: 'getAxisText', name }); if (reply.ok) textSheet(name, '这段文字能在另一台电脑的打轴里导入。', reply.text); }
async function showFile(name) {
  const reply = await act({ cmd: 'getAxisFile', name });
  if (reply.ok) textSheet('工坊投稿文件', reply.notice.split('\n\n')[0], reply.text, state.app ? null : big('存成文件', () => save(reply.name, reply.text, 'application/json'), { kind: 'soft' }));
}

const drawTurns = (list, axis, tap) => turns(list, axis).map(turn => h('div', { class: 'turn', key: `${turn.start} ${turn.who}` }, h('b', {}, turn.who || '还没选谁上场'),
  h('div', { class: 'cells' }, turn.steps.map(({ step, i }) => { const said = stepWords(step, axes.value.kinds, axis); return h(tap ? 'button' : 'span', { key: i, class: `cell${step.optional ? ' maybe' : ''}${step.joined ? ' joined' : ''}`, ...(tap && { type: 'button', onclick: () => tap(i), 'aria-label': `第 ${i + 1} 步，${said.name}` }) },
    h('b', {}, said.name), said.time || said.key ? h('small', {}, [said.key, said.time].filter(Boolean).join(' ')) : null, step.note ? h('small', { class: 'mark' }, step.note) : null); }))));

function drawAxis() {
  const { name, axis } = open, using = axes.value.using === name;
  return [
    h('div', { class: 'crumb', key: 'crumb' }, h('button', { class: 'link', type: 'button', onclick: goBack }, '全部的轴'), h('button', { class: 'link', type: 'button', onclick: () => menu(name) }, '更多')),
    h('h1', { key: 'name' }, name), axis.problems.length ? h('div', { class: 'warm', key: 'problems' }, h('div', {}, h('b', {}, '还不能开打'), axis.problems.map(text => h('p', { key: text }, text)))) : null,
    h('div', { class: 'cols', key: 'cols' }, h('div', { class: 'col' }, h('section', {}, title('队伍'), h('div', { class: 'team' }, [0, 1, 2, 3].map(slot => h('button', { key: slot, class: 'mate', type: 'button', onclick: () => pickPerson(slot) }, h('small', {}, `${slot + 1} 号位`), h('b', {}, EMPTY(axis.team[slot]) ? '选角色' : axis.team[slot]))))),
      using ? note('打轴现在用的就是这套。') : big('用这套', async () => { const reply = await act({ cmd: 'useAxis', name }); if (reply.ok) { take(reply); toast(`打轴换成「${name}」了。`); } }, { disabled: axis.problems.length > 0 }),
      big('按队伍排一套参考', () => void suggest(), { kind: 'soft', disabled: axis.team.every(EMPTY) }), axis.tips.length ? h('section', {}, title('可以更好'), h('div', { class: 'plate padded say-lines' }, axis.tips.map(text => h('p', { key: text }, text)))) : null),
    h('div', { class: 'col' }, segments([['opening', `启动，${axis.opening.length} 步`], ['loop', `循环，${axis.loop.length} 步`]], part, key => { part = key; render(); }), note(part === 'opening' ? '只在开头打一遍。' : '打完启动以后，一直重复这一段。'),
      axis[part].length ? h('div', { class: 'plate padded', key: part }, drawTurns(axis[part], axis, openStep)) : empty('还没有步骤。'), big('在最后加一步', () => addStep(axis[part].length), { kind: 'soft', glyph: 'plus' })))
  ];
}

const making = async (cmd, close = null) => { const reply = await act(cmd); if (!reply.ok) return reply.error ?? null; take(reply); close?.(); void show(reply.name); return null; };
export const axesPage = {
  id: 'axes', name: '打轴', icon: 'bars', back: goBack,
  enter() { axes.drop(); },
  draw(snapshot) {
    const found = axes.look(), assist = snapshot.assists.find(one => one.id === 'AxisTask');
    if (!found) return waiting(axes);
    if (open) return drawAxis();
    return [
      note('把一套输出顺序写下来，打的时候在游戏画面上一步步提醒，或者替你按。', 'top'),
      assist ? plate(double({ icon: assist.icon, on: assist.on, name: '打轴', line: assist.on && assist.status || assist.set, tone: assist.on && assist.status ? 'live' : '', act: () => openAssist(assist.id),
        side: h('button', { class: 'switch', type: 'button', role: 'switch', 'aria-checked': String(assist.on), 'aria-label': '打轴', onclick: () => void act({ cmd: 'setAssist', id: assist.id, on: !assist.on }) }, h('i', { class: 'knob' })) })) : null,
      title('我的轴'), found.names.length ? plate(found.names.map(name => double({ key: name, icon: name === found.using ? 'check' : 'bars', on: name === found.using, name, line: name === found.using ? '正在用' : '', act: () => void show(name), side: round({ glyph: 'dots', label: `管理${name}`, act: () => menu(name) }) }))) : empty('还没有轴。先看看示例，或者自己排一套。'),
      big('新建一套', () => void making({ cmd: 'newAxis', from: 'empty' }), { glyph: 'plus' }),
      pair(big('加入示例', () => void making({ cmd: 'newAxis', from: 'sample' }), { kind: 'soft' }), big('从文字导入', () => askText({ title: '从文字导入', about: '把别人发来的轴粘贴到这里。', long: true, most: 8000, yes: '导入' }, async text => text ? making({ cmd: 'importAxis', text }) : '还没有文字。'), { kind: 'soft' }))
    ];
  }
};
