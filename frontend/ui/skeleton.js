/** Minimal pulsing placeholder for the gap between a route rendering and its
 * data actually arriving — library and series both await at least one fetch
 * before their first real paint, which was a blank section until then.
 * aria-busy tells assistive tech this region is still loading without extra
 * visually-hidden text; the bars themselves carry no content, so they're
 * aria-hidden. */

const bar = (width = '100%') => `<div class="skeleton-bar" style="width:${width}" aria-hidden="true"></div>`;

const card = () => `<div class="card-row">${bar('55%')}${bar('30%')}${bar('90%')}</div>`;

export const skeletonCards = (count = 3) => `<div aria-busy="true">${Array.from({length: count}, card).join('')}</div>`;
