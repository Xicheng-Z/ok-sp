// Turns what the PC says into the words on the screen. Nothing here touches the page, so all of it can be tested alone.
import { dayName, dayOf, duration, elapsed, hourMinute, lasting } from './time.js';

const TRIAL = '（实验）';
/** ok-sp puts notes in brackets behind some names. */
export const shortName = name => name.split('（')[0].trim();
export const isTrial = name => name.endsWith(TRIAL);
export const isPicture = text => typeof text === 'string' && /^data:image\/(jpeg|webp|png|svg\+xml)[;,]/.test(text);
export const isRunning = snapshot => !!snapshot && (!!snapshot.run || snapshot.queue.length > 0);
export const DAILY = 'DailyUnifiedTask';

const RESULT = {
  done: ['good', '全部做完'], partial: ['warn', '没有全部做完'], unclear: ['bad', '结果要核对'], failed: ['bad', '没有做成'], stopped: ['', '停下了']
};
export const resultOf = run => { const [tone, word] = RESULT[run.state] ?? ['', run.state]; return { tone, word: run.state === 'done' && run.task !== DAILY ? '做完了' : word }; };
/** What is said the moment a run ends. */
export const endedLine = run => `${shortName(run.name)}${{ done: '做完了', partial: '没有全部做完', unclear: '有结果要核对', failed: '没有做成', stopped: '停下了' }[run.state] ?? '结束了'}`;
/** The line below a run in the list. */
export const runLine = run => run.state === 'done' ? run.items.length ? `${run.items.filter(one => one.state === 'done').length} 项做完${run.items.some(one => one.state === 'skip') ? `，${run.items.filter(one => one.state === 'skip').length} 项跳过` : ''}` : run.text || '做完了' : run.text || resultOf(run).word;
export const took = run => duration(run.startedAt, run.endedAt);

export function byDay(runs, today) {
  const days = [];
  for (const run of runs) {
    const day = dayOf(run.endedAt);
    if (days.at(-1)?.day !== day) days.push({ day, name: dayName(day, today), runs: [] });
    days.at(-1).runs.push(run);
  }
  return days;
}

/** The parts of the daily that count: what is on, in the order it is done. */
export const chosen = daily => daily.items.filter(item => item.on).sort((a, b) => a.place - b.place);
export const groupsOf = items => [...new Set(items.map(item => item.group))].map(name => ({ name, items: items.filter(item => item.group === name) }));

const DOT = { now: 'live', done: 'good', fail: 'bad', skip: '', wait: '' };
export function progressRows(daily) {
  const names = new Map(daily.items.map(item => [item.key, item]));
  return Object.entries(daily.progress).map(([key, one]) => ({
    key, name: names.get(key)?.name ?? key, icon: names.get(key)?.icon ?? 'dots', state: one.state, tone: DOT[one.state] ?? '',
    text: one.text || { wait: '等待', now: '正在进行' }[one.state] || '', time: one.seconds > 0 ? lasting(one.seconds * 1000) : ''
  }));
}

/** The top of the 今日 page. mode: need, live, paused, starting, idle. */
export function todayView(snapshot, runs, now, today) {
  const { run, queue, game, tasks, daily, needs } = snapshot, named = id => shortName(tasks.find(one => one.id === id)?.name ?? id);
  if (needs && (run || queue.length)) return { mode: 'need', title: needs.title, text: needs.text, left: needs.until ? Math.max(0, Math.ceil((Date.parse(needs.until) - now) / 1000)) : null };
  if (run) {
    const time = run.startedAt ? elapsed(run.startedAt, now) : '', rows = daily && run.id === DAILY ? progressRows(daily) : [], at = rows.findIndex(one => one.state === 'now');
    const said = run.lines.at(-1)?.text ?? '';
    if (run.paused) return { mode: 'paused', title: `${shortName(run.name)}暂停了`, text: time };
    if (at >= 0) return { mode: 'live', title: rows[at].text, text: `第 ${at + 1} 项，共 ${rows.length} 项 · ${time}` };
    return { mode: 'live', title: `正在运行${shortName(run.name)}`, text: [time, said].filter(Boolean).join(' · ') };
  }
  if (queue.length) return { mode: 'starting', title: game.state === 'open' ? `马上开始${named(queue[0])}` : '正在打开白银之城', text: game.state === 'open' ? '' : snapshot.launch ?? '第一次打开可能要一两分钟。' };
  const last = (runs ?? []).find(one => one.task === DAILY && dayOf(one.endedAt) === today);
  const title = !last ? '今天还没跑日常' : { done: `今天 ${hourMinute(last.endedAt)} 跑完了日常`, partial: '今天的日常没有全部做完', unclear: '今天的日常有结果要核对', failed: '今天的日常没有做成', stopped: '今天的日常停在半路' }[last.state];
  return { mode: 'idle', title, last, text: { open: '游戏开着。', opening: '正在打开白银之城…', closed: '游戏没有打开，点开始会自动打开。' }[game.state] };
}

/** Stopping a walk that is being recorded is also what keeps it. */
export const stopWord = snapshot => snapshot.run?.id === 'GatherTask' && snapshot.tasks.find(one => one.id === 'GatherTask')?.set.includes('录一条新路线') ? '走完了，保存路线' : '停止任务';

export const TASK_STATE = { starting: '等游戏打开', queued: '排队中', running: '正在运行', paused: '暂停了' };
export const countdown = seconds => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;

// ---- Settings ----
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/** Those that matter with the current values of the others. */
export function shownSettings(settings) {
  const values = new Map(), shown = [];
  for (const one of settings) {
    if (one.when.some(rule => !rule.any.some(value => same(value, values.get(rule.key))))) continue;
    values.set(one.key, one.value);
    shown.push(one);
  }
  return shown;
}
export const settingGroups = settings => ['', '战斗', '更多'].map(name => ({ name, rows: settings.filter(one => one.group === name) })).filter(group => group.rows.length);

export function valueText(one) {
  const nameOf = key => one.options?.find(option => option.key === key)?.label ?? String(key);
  switch (one.kind) {
    case 'choice': return nameOf(one.value);
    case 'choices': case 'order': return !one.value.length ? '没有选' : one.value.length > 2 ? `${one.value.length} 个` : one.value.map(nameOf).join('、');
    case 'secret': return one.value ? '已经填了' : '没有填';
    default: return String(one.value ?? '');
  }
}
export const LIMITLESS = 99999999;
export const limits = ({ kind, min, max }) => kind !== 'whole' && kind !== 'number' ? '' : max >= LIMITLESS ? '' : `${min} 到 ${max}`;

/** What was typed, as the PC wants it; undefined when it does not fit. */
export function readTyped(one, typed) {
  if (one.kind !== 'whole' && one.kind !== 'number') return typed;
  const text = typed.trim().normalize('NFKC').replace('。', '.');
  if (!/^-?\d+(\.\d+)?$/.test(text)) return undefined;
  const value = Number(text);
  return one.kind === 'whole' && !Number.isInteger(value) || value < one.min || value > one.max ? undefined : value;
}
