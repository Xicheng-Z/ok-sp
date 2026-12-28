// What the sheet about notifications says (sheets/notices.js). Every phone decides for itself what it lets an app do, each
// maker has other words for it, and most tell the app nothing. So the user has to look once whether one really pops up.
import { dayName, dayOf, hourMinute, lasting } from './time.js';

/** Makers with switches of their own for what may go on in the background, beside the one of Android. They do not tell the app. */
const OWN_LIST = ['vivo', 'xiaomi', 'oppo', 'oneplus', 'realme', 'huawei', 'honor', 'meizu', 'samsung'];

const button = (act, label, main = false) => ({ act, label, main });

/** A moment by the phone's own clock, written like the times that come from the PC. */
const local = at => new Date(at - new Date(at).getTimezoneOffset() * 60000).toISOString();
const when = (at, now) => `${dayName(dayOf(local(at)), dayOf(local(now)))} ${hourMinute(local(at))}`;

/**
 * Whether they pop up on top of the screen.
 * @param phone What the app knows (PcLink.java): shown, pops, quiet, maker.
 * @param tried What became of the one that was sent to find out: null, 'sent', 'seen', 'unseen', or 'opened' when the user
 *   has been to the settings since.
 */
export function popView({ shown, pops, quiet, maker }, tried) {
  const again = button('try', `再试一次`), open = button('pop', `去打开`, true);
  if (!shown) return { tone: 'bad', text: `手机不让 OK-SP-Mobile 发通知。请先允许它发通知。`, buttons: [open] };
  if (tried === 'sent') return { tone: 'plain', text: `刚发了一条。看到它从屏幕上方弹出来了吗？`, buttons: [button('unseen', `没有弹出来`), button('seen', `弹出来了`, true)] };
  if (tried === 'seen') return { tone: 'good', text: `能弹出来，没有问题。`, buttons: [again] };
  if (tried === 'opened') return { tone: 'plain', text: `打开「悬浮通知」以后，再发一条试试。`, buttons: [button('pop', `去打开`), button('try', `再试一次`, true)] };
  if (tried === 'unseen' && quiet) return { tone: 'bad', text: `手机开着勿扰模式，这时通知不会弹出来。关掉它，再试一次。`, buttons: [button('try', `再试一次`, true)] };
  if (tried === 'unseen' || !pops) return {
    tone: 'bad', buttons: [again, open],
    text: maker === 'vivo' ? `手机没让它弹出来。请点「去打开」，再点「提醒方式」，打开「悬浮通知」。` : `手机没让它弹出来。请点「去打开」，打开「悬浮通知」。有的手机叫「横幅通知」。`
  };
  return { tone: 'plain', text: `通知应该从屏幕上方弹出来，但很多手机会拦住。先发一条看看。`, buttons: [button('try', `发一条试试`, true)] };
}

/**
 * Whether the app may go on after the user has left it. Without that it cannot say in time how a run ended, and an alarm
 * for a plan may not bring it back.
 * @param phone What the app knows: stays, maker, and held: { at, ms }, the last time the phone has held the app still.
 */
export function stayView({ stays, maker, held }, now) {
  const own = !!held || OWN_LIST.includes(maker), vivo = maker === 'vivo';
  const steps = [{ act: 'stay', label: `允许后台运行`, hint: stays ? '' : `在弹出的窗口里点「允许」`, state: stays ? `已允许` : '' }];
  if (own) steps.push(
    { act: 'battery', label: vivo ? `后台耗电管理` : `电池里的后台限制`, state: '',
      hint: vivo ? `进去后点「后台耗电管理」，把 OK-SP-Mobile 改成「允许后台高耗电」。Tailscale 也这样改` : `找到 OK-SP-Mobile，改成不限制。Tailscale 也这样改` },
    { act: 'start', label: `自启动`, state: '', hint: `进去后点「权限」，打开「自启动」。这样计划到点时才叫得醒它` }
  );
  return {
    text: own ? `离开 App 以后，手机为了省电可能会让它停下来，通知就会晚到，或者收不到。请把下面几项都打开。`
      : stays ? `离开 App 以后，它会继续看着任务。` : `离开 App 以后，手机为了省电可能会让它停下来，通知就会晚到。请允许它在后台运行。`,
    held: held && `最近一次停下来：${when(held.at, now)}，停了 ${lasting(held.ms)}。`,
    steps
  };
}

/** The last ones that were sent, whether the phone has shown them or not. */
export const toldView = ({ told }, now) => told.map(({ at, title }) => ({ key: `${at} ${title}`, when: when(at, now), title }));
