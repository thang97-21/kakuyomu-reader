import * as api from '../api.js';
import {seriesList, invalidateSeries, invalidateEpisodes} from '../cache.js';
import {app, esc, on, formatKakuyomuTime} from '../ui/dom.js';
import {chrome, wireChrome} from '../ui/chrome.js';
import {iconArrowRight} from '../ui/icons.js';
import {skeletonCards} from '../ui/skeleton.js';

function card(item) {
  // lastKakuyomuUpdateAt (source's own publish time) and lastSyncedAt (when
  // our scheduled sweep last actually checked this series) are both absent
  // until that sweep has run at least once (off by default — see Settings);
  // no badge at all reads better than a misleading "never".
  const updated = formatKakuyomuTime(item.lastKakuyomuUpdateAt);
  const synced = formatKakuyomuTime(item.lastSyncedAt);
  const badge = updated ? `<span class="badge">updated ${esc(updated)}</span>` : '';
  const syncBadge = synced ? `<span class="badge">synced ${esc(synced)}</span>` : '';
  // list_series attaches this from the signed-in user's own progress record
  // (backend/app.py) — one round trip, not one per card. Absent for a series
  // no one's opened yet, same "no badge beats a misleading one" call as above.
  const continueLink = item.lastReadEpisodeId
    ? `<a class="button" href="#/read/${encodeURIComponent(item.id)}/${encodeURIComponent(item.lastReadEpisodeId)}">Continue reading ${iconArrowRight()}</a>`
    : '';
  // synopsisHtml is rendered and sanitized server-side (app.py's list_series)
  // — trusted HTML. A card is a preview, not the full page, so it keeps the
  // single muted <p> treatment rather than the series page's full paragraph
  // spacing; the fallback only fires for a cached response predating the field.
  // synopsisHtml can itself contain multiple <p> blocks — a <p> wrapper
  // around that would be invalid nested-<p> markup the browser silently
  // mangles, so this is a <div>, not a <p>, despite the "muted" text look.
  const synopsis = item.synopsisHtml || (item.synopsisEn ? `<p>${esc(item.synopsisEn)}</p>` : '<p>Open the work landing page in Kakuyomu to sync it.</p>');
  return `<div class="card-row" data-series-id="${esc(item.id)}"><a class="card" href="#/series/${encodeURIComponent(item.id)}"><h2>${esc(item.titleEn || 'Waiting for browser sync')}</h2><div>${esc(item.authorEn || 'Kakuyomu')}</div><div class="muted card-synopsis">${synopsis}</div><span class="badge">${item.knownEpisodeIds.length} episodes</span>${badge}${syncBadge}</a><div class="card-actions">${continueLink}<button class="secondary" type="button" data-remove-step="ask">Remove</button></div></div>`;
}

export async function library() {
  // Render the shell (and a skeleton) immediately — seriesList() is the
  // page's first paint blocker otherwise, and this section sat blank for
  // that whole round trip before.
  app.innerHTML = `${chrome()}<h1>Library</h1><form id="add" class="toolbar"><input required name="url" placeholder="https://kakuyomu.jp/works/..." aria-label="Kakuyomu series URL"><button>Add series</button></form><p id="add-error" class="error hidden"></p><section>${skeletonCards(3)}</section>`;
  wireChrome();

  on('#add', 'submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('button');
    const errorEl = document.querySelector('#add-error');
    button.disabled = true;
    errorEl.classList.add('hidden');
    try {
      await api.addSeries(new FormData(form).get('url'));
      invalidateSeries(); // the list this page just rendered is now stale
      location.hash = '#/';
      await library();
    } catch (error) {
      button.disabled = false;
      errorEl.textContent = error.message;
      errorEl.classList.remove('hidden');
    }
  });

  // Untracking is destructive (episodes, translations, conversation state
  // all go with it — see Storage.delete_series), so a bare click can't be
  // enough: the first click only arms the button, a second click on the
  // same button confirms, and a click anywhere else quietly disarms it.
  document.querySelector('section')?.addEventListener('click', async event => {
    const button = event.target.closest('[data-remove-step]');
    if (!button) return;
    event.preventDefault();
    const row = button.closest('.card-row');
    const seriesId = row?.dataset.seriesId;
    if (button.dataset.removeStep === 'ask') {
      button.dataset.removeStep = 'confirm';
      button.textContent = 'Really remove?';
      button.classList.add('danger');
      const disarm = outerEvent => {
        if (outerEvent.target !== button) {
          button.dataset.removeStep = 'ask';
          button.textContent = 'Remove';
          button.classList.remove('danger');
          document.removeEventListener('click', disarm, true);
        }
      };
      document.addEventListener('click', disarm, true);
      return;
    }
    button.disabled = true;
    button.textContent = 'Removing…';
    const errorEl = document.querySelector('#add-error');
    try {
      await api.deleteSeries(seriesId);
      invalidateSeries();
      // Otherwise a removed-then-re-added series (same Kakuyomu id) would
      // serve this session's stale episode list instead of a fresh fetch.
      invalidateEpisodes(seriesId);
      row.remove();
      if (!document.querySelector('.card-row')) {
        document.querySelector('section').innerHTML = '<p class="muted">Nothing tracked yet.</p>';
      }
    } catch (error) {
      button.disabled = false;
      button.dataset.removeStep = 'ask';
      button.textContent = 'Remove';
      button.classList.remove('danger');
      errorEl.textContent = error.message;
      errorEl.classList.remove('hidden');
    }
  });

  const rows = (await seriesList()).map(card).join('') || '<p class="muted">Nothing tracked yet.</p>';
  document.querySelector('section').innerHTML = rows;
}
