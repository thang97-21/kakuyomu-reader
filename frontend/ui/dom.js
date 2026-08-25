// Shared DOM helpers. Kept deliberately tiny — this is a five-view app, not a
// place that needs a rendering library.

export const app = document.querySelector('#app');

export const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

/** querySelector + addEventListener, tolerant of a missing node. */
export function on(selector, event, handler) {
  const node = document.querySelector(selector);
  node?.addEventListener(event, handler);
  return node;
}

/** Trigger a client-side download without a round trip to the server. */
export function download(filename, blob) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  // Revoking immediately races the click in some browsers; one frame is enough.
  requestAnimationFrame(() => URL.revokeObjectURL(url));
}

/** dd/mm/yy - HH:MM, in the viewer's local time. Kakuyomu's own timestamps
 * (lastKakuyomuUpdateAt, episode publishedAt) are UTC ISO strings; this is
 * for reading them, not for anything that round-trips back to the API. */
export function formatKakuyomuTime(iso) {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  const pad = n => String(n).padStart(2, '0');
  return `${pad(date.getDate())}/${pad(date.getMonth() + 1)}/${pad(date.getFullYear() % 100)} - ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
