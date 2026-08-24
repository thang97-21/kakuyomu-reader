// One function per backend route. Nothing else in the app should call fetch,
// so the auth header and error shape are decided in exactly one place.

async function request(path, options = {}) {
  const token = window.readerAuth?.token();
  const response = await fetch(`/api${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(token ? {Authorization: `Bearer ${token}`} : {}),
      ...(options.headers || {}),
    },
    ...options,
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail;
    const error = new Error(detail || `${response.status} ${response.statusText}`);
    // Callers need to tell a real 404 from an API Gateway timeout on a
    // translation that is still running server-side. See UI_PLAN.md §1.1.
    error.status = response.status;
    throw error;
  }
  return response;
}

const json = async (path, options) => (await request(path, options)).json();

export const listSeries = () => json('/series');
export const addSeries = url => json('/series', {method: 'POST', body: JSON.stringify({url})});
export const listEpisodes = seriesId => json(`/series/${seriesId}/episodes`);
export const getEpisode = (seriesId, episodeId) => json(`/episodes/${seriesId}/${episodeId}`);
export const translateEpisode = (seriesId, episodeId, {force = false} = {}) =>
  json(`/episodes/${seriesId}/${episodeId}/translate${force ? '?force=true' : ''}`, {method: 'POST'});
export const setProgress = (seriesId, lastReadEpisodeId) =>
  json(`/progress/${seriesId}`, {method: 'PATCH', body: JSON.stringify({lastReadEpisodeId})});
export const getConfig = () => json('/config');
export const patchConfig = body => json('/config', {method: 'PATCH', body: JSON.stringify(body)});
export const exportSeries = seriesId => request(`/series/${seriesId}/export`);

export {request};
