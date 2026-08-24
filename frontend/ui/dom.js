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
