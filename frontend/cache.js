// Per-page-load memo for the two list endpoints.
//
// This is not premature: backend/app.py:251 calls get_episode() for every row
// in list_episodes, so one episode-list fetch on a 118-episode series is 118 S3
// reads. The reader needs that list for prev/next navigation, and re-fetching
// it on every episode open would double the cost of reading a chapter.

import * as api from './api.js';

const series = {value: null};
const episodes = new Map();

function numericKey(value) {
  const direct = Number(value);
  if (Number.isFinite(direct)) return direct;
  const match = String(value ?? '').match(/\d+/);
  return match ? Number(match[0]) : Number.POSITIVE_INFINITY;
}

// Only match the episode's own 話 marker, never a chapter/part reference it
// merely makes (an episode titled "第一部　あとがき" — Chapter 1 Afterword —
// mentions chapter 1 but isn't episode 1). Matching 部/章 here used to tie it
// with the real episode 1 on semantic number and lose the id-string
// tiebreak, sorting the afterword first instead of last. Absent a 話 marker,
// Kakuyomu's actual scrape order (item.order) is trusted instead — chapters
// are ordered separately (series.js renders the API's chapters array as-is;
// backend/normalization.py already sequences it off raw scrape order, not a
// client-reconstructed guess).
const EPISODE_MARKERS = [/第\s*(\d+)\s*話/, /\bepisode\s*(\d+)\b/i];

function itemOrder(item) {
  const title = String(item.title ?? item.titleRaw ?? '');
  const [native, english] = EPISODE_MARKERS;
  const semantic = title.match(native) || title.match(english);
  return semantic ? Number(semantic[1]) : numericKey(item.order);
}

/** Stable numerical ordering for episode rows whose order may arrive as text. */
export function sortByNumericOrder(items) {
  return [...items].sort((left, right) => {
    const leftOrder = itemOrder(left);
    const rightOrder = itemOrder(right);
    if (leftOrder !== rightOrder) return leftOrder - rightOrder;
    const leftId = String(left.episodeId ?? left.chapterId ?? left.titleRaw ?? left.title ?? '');
    const rightId = String(right.episodeId ?? right.chapterId ?? right.titleRaw ?? right.title ?? '');
    return leftId < rightId ? -1 : leftId > rightId ? 1 : 0;
  });
}

export async function seriesList() {
  if (!series.value) series.value = (await api.listSeries()).series;
  return series.value;
}

export async function episodeList(seriesId) {
  if (!episodes.has(seriesId)) episodes.set(seriesId, sortByNumericOrder((await api.listEpisodes(seriesId)).episodes));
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
