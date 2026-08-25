import * as api from '../api.js';
import {seriesList, episodeList, sortByNumericOrder, invalidateSeries, invalidateEpisodes} from '../cache.js';
import {app, esc, on, download, formatKakuyomuTime} from '../ui/dom.js';
import {chrome, wireChrome} from '../ui/chrome.js';
import {iconArrowLeft, iconArrowRight, iconExternal} from '../ui/icons.js';
import {skeletonCards} from '../ui/skeleton.js';
import {publicationCard} from '../ui/publication-card.js';

function chapterCards(seriesId, chapters) {
  // chapter.title is the deterministic 第N部/第N章 -> "Chapter N" conversion
  // (backend/title_format.py, applied in storage.py) — chapter.titleRaw is
  // the untouched scraped text, kept on the object but not shown here.
  return sortByNumericOrder(chapters, 'chapter').map(chapter => `<a class="card" href="#/series/${encodeURIComponent(seriesId)}/${encodeURIComponent(chapter.chapterId)}"><h2>${esc(chapter.title || chapter.titleRaw)}</h2><span class="badge">${chapter.episodeIds.length} episodes</span></a>`).join('');
}

function episodeRows(seriesId, episodes) {
  return episodes.map(episode => `<a class="episode" href="#/read/${encodeURIComponent(seriesId)}/${encodeURIComponent(episode.episodeId)}">${esc(episode.title)} <span class="badge">${episode.translated ? 'translated' : 'translate on read'}</span>${episode.publishedAt ? ` <span class="muted">${new Date(episode.publishedAt).toLocaleDateString()}</span>` : ''}</a>`).join('') || '<p class="muted">Awaiting browser sync.</p>';
}

export async function seriesPage(seriesId, chapterId) {
  // seriesList() then episodeList() run before anything about this specific
  // series is known, so unlike library() there's no real shell to paint
  // early — just chrome plus a skeleton standing in for the two awaits below.
  app.innerHTML = `${chrome()}<a href="#/">${iconArrowLeft()} Library</a><section>${skeletonCards(2)}</section>`;
  wireChrome();

  const item = (await seriesList()).find(entry => entry.id === seriesId);
  if (!item) throw new Error('Series not found');

  const episodes = await episodeList(seriesId);
  const selected = chapterId ? episodes.filter(episode => episode.chapterId === chapterId) : sortByNumericOrder(episodes);
  const body = !chapterId && item.chapters
    ? `<section>${chapterCards(seriesId, item.chapters)}</section>`
    : `<section>${episodeRows(seriesId, selected)}</section>`;
  const status = episodes.length
    ? `<p class="muted">Translation status: ${episodes.filter(episode => episode.translated).length} of ${episodes.length} episodes translated</p>`
    : '';
  // lastKakuyomuUpdateAt comes from Kakuyomu's own lastEpisodePublishedAt
  // (backend/sync_handler.py's record_sync) — when the source actually last
  // changed, not when this app last happened to check it. lastSyncedAt is
  // the other half: when our own scheduled sweep last actually ran for
  // this series, whether or not it found anything new.
  const updated = formatKakuyomuTime(item.lastKakuyomuUpdateAt);
  const synced = formatKakuyomuTime(item.lastSyncedAt);
  const telemetry = updated ? `<p class="muted">Last updated on Kakuyomu: ${esc(updated)}</p>` : '';
  const syncTelemetry = synced ? `<p class="muted">Last synced: ${esc(synced)}</p>` : '';
  const original = `<a class="button secondary" href="https://kakuyomu.jp/works/${encodeURIComponent(seriesId)}" target="_blank" rel="noopener noreferrer">View on Kakuyomu ${iconExternal()}</a>`;

  // item.publication is populated by the sync-time discovery pass. The card
  // owns markup; the action handler below owns the paid call. Absent/undefined
  // publication just renders nothing, same "no badge beats a misleading one"
  // posture the rest of this page already uses.
  const publicationBlock = item.publication
    ? `<section class="publication-section"><h2>Book Release</h2>${publicationCard(seriesId, item.publication)}</section>`
    : '';

  // Both point at the same "someone has to ask the server" reality: sync
  // only runs on its own schedule (or never — it's opt-in), and translation
  // only happens when an episode is opened (or the background sweep, also
  // opt-in). Neither button appears unless there's something for it to do.
  const continueLink = item.lastReadEpisodeId
    ? `<a class="button" id="continue-reading" href="#/read/${encodeURIComponent(seriesId)}/${encodeURIComponent(item.lastReadEpisodeId)}">Continue reading ${iconArrowRight()}</a>`
    : '';
  const untranslatedCount = episodes.filter(episode => !episode.translated).length;
  const translateRemainingButton = untranslatedCount
    ? `<button class="secondary" id="translate-remaining">Translate remaining ${untranslatedCount}</button>`
    : '';

  app.innerHTML = `${chrome()}<a href="#/">${iconArrowLeft()} Library</a><h1>${esc(item.titleEn || 'Waiting for metadata')}</h1><p>${esc(item.authorEn)}<br>${esc(item.synopsisEn)}</p>${telemetry}${syncTelemetry}${publicationBlock}${status}<p id="series-error" class="error hidden"></p><div class="toolbar">${continueLink}<button id="export">Download translated</button>${translateRemainingButton}<button class="secondary" id="sync-now">Sync now</button><button class="secondary" id="refresh-metadata">Refresh metadata</button>${original}</div>${body}`;
  wireChrome();

  on('#export', 'click', async () => {
    const response = await api.exportSeries(seriesId);
    download(`${seriesId}-translated.zip`, await response.blob());
  });

  const errorEl = document.querySelector('#series-error');
  const showError = message => { errorEl.textContent = message; errorEl.classList.remove('hidden'); };

  on('#sync-now', 'click', async event => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = 'Syncing…';
    errorEl.classList.add('hidden');
    try {
      await api.syncSeriesNow(seriesId);
      // The sweep's own discovery just wrote straight to Storage — the
      // in-memory series/episode cache doesn't know that happened.
      invalidateSeries();
      invalidateEpisodes(seriesId);
      await seriesPage(seriesId, chapterId);
    } catch (error) {
      button.disabled = false;
      button.textContent = 'Sync now';
      showError(error.message);
    }
  });

  on('#refresh-metadata', 'click', async event => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = 'Refreshing…';
    errorEl.classList.add('hidden');
    try {
      // The only path left that retranslates title/author/synopsis after a
      // series' first sync — sync_handler.py's own auto-refresh stops after
      // that first pass on purpose. See backend/app.py's refresh_metadata.
      await api.refreshMetadata(seriesId);
      invalidateSeries();
      await seriesPage(seriesId, chapterId);
    } catch (error) {
      button.disabled = false;
      button.textContent = 'Refresh metadata';
      showError(error.message);
    }
  });

  on('#translate-remaining', 'click', async event => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = 'Queuing…';
    errorEl.classList.add('hidden');
    try {
      const result = await api.translateRemaining(seriesId);
      // Queued, not translated — each one still finishes on the worker's own
      // time (they run in order; see translate_remaining's docstring). A
      // static confirmation beats faking a live progress bar for work that
      // isn't happening on this page.
      button.textContent = result.queued ? `Queued ${result.queued}` : 'Nothing to queue';
    } catch (error) {
      button.disabled = false;
      button.textContent = `Translate remaining ${untranslatedCount}`;
      showError(error.message);
    }
  });

  on('#translate-publication', 'click', async event => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = 'Translating…';
    errorEl.classList.add('hidden');
    try {
      await api.translatePublication(seriesId);
      invalidateSeries();
      await seriesPage(seriesId, chapterId);
    } catch (error) {
      button.disabled = false;
      button.textContent = 'Translate blurb';
      showError(error.message);
    }
  });
}
