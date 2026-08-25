"""SQS worker for long-running episode translations, safely outside API Gateway."""
from __future__ import annotations

import json
import logging
from typing import Any

try:
    from app import _translate_episode, build_storage
except ModuleNotFoundError:
    from backend.app import _translate_episode, build_storage

logger = logging.getLogger(__name__)


def handler(event: dict[str, Any], context: Any) -> dict[str, int]:
    store = build_storage()
    processed = 0
    for record in event.get("Records", []):
        payload = json.loads(record["body"])
        series_id = payload["seriesId"]
        episode_id = payload["episodeId"]
        job_id = payload["jobId"]
        if not store.claim_translation_job(series_id, episode_id, job_id):
            continue
        try:
            _translate_episode(series_id, episode_id, store, force=bool(payload.get("force")))
        except Exception:
            store.fail_translation_job(series_id, episode_id, job_id)
            # The job record is the durable failure contract for the reader.
            # Re-raising would leave this FIFO group invisible for the full
            # visibility lease, then retry the same provider failure twice
            # more before finally reaching the DLQ. That is a queue stall,
            # not useful resilience. A reader can explicitly requeue a failed
            # episode once its configuration or source has been corrected.
            logger.exception("Translation job failed and was acknowledged: series=%s episode=%s job=%s", series_id, episode_id, job_id)
            processed += 1
            continue
        store.complete_translation_job(series_id, episode_id, job_id)
        processed += 1
    return {"processed": processed}
