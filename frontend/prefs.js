// Reader preferences: one object, one localStorage key, applied as CSS custom
// properties. Before this existed the theme persisted and the font size did
// not — A+/A- wrote straight to documentElement.style and was lost on reload.

const KEY = 'kr.prefs';
const LEGACY_THEME_KEY = 'theme';

export const THEMES = ['auto', 'light', 'sepia', 'dark'];

export const FONT_STACKS = {
  serif: 'Literata, Georgia, serif',
  sans: 'system-ui, "Segoe UI", Helvetica, Arial, sans-serif',
};

export const DEFAULTS = {
  theme: 'auto',      // auto follows the OS until the reader picks a side
  fontScale: 1,       // multiplier on the stylesheet's base root size
  fontFamily: 'serif',
  lineHeight: 1.75,
  measure: 72,        // ch, the reader column width
  justify: false,
  paraStyle: 'spaced', // spaced | indented
};

let cache = null;

function migrateLegacy() {
  // Pre-module builds stored the theme alone, under a bare `theme` key, using
  // '' for light. Carry it across once rather than resetting a live reader.
  const legacy = localStorage.getItem(LEGACY_THEME_KEY);
  if (legacy === null) return {};
  localStorage.removeItem(LEGACY_THEME_KEY);
  return {theme: legacy === '' ? 'light' : legacy};
}

export function load() {
  if (cache) return cache;
  let stored = null;
  try {
    stored = JSON.parse(localStorage.getItem(KEY));
  } catch {
    stored = null; // corrupt entry: fall back to defaults rather than throwing on boot
  }
  cache = {...DEFAULTS, ...(stored || migrateLegacy())};
  return cache;
}

export function save(patch) {
  cache = {...load(), ...patch};
  try {
    localStorage.setItem(KEY, JSON.stringify(cache));
  } catch {
    // Private browsing or blocked site data. Preferences stay session-only,
    // which is degraded but not broken — never let this take down a render.
  }
  apply();
  return cache;
}

export function resolvedTheme(prefs = load()) {
  if (prefs.theme !== 'auto') return prefs.theme;
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function apply(prefs = load()) {
  const theme = resolvedTheme(prefs);
  // style.css keys light off a bare :root, so light is the empty attribute.
  document.body.dataset.theme = theme === 'light' ? '' : theme;
  document.body.dataset.justify = prefs.justify ? 'on' : '';

  const indented = prefs.paraStyle === 'indented';
  const root = document.documentElement;
  root.style.setProperty('--font-scale', String(prefs.fontScale));
  root.style.setProperty('--reader-font', FONT_STACKS[prefs.fontFamily] || FONT_STACKS.serif);
  root.style.setProperty('--reader-line-height', String(prefs.lineHeight));
  root.style.setProperty('--measure', `${prefs.measure}ch`);
  // Indented paragraphs are a book convention: no blank line between them,
  // the indent alone marks the break. Mixing both looks like a mistake.
  root.style.setProperty('--para-space', indented ? '0rem' : '1.25rem');
  root.style.setProperty('--para-indent', indented ? '1.5em' : '0');
}

/** Re-apply when the OS flips light/dark, but only while following it. */
export function watchSystemTheme() {
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if (load().theme === 'auto') apply();
  });
}
