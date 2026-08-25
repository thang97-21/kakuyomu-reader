"""EventBridge Scheduler entry point for the optional background-translation
sweep (SweepFunction in template.yaml). Not behind API Gateway or Mangum —
Scheduler invokes Lambda directly with a plain event/context pair, so this is
a bare handler, not a FastAPI route.

Fires every 5 minutes unconditionally; auto_translate.enabled is a live config
read, not the schedule's own state, so toggling it from Settings is a plain
PATCH /api/config write instead of a scheduler:UpdateSchedule call. Disabled
is therefore one cheap DynamoDB read and nothing else — no DeepSeek spend, no
S3 traffic. That's what keeps "pay only for what you click to read" the actual
default rather than a documented intention.
"""
from __future__ import annotations

import logging
from typing import Any

try:  # Lambda deploys backend/ as the package root.
    from app import _translate_episode, build_storage
    from config import effective_config
    from translation_queue import enqueue_translation
except ModuleNotFoundError:  # Repository-root tests retain normal package imports.
    from backend.app import _translate_episode, build_storage
    from backend.config import effective_config
    from backend.translation_queue import enqueue_translation

logger = logging.getLogger(__name__)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    store = build_storage()
    config = effective_config(store.get_config())
    auto_translate = config["auto_translate"]
    if not auto_translate["enabled"]:
        return {"translated": 0, "reason": "auto_translate disabled"}

    batch_size = auto_translate["batch_size"]
    translated = 0
    for series in store.list_series():
        if translated >= batch_size:
            break
        # list_episodes is already oldest-first (sorted by order); has_translation
        # is a cheap HEAD, not a body fetch, so scanning past an already-translated
        # prefix every run stays fast even as that prefix grows.
        for summary in store.list_episodes(series["id"]):
            if translated >= batch_size:
                break
            episode_id = summary["episodeId"]
            if store.has_translation(series["id"], episode_id):
                continue
            try:
                enqueue_translation(store, series["id"], episode_id, force=False)
                translated += 1
            except Exception:
                # One bad episode (malformed source, transient DeepSeek error)
                # must not sink the rest of this run's batch or the next
                # scheduled invocation five minutes from now.
                logger.exception("Sweep failed to translate %s/%s", series["id"], episode_id)
    return {"translated": translated}
