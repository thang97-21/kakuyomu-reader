import {app, esc, on} from './ui/dom.js';
import {chrome, wireChrome} from './ui/chrome.js';
import {createRouter} from './router.js';
import * as prefs from './prefs.js';
import {library} from './views/library.js';
import {seriesPage} from './views/series.js';
import {reader} from './views/reader.js';
import {settings} from './views/settings.js';
import {releases} from './views/releases.js';

prefs.apply();
prefs.watchSystemTheme();

function signInScreen() {
  app.innerHTML = '<section><h1>Kakuyomu Reader</h1><p>Sign in with the personal Cognito account to open your library.</p><button id="signin">Sign in</button></section>';
  on('#signin', 'click', () => {
    window.readerAuth.login().catch(error => {
      app.innerHTML = `<p class="error">${esc(error.message)}</p>`;
    });
  });
}

function errorScreen(message) {
  app.innerHTML = `${chrome()}<p class="error">${esc(message)}</p>`;
  wireChrome();
}

const routes = [
  ['/', () => library()],
  ['/settings', () => settings()],
  ['/releases', () => releases()],
  ['/series/:seriesId/:chapterId?', ({seriesId, chapterId}) => seriesPage(seriesId, chapterId)],
  ['/read/:seriesId/:episodeId', ({seriesId, episodeId}) => reader(seriesId, episodeId)],
];

const router = createRouter(routes, {
  // Every route is behind the reader's Cognito session; resolving auth here
  // keeps each view free of the question.
  before: async () => {
    await window.READER_AUTH_READY;
    if (window.readerAuth?.token()) return true;
    signInScreen();
    return false;
  },
  notFound: hash => errorScreen(`No such page: ${hash}`),
  onError: error => errorScreen(error.message),
});

router.start();
