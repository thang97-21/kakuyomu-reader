// The reading-preferences popover: the controls an EPUB reader is expected to
// have. Every one of these is a CSS custom property, so changing one repaints
// without re-rendering the episode — no scroll jump mid-chapter.

import * as prefs from '../prefs.js';
import {themeButton, cycleTheme, stepFontScale} from './chrome.js';

const selected = (value, option) => (value === option ? ' selected' : '');

export function typographyPanel() {
  const current = prefs.load();
  return `<div class="prefs-panel hidden" id="prefs-panel" role="dialog" aria-label="Reading preferences">
<div class="prefs-row"><span>Theme</span>${themeButton('reading-theme')}</div>
<div class="prefs-row"><span>Size</span><span class="toolbar"><button class="secondary" id="prefs-smaller">A−</button><button class="secondary" id="prefs-larger">A+</button></span></div>
<label>Typeface <select name="fontFamily"><option value="serif"${selected(current.fontFamily, 'serif')}>Serif</option><option value="sans"${selected(current.fontFamily, 'sans')}>Sans</option></select></label>
<label>Line height <input type="range" name="lineHeight" min="1.3" max="2.2" step="0.05" value="${current.lineHeight}"></label>
<label>Column width <input type="range" name="measure" min="45" max="100" step="1" value="${current.measure}"></label>
<label>Paragraphs <select name="paraStyle"><option value="spaced"${selected(current.paraStyle, 'spaced')}>Spaced</option><option value="indented"${selected(current.paraStyle, 'indented')}>Indented</option></select></label>
<label><input type="checkbox" name="justify"${current.justify ? ' checked' : ''}> Justify text</label>
<p class="muted">Justified text is hyphenated; without hyphenation it opens rivers of whitespace down the page.</p>
<div class="toolbar"><button class="secondary" id="prefs-reset">Reset to defaults</button></div>
</div>`;
}

export function wireTypography() {
  const panel = document.querySelector('#prefs-panel');
  if (!panel) return () => {};

  const rerender = () => {
    // Only the range/select values need syncing after a reset; the rest is CSS.
    const current = prefs.load();
    panel.querySelector('[name=fontFamily]').value = current.fontFamily;
    panel.querySelector('[name=lineHeight]').value = current.lineHeight;
    panel.querySelector('[name=measure]').value = current.measure;
    panel.querySelector('[name=paraStyle]').value = current.paraStyle;
    panel.querySelector('[name=justify]').checked = current.justify;
  };

  panel.addEventListener('input', event => {
    const field = event.target;
    if (field.name === 'lineHeight') prefs.save({lineHeight: Number(field.value)});
    else if (field.name === 'measure') prefs.save({measure: Number(field.value)});
    else if (field.name === 'fontFamily') prefs.save({fontFamily: field.value});
    else if (field.name === 'paraStyle') prefs.save({paraStyle: field.value});
    else if (field.name === 'justify') prefs.save({justify: field.checked});
  });

  panel.addEventListener('click', event => {
    const id = event.target.id;
    if (id === 'reading-theme') cycleTheme();
    else if (id === 'prefs-smaller') stepFontScale(-1);
    else if (id === 'prefs-larger') stepFontScale(1);
    else if (id === 'prefs-reset') { prefs.save({...prefs.DEFAULTS}); rerender(); }
  });

  return {
    toggle: () => panel.classList.toggle('hidden'),
    hide: () => panel.classList.add('hidden'),
    isOpen: () => !panel.classList.contains('hidden'),
  };
}
