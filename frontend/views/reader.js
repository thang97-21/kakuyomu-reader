import * as api from '../api.js';
import {episodeList, markTranslated} from '../cache.js';
import {setTeardown, runTeardown} from '../lifecycle.js';
import {app, esc, on, download} from '../ui/dom.js';
import {chrome, wireChrome, cycleTheme} from '../ui/chrome.js';
import {typographyPanel, wireTypography} from '../ui/typography.js';

/**
 * The translated Markdown is a narrow, known shape: an optional '# ' work
 * title, an optional '## ' episode title, then prose. A full Markdown parser
 * would be a dependency bought for nothing.
 *
 * lang="en" is load-bearing, not decoration — CSS hyphens:auto does nothing
 * without a language to hyphenate in, and justified text needs it.
 */
export function article(markdown) {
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
  : `<span class="button secondary disabled" aria-disabled="true">${label}</span>`;

export async function reader(seriesId, episodeId) {
  // Retranslate re-enters this function without a route change, so tear down
  // our own previous listeners here rather than relying only on the router.
  runTeardown();

  // Ordered list, cached for the page load — this is what makes prev/next
  // possible without a second full episode fetch per chapter opened.
  const episodes = await episodeList(seriesId);
  const index = episodes.findIndex(entry => entry.episodeId === episodeId);
  const previous = index > 0 ? episodes[index - 1] : null;
  const next = index >= 0 && index < episodes.length - 1 ? episodes[index + 1] : null;

  let episode = await api.getEpisode(seriesId, episodeId);
  if (!episode.translatedText) {
    episode = await api.translateEpisode(seriesId, episodeId);
    markTranslated(seriesId, episodeId);
  }
  await api.setProgress(seriesId, episodeId);

  const seriesHash = `#/series/${encodeURIComponent(seriesId)}`;
  const position = index >= 0 ? `${index + 1} / ${episodes.length}` : '';

  app.innerHTML = `${chrome()}<div class="progress" id="progress"></div>${article(episode.translatedText)}<p id="retranslate-error" class="error hidden"></p>${typographyPanel()}<nav class="reading-bar" id="reading-bar"><a class="button secondary" href="${seriesHash}">☰ Episodes</a>${navLink(seriesId, previous, '← Prev', 'prev')}<span class="muted position">${position}</span>${navLink(seriesId, next, 'Next →', 'next')}<button class="secondary" id="prefs-toggle" aria-label="Reading preferences">Aa</button><button class="secondary" id="retranslate">Retranslate</button><button class="secondary" id="download">.md</button></nav>`;
  wireChrome();

  const panel = wireTypography();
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
      case 'Escape': if (panel.isOpen()) panel.hide(); else location.hash = seriesHash; break;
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

  on('#prefs-toggle', 'click', () => panel.toggle());
  on('#download', 'click', () => download(`${episodeId}.md`, new Blob([episode.translatedText], {type: 'text/markdown'})));

  on('#retranslate', 'click', async event => {
    const button = event.currentTarget;
    const errorEl = document.querySelector('#retranslate-error');
    button.disabled = true;
    button.textContent = 'Retranslating…';
    errorEl.classList.add('hidden');
    try {
      await api.translateEpisode(seriesId, episodeId, {force: true});
      await reader(seriesId, episodeId);
    } catch (error) {
      button.disabled = false;
      button.textContent = 'Retranslate';
      errorEl.textContent = error.message;
      errorEl.classList.remove('hidden');
    }
  });

  setTeardown(() => {
    removeEventListener('keydown', onKey);
    removeEventListener('scroll', updateProgress);
    delete document.body.dataset.reading;
    delete document.body.dataset.chrome;
  });
}
