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

// Only match a marker that denotes the item's *own* position, never a
// reference it merely makes to something else. An episode titled "第一部
// あとがき" (Chapter 1 Afterword) mentions chapter 1 but isn't episode 1 —
// matching 部/章 (or, post-translation, the English "Chapter"/"Part"
// keywords) there used to tie it with the real episode 1 on semantic number
// and lose the id-string tiebreak, sorting the afterword first instead of
// last. Episodes only get a semantic override from their own 話 marker;
// Kakuyomu's actual scrape order (item.order) is trusted otherwise — that's
// the real "Kakuyomu's own sorting" for anything that isn't itself numbered.
const MARKERS = {episode: [/第\s*(\d+)\s*話/, /\bepisode\s*(\d+)\b/i], chapter: [/第\s*(\d+)\s*[部章]/, /\b(?:chapter|part)\s*(\d+)\b/i]};

function itemOrder(item, kind) {
  const title = String(item.title ?? item.titleRaw ?? '');
  const [native, english] = MARKERS[kind];
  const semantic = title.match(native) || title.match(english);
  return semantic ? Number(semantic[1]) : numericKey(item.order);
}

/** Stable numerical ordering for API rows whose order may arrive as text.
 * `kind` picks which marker denotes an item's own number — 'episode' (話)
 * for episode rows, 'chapter' (部/章) for chapter cards — so one never
 * matches the other's reference to it. */
export function sortByNumericOrder(items, kind = 'episode') {
  return [...items].sort((left, right) => {
    const leftOrder = itemOrder(left, kind);
    const rightOrder = itemOrder(right, kind);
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
