// A route that attaches document-level listeners (the reader attaches keydown
// and scroll) must be able to detach them. Without this the reader's arrow-key
// handler stacks up once per episode opened, and by chapter ten a single
// keypress fires ten navigations.

let teardown = null;

export function setTeardown(fn) {
  teardown = fn;
}

/** Safe to call twice; the second call is a no-op. */
export function runTeardown() {
  const pending = teardown;
  teardown = null;
  pending?.();
}
