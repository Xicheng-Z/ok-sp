// Times come from the PC as ISO strings with its own offset, so its wall clock can be read off the text itself.
const pad = n => String(n).padStart(2, '0');

/** How far the clock of this device is behind the PC's, in ms. They can differ by minutes. */
export const clockOffset = (pcTime, receivedAt) => Date.parse(pcTime) - receivedAt;
/** The PC's day at a moment. like: any time the PC wrote, for its offset. */
export function dayAt(now, like) {
  const [, sign, hours, minutes] = /([+-])(\d\d):(\d\d)$/.exec(like) ?? [0, '+', 0, 0];
  return new Date(now + (sign === '-' ? -1 : 1) * (hours * 60 + Number(minutes)) * 60000).toISOString().slice(0, 10);
}
export const clockTime = iso => iso.slice(11, 19);
export const hourMinute = iso => iso.slice(11, 16);
const dayNumber = iso => Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) / 86400000;
export function dayName(iso, today) {
  const ago = dayNumber(today) - dayNumber(iso);
  return ago === 0 ? '今天' : ago === 1 ? '昨天' : `${Number(iso.slice(5, 7))}月${Number(iso.slice(8, 10))}日`;
}
export const dayAndTime = (iso, today) => `${dayName(iso, today)} ${hourMinute(iso)}`;

/** When a picture was taken. During a pause the last one stays for long, so with now its age is said too. */
export function takenAt(iso, now = 0) {
  if (!iso) return '不知道是什么时候的画面';
  const age = Math.floor((now - Date.parse(iso)) / 1000);
  return age >= 10 ? `${clockTime(iso)} · ${lasting(age)}前` : clockTime(iso);
}

/** 2:05 or 1:02:05, counting up. */
export function elapsed(startedAt, now) {
  const s = Math.max(0, Math.floor((now - Date.parse(startedAt)) / 1000)), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h > 0 ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}
export function lasting(seconds) {
  if (seconds < 60) return `${seconds} 秒`;
  const m = Math.floor(seconds / 60);
  return m < 60 ? seconds % 60 ? `${m} 分 ${seconds % 60} 秒` : `${m} 分` : `${Math.floor(m / 60)} 小时 ${m % 60} 分`;
}
