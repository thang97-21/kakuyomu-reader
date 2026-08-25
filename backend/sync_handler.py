"""EventBridge Scheduler entry point for the optional ingest sync
(IngestSyncFunction in template.yaml). Not behind API Gateway or Mangum —
Scheduler invokes Lambda directly with a plain event/context pair, same
shape as sweep_handler.py, which this deliberately mirrors.

Replaces userscript/kakuyomu-sync.user.js (retired): that script only ever
ran because a human had a matching Kakuyomu tab open — its own header
comment called this out as a deliberate design choice ("No unattended
polling"). This Lambda breaks that rule on purpose, on a schedule, whether
or not anyone is reading. See config.yaml's ingest_sync block for why that
stays opt-in rather than becoming the new default, same "pay/act only for
what you actually asked for" posture as auto_translate.

Discovery: one landing-page fetch per tracked series, via
kakuyomu_scraper.discover_series — parses the page's embedded Apollo cache
for the complete episode list, no TOC click, no headless browser, no manual
URL entry. That data is undocumented and could change shape without notice
(see discover_series's own docstring); a series that fails discovery this
run is skipped and logged, not retried harder — there is no fallback path.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

try:  # Lambda deploys backend/ as the package root.
    from app import _save_metadata, build_storage
    from config import effective_config
    from kakuyomu_scraper import discover_publication, discover_series, extract_episode, fetch, find_earliest_volume, sleep_between_requests
except ModuleNotFoundError:  # Repository-root tests retain normal package imports.
    from backend.app import _save_metadata, build_storage
    from backend.config import effective_config
    from backend.kakuyomu_scraper import discover_publication, discover_series, extract_episode, fetch, find_earliest_volume, sleep_between_requests

logger = logging.getLogger(__name__)


def _refresh_metadata_if_changed(series_id: str, discovered: dict[str, Any], series: dict[str, Any], store: Any) -> None:
    """First-sync-only. A series moves "pending" -> "active" the moment its
    metadata is saved once (Storage.update_series_metadata), so status is
    already the exact signal for "has this series ever been translated" —
    reusing it here means a series past its first sync never auto-retranslates
    again, no matter how much titleRaw drifts on Kakuyomu's own page. That's
    not just a cost guard (the DeepSeek call behind a metadata save is not
    cheap): a curated titleEn/synopsisEn can diverge from a literal retranslation
    on purpose, and a raw-text edit on Kakuyomu's end used to silently clobber
    it on the next scheduled tick. Re-translating after the first pass is now a
    deliberate, human-triggered action only — see app.py's POST .../metadata/refresh."""
    if series.get("status") != "pending":
        return
    if not discovered["titleRaw"]:
        logger.warning("Empty series metadata scraped for %s — Kakuyomu markup may have changed.", series_id)
        return
    unchanged = (
        discovered["titleRaw"] == series.get("titleRaw")
        and discovered["authorRaw"] == series.get("authorRaw")
        and discovered["synopsisRaw"] == series.get("synopsisRaw")
    )
    if unchanged:
        return
    _save_metadata(series_id, discovered["titleRaw"], discovered["authorRaw"], discovered["synopsisRaw"], store)


def _refresh_publication_if_changed(series_id: str, discovered: dict[str, Any], series: dict[str, Any], store: Any) -> None:
    """Fetch and persist book data only when Kakuyomu points at a new volume."""
    book_url = discovered.get("bookInformationUrl")
    if not discovered.get("hasPublication") or not book_url:
        return
    if book_url == (series.get("publication") or {}).get("url"):
        return

    try:
        publication_html = fetch(book_url)
    except Exception:
        logger.exception("Publication page fetch failed for series %s", series_id)
        return
    finally:
        sleep_between_requests()

    publication = discover_publication(publication_html)
    if publication is None:
        logger.warning("Publication discovery failed for series %s — skipping this run.", series_id)
        return

    # A print release sharing its web novel's exact raw title (byte for
    # byte) is the same work under the same name — reuse the already-curated
    # canon titleEn directly rather than letting a second, independent
    # DeepSeek call for the book jacket drift from it. A book retitled for
    # print (a spin-off, an anthology, a renamed edition) gets its own
    # translation instead, via the on-demand publication/translate route.
    if publication.get("titleRaw") == series.get("titleRaw"):
        publication["titleEn"] = series.get("titleEn")

    earliest = find_earliest_volume(publication)
    if earliest is not None:
        try:
            earliest_html = fetch(f"https://kakuyomu.jp/publication/entry/{earliest['isbn']}")
            earliest_full = discover_publication(earliest_html)
            if earliest_full is not None:
                publication["volumes"][-1] = {
                    key: earliest_full[key]
                    for key in ("isbn", "titleRaw", "coverImageUrl", "releasedAt", "priceTag")
                }
        except Exception:
            logger.exception("Volume 1 fetch failed for series %s — keeping the stub entry.", series_id)
        finally:
            sleep_between_requests()

    store.update_series_publication(series_id, {
        **publication,
        "url": book_url,
        "updatedAt": datetime.now(UTC).isoformat(),
    })


def sync_one_series(series: dict[str, Any], store: Any, *, batch_size: int) -> dict[str, Any]:
    """One series' worth of the scheduled sweep's body, pulled out so the
    "sync now" API route (app.py) can run it on demand for a single series
    without waiting for the next scheduled tick. `batch_size` is the caller's
    remaining new-episode budget for this call, not a per-series constant —
    the scheduled handler below shares one budget across every series in a
    run; a manual sync passes the config default for just the one."""
    try:
        landing_html = fetch(f"https://kakuyomu.jp/works/{series['id']}")
    except Exception:
        logger.exception("Landing page fetch failed for series %s", series["id"])
        return {"ingested": 0, "errors": []}
    finally:
        sleep_between_requests()

    discovered = discover_series(series["id"], landing_html)
    if discovered is None:
        logger.warning("Apollo-state discovery failed for series %s — skipping this run.", series["id"])
        return {"ingested": 0, "errors": []}

    # Deliberately asymmetric: metadata only auto-fires on a series' first-ever
    # sync (gated inside _refresh_metadata_if_changed), while publication
    # detection stays unconditional on every tick below — Kakuyomu's own
    # hasPublication flag is a cheap fact to check every time, and there's no
    # curated-translation-clobbering risk on the publication side the way
    # there is for titleEn/synopsisEn. Don't "fix" this into symmetry.
    _refresh_metadata_if_changed(series["id"], discovered, series, store)
    _refresh_publication_if_changed(series["id"], discovered, series, store)
    store.record_sync(series["id"], synced_at=datetime.now(UTC).isoformat(), kakuyomu_updated_at=discovered.get("lastEpisodePublishedAt"))

    known_ids = set(series.get("knownEpisodeIds") or [])
    new_episodes = [entry for entry in discovered["episodes"] if entry["episodeId"] not in known_ids]

    ingested = 0
    errors: list[str] = []
    for entry in new_episodes:
        if ingested >= batch_size:
            break
        episode_id = entry["episodeId"]
        episode_url = f"https://kakuyomu.jp/works/{series['id']}/episodes/{episode_id}"
        try:
            episode_html = fetch(episode_url)
            episode = extract_episode(episode_url, episode_html, order=entry["order"])
            episode["title"] = entry["title"] or episode["title"]
            episode["chapterRaw"] = entry["chapterRaw"]
            episode["publishedAt"] = entry["publishedAt"]
            if not episode["rawText"]:
                # Empty body: either the page structure moved, or — with
                # no paid session on this fetch — this is a Kakuyomu Plus
                # episode Kakuyomu's own server declined to render for an
                # anonymous request. Either way, never ingest a blank
                # chapter as if it were real content.
                logger.warning("Empty episode body extracted for %s — skipping.", episode_url)
                continue
            store.save_episode(episode)
            ingested += 1
        except Exception:
            logger.exception("Sync failed on %s", episode_url)
            errors.append(episode_url)
        finally:
            sleep_between_requests()

    return {"ingested": ingested, "errors": errors}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    store = build_storage()
    config = effective_config(store.get_config())
    ingest_sync = config["ingest_sync"]
    if not ingest_sync["enabled"]:
        return {"ingested": 0, "reason": "ingest_sync disabled"}

    batch_size = ingest_sync["batch_size"]
    ingested = 0
    errors: list[str] = []

    for series in store.list_series():
        if ingested >= batch_size:
            break
        result = sync_one_series(series, store, batch_size=batch_size - ingested)
        ingested += result["ingested"]
        errors.extend(result["errors"])

    return {"ingested": ingested, "errors": errors}
