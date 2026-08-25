import * as api from '../api.js';
import {episodeList, markTranslated, sortByNumericOrder} from '../cache.js';
import {setTeardown, runTeardown} from '../lifecycle.js';
import {app, esc, on, download} from '../ui/dom.js';
import {chrome, wireChrome, cycleTheme} from '../ui/chrome.js';
import {typographyPanel, wireTypography} from '../ui/typography.js';
import {iconArrowLeft, iconArrowRight, iconExternal, iconList, iconClose} from '../ui/icons.js';

/**
 * The API returns sanitized HTML generated from the canonical Markdown. The
 * small fallback below keeps locally mocked/legacy responses readable until
 * they receive the new field.
 *
 * lang="en" is load-bearing, not decoration — CSS hyphens:auto does nothing
 * without a language to hyphenate in, and justified text needs it.
 */
export function article(markdown, renderedHtml = '') {
  if (renderedHtml) {
    const body = /<h1\b/i.test(renderedHtml) ? renderedHtml : `<h1>Episode</h1>${renderedHtml}`;
    return `<article class="reader" id="episode" lang="en">${body}</article>`;
  }
  let heading = 'Episode';
  let subheading = '';
  const body = [];
  for (const line of markdown.replace(/\r/g, '').split('\n')) {
    if (line.startsWith('# ') && heading === 'Episode') heading = line.slice(2);
    else if (line.startsWith('## ') && !subheading) subheading = line.slice(3);
    else if (line.trim()) body.push(`<p>${esc(line)}</p>`);
  }
  return `<article class="reader" id="episode" lang="en"><h1>${esc(heading)}</h1>${subheading ? `<h2>${esc(subheading)}</h2>` : ''}${body.join('')}</article>`;
}

const readHash = (seriesId, episodeId) => `#/read/${encodeURIComponent(seriesId)}/${encodeURIComponent(episodeId)}`;

const navLink = (seriesId, episode, label, id) => episode
  ? `<a class="button secondary" id="${id}" href="${readHash(seriesId, episode.episodeId)}" title="${esc(episode.title)}">${label}</a>`
  : `<span class="button secondary disabled" id="${id}" aria-disabled="true">${label}</span>`;
const sleep = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));

function episodePicker(seriesId, episodes, episodeId) {
  const rows = episodes.map((episode, rowIndex) => {
    const current = episode.episodeId === episodeId;
    return `<a class="episode-picker-item${current ? ' current' : ''}" href="${readHash(seriesId, episode.episodeId)}"${current ? ' aria-current="page"' : ''}><span class="episode-picker-number">${rowIndex + 1}</span><span>${esc(episode.title || `Episode ${rowIndex + 1}`)}</span></a>`;
  }).join('');

  return `<dialog class="episode-picker" id="episode-picker" aria-labelledby="episode-picker-title"><div class="episode-picker-shell"><div class="episode-picker-header"><div><strong id="episode-picker-title">Episodes</strong><span class="muted">${episodes.length} total</span></div><form method="dialog"><button class="secondary episode-picker-close" aria-label="Close episode list" value="close">${iconClose()}</button></form></div><nav class="episode-picker-list" aria-label="Series episodes">${rows}</nav></div></dialog>`;
}

function editorDialog() {
  return `<dialog class="editor-dialog" id="editor-dialog" aria-labelledby="editor-title"><div class="editor-shell"><div class="editor-header"><strong id="editor-title">Edit translation</strong><form method="dialog"><button class="secondary" aria-label="Close editor">${iconClose()}</button></form></div><form id="editor-form"><textarea id="editor-text" rows="24" spellcheck="false" aria-label="Translated Markdown"></textarea><p id="editor-error" class="error hidden"></p><div class="toolbar editor-actions"><button class="secondary" type="button" id="editor-cancel">Cancel</button><button type="submit" id="editor-save">Save changes</button></div></form></div></dialog>`;
}

function translatingScreen(seriesId, position) {
  app.innerHTML = `${chrome()}<section class="translating"><div class="spinner" aria-hidden="true"></div><h1>Translation queued</h1><p class="muted">The worker is translating this episode. This page will refresh when the saved result arrives.</p><p class="muted" id="translating-elapsed">Waiting…</p><p class="muted">${esc(position)}</p><a class="button secondary" href="#/series/${encodeURIComponent(seriesId)}">${iconArrowLeft()} Episodes</a></section>`;
  wireChrome();
}

const formatElapsed = seconds =>
  seconds < 60 ? `Waiting… ${seconds}s` : `Waiting… ${Math.floor(seconds / 60)}m ${seconds % 60}s`;

async function waitForTranslation(seriesId, episodeId) {
  const start = Date.now();
  const deadline = start + 16 * 60 * 1000;
  while (Date.now() < deadline) {
    await sleep(2500);
    // Up to 16 minutes of polling used to sit behind static text with no
    // sign anything was happening. This element is gone the moment the user
    // navigates away, hence the optional-chained lookup instead of a stored
    // reference.
    document.querySelector('#translating-elapsed')?.replaceChildren(formatElapsed(Math.round((Date.now() - start) / 1000)));
    const episode = await api.getEpisode(seriesId, episodeId);
    if (episode.translatedText) return episode;
    const job = await api.getTranslationStatus(seriesId, episodeId);
    if (job.status === 'failed') throw new Error('Translation worker failed before saving an episode. Retry it from the episode list.');
  }
  throw new Error('Translation is still running. Reopen this episode later; it will not be submitted again.');
}


export async function reader(seriesId, episodeId, {force = false} = {}) {
  // Retranslate re-enters this function without a route change, so tear down
  // our own previous listeners here rather than relying only on the router.
  runTeardown();

  // Ordered list, cached for the page load — this is what makes prev/next
  // possible without a second full episode fetch per chapter opened.
  const episodes = sortByNumericOrder(await episodeList(seriesId));
  const index = episodes.findIndex(entry => entry.episodeId === episodeId);
  const previous = index > 0 ? episodes[index - 1] : null;
  const next = index >= 0 && index < episodes.length - 1 ? episodes[index + 1] : null;

  let episode = await api.getEpisode(seriesId, episodeId);
  if (!episode.translatedText || force) {
    await api.translateEpisode(seriesId, episodeId, {force});
    translatingScreen(seriesId, index >= 0 ? `${index + 1} / ${episodes.length}` : '');
    episode = await waitForTranslation(seriesId, episodeId);
    // getEpisode now returns the formatted title alongside the translation —
    // without passing it through, the cached episode list/picker keeps
    // showing the raw scraped title for the rest of the session even though
    // the badge correctly flips to "translated".
    markTranslated(seriesId, episodeId, episode.title);
  }
  await api.setProgress(seriesId, episodeId);

  const seriesHash = `#/series/${encodeURIComponent(seriesId)}`;
  const position = index >= 0 ? `${index + 1} / ${episodes.length}` : '';

  // New tab: reader stays on the translated page underneath, matching the
  // series page's "View on Kakuyomu" link. No new CSS grid-area assigned
  // yet (frontend CSS pass is in progress elsewhere) — it just wraps onto
  // its own row on the mobile reading-bar grid until that's styled in.
  const originalLink = `<a class="button secondary" id="original-link" href="https://kakuyomu.jp/works/${encodeURIComponent(seriesId)}/episodes/${encodeURIComponent(episodeId)}" target="_blank" rel="noopener noreferrer" title="Open this episode on Kakuyomu">Kakuyomu ${iconExternal()}</a>`;

  app.innerHTML = `${chrome()}<div class="progress" id="progress"></div>${article(episode.translatedText, episode.translatedHtml)}<p id="retranslate-error" class="error hidden"></p>${typographyPanel()}${episodePicker(seriesId, episodes, episodeId)}${editorDialog()}<nav class="reading-bar" id="reading-bar"><button class="secondary" id="episodes-toggle" aria-haspopup="dialog" aria-controls="episode-picker">${iconList()} Episodes</button>${navLink(seriesId, previous, `${iconArrowLeft()} Prev`, 'prev')}<span class="muted position">${position}</span>${navLink(seriesId, next, `Next ${iconArrowRight()}`, 'next')}<button class="secondary" id="prefs-toggle" aria-label="Reading preferences">Aa</button><button class="secondary" id="edit-translation">Edit</button><button class="secondary" id="retranslate">Retranslate</button><button class="secondary" id="download">.md</button>${originalLink}</nav>`;
  wireChrome();

  const panel = wireTypography();
  const picker = document.querySelector('#episode-picker');
  const currentPickerEpisode = picker?.querySelector('[aria-current="page"]');
  const editor = document.querySelector('#editor-dialog');
  document.body.dataset.reading = 'on';
  document.body.dataset.chrome = '';

  const progress = document.querySelector('#progress');
  const updateProgress = () => {
    const span = document.documentElement.scrollHeight - window.innerHeight;
    const ratio = span > 0 ? window.scrollY / span : 0;
    progress.style.width = `${Math.min(100, Math.max(0, ratio * 100))}%`;
  };

  const toggleChrome = () => {
    document.body.dataset.chrome = document.body.dataset.chrome === 'hidden' ? '' : 'hidden';
    if (document.body.dataset.chrome === 'hidden') panel.hide();
  };

  const go = target => { if (target) location.hash = readHash(seriesId, target.episodeId); };

  const onKey = event => {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.target.closest?.('input, select, textarea')) return;
    switch (event.key) {
      case 'ArrowLeft': go(previous); break;
      case 'ArrowRight': go(next); break;
      case 'm': toggleChrome(); break;
      case 't': cycleTheme(); break;
      case 'Escape':
        if (picker?.open) picker.close();
        else if (editor?.open) editor.close();
        else if (panel.isOpen()) panel.hide();
        else location.hash = seriesHash;
        break;
      default: return;
    }
  };

  const onArticleClick = event => {
    // A click that lands on a control, or that ends a text selection, is not a
    // request to hide the furniture.
    if (event.target.closest('a, button, input, select, label')) return;
    if (window.getSelection?.()?.toString()) return;
    toggleChrome();
  };

  document.querySelector('#episode').addEventListener('click', onArticleClick);
  addEventListener('keydown', onKey);
  addEventListener('scroll', updateProgress, {passive: true});
  updateProgress();

  on('#episodes-toggle', 'click', () => {
    if (!picker?.open) {
      picker.showModal();
      requestAnimationFrame(() => currentPickerEpisode?.scrollIntoView({block: 'center'}));
    }
  });
  picker?.addEventListener('click', event => {
    if (event.target === picker) picker.close();
  });
  editor?.addEventListener('click', event => {
    if (event.target === editor) editor.close();
  });
  on('#edit-translation', 'click', () => {
    const text = document.querySelector('#editor-text');
    const error = document.querySelector('#editor-error');
    if (!text || !editor) return;
    text.value = episode.translatedText;
    error?.classList.add('hidden');
    editor.showModal();
    text.focus();
  });
  on('#editor-cancel', 'click', () => editor?.close());
  on('#editor-form', 'submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const text = form.querySelector('#editor-text');
    const save = form.querySelector('#editor-save');
    const error = form.querySelector('#editor-error');
    const value = String(text.value || '');
    if (!value.trim()) {
      error.textContent = 'The translation cannot be empty.';
      error.classList.remove('hidden');
      return;
    }
    save.disabled = true;
    error.classList.add('hidden');
    try {
      const saved = await api.editEpisode(seriesId, episodeId, value);
      markTranslated(seriesId, episodeId, saved.title);
      editor.close();
      await reader(seriesId, episodeId);
    } catch (editError) {
      save.disabled = false;
      error.textContent = editError.message;
      error.classList.remove('hidden');
    }
  });
  on('#prefs-toggle', 'click', () => panel.toggle());
  on('#download', 'click', () => download(`${episodeId}.md`, new Blob([episode.translatedText], {type: 'text/markdown'})));

  on('#retranslate', 'click', async event => {
    const button = event.currentTarget;
    const errorEl = document.querySelector('#retranslate-error');
    // Retranslate overwrites whatever's there now — including a hand edit
    // from the Edit dialog, which the backend treats as canon once saved —
    // and spends real DeepSeek credits to do it. That's a more expensive
    // mistake than removing a series, so it gets at least the same confirm
    // step library.js already uses for that.
    if (button.dataset.confirmStep !== 'confirm') {
      button.dataset.confirmStep = 'confirm';
      button.textContent = 'Really retranslate?';
      button.classList.add('danger');
      const disarm = outerEvent => {
        if (outerEvent.target !== button) {
          delete button.dataset.confirmStep;
          button.textContent = 'Retranslate';
          button.classList.remove('danger');
          document.removeEventListener('click', disarm, true);
        }
      };
      document.addEventListener('click', disarm, true);
      return;
    }
    button.disabled = true;
    button.textContent = 'Retranslating…';
    button.classList.remove('danger');
    errorEl.classList.add('hidden');
    try {
      await reader(seriesId, episodeId, {force: true});
    } catch (error) {
      button.disabled = false;
      delete button.dataset.confirmStep;
      button.textContent = 'Retranslate';
      errorEl.textContent = error.message;
      errorEl.classList.remove('hidden');
    }
  });

  setTeardown(() => {
    if (picker?.open) picker.close();
    if (editor?.open) editor.close();
    removeEventListener('keydown', onKey);
    removeEventListener('scroll', updateProgress);
    delete document.body.dataset.reading;
    delete document.body.dataset.chrome;
  });
}
