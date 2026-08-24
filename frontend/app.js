const app = document.querySelector('#app');
const api = async (path, options = {}) => {
  const token = window.readerAuth?.token();
  const response = await fetch(`/api${path}`, {headers: {'Content-Type': 'application/json', ...(token ? {Authorization:`Bearer ${token}`} : {}), ...(options.headers || {})}, ...options});
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || `${response.status} ${response.statusText}`);
  return response;
};
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const chrome = () => `<header><a href="#/"><strong>Kakuyomu Reader</strong></a><div class="toolbar"><a class="secondary" href="#/settings">Settings</a><button class="secondary" id="theme">Theme</button><button class="secondary" id="smaller">A−</button><button class="secondary" id="larger">A+</button><button class="secondary" id="signout">Sign out</button></div></header>`;
function wireChrome() {
  document.querySelector('#theme')?.addEventListener('click', () => { const values=['','sepia','dark']; const index=values.indexOf(document.body.dataset.theme || ''); document.body.dataset.theme=values[(index+1)%values.length]; localStorage.theme=document.body.dataset.theme; });
  document.querySelector('#smaller')?.addEventListener('click', () => document.documentElement.style.fontSize=`${Math.max(14, parseInt(getComputedStyle(document.documentElement).fontSize)-1)}px`);
  document.querySelector('#larger')?.addEventListener('click', () => document.documentElement.style.fontSize=`${Math.min(26, parseInt(getComputedStyle(document.documentElement).fontSize)+1)}px`);
  document.querySelector('#signout')?.addEventListener('click', () => window.readerAuth.logout());
}
function article(markdown) {
  let h1='Episode', h2='', body=[];
  for (const line of markdown.replace(/\r/g,'').split('\n')) { if (line.startsWith('# ') && h1==='Episode') h1=line.slice(2); else if (line.startsWith('## ') && !h2) h2=line.slice(3); else if (line.trim()) body.push(`<p>${esc(line)}</p>`); }
  return `<article class="reader"><h1>${esc(h1)}</h1>${h2 ? `<h2>${esc(h2)}</h2>` : ''}${body.join('')}</article>`;
}
async function library() {
  const {series} = await (await api('/series')).json();
  const rows = series.map(s => `<a class="card" href="#/series/${s.id}"><h2>${esc(s.titleEn || 'Waiting for browser sync')}</h2><div>${esc(s.authorEn || 'Kakuyomu')}</div><p class="muted">${esc(s.synopsisEn || 'Open the work landing page in Kakuyomu to sync it.')}</p><span class="badge">${s.knownEpisodeIds.length} episodes</span></a>`).join('') || '<p class="muted">Nothing tracked yet.</p>';
  app.innerHTML = `${chrome()}<h1>Library</h1><form id="add" class="toolbar"><input required name="url" placeholder="https://kakuyomu.jp/works/..." aria-label="Kakuyomu series URL"><button>Add series</button></form><p id="add-error" class="error hidden"></p><section>${rows}</section>`;
  wireChrome();
  document.querySelector('#add').addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('button');
    const errorEl = document.querySelector('#add-error');
    button.disabled = true;
    errorEl.classList.add('hidden');
    try {
      await api('/series', {method:'POST', body:JSON.stringify({url:new FormData(form).get('url')})});
      location.hash = '#/';
      await library();
    } catch (error) {
      button.disabled = false;
      errorEl.textContent = error.message;
      errorEl.classList.remove('hidden');
    }
  });
}
async function seriesPage(seriesId, chapterId) {
  const {series} = await (await api('/series')).json(); const item=series.find(s => s.id===seriesId); if (!item) throw new Error('Series not found');
  const {episodes} = await (await api(`/series/${seriesId}/episodes`)).json(); const selected=chapterId ? episodes.filter(e => e.chapterRaw===decodeURIComponent(chapterId)) : episodes;
  const folders = !chapterId && item.chapters ? `<section>${item.chapters.map(c => `<a class="card" href="#/series/${seriesId}/${encodeURIComponent(c.chapterId)}"><h2>${esc(c.titleRaw)}</h2><span class="badge">${c.episodeIds.length} episodes</span></a>`).join('')}</section>` : `<section>${selected.map(e => `<a class="episode" href="#/read/${seriesId}/${e.episodeId}">${esc(e.title)} <span class="badge">${e.translated?'translated':'translate on read'}</span>${e.publishedAt?` <span class="muted">${new Date(e.publishedAt).toLocaleDateString()}</span>`:''}</a>`).join('') || '<p class="muted">Awaiting browser sync.</p>'}</section>`;
  const status = episodes.length ? `<p class="muted">Translation status: ${episodes.filter(e => e.translated).length} of ${episodes.length} episodes translated</p>` : '';
  app.innerHTML = `${chrome()}<a href="#/">← Library</a><h1>${esc(item.titleEn || 'Waiting for metadata')}</h1><p>${esc(item.authorEn)}<br>${esc(item.synopsisEn)}</p>${status}<button id="export">Download translated</button>${folders}`;
  wireChrome(); document.querySelector('#export').addEventListener('click', async () => { const r=await api(`/series/${seriesId}/export`); const a=document.createElement('a'); a.href=URL.createObjectURL(await r.blob()); a.download=`${seriesId}-translated.zip`; a.click(); });
}
async function settings() {
  const c = await (await api('/config')).json();
  const et = c.episode_translation, mt = c.metadata_translation, at = c.auto_translate;
  app.innerHTML = `${chrome()}<a href="#/">← Library</a><h1>Settings</h1><form id="config"><fieldset><legend>Model</legend><label>Model <select name="model"><option value="deepseek-v4-flash" ${c.deepseek.model==='deepseek-v4-flash'?'selected':''}>deepseek-v4-flash</option><option value="deepseek-v4-pro" ${c.deepseek.model==='deepseek-v4-pro'?'selected':''}>deepseek-v4-pro</option></select></label></fieldset><fieldset><legend>Episode translation</legend><label>Max output tokens <input type="number" name="episodeMaxTokens" min="256" max="384000" value="${et.max_output_tokens}"></label><label>Top-p <input type="number" name="episodeTopP" min="0" max="1" step="0.01" value="${et.top_p}"></label><label><input type="checkbox" name="episodeThinking" ${et.thinking.enabled?'checked':''}> Enable thinking</label><label>Thinking budget <input type="number" name="episodeBudget" min="1024" max="128000" value="${et.thinking.budget_tokens}"></label></fieldset><fieldset><legend>Metadata translation</legend><label>Max output tokens <input type="number" name="metaMaxTokens" min="256" max="384000" value="${mt.max_output_tokens}"></label><label>Top-p <input type="number" name="metaTopP" min="0" max="1" step="0.01" value="${mt.top_p}"></label><label><input type="checkbox" name="metaThinking" ${mt.thinking.enabled?'checked':''}> Enable thinking</label><label>Thinking budget <input type="number" name="metaBudget" min="1024" max="128000" value="${mt.thinking.budget_tokens}"></label></fieldset><fieldset><legend>Background translation</legend><p class="muted">Off by default: episodes translate only when opened. Turning this on runs a bounded batch every few minutes until the backlog clears — real DeepSeek spend ahead of reading, not instead of it.</p><label><input type="checkbox" name="autoTranslateEnabled" ${at.enabled?'checked':''}> Auto-translate new episodes in the background</label><label>Episodes per run <input type="number" name="autoTranslateBatch" min="1" max="5" value="${at.batch_size}"></label></fieldset><div class="toolbar"><button>Save</button><span id="saved" class="muted hidden">Saved.</span></div></form>`;
  wireChrome();
  document.querySelector('#config').addEventListener('submit', async event => {
    event.preventDefault();
    const f = event.currentTarget;
    const saved = document.querySelector('#saved');
    saved.classList.add('hidden');
    try {
      await api('/config', {method:'PATCH', body: JSON.stringify({
        model: f.model.value,
        episode_translation: {max_output_tokens:Number(f.episodeMaxTokens.value), top_p:Number(f.episodeTopP.value), thinking:{enabled:f.episodeThinking.checked, budget_tokens:Number(f.episodeBudget.value)}},
        metadata_translation: {max_output_tokens:Number(f.metaMaxTokens.value), top_p:Number(f.metaTopP.value), thinking:{enabled:f.metaThinking.checked, budget_tokens:Number(f.metaBudget.value)}},
        auto_translate: {enabled:f.autoTranslateEnabled.checked, batch_size:Number(f.autoTranslateBatch.value)},
      })});
      saved.textContent = 'Saved.';
      saved.classList.remove('hidden');
    } catch (error) {
      saved.textContent = error.message;
      saved.classList.remove('hidden');
    }
  });
}
async function reader(seriesId, episodeId) {
  let episode=await (await api(`/episodes/${seriesId}/${episodeId}`)).json(); if (!episode.translatedText) episode=await (await api(`/episodes/${seriesId}/${episodeId}/translate`, {method:'POST'})).json();
  await api(`/progress/${seriesId}`, {method:'PATCH', body:JSON.stringify({lastReadEpisodeId:episodeId})});
  app.innerHTML=`${chrome()}<div class="toolbar"><a href="#/series/${seriesId}">← Episodes</a><button id="retranslate" class="secondary">Retranslate</button><button id="download" class="secondary">Download .md</button></div><p id="retranslate-error" class="error hidden"></p>${article(episode.translatedText)}`;
  wireChrome();
  document.querySelector('#download').addEventListener('click', () => { const a=document.createElement('a'); a.href=URL.createObjectURL(new Blob([episode.translatedText], {type:'text/markdown'})); a.download=`${episodeId}.md`; a.click(); });
  document.querySelector('#retranslate').addEventListener('click', async event => {
    const button = event.currentTarget;
    const errorEl = document.querySelector('#retranslate-error');
    button.disabled = true;
    button.textContent = 'Retranslating…';
    errorEl.classList.add('hidden');
    try {
      await api(`/episodes/${seriesId}/${episodeId}/translate?force=true`, {method:'POST'});
      await reader(seriesId, episodeId);
    } catch (error) {
      button.disabled = false;
      button.textContent = 'Retranslate';
      errorEl.textContent = error.message;
      errorEl.classList.remove('hidden');
    }
  });
}
async function render() { try { await window.READER_AUTH_READY; if (!window.readerAuth?.token()) { app.innerHTML=`<section><h1>Kakuyomu Reader</h1><p>Sign in with the personal Cognito account to open your library.</p><button id="signin">Sign in</button></section>`; document.querySelector('#signin').addEventListener('click', () => window.readerAuth.login().catch(error => { app.innerHTML=`<p class="error">${esc(error.message)}</p>`; })); return; } const parts=(location.hash || '#/').slice(2).split('/').filter(Boolean); if (!parts.length) return library(); if (parts[0]==='series') return seriesPage(parts[1], parts[2]); if (parts[0]==='read') return reader(parts[1], parts[2]); if (parts[0]==='settings') return settings(); } catch (error) { app.innerHTML=`${chrome()}<p class="error">${esc(error.message)}</p>`; wireChrome(); } }
document.body.dataset.theme=localStorage.theme || ''; addEventListener('hashchange', render); render();
