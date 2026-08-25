/** Shared vertical/portrait card for a series' book publication — deliberately
 * not this app's usual flat .card row. Design lifted directly from Kakuyomu's
 * own publication page (https://kakuyomu.jp/publication/entry/{isbn}), which
 * is cover-dominant: a tall book cover on a colored wash sampled from the
 * cover art itself, title/label/price/date beside it, retailer links below.
 *
 * That per-book wash color (`coverBackgroundColor`) frames only the cover
 * image here, never the details text — it's arbitrary per title (sampled
 * from whatever art the book has), so there's no way to guarantee this app's
 * themed ink/muted text stays readable if it sat underneath.
 *
 * Two render modes:
 *   compact  — the Releases grid: cover, title, label/price/date, volume
 *              range. No button, no retailer row — every card in a grid of
 *              many needs to stay scannable, not become its own mini-page.
 *   full     — a single series' own page: everything, including the
 *              "Translate blurb" button and retailer links.
 *
 * This module only builds markup. It does not fetch data, wire click
 * handlers, or know how `#translate-publication` gets its listener — that's
 * the caller's job (frontend/views/releases.js, frontend/views/series.js).
 */

import {esc, formatKakuyomuTime} from './dom.js';
import {iconExternal} from './icons.js';

export function publicationCard(seriesId, publication, {compact = false} = {}) {
  const volumes = publication.volumes || [];
  const latest = volumes[0];
  const earliest = volumes[volumes.length - 1];
  const volumeRange = volumes.length > 1 ? ` · Vol. 1–${volumes.length}` : '';

  const volumeStrip = volumes.length > 1
    ? `<div class="publication-volumes">${volumeThumb(latest)}${volumes.length > 2 ? '<span class="muted">···</span>' : ''}${volumeThumb(earliest)}</div>`
    : '';

  const blurb = publication.catchphraseEn || publication.catchphraseRaw;
  const translateButton = !compact && !publication.catchphraseEn
    ? `<button class="secondary" id="translate-publication" data-series-id="${esc(seriesId)}">Translate blurb</button>`
    : '';
  const retailers = !compact
    ? `<div class="toolbar">${(publication.retailers || []).map(retailerLink).join('')}</div>`
    : '';

  return `<div class="publication-card">
    <div class="publication-cover-frame" style="background:${esc(publication.coverBackgroundColor || 'transparent')}">
      <img class="publication-cover" src="${esc(publication.coverImageUrl)}" alt="${esc(publication.titleEn || publication.titleRaw)}">
    </div>
    <div class="publication-details">
      <h3>${esc(publication.titleEn || publication.titleRaw)}</h3>
      <p class="muted">${esc(publication.labelEn || publication.label)} · ${esc(publication.priceTag)}</p>
      <p class="muted">${esc(formatKakuyomuTime(publication.releasedAt) || '')}${volumeRange}</p>
      ${volumeStrip}
      ${blurb ? `<p>${esc(blurb)}</p>` : ''}
      ${translateButton}
      ${retailers}
    </div>
  </div>`;
}

const volumeThumb = volume =>
  `<img src="${esc(volume.coverImageUrl)}" alt="${esc(volume.titleRaw)}" title="${esc(volume.titleRaw)}">`;

const retailerLink = retailer =>
  `<a class="button secondary" href="${esc(retailer.url)}" target="_blank" rel="noopener noreferrer">${esc(retailer.label)} ${iconExternal()}</a>`;
