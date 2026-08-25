import {seriesList} from '../cache.js';
import {app} from '../ui/dom.js';
import {chrome, wireChrome} from '../ui/chrome.js';
import {iconArrowLeft} from '../ui/icons.js';
import {skeletonCards} from '../ui/skeleton.js';
import {publicationCard} from '../ui/publication-card.js';

export async function releases() {
  app.innerHTML = `${chrome()}<a href="#/">${iconArrowLeft()} Library</a><h1>Book Releases</h1><section class="publication-grid">${skeletonCards(3)}</section>`;
  wireChrome();

  const items = (await seriesList()).filter(item => item.publication);
  const now = Date.now();
  const upcoming = items
    .filter(item => new Date(item.publication.releasedAt) > now)
    .sort((left, right) => new Date(left.publication.releasedAt) - new Date(right.publication.releasedAt));
  const released = items
    .filter(item => new Date(item.publication.releasedAt) <= now)
    .sort((left, right) => new Date(right.publication.releasedAt) - new Date(left.publication.releasedAt));
  const group = (label, groupItems) => groupItems.length
    ? `<h2>${label}</h2><div class="publication-grid">${groupItems.map(item => `<a href="#/series/${encodeURIComponent(item.id)}">${publicationCard(item.id, item.publication, {compact: true})}</a>`).join('')}</div>`
    : '';

  const content = items.length
    ? group('Upcoming', upcoming) + group('Released', released)
    : '<p class="muted">No tracked series has an announced book release yet.</p>';
  document.querySelector('section').outerHTML = content;
}
