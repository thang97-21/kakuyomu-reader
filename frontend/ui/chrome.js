import {on} from './dom.js';
import * as prefs from '../prefs.js';

// The old control was a three-way cycle on a button labelled "Theme", which
// told you nothing about which theme you were in. This one names its state.
const THEME_LABELS = {auto: '◐ Auto', light: '☀ Light', sepia: '◑ Sepia', dark: '☾ Dark'};

// The stylesheet's base root size is 18px; these bounds reproduce the old
// 14px-26px clamp as a scale factor, which is what actually persists now.
const MIN_SCALE = 14 / 18;
const MAX_SCALE = 26 / 18;
const STEP = 1 / 18;

export const themeLabel = () => THEME_LABELS[prefs.load().theme] || THEME_LABELS.auto;

export const themeButton = (id = 'theme') =>
  `<button class="secondary" id="${id}" aria-label="Colour theme: ${prefs.load().theme}">${themeLabel()}</button>`;

export const chrome = () => `<header><a href="#/"><strong>Kakuyomu Reader</strong></a><div class="toolbar"><a class="secondary" href="#/settings">Settings</a>${themeButton()}<button class="secondary" id="smaller">A−</button><button class="secondary" id="larger">A+</button><button class="secondary" id="signout">Sign out</button></div></header>`;

export function cycleTheme() {
  const next = prefs.THEMES[(prefs.THEMES.indexOf(prefs.load().theme) + 1) % prefs.THEMES.length];
  prefs.save({theme: next});
  for (const button of document.querySelectorAll('#theme, #reading-theme')) {
    button.textContent = themeLabel();
    button.setAttribute('aria-label', `Colour theme: ${next}`);
  }
  return next;
}

export function stepFontScale(direction) {
  const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, prefs.load().fontScale + direction * STEP));
  prefs.save({fontScale: Number(scale.toFixed(4))});
  return scale;
}

export function wireChrome() {
  on('#theme', 'click', cycleTheme);
  on('#smaller', 'click', () => stepFontScale(-1));
  on('#larger', 'click', () => stepFontScale(1));
  on('#signout', 'click', () => window.readerAuth.logout());
}
