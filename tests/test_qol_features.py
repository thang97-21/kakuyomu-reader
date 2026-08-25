"""Coverage for this session's QoL pass: "continue reading" (list_series
progress enrichment), the stale-title-after-translate fix (get_episode's new
title field), and the two new on-demand actions (sync-now, translate-remaining)."""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from backend import app as reader_app
from backend.storage import MemoryStorage


class ListSeriesProgressTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({"id": "series", "titleEn": "Series"})
        self.store.save_episode({"seriesId": "series", "episodeId": "ep1", "order": 1, "title": "Ep 1", "rawText": "JP"})

    def test_series_with_no_progress_has_no_last_read_episode(self) -> None:
        result = reader_app.list_series(user="reader-1", store=self.store)
        self.assertIsNone(result["series"][0]["lastReadEpisodeId"])

    def test_series_with_progress_reports_the_last_read_episode(self) -> None:
        self.store.set_progress("reader-1", "series", "ep1")
        result = reader_app.list_series(user="reader-1", store=self.store)
        self.assertEqual(result["series"][0]["lastReadEpisodeId"], "ep1")

    def test_progress_is_scoped_to_the_requesting_user(self) -> None:
        self.store.set_progress("someone-else", "series", "ep1")
        result = reader_app.list_series(user="reader-1", store=self.store)
        self.assertIsNone(result["series"][0]["lastReadEpisodeId"])


class ListSeriesSynopsisRenderingTests(unittest.TestCase):
    """synopsisEn was always plain prose with real paragraph breaks — it just
    landed in the UI as one flat escaped <p>, collapsing every break, bold,
    and italic the translator wrote. list_series now renders it through the
    same markdown pipeline episode translations already use, computed fresh
    on every read so an already-translated series is fixed with no
    re-translation or migration needed."""
    def setUp(self) -> None:
        self.store = MemoryStorage()

    def test_blank_line_paragraphs_become_separate_p_tags(self) -> None:
        self.store.add_series({"id": "series", "titleEn": "Series", "synopsisEn": "First paragraph.\n\nSecond paragraph."})
        result = reader_app.list_series(user="reader-1", store=self.store)
        html = result["series"][0]["synopsisHtml"]
        self.assertEqual(html.count("<p>"), 2)
        self.assertIn("<p>First paragraph.</p>", html)
        self.assertIn("<p>Second paragraph.</p>", html)

    def test_bold_markdown_renders_as_strong(self) -> None:
        self.store.add_series({"id": "series", "titleEn": "Series", "synopsisEn": "A **bold** claim."})
        result = reader_app.list_series(user="reader-1", store=self.store)
        self.assertIn("<strong>bold</strong>", result["series"][0]["synopsisHtml"])

    def test_missing_synopsis_renders_to_empty_string_not_an_error(self) -> None:
        self.store.add_series({"id": "series", "titleEn": "Series"})
        result = reader_app.list_series(user="reader-1", store=self.store)
        self.assertEqual(result["series"][0]["synopsisHtml"], "")

    def test_raw_html_in_synopsis_is_stripped_not_executed(self) -> None:
        # Defense in depth: even though this field only ever comes from
        # DeepSeek or a manual edit, never third-party HTML, synopsisHtml is
        # injected as trusted innerHTML on the frontend — it must go through
        # the same sanitizer as episode content, not a lesser one.
        self.store.add_series({"id": "series", "titleEn": "Series", "synopsisEn": "Safe text. <script>alert(1)</script>"})
        result = reader_app.list_series(user="reader-1", store=self.store)
        self.assertNotIn("<script", result["series"][0]["synopsisHtml"])


class GetEpisodeTitleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({"id": "series", "titleEn": "Series"})

    def test_untranslated_episode_returns_the_raw_title(self) -> None:
        self.store.save_episode({"seriesId": "series", "episodeId": "ep1", "order": 1, "title": "第1話　Hello", "rawText": "JP"})
        result = reader_app.get_episode("series", "ep1", _="reader-1", store=self.store)
        self.assertEqual(result["title"], "第1話　Hello")

    def test_translated_episode_returns_the_formatted_title(self) -> None:
        self.store.save_episode({"seriesId": "series", "episodeId": "ep1", "order": 1, "title": "第1話　Hello", "rawText": "JP"})
        self.store.save_translation("series", "ep1", "## A Fine Beginning\n\nBody text.", "<h2>A Fine Beginning</h2><p>Body text.</p>")
        result = reader_app.get_episode("series", "ep1", _="reader-1", store=self.store)
        self.assertEqual(result["title"], "Episode 1 - A Fine Beginning")


class _FakeTranslator:
    def translate(self, system, prompt, *, max_output_tokens, top_p, thinking):
        if "<book_publication>" in prompt:
            result = {"catchphraseEn": "A translated hook", "introductionEn": "A translated blurb."}
            if "<title>" in prompt:
                result["titleEn"] = "Translated Book Title"
            return json.dumps(result)
        return json.dumps({"titleEn": "T", "authorEn": "A", "synopsisEn": "S"})


class SyncSeriesNowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({"id": "999", "titleEn": ""})
        self._translator_patch = patch.object(reader_app, "translator", lambda deepseek_config: _FakeTranslator())
        self._translator_patch.start()
        self.addCleanup(self._translator_patch.stop)

    def test_404s_for_an_untracked_series(self) -> None:
        with self.assertRaises(reader_app.HTTPException) as excinfo:
            reader_app.sync_series_now("nope", _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 404)

    def test_runs_the_same_discovery_sync_handler_uses_for_one_series(self) -> None:
        landing = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({
            "props": {"pageProps": {"__APOLLO_STATE__": {
                "Work:999": {"title": "T", "introduction": "S", "author": {"__ref": "UserAccount:1"}, "tableOfContentsV2": [], "lastEpisodePublishedAt": "2026-01-01T00:00:00Z"},
                "UserAccount:1": {"activityName": "A"},
            }}}
        }) + "</script>"
        with patch("backend.sync_handler.fetch", return_value=landing), patch("backend.sync_handler.sleep_between_requests"):
            result = reader_app.sync_series_now("999", _="reader-1", store=self.store)
        self.assertEqual(result, {"ingested": 0, "errors": []})
        self.assertIsNotNone(self.store.get_series("999")["lastSyncedAt"])


class _Queue:
    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []

    def send_message(self, **kwargs: object) -> None:
        self.messages.append(kwargs)


class TranslateRemainingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({"id": "series", "titleEn": "Series"})
        self.store.save_episode({"seriesId": "series", "episodeId": "ep1", "order": 1, "title": "One", "rawText": "JP"})
        self.store.save_episode({"seriesId": "series", "episodeId": "ep2", "order": 2, "title": "Two", "rawText": "JP"})
        self.store.save_translation("series", "ep1", "EN", "<p>EN</p>")

    def test_404s_for_an_untracked_series(self) -> None:
        with self.assertRaises(reader_app.HTTPException) as excinfo:
            reader_app.translate_remaining("nope", _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 404)

    def test_queues_only_the_untranslated_episodes_in_order(self) -> None:
        queue = _Queue()
        with patch.dict(os.environ, {"TRANSLATION_QUEUE_URL": "https://queue.example"}), patch("backend.translation_queue._sqs_client", queue):
            result = reader_app.translate_remaining("series", _="reader-1", store=self.store)
        self.assertEqual(result, {"queued": 1})
        self.assertEqual(len(queue.messages), 1)
        self.assertEqual(json.loads(queue.messages[0]["MessageBody"])["episodeId"], "ep2")

    def test_queue_not_configured_surfaces_as_503_not_a_silent_partial_result(self) -> None:
        with self.assertRaises(reader_app.HTTPException) as excinfo:
            reader_app.translate_remaining("series", _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 503)


class RefreshMetadataTests(unittest.TestCase):
    """POST /api/series/{id}/metadata/refresh — the manual override that's
    now the only way to retranslate title/author/synopsis once a series is
    past its first sync (backend/sync_handler.py's status == "pending" gate)."""
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({"id": "999", "status": "active", "titleEn": "Old Curated Title", "titleRaw": "Old Raw"})
        self._translator_patch = patch.object(reader_app, "translator", lambda deepseek_config: _FakeTranslator())
        self._translator_patch.start()
        self.addCleanup(self._translator_patch.stop)

    def _landing(self, title: str = "New Raw Title", author: str = "New Author", synopsis: str = "New synopsis.") -> str:
        return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({
            "props": {"pageProps": {"__APOLLO_STATE__": {
                "Work:999": {"title": title, "introduction": synopsis, "author": {"__ref": "UserAccount:1"}, "tableOfContentsV2": []},
                "UserAccount:1": {"activityName": author},
            }}}
        }) + "</script>"

    def test_404s_for_an_untracked_series(self) -> None:
        with self.assertRaises(reader_app.HTTPException) as excinfo:
            reader_app.refresh_metadata("nope", _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 404)

    def test_refetches_and_retranslates_regardless_of_prior_status(self) -> None:
        with patch("backend.app.fetch", return_value=self._landing()), patch("backend.app.sleep_between_requests"):
            result = reader_app.refresh_metadata("999", _="reader-1", store=self.store)
        self.assertEqual(result, {"ok": True})
        series = self.store.get_series("999")
        self.assertEqual(series["titleEn"], "T")  # _FakeTranslator's fixed output
        self.assertEqual(series["titleRaw"], "New Raw Title")

    def test_kakuyomu_unreachable_returns_502_not_a_silent_no_op(self) -> None:
        def broken_fetch(url):
            raise RuntimeError("network blip")
        with patch("backend.app.fetch", side_effect=broken_fetch), patch("backend.app.sleep_between_requests"):
            with self.assertRaises(reader_app.HTTPException) as excinfo:
                reader_app.refresh_metadata("999", _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 502)

    def test_discovery_failure_returns_502(self) -> None:
        with patch("backend.app.fetch", return_value="<html>no next data here</html>"), patch("backend.app.sleep_between_requests"):
            with self.assertRaises(reader_app.HTTPException) as excinfo:
                reader_app.refresh_metadata("999", _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 502)


class EditMetadataTests(unittest.TestCase):
    """PATCH /api/series/{id}/metadata — the manual, no-DeepSeek-call override.
    Mirrors edit_translation's hand-correction pattern for episode text."""
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({"id": "999", "status": "pending", "titleEn": "", "authorEn": "", "synopsisEn": ""})

    def test_404s_for_an_untracked_series(self) -> None:
        with self.assertRaises(reader_app.HTTPException) as excinfo:
            reader_app.edit_metadata("nope", reader_app.MetadataEdit(titleEn="X"), _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 404)

    def test_saves_the_edited_fields_verbatim_with_no_translator_call(self) -> None:
        def poison(*args, **kwargs):
            raise AssertionError("a manual metadata edit must never call the translator")
        with patch.object(reader_app, "translator", poison):
            result = reader_app.edit_metadata(
                "999",
                reader_app.MetadataEdit(titleEn="Hand-Fixed Title", authorEn="Hand-Fixed Author", synopsisEn="Hand-fixed synopsis."),
                _="reader-1", store=self.store,
            )
        self.assertEqual(result, {"ok": True})
        series = self.store.get_series("999")
        self.assertEqual(series["titleEn"], "Hand-Fixed Title")
        self.assertEqual(series["authorEn"], "Hand-Fixed Author")
        self.assertEqual(series["synopsisEn"], "Hand-fixed synopsis.")

    def test_marks_a_still_pending_series_active(self) -> None:
        # A manual edit is just as much "this series has real metadata now"
        # as an automatic first-sync translation would have been.
        reader_app.edit_metadata("999", reader_app.MetadataEdit(titleEn="Hand-Fixed Title"), _="reader-1", store=self.store)
        self.assertEqual(self.store.get_series("999")["status"], "active")

    def test_does_not_touch_the_raw_scraped_fields(self) -> None:
        self.store.series["999"]["titleRaw"] = "元のタイトル"
        reader_app.edit_metadata("999", reader_app.MetadataEdit(titleEn="Hand-Fixed Title"), _="reader-1", store=self.store)
        self.assertEqual(self.store.get_series("999")["titleRaw"], "元のタイトル")


class PublicationTranslationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({"id": "series", "titleEn": "Series"})
        self._translator_patch = patch.object(reader_app, "translator", lambda deepseek_config: _FakeTranslator())
        self._translator_patch.start()
        self.addCleanup(self._translator_patch.stop)

    def _publication(self, **overrides) -> dict:
        return {
            "isbn": "9784041177457",
            "titleRaw": "本のタイトル",
            "catchphraseRaw": "本のフック",
            "introductionRaw": "本の紹介文",
            "titleEn": None,
            "catchphraseEn": None,
            "introductionEn": None,
            **overrides,
        }

    def test_404s_for_an_untracked_series(self) -> None:
        with self.assertRaises(reader_app.HTTPException) as excinfo:
            reader_app.translate_publication("nope", _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 404)

    def test_404s_when_no_publication_is_recorded(self) -> None:
        with self.assertRaises(reader_app.HTTPException) as excinfo:
            reader_app.translate_publication("series", _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 404)

    def test_saves_both_translated_publication_fields(self) -> None:
        self.store.series["series"]["publication"] = self._publication()
        result = reader_app.translate_publication("series", _="reader-1", store=self.store)
        self.assertEqual(result, {"ok": True})
        publication = self.store.get_series("series")["publication"]
        self.assertEqual(publication["catchphraseEn"], "A translated hook")
        self.assertEqual(publication["introductionEn"], "A translated blurb.")
        self.assertTrue(publication["updatedAt"])

    def test_translates_title_too_when_it_was_never_reused_from_canon(self) -> None:
        self.store.series["series"]["publication"] = self._publication(titleEn=None)
        reader_app.translate_publication("series", _="reader-1", store=self.store)
        publication = self.store.get_series("series")["publication"]
        self.assertEqual(publication["titleEn"], "Translated Book Title")

    def test_never_overwrites_a_title_already_reused_from_canon(self) -> None:
        # sync_handler.py sets titleEn directly (no DeepSeek call) whenever the
        # book's raw title byte-matches the web novel's own — clicking
        # "Translate blurb" afterward must not let an independent retranslation
        # quietly drift away from that reused canon title.
        self.store.series["series"]["publication"] = self._publication(titleEn="I Got Involved with the Girl...")
        reader_app.translate_publication("series", _="reader-1", store=self.store)
        publication = self.store.get_series("series")["publication"]
        self.assertEqual(publication["titleEn"], "I Got Involved with the Girl...")

    def test_malformed_translation_json_returns_502(self) -> None:
        self.store.series["series"]["publication"] = self._publication()

        class BrokenTranslator:
            def translate(self, *args, **kwargs):
                return "not json"

        with patch.object(reader_app, "translator", lambda deepseek_config: BrokenTranslator()):
            with self.assertRaises(reader_app.HTTPException) as excinfo:
                reader_app.translate_publication("series", _="reader-1", store=self.store)
        self.assertEqual(excinfo.exception.status_code, 502)


if __name__ == "__main__":
    unittest.main()
