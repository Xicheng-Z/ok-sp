// The gacha summary as one picture. The account is not on it.
import { state } from '../core/store.js';

const SANS = '"PingFang SC", MiSans, "Noto Sans SC", "Microsoft YaHei", sans-serif', SERIF = '"Source Han Serif SC", "Noto Serif SC", "Noto Serif CJK SC", "Songti SC", STSong, SimSun, serif';
const TONES = { low: '#1d6b49', mid: '#4752bd', high: '#b56410', full: '#a93226' };

export function drawCard(sum) {
  const golds = sum.golds.slice(0, 24), W = 1080, top = 330, pools = 96 * sum.pools.length, half = Math.ceil(golds.length / 2), H = top + pools + 120 + half * 62 + 90;
  const canvas = document.createElement('canvas'), c = canvas.getContext('2d');
  canvas.width = W; canvas.height = H;
  const sky = c.createLinearGradient(0, 0, 0, H);
  [['#8db8ec', 0], ['#b0cef3', .3], ['#d3e2f6', .56], ['#eef0f1', .8], ['#fbeedd', 1]].forEach(([colour, at]) => sky.addColorStop(at, colour));
  c.fillStyle = sky; c.fillRect(0, 0, W, H);
  const text = (words, x, y, font, colour = '#14181f', align = 'left', most) => { c.font = font; c.fillStyle = colour; c.textAlign = align; c.fillText(words, x, y, most); };
  const bar = (x, y, w, share, colour) => { c.fillStyle = 'rgba(80, 104, 150, .2)'; c.beginPath(); c.roundRect(x, y, w, 12, 6); c.fill(); c.fillStyle = colour; c.beginPath(); c.roundRect(x, y, Math.max(12, w * share), 12, 6); c.fill(); };
  text(sum.title, 60, 116, `900 64px ${SERIF}`, '#14181f', 'left', W - 120);
  sum.scores.forEach((one, i) => { const room = (W - 120) / sum.scores.length, x = 60 + i * room; text(one.value + one.unit, x, 212, `900 50px ${SERIF}`, '#14181f', 'left', room - 16); text(one.name, x, 252, `500 23px ${SANS}`, '#35425a', 'left', room - 16); });
  sum.pools.forEach((one, i) => { const y = top + i * 96; text(one.name, 60, y, `700 30px ${SANS}`); text(`已垫 ${one.pity} / ${one.hard} · 共 ${one.total} 抽`, W - 60, y, `500 26px ${SANS}`, '#35425a', 'right'); bar(60, y + 18, W - 120, Math.min(1, one.pity / one.hard), '#4752bd'); });
  text(golds.length < sum.golds.length ? `最近 ${golds.length} 个五星` : '五星', 60, top + pools + 40, `900 38px ${SERIF}`);
  golds.forEach((one, i) => {
    const x = 60 + (i >= half ? 500 : 0), y = top + pools + 100 + i % half * 62;
    text(`${one.name}${one.off ? '（歪）' : ''}`, x, y, `600 28px ${SANS}`, '#14181f', 'left', 270); text(`${one.count} 抽`, x + 460, y, `700 28px ${SANS}`, TONES[one.tone], 'right');
    bar(x, y + 14, 460, one.share, TONES[one.tone]);
  });
  text('ok-sp 抽卡总结', W - 60, H - 40, `500 24px ${SANS}`, '#47536a', 'right');
  return canvas;
}

/** Answers what to tell the user. In the app Android takes the picture and says so itself. */
export async function saveCard(sum) {
  const canvas = drawCard(sum), link = document.createElement('a');
  link.download = `ok-sp-抽卡总结-${new Date().toISOString().slice(0, 10)}.png`;
  if (state.app) { link.href = canvas.toDataURL('image/png'); link.click(); return ''; }
  const blob = await new Promise(done => canvas.toBlob(done, 'image/png'));
  link.href = URL.createObjectURL(blob);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  return '图片存好了。';
}
