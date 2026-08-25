/** Small stroke-based icon set, hand-authored to replace the unicode dingbats
 * (☾ ☀ ◐ ◑ ☰ × ← → ↗) that used to carry the toolbar — those render
 * inconsistently across platform fonts (weight, baseline, whether the glyph
 * even exists) where a shared SVG language doesn't. Each icon is 1em square
 * so it scales with the button's own font-size, and uses stroke="currentColor"
 * so it always matches the button's text colour across every theme without
 * separate light/dark/sepia variants. No external font or icon-library
 * dependency — this app has no build step, so anything it uses has to be
 * either inlined or fetched, and inlined is both smaller and offline-safe. */

const icon = paths =>
  `<svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${paths}</svg>`;

export const iconSun = () => icon('<circle cx="12" cy="12" r="4"/><path d="M12 2v2.5M12 19.5V22M4.2 4.2l1.8 1.8M18 18l1.8 1.8M2 12h2.5M19.5 12H22M4.2 19.8 6 18M18 6l1.8-1.8"/>');

export const iconMoon = () => icon('<path d="M20.5 14.7A8.5 8.5 0 1 1 9.3 3.5a7 7 0 0 0 11.2 11.2Z"/>');

// Filled half-circle inside an outline ring reads as "auto/mixed" without
// borrowing the sun or moon glyph, so it can't be mistaken for either state.
export const iconAuto = () => icon('<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18Z" fill="currentColor" stroke="none"/>');

// Open book for the sepia/"old paper" theme, distinct from the plain circle
// states so all four theme icons are silhouette-distinguishable at a glance.
export const iconBook = () => icon('<path d="M12 6.5C10.5 5 8 4.2 4.8 4a.8.8 0 0 0-.8.8v13a.7.7 0 0 0 .75.7c3 .1 5.5.9 7.25 2.5V6.5Z"/><path d="M12 6.5C13.5 5 16 4.2 19.2 4a.8.8 0 0 1 .8.8v13a.7.7 0 0 1-.75.7c-3 .1-5.5.9-7.25 2.5V6.5Z"/>');

export const iconArrowLeft = () => icon('<path d="M19 12H5M11 18l-6-6 6-6"/>');

export const iconArrowRight = () => icon('<path d="M5 12h14M13 6l6 6-6 6"/>');

export const iconExternal = () => icon('<path d="M14 4h6v6M20 4 10 14M19 13.5v5A1.5 1.5 0 0 1 17.5 20h-11A1.5 1.5 0 0 1 5 18.5v-11A1.5 1.5 0 0 1 6.5 6H12"/>');

export const iconList = () => icon('<path d="M4 6h16M4 12h16M4 18h16"/>');

export const iconClose = () => icon('<path d="M6 6l12 12M18 6 6 18"/>');
