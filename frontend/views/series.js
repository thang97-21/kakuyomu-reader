import * as api from '../api.js';
import {seriesList, episodeList} from '../cache.js';
import {app, esc, on, download} from '../ui/dom.js';
import {chrome, wireChrome} from '../ui/chrome.js';

function chapterCards(seriesId, chapters) {
  return chapters.map(chapter => `<a class="card" href="#/series/${encodeURIComponent(seriesId)}/${encodeURIComponent(chapter.chapterId)}"><h2>${esc(chapter.titleRaw)}</h2><span class="badge">${chapter.episodeIds.length} episodes</span></a>`).join('');
}

function episodeRows(seriesId, episodes) {
  return episodes.map(episode => `<a class="episode" href="#/read/${encodeURIComponent(seriesId)}/${encodeURIComponent(episode.episodeId)}">${esc(episode.title)} <span class="badge">${episode.translated ? 'translated' : 'translate on read'}</span>${episode.publishedAt ? ` <span class="muted">${new Date(episode.publishedAt).toLocaleDateString()}</span>` : ''}</a>`).join('') || '<p class="muted">Awaiting browser sync.</p>';
}

export async function seriesPage(seriesId, chapterId) {
  const item = (await seriesList()).find(entry => entry.id === seriesId);
  if (!item) throw new Error('Series not found');

  const episodes = await episodeList(seriesId);
  const selected = chapterId ? episodes.filter(episode => episode.chapterRaw === chapterId) : episodes;
  const body = !chapterId && item.chapters
    ? `<section>${chapterCards(seriesId, item.chapters)}</section>`
    : `<section>${episodeRows(seriesId, selected)}</section>`;
  const status = episodes.length
    ? `<p class="muted">Translation status: ${episodes.filter(episode => episode.translated).length} of ${episodes.length} episodes translated</p>`
    : '';

  app.innerHTML = `${chrome()}<a href="#/">← Library</a><h1>${esc(item.titleEn || 'Waiting for metadata')}</h1><p>${esc(item.authorEn)}<br>${esc(item.synopsisEn)}</p>${status}<button id="export">Download translated</button>${body}`;
  wireChrome();

  on('#export', 'click', async () => {
    const response = await api.exportSeries(seriesId);
    download(`${seriesId}-translated.zip`, await response.blob());
  });
}
