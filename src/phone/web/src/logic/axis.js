// The words for the steps of a rotation.
export const KEYS = { F: 'F', E: 'E', Q: 'Q', '左键': '左键', Shift: 'Shift' };
const second = n => `${Math.round(n * 100) / 100} 秒`;
export const personOf = (axis, slot) => slot ? axis.team[slot - 1] && axis.team[slot - 1] !== '？' && axis.team[slot - 1] !== '空' ? axis.team[slot - 1] : `${slot} 号位` : '';

export function stepWords(step, kinds, axis) {
  const kind = kinds.find(one => one.id === step.kind);
  const name = kind?.slot ? `${kind.id === 'switch' ? '换' : kind.name} ${personOf(axis, step.slot)}` : kind?.name ?? step.kind;
  return { name, key: kind?.slot ? String(step.slot || '') : kind?.label ?? '', time: [step.taps ? `${step.taps} 下` : '', kind?.seconds ? second(step.seconds) : ''].filter(Boolean).join(' '), hint: [step.optional ? '没亮就跳过' : '', step.joined ? '紧跟上一步' : '', step.note].filter(Boolean).join(' · ') };
}
/** The steps cut where somebody else comes on: who, and what they do. */
export function turns(steps, axis) {
  const found = [];
  steps.forEach((step, i) => {
    if (step.kind === 'switch' || step.kind === 'ambush' || !found.length) found.push({ who: personOf(axis, step.slot), start: i, steps: [] });
    found.at(-1).steps.push({ step, i });
  });
  return found;
}
export const newStep = (kind, slot = 1) => ({ kind: kind.id, slot: kind.slot ? slot : 0, seconds: kind.seconds || 0, optional: false, joined: false, note: '', taps: 0 });
export function moved(steps, i, by) {
  const next = [...steps], to = i + by;
  if (to < 0 || to >= next.length) return next;
  [next[i], next[to]] = [next[to], next[i]];
  return next;
}
