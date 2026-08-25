import * as api from '../api.js';
import {app, on} from '../ui/dom.js';
import {chrome, wireChrome} from '../ui/chrome.js';
import {iconArrowLeft} from '../ui/icons.js';

const thinkingFields = (prefix, settings) => `<label>Max output tokens <input type="number" name="${prefix}MaxTokens" min="256" max="384000" value="${settings.max_output_tokens}"></label><label>Top-p <input type="number" name="${prefix}TopP" min="0" max="1" step="0.01" value="${settings.top_p}"></label><label><input type="checkbox" name="${prefix}Thinking" ${settings.thinking.enabled ? 'checked' : ''}> Enable thinking</label><label>Thinking budget <input type="number" name="${prefix}Budget" min="1024" max="128000" value="${settings.thinking.budget_tokens}"></label>`;

const readGroup = (form, prefix) => ({
  max_output_tokens: Number(form[`${prefix}MaxTokens`].value),
  top_p: Number(form[`${prefix}TopP`].value),
  thinking: {enabled: form[`${prefix}Thinking`].checked, budget_tokens: Number(form[`${prefix}Budget`].value)},
});

export async function settings() {
  const config = await api.getConfig();
  const auto = config.auto_translate;

  app.innerHTML = `${chrome()}<a href="#/">${iconArrowLeft()} Library</a><h1>Settings</h1><form id="config"><fieldset><legend>Model</legend><label>Model <select name="model"><option value="deepseek-v4-flash" ${config.deepseek.model === 'deepseek-v4-flash' ? 'selected' : ''}>deepseek-v4-flash</option><option value="deepseek-v4-pro" ${config.deepseek.model === 'deepseek-v4-pro' ? 'selected' : ''}>deepseek-v4-pro</option></select></label></fieldset><fieldset><legend>Episode translation</legend>${thinkingFields('episode', config.episode_translation)}</fieldset><fieldset><legend>Metadata translation</legend>${thinkingFields('meta', config.metadata_translation)}</fieldset><fieldset><legend>Background translation</legend><p class="muted">Off by default: episodes translate only when opened. Turning this on runs a bounded batch every few minutes until the backlog clears — real DeepSeek spend ahead of reading, not instead of it. The setting is global, not per series.</p><label><input type="checkbox" name="autoTranslateEnabled" ${auto.enabled ? 'checked' : ''}> Auto-translate new episodes in the background</label><label>Episodes per run <input type="number" name="autoTranslateBatch" min="1" max="5" value="${auto.batch_size}"></label></fieldset><div class="toolbar"><button>Save</button><span id="saved" class="muted hidden">Saved.</span></div></form>`;
  wireChrome();

  on('#config', 'submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const saved = document.querySelector('#saved');
    saved.classList.add('hidden');
    try {
      await api.patchConfig({
        model: form.model.value,
        episode_translation: readGroup(form, 'episode'),
        metadata_translation: readGroup(form, 'meta'),
        auto_translate: {enabled: form.autoTranslateEnabled.checked, batch_size: Number(form.autoTranslateBatch.value)},
      });
      saved.textContent = 'Saved.';
    } catch (error) {
      saved.textContent = error.message;
    }
    saved.classList.remove('hidden');
  });
}
