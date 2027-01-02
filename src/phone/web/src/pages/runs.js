import { h } from '../core/dom.js';
import { onRender, render, state, today as day } from '../core/store.js';
import { dayAndTime, hourMinute } from '../logic/time.js';
import { byDay, isPicture, resultOf, shortName, shortReason, took } from '../logic/view.js';
import { link, note, plate, reason, screen, steps, title } from '../parts/ui.js';
import { picture, runs as askRuns } from '../pc/link.js';

const AGAIN_MS = 4000;
let kept = null, newest = null, asking = false, notBefore = 0, turn = 0; // The list, and which run was the last one when it was asked for.
const pictures = new Map(); // id of a run -> found: where it stopped, or why that is not to be seen. again: when to ask once more.

async function look(last) {
  if (asking || state.status !== 'online' || newest === last || Date.now() < notBefore) return;
  asking = true;
  const mine = turn, reply = await askRuns();
  asking = false;
  if (mine !== turn || !reply) return render(); // Paired again meanwhile.
  if (reply.ok) { kept = reply.runs; newest = last; } else { notBefore = Date.now() + AGAIN_MS; setTimeout(render, AGAIN_MS + 100); }
  render();
}
onRender(({ snapshot }) => { if (!snapshot) { turn++; kept = newest = null; pictures.clear(); } }); // Not paired, or paired again.

function shot(run) {
  if (!run.picture) return null;
  const had = pictures.get(run.id);
  if (!had || state.status === 'online' && had.again <= Date.now()) {
    pictures.set(run.id, { found: had?.found ?? '', again: Infinity });
    const mine = turn;
    void picture(run.id).then(reply => {
      if (mine !== turn || !reply) return;
      pictures.set(run.id, { found: reply.ok ? reply.image : reply.error ?? '画面没能取到。', again: reply.ok ? Infinity : Date.now() + AGAIN_MS });
      if (!reply.ok) setTimeout(render, AGAIN_MS + 100);
      render();
    });
  }
  const { found } = pictures.get(run.id);
  return h('section', { key: 'picture' }, title('停下时的画面'), isPicture(found) ? screen(found) : screen(null, null, found || '正在取画面…'));
}

function one(run) {
  const { word } = resultOf(run);
  return h('div', { class: 'cols' },
    h('div', { class: 'col' }, h('section', { class: 'hero' }, h('h1', {}, `${shortName(run.name)}${word}`), h('p', {}, `${dayAndTime(run.startedAt, day())} 开始，用了 ${took(run)}`)), reason(run.text), shot(run)),
    h('div', { class: 'col' }, steps(run.steps)));
}

export const runs = {
  id: 'runs', name: '记录', icon: 'log',
  draw(snapshot, id) {
    void look(snapshot.last?.id);
    if (!kept) return note('正在读取…');
    if (id) { const run = kept.find(one => one.id === id); return run ? one(run) : note('这条记录已经不在了。'); }
    if (!kept.length) return note('还没有记录。任务跑完一次，就会出现在这里。');
    return [byDay(kept, day()).map(({ name, runs: all }) => h('section', { key: name }, title(name), plate(all.map(run => {
      const { tone, word } = resultOf(run), why = shortReason(run.text);
      return link({ key: run.id, to: `#runs/${run.id}`, name: shortName(run.name), line: why.startsWith(word) ? why : `${word} · ${why}`, tone, end: hourMinute(run.endedAt) });
    })))), note(`电脑上最近的运行，谁启动的都记，最多留 60 次。`)];
  }
};
