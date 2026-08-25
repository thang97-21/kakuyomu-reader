import {on} from './dom.js';
import * as prefs from '../prefs.js';
import {iconAuto, iconSun, iconBook, iconMoon} from './icons.js';

// The old control was a three-way cycle on a button labelled "Theme", which
// told you nothing about which theme you were in. This one names its state.
// The unicode glyphs it briefly carried (◐ ☀ ◑ ☾) rendered as four
// different levels of legible depending on the platform's font — inline SVG
// doesn't have that problem.
const THEME_ICONS = {auto: iconAuto, light: iconSun, sepia: iconBook, dark: iconMoon};
const THEME_NAMES = {auto: 'Auto', light: 'Light', sepia: 'Sepia', dark: 'Dark'};
const THEME_LABELS = Object.fromEntries(
  Object.keys(THEME_NAMES).map(theme => [theme, `${THEME_ICONS[theme]()} ${THEME_NAMES[theme]}`])
);

// The stylesheet's base root size is 18px; these bounds reproduce the old
// 14px-26px clamp as a scale factor, which is what actually persists now.
const MIN_SCALE = 14 / 18;
const MAX_SCALE = 26 / 18;
const STEP = 1 / 18;

export const themeLabel = () => THEME_LABELS[prefs.load().theme] || THEME_LABELS.auto;

export const themeButton = (id = 'theme') =>
  `<button class="secondary" id="${id}" aria-label="Colour theme: ${prefs.load().theme}">${themeLabel()}</button>`;

export const chrome = () => `<header><a class="brand" href="#/" aria-label="Kakuyomu Reader home"><img class="brand-logo" src="logo.png" alt=""></a><div class="toolbar"><a class="button secondary" href="#/settings">Settings</a><a class="button secondary" href="#/releases">Releases</a>${themeButton()}<button class="secondary" id="smaller">A−</button><button class="secondary" id="larger">A+</button><button class="secondary" id="signout">Sign out</button></div></header>`;

export function cycleTheme() {
  const next = prefs.THEMES[(prefs.THEMES.indexOf(prefs.load().theme) + 1) % prefs.THEMES.length];
  prefs.save({theme: next});
  for (const button of document.querySelectorAll('#theme, #reading-theme')) {
    // themeLabel() carries an inline <svg> now, not plain text — textContent
    // would print the markup itself instead of rendering it.
    button.innerHTML = themeLabel();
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
