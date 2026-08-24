// Per-page-load memo for the two list endpoints.
//
// This is not premature: backend/app.py:251 calls get_episode() for every row
// in list_episodes, so one episode-list fetch on a 118-episode series is 118 S3
// reads. The reader needs that list for prev/next navigation, and re-fetching
// it on every episode open would double the cost of reading a chapter.

import * as api from './api.js';

const series = {value: null};
const episodes = new Map();

export async function seriesList() {
  if (!series.value) series.value = (await api.listSeries()).series;
  return series.value;
}

export async function episodeList(seriesId) {
  if (!episodes.has(seriesId)) episodes.set(seriesId, (await api.listEpisodes(seriesId)).episodes);
  return episodes.get(seriesId);
}

export function invalidateSeries() {
  series.value = null;
}

export function invalidateEpisodes(seriesId) {
  episodes.delete(seriesId);
}

/** A fresh translation changes one flag; drop the whole list only if absent. */
export function markTranslated(seriesId, episodeId, title) {
  const row = episodes.get(seriesId)?.find(episode => episode.episodeId === episodeId);
  if (!row) return;
  row.translated = true;
  if (title) row.title = title;
}
