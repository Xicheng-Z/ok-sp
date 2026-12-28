// Rewards that were claimed without the result being seen. ok-sp leaves them alone until somebody has looked in the game.
import { h } from '../core/dom.js';
import { keep, state, toast } from '../core/store.js';
import { act, openSheet } from '../parts/sheets.js';
import { big, empty, note, waiting } from '../parts/ui.js';

const pending = keep(() => ({ cmd: 'getPending' }));
export function openPending() {
  pending.drop();
  openSheet(() => {
    const found = pending.look(state.snapshot?.pending ?? 0);
    return { title: '待核验记录', about: '点了领取，但没看清结果。先到游戏里看有没有到账，再来归档。', tall: true, body: !found ? waiting(pending) : found.records.length ? found.records.map(one => h('section', { class: 'plate padded', key: one.file },
      h('h3', {}, one.title), h('dl', {}, h('dt', {}, '时间'), h('dd', {}, one.at), h('dt', {}, '状态'), h('dd', {}, one.status), h('dt', {}, '挡住了'), h('dd', {}, one.scope), one.operation ? [h('dt', {}, '做到哪'), h('dd', {}, one.operation)] : null),
      note(one.hint), one.canArchive ? big('我核对过了', async () => { const reply = await act({ cmd: 'archivePending', file: one.file, digest: one.digest }); if (reply.ok) { pending.take(reply); toast(reply.text); } }, { kind: 'soft' }) : note(one.refusal, 'bad')))
      : empty('没有要核对的。') };
  }, { name: 'pending' });
}
