// Hash router with guarded params and per-route scroll memory.
//
// The predecessor was a chain of ifs that read parts[1]/parts[2] unguarded, so
// a malformed hash threw into the generic error view, and it never restored
// scroll — returning from an episode dropped you at the top of a 118-row list.

import {runTeardown} from './lifecycle.js';

const SCROLL_KEY = 'kr.scroll';

function readScrollMap() {
  try {
    return JSON.parse(sessionStorage.getItem(SCROLL_KEY)) || {};
  } catch {
    return {};
  }
}

function writeScroll(hash, position) {
  try {
    sessionStorage.setItem(SCROLL_KEY, JSON.stringify({...readScrollMap(), [hash]: position}));
  } catch {
    // Session storage unavailable; scroll memory is a convenience, not a feature
    // worth failing a navigation over.
  }
}

/**
 * Match one route pattern against the current hash segments.
 * ':name' captures a segment, ':name?' captures an optional trailing one.
 * Returns a params object, or null when the pattern does not apply.
 */
export function match(pattern, parts) {
  const segments = pattern.split('/').filter(Boolean);
  const required = segments.filter(segment => !segment.endsWith('?')).length;
  if (parts.length < required || parts.length > segments.length) return null;
  const params = {};
  for (const [index, segment] of segments.entries()) {
    if (segment.startsWith(':')) {
      const name = segment.replace(/^:|\?$/g, '');
      if (parts[index] !== undefined) params[name] = decodeURIComponent(parts[index]);
      continue;
    }
    if (segment !== parts[index]) return null;
  }
  return params;
}

export function createRouter(routes, {before, notFound, onError}) {
  let previousHash = null;

  async function handle() {
    const hash = location.hash || '#/';
    if (previousHash !== null) writeScroll(previousHash, window.scrollY);
    previousHash = hash;

    try {
      runTeardown(); // detach the outgoing route's document-level listeners
      if (before && (await before()) === false) return;
      const parts = hash.slice(2).split('/').filter(Boolean);
      for (const [pattern, handler] of routes) {
        const params = match(pattern, parts);
        if (!params) continue;
        await handler(params);
        window.scrollTo(0, readScrollMap()[hash] || 0);
        return;
      }
      notFound(hash);
    } catch (error) {
      onError(error);
    }
  }

  return {
    start() {
      addEventListener('hashchange', handle);
      return handle();
    },
    refresh: handle,
  };
}
