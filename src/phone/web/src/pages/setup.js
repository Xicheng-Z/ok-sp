import { h } from '../core/dom.js';
import { prefs, setPref } from '../core/prefs.js';
import { link, render, state, toast, useDemo } from '../core/store.js';
import { ask, choose } from '../parts/sheets.js';
import { big, note, plate, row, title, toggle } from '../parts/ui.js';
import { openNotices } from '../sheets/notices.js';
import { drawPcs, lookAround, pair } from '../sheets/pcs.js';

const THEMES = { system: '跟随系统', light: '浅色', dark: '深色' };
async function change(key, value) {
  const why = await setPref(key, value);
  if (why) toast(why);
  render();
}
/** After the first start from the phone: whether it should tell how it ended. Asked once. */
export function offerToTell() {
  if (prefs.asked || prefs.notify || !state.app) return;
  void setPref('asked', true);
  ask({ title: '跑完告诉你？', lines: ['离开 App 以后，任务一跑完，或者要你帮忙时，就通知你。不经过任何推送服务。'], yes: '好，通知我', no: '不用' }, () => void change('notify', true));
}

/** The phone had stopped the app during a run, so something was told late. */
export const cutOff = () => state.cutOff && prefs.notify ? h('div', { class: 'warm', key: 'cut-off' }, h('div', {}, h('b', {}, '刚才的通知晚到了'), h('p', {}, '手机为了省电，停过这个 App。')),
  h('button', { class: 'small', type: 'button', onclick: () => { state.cutOff = false; render(); void openNotices(); } }, '怎么办')) : null;

export const setupPage = {
  id: 'setup', get name() { return state.app ? 'App 设置' : '网页设置'; }, icon: 'gear', about: '电脑、外观', alone: true,
  enter() { lookAround(); },
  draw() {
    const option = (key, name, line) => state.app ? toggle({ key, name, line, on: prefs[key], act: () => void change(key, !prefs[key]) }) : null;
    return [
      title('电脑'), drawPcs(true), state.canConnect && !(state.web && link) ? big(state.pcs.length ? '添加电脑' : '连接电脑', () => pair(), { kind: state.pcs.length ? 'soft' : '' }) : null,
      title(state.app ? '这个 App' : '这个网页'), plate(row({ name: '外观', end: THEMES[prefs.theme], act: () => choose({ title: '外观', options: Object.entries(THEMES).map(([key, label]) => ({ key, label })), selected: prefs.theme }, key => void change('theme', key)) }),
        option('notify', '跑完通知我', '任务结束，或者要你帮忙时'), option('awake', '看着的时候不锁屏', '任务运行时屏幕一直亮着'), option('sparing', '用流量时省一点', '画面小一些，隔久一点取一次'),
        state.app && prefs.notify ? row({ name: '通知收不到？', act: () => void openNotices() }) : null,
        !link?.demo && !state.web ? row({ name: '看看演示', line: '不用连接电脑', act: () => void useDemo() }) : null,
        row({ name: '版本', end: state.app?.version ?? (state.web ? '网页版' : '演示') })),
      state.web ? note('想在离开网页以后也收到通知，请到「助手设置 → 通知」填一个推送渠道。', 'end') : null,
      state.app ? note('OK-SP-Mobile 是给 ok-sp 用的开源项目，和游戏官方没有关系。', 'end') : null
    ];
  }
};
