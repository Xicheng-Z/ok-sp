// Times come from the PC as ISO strings with its own offset, so its wall clock can be read off the text itself.

const pad = n => String(n).padStart(2, '0');
const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
const DAY = 86400000;

/** How far the phone's clock is behind the PC's, in ms. They can differ by minutes. */
export const clockOffset = (pcTime, receivedAt) => Date.parse(pcTime) - receivedAt;

export const dayOf = iso => iso.slice(0, 10);
export const hourMinute = iso => iso.slice(11, 16);
export const clockTime = iso => iso.slice(11, 19);

const dayNumber = day => Date.parse(`${day}T00:00:00Z`) / DAY;
export const addDays = (day, n) => new Date((dayNumber(day) + n) * DAY).toISOString().slice(0, 10);
export const weekdayName = n => WEEKDAYS[n];
export const weekday = day => weekdayName(new Date(dayNumber(day) * DAY).getUTCDay());

export function dayName(day, today) {
  const away = dayNumber(day) - dayNumber(today);
  if (away === 0) return `今天`;
  if (away === 1) return `明天`;
  if (away === -1) return `昨天`;
  return Math.abs(away) < 7 ? weekday(day) : `${Number(day.slice(5, 7))}月${Number(day.slice(8))}日`;
}

/** 2:05 or 1:02:05, counting up. */
export function elapsed(startedAt, now, offset = 0) {
  const s = Math.max(0, Math.floor((now + offset - Date.parse(startedAt)) / 1000));
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h > 0 ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}

export const secondsUntil = (iso, now, offset = 0) => Math.max(0, Math.ceil((Date.parse(iso) - now - offset) / 1000));

/** Same wording as the PC's own "next run" line. */
export function fromNow(iso, now, offset = 0) {
  const minutes = Math.ceil((Date.parse(iso) - now - offset) / 60000);
  if (minutes <= 1) return `不到 1 分钟后`;
  if (minutes < 60) return `${minutes} 分钟后`;
  const days = Math.floor(minutes / 1440), hours = Math.floor(minutes / 60) % 24;
  return days > 0 ? `${days} 天 ${hours} 小时后` : `${hours} 小时 ${minutes % 60} 分钟后`;
}

export const duration = (from, to) => lasting(Date.parse(to) - Date.parse(from));

export function lasting(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s} 秒`;
  const m = Math.floor(s / 60);
  if (m < 60) return s % 60 ? `${m} 分 ${s % 60} 秒` : `${m} 分`;
  return `${Math.floor(m / 60)} 小时 ${m % 60} 分`;
}
