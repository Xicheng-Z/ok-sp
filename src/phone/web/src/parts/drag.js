/**
 * Drags a row by its grip. The other rows step aside; `drop` hears once, when the finger lifts, where the row landed.
 * `scroller` is the element that scrolls when the list is longer than the screen; without one it is the page.
 */
export function dragRow(event, li, { scroller = null, drop, began = () => {}, ended = () => {} }) {
  if (event.button > 0) return;
  event.preventDefault();
  const grip = event.currentTarget, rows = [...li.parentElement.children];
  const from = rows.indexOf(li), height = li.offsetHeight;
  const scrolled = () => scroller ? scroller.scrollTop : scrollY;
  const startY = event.clientY + scrolled();
  let to = from, y = event.clientY, frame;
  grip.setPointerCapture(event.pointerId);
  li.classList.add('dragged');
  li.parentElement.classList.add('dragging');
  began();

  const place = () => {
    const dy = Math.min(Math.max(y + scrolled() - startY, -from * height), (rows.length - 1 - from) * height);
    to = from + Math.round(dy / height);
    li.style.transform = `translateY(${dy}px)`;
    rows.forEach((row, i) => {
      if (row !== li) row.style.transform = i > from && i <= to ? `translateY(${-height}px)` : i < from && i >= to ? `translateY(${height}px)` : '';
    });
  };
  // A list longer than the screen scrolls while the finger rests near an edge.
  const edge = scroller?.getBoundingClientRect() ?? { top: 30, bottom: innerHeight - 70 };
  const roll = () => {
    const speed = y < edge.top + 60 ? -9 : y > edge.bottom - 60 ? 9 : 0;
    if (speed) { (scroller ?? window).scrollBy(0, speed); place(); }
    frame = requestAnimationFrame(roll);
  };
  const finish = landed => {
    cancelAnimationFrame(frame);
    grip.onpointermove = grip.onpointerup = grip.onpointercancel = null;
    li.classList.remove('dragged');
    li.parentElement.classList.remove('dragging'); // First, so nothing slides back while the new order is drawn.
    for (const row of rows) row.style.transform = '';
    ended();
    if (landed && to !== from) drop(to);
  };
  grip.onpointermove = e => { y = e.clientY; place(); };
  grip.onpointerup = () => finish(true);
  grip.onpointercancel = () => finish(false);
  frame = requestAnimationFrame(roll);
}

/** The same with the arrow keys. */
export const dragKeys = act => event => {
  const step = { ArrowUp: -1, ArrowDown: 1 }[event.key];
  if (!step) return;
  event.preventDefault();
  act(step);
};
