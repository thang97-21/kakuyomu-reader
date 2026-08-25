from __future__ import annotations

import os
import json
import unittest
from unittest.mock import patch

from backend.storage import MemoryStorage
from backend.translation_queue import enqueue_translation
from backend.translation_worker import handler


class _Queue:
    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []

    def send_message(self, **kwargs: object) -> None:
        self.messages.append(kwargs)


class TranslationJobTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({"id": "series"})
        self.store.save_episode({"seriesId": "series", "episodeId": "episode", "order": 1, "title": "One", "rawText": "JP"})

    def test_duplicate_enqueue_reuses_the_same_job(self) -> None:
        queue = _Queue()
        with patch.dict(os.environ, {"TRANSLATION_QUEUE_URL": "https://queue.example"}), patch("backend.translation_queue._sqs_client", queue):
            first = enqueue_translation(self.store, "series", "episode", force=False)
            second = enqueue_translation(self.store, "series", "episode", force=False)

        self.assertEqual(first["jobId"], second["jobId"])
        self.assertEqual(len(queue.messages), 1)
        self.assertTrue(self.store.claim_translation_job("series", "episode", first["jobId"]))
        self.assertFalse(self.store.claim_translation_job("series", "episode", first["jobId"]))

    def test_failed_job_can_be_requeued_with_a_new_id(self) -> None:
        first, _ = self.store.create_translation_job("series", "episode", force=False)
        self.store.fail_translation_job("series", "episode", first["jobId"])
        second, created = self.store.create_translation_job("series", "episode", force=False)

        self.assertTrue(created)
        self.assertNotEqual(first["jobId"], second["jobId"])

    def test_worker_acknowledges_a_terminal_provider_failure(self) -> None:
        job, _ = self.store.create_translation_job("series", "episode", force=False)
        event = {"Records": [{"body": json.dumps({"seriesId": "series", "episodeId": "episode", "jobId": job["jobId"], "force": False})}]}

        with patch("backend.translation_worker.build_storage", return_value=self.store), patch("backend.translation_worker._translate_episode", side_effect=RuntimeError("provider produced no text")):
            result = handler(event, None)

        self.assertEqual(result, {"processed": 1})
        self.assertEqual(self.store.get_translation_job("series", "episode")["status"], "failed")


if __name__ == "__main__":
    unittest.main()
