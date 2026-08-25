"""Durable hand-off for reader-triggered translation work."""
from __future__ import annotations

import json
import os
from typing import Any

_sqs_client: Any | None = None


def _queue_client() -> Any:
    global _sqs_client
    if _sqs_client is None:
        import boto3
        _sqs_client = boto3.client("sqs")
    return _sqs_client


def enqueue_translation(store: Any, series_id: str, episode_id: str, *, force: bool) -> dict[str, Any]:
    """Create one durable job, then hand it to the series-ordered FIFO queue."""
    job, created = store.create_translation_job(series_id, episode_id, force=force)
    if not created:
        return job

    queue_url = os.environ.get("TRANSLATION_QUEUE_URL")
    if not queue_url:
        store.fail_translation_job(series_id, episode_id, job["jobId"])
        raise RuntimeError("Translation queue is not configured")
    try:
        _queue_client().send_message(
            QueueUrl=queue_url,
            MessageBody=json.dumps({"seriesId": series_id, "episodeId": episode_id, "jobId": job["jobId"], "force": force}),
            MessageGroupId=series_id,
            MessageDeduplicationId=job["jobId"],
        )
    except Exception:
        store.fail_translation_job(series_id, episode_id, job["jobId"])
        raise
    return job
