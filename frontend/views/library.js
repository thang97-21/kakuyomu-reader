import * as api from '../api.js';
import {seriesList, invalidateSeries} from '../cache.js';
import {app, esc, on} from '../ui/dom.js';
import {chrome, wireChrome} from '../ui/chrome.js';

function card(item) {
  return `<a class="card" href="#/series/${encodeURIComponent(item.id)}"><h2>${esc(item.titleEn || 'Waiting for browser sync')}</h2><div>${esc(item.authorEn || 'Kakuyomu')}</div><p class="muted">${esc(item.synopsisEn || 'Open the work landing page in Kakuyomu to sync it.')}</p><span class="badge">${item.knownEpisodeIds.length} episodes</span></a>`;
}

export async function library() {
  const rows = (await seriesList()).map(card).join('') || '<p class="muted">Nothing tracked yet.</p>';
  app.innerHTML = `${chrome()}<h1>Library</h1><form id="add" class="toolbar"><input required name="url" placeholder="https://kakuyomu.jp/works/..." aria-label="Kakuyomu series URL"><button>Add series</button></form><p id="add-error" class="error hidden"></p><section>${rows}</section>`;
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
}
