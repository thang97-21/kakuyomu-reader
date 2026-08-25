"""Orchestration tests for backend/sync_handler.py against MemoryStorage.
Network (kakuyomu_scraper.fetch) and the DeepSeek translator (app.translator)
are both faked — no live HTTP, no provider spend, no sleeping through the
real crawl delay.

Landing-page stubs here are synthetic-but-structurally-valid __NEXT_DATA__
payloads, built to match the real Apollo cache shape confirmed live against
kakuyomu.jp (see tests/test_kakuyomu_scraper.py's DiscoverSeriesTests, which
tests the parser itself against a real trimmed capture). This file tests
control flow — batching, dedup, telemetry — not markup fidelity.

There is no registry fallback to test: a series that fails discovery is
skipped and logged, full stop. See test_discovery_failure_skips_the_series."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from backend import app as app_module
from backend import sync_handler
from backend.storage import MemoryStorage

EPISODE_HTML = """
<p class="widget-episodeTitle">{title}</p>
<div class="widget-episodeBody js-episode-body">
<p id="p1">Body for {title}.</p>
</div>
"""


def next_data_landing_html(work_id: str, title: str, author: str, synopsis: str, chapters: list[tuple[str, list[tuple[str, str, str]]]], *, last_episode_published_at: str | None = None, has_publication: bool = False, book_information_url: str | None = None) -> str:
    """chapters: [(chapter_title, [(episode_id, episode_title, published_at), ...]), ...]"""
    apollo: dict = {
        f"Work:{work_id}": {
            "title": title,
            "introduction": synopsis,
            "author": {"__ref": "UserAccount:1"},
            "tableOfContentsV2": [],
            "lastEpisodePublishedAt": last_episode_published_at,
            "hasPublication": has_publication,
            "bookInformationUrl": book_information_url,
        },
        "UserAccount:1": {"activityName": author},
    }
    for index, (chapter_title, episodes) in enumerate(chapters):
        toc_key = f"TableOfContentsChapter:{index}"
        chapter_key = f"Chapter:{index}"
        apollo[f"Work:{work_id}"]["tableOfContentsV2"].append({"__ref": toc_key})
        apollo[chapter_key] = {"title": chapter_title}
        apollo[toc_key] = {"chapter": {"__ref": chapter_key}, "episodeUnions": []}
        for episode_id, episode_title, published_at in episodes:
            ep_key = f"Episode:{episode_id}"
            apollo[ep_key] = {"id": episode_id, "title": episode_title, "publishedAt": published_at}
            apollo[toc_key]["episodeUnions"].append({"__ref": ep_key})
    next_data = {"props": {"pageProps": {"__APOLLO_STATE__": apollo}}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'


def next_data_publication_html(isbn: str = "9784041177457", title: str = "Book Title") -> str:
    ref = "MediaFranchisedWorkNovelV2:test"
    apollo: dict = {
        "ROOT_QUERY": {f'mediaFranchisedWorkV2({{"slug":"{isbn}"}})': {"__ref": ref}},
        ref: {
            "title": title,
            "slug": isbn,
            "isbn": isbn,
            "catchphrase": "Book hook",
            "introduction": "Book introduction",
            "releasedAt": "2026-09-01T00:00:00Z",
            "publisher": "kadokawa",
            "priceTag": "本体820円＋税",
            "bookFormat": "文庫判",
            "coverBackgroundColor": "#542417",
            "thumbnail": {"src": "https://cdn.example/cover.webp"},
            "label": {"__ref": "MediaFranchisedWorkProvider:test"},
            "authors": [{"name": "Author", "role": "著者", "url": None}],
            "primaryRetailers": [{"__ref": "MediaFranchisedWorkRetailer:test"}],
            "secondaryRetailers": [],
            "collection": None,
        },
        "MediaFranchisedWorkProvider:test": {"name": "Label"},
        "MediaFranchisedWorkRetailer:test": {"label": "Store", "url": "https://example.test/store"},
    }
    next_data = {"props": {"pageProps": {"__APOLLO_STATE__": apollo}}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'


class FakeTranslator:
    def translate(self, system, prompt, *, max_output_tokens, top_p, thinking):
        return json.dumps({"titleEn": "Translated Title", "authorEn": "Translated Author", "synopsisEn": "Translated synopsis."})


class SyncHandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({"id": "999", "platform": "kakuyomu", "status": "pending", "titleEn": "", "authorEn": "", "synopsisEn": "", "createdAt": "2026-01-01"})
        app_module.translator = lambda deepseek_config: FakeTranslator()
        self._sleep_patch = patch("backend.sync_handler.sleep_between_requests")
        self._sleep_patch.start()
        self._store_patch = patch("backend.sync_handler.build_storage", lambda: self.store)
        self._store_patch.start()

    def tearDown(self) -> None:
        self._sleep_patch.stop()
        self._store_patch.stop()

    def _run(self, pages: dict[str, str]):
        def fake_fetch(url: str) -> str:
            if url not in pages:
                raise AssertionError(f"unexpected fetch: {url}")
            return pages[url]
        with patch("backend.sync_handler.fetch", side_effect=fake_fetch):
            return sync_handler.handler({}, None)

    def test_explicitly_disabled_makes_no_requests_at_all(self) -> None:
        self.store.set_config({"ingest_sync": {"enabled": False}})
        result = self._run({})
        self.assertEqual(result, {"ingested": 0, "reason": "ingest_sync disabled"})

    def test_enabled_by_deploy_time_default_with_no_config_override_at_all(self) -> None:
        # config.yaml ships ingest_sync.enabled: true — a tracked series with
        # no PATCH /api/config override yet must still sync, not sit asleep
        # waiting for someone to flip a Settings toggle after every deploy.
        landing = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Episode One", "2026-01-01T00:00:00Z")]),
        ], last_episode_published_at="2026-01-01T00:00:00Z")
        pages = {
            "https://kakuyomu.jp/works/999": landing,
            "https://kakuyomu.jp/works/999/episodes/1": EPISODE_HTML.format(title="Episode One"),
        }
        result = self._run(pages)
        self.assertEqual(result, {"ingested": 1, "errors": []})

    def test_full_auto_discovery_with_no_registry_at_all(self) -> None:
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        landing = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Episode One", "2026-01-01T00:00:00Z"), ("2", "Episode Two", "2026-01-02T00:00:00Z")]),
        ], last_episode_published_at="2026-01-02T00:00:00Z")
        pages = {
            "https://kakuyomu.jp/works/999": landing,
            "https://kakuyomu.jp/works/999/episodes/1": EPISODE_HTML.format(title="Episode One"),
            "https://kakuyomu.jp/works/999/episodes/2": EPISODE_HTML.format(title="Episode Two"),
        }

        result = self._run(pages)

        self.assertEqual(result, {"ingested": 2, "errors": []})
        episode_one = self.store.get_episode("999", "1")
        self.assertEqual(episode_one["title"], "Episode One")
        self.assertEqual(episode_one["chapterRaw"], "第一章")
        self.assertEqual(episode_one["publishedAt"], "2026-01-01T00:00:00Z")
        self.assertEqual(episode_one["order"], 1)
        series = self.store.get_series("999")
        self.assertEqual(series["titleEn"], "Translated Title")

    def test_records_sync_telemetry_on_every_successful_discovery(self) -> None:
        # Telemetry must land even when nothing new was ingested — it
        # reflects "we checked and here's what Kakuyomu says", not "we found
        # something new".
        self.store.save_episode({"seriesId": "999", "episodeId": "1", "order": 1, "title": "Already here", "chapterRaw": None, "publishedAt": None, "rawText": "existing"})
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        landing = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Episode One", "2026-01-01T00:00:00Z")]),
        ], last_episode_published_at="2026-01-01T00:00:00Z")

        result = self._run({"https://kakuyomu.jp/works/999": landing})

        self.assertEqual(result, {"ingested": 0, "errors": []})
        series = self.store.get_series("999")
        self.assertEqual(series["lastKakuyomuUpdateAt"], "2026-01-01T00:00:00Z")
        self.assertTrue(series["lastSyncedAt"])  # our own wall-clock timestamp, not asserting an exact value

    def test_missing_last_episode_published_at_does_not_clobber_a_previous_value(self) -> None:
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        landing_with_value = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Episode One", "2026-01-01T00:00:00Z")]),
        ], last_episode_published_at="2026-01-01T00:00:00Z")
        self._run({"https://kakuyomu.jp/works/999": landing_with_value, "https://kakuyomu.jp/works/999/episodes/1": EPISODE_HTML.format(title="Episode One")})
        self.assertEqual(self.store.get_series("999")["lastKakuyomuUpdateAt"], "2026-01-01T00:00:00Z")

        landing_without_value = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Episode One", "2026-01-01T00:00:00Z")]),
        ], last_episode_published_at=None)
        self._run({"https://kakuyomu.jp/works/999": landing_without_value})
        self.assertEqual(self.store.get_series("999")["lastKakuyomuUpdateAt"], "2026-01-01T00:00:00Z")

    def test_already_known_episodes_are_never_refetched(self) -> None:
        self.store.save_episode({"seriesId": "999", "episodeId": "1", "order": 1, "title": "Already here", "chapterRaw": None, "publishedAt": None, "rawText": "existing"})
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        landing = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Episode One", "2026-01-01T00:00:00Z")]),
        ])
        pages = {"https://kakuyomu.jp/works/999": landing}  # episode 1's page deliberately absent — fetching it fails the test

        result = self._run(pages)

        self.assertEqual(result, {"ingested": 0, "errors": []})
        self.assertEqual(self.store.get_episode("999", "1")["rawText"], "existing")

    def test_unchanged_metadata_never_calls_the_translator(self) -> None:
        self.store.series["999"].update({"titleRaw": "Series Title", "authorRaw": "Author Name", "synopsisRaw": "A synopsis."})
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        landing = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Episode One", "2026-01-01T00:00:00Z")]),
        ])
        pages = {
            "https://kakuyomu.jp/works/999": landing,
            "https://kakuyomu.jp/works/999/episodes/1": EPISODE_HTML.format(title="Episode One"),
        }

        def poison(*args, **kwargs):
            raise AssertionError("translator must not be called when raw metadata is unchanged")
        app_module.translator = poison

        result = self._run(pages)
        self.assertEqual(result["ingested"], 1)

    def test_first_sync_translates_metadata_even_though_status_is_pending(self) -> None:
        # setUp's series starts "pending" with empty titleRaw/authorEn/etc —
        # a first sync must still translate even though nothing was
        # "changed" yet, since there was never a prior value to compare against.
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        landing = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Episode One", "2026-01-01T00:00:00Z")]),
        ])
        pages = {
            "https://kakuyomu.jp/works/999": landing,
            "https://kakuyomu.jp/works/999/episodes/1": EPISODE_HTML.format(title="Episode One"),
        }

        self._run(pages)

        series = self.store.get_series("999")
        self.assertEqual(series["titleEn"], "Translated Title")
        self.assertEqual(series["status"], "active")

    def test_subsequent_sync_never_auto_retranslates_even_if_raw_metadata_changed(self) -> None:
        # The exact regression this gate exists for: series 822139843626182654
        # (this session's live incident) had its curated titleEn silently
        # clobbered by a scheduled tick retranslating drifted raw text. Once a
        # series is past its first sync (status == "active"), a changed
        # titleRaw/authorRaw/synopsisRaw must never trigger an automatic
        # retranslation again — only the manual /metadata/refresh route can.
        self.store.series["999"].update({
            "status": "active",
            "titleRaw": "Old Raw Title", "authorRaw": "Old Author", "synopsisRaw": "Old synopsis.",
            "titleEn": "Curated Canon Title", "authorEn": "Curated Author", "synopsisEn": "Curated synopsis.",
        })
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        landing = next_data_landing_html("999", "New Raw Title", "New Author", "A new synopsis.", [
            ("第一章", [("1", "Episode One", "2026-01-01T00:00:00Z")]),
        ])
        pages = {
            "https://kakuyomu.jp/works/999": landing,
            "https://kakuyomu.jp/works/999/episodes/1": EPISODE_HTML.format(title="Episode One"),
        }

        def poison(*args, **kwargs):
            raise AssertionError("translator must not be called on an already-active series, no matter how raw metadata drifted")
        app_module.translator = poison

        self._run(pages)

        series = self.store.get_series("999")
        self.assertEqual(series["titleEn"], "Curated Canon Title")

    def test_publication_is_fetched_and_stored_when_newly_announced(self) -> None:
        book_url = "https://kakuyomu.jp/publication/entry/9784041177457"
        landing = next_data_landing_html(
            "999", "Series Title", "Author Name", "A synopsis.", [],
            has_publication=True, book_information_url=book_url,
        )
        with patch("backend.sync_handler.fetch", side_effect={
            "https://kakuyomu.jp/works/999": landing,
            book_url: next_data_publication_html(),
        }.get) as fetch_mock:
            result = sync_handler.handler({}, None)

        self.assertEqual(result, {"ingested": 0, "errors": []})
        publication = self.store.get_series("999")["publication"]
        self.assertEqual(publication["isbn"], "9784041177457")
        self.assertEqual(publication["url"], book_url)
        self.assertEqual(fetch_mock.call_count, 2)

    def test_publication_title_reuses_canon_when_it_byte_matches_the_web_novel(self) -> None:
        book_url = "https://kakuyomu.jp/publication/entry/9784041177457"
        self.store.series["999"].update({"titleRaw": "同じタイトル", "titleEn": "Curated Canon Title"})
        landing = next_data_landing_html(
            "999", "同じタイトル", "Author Name", "A synopsis.", [],
            has_publication=True, book_information_url=book_url,
        )
        with patch("backend.sync_handler.fetch", side_effect={
            "https://kakuyomu.jp/works/999": landing,
            book_url: next_data_publication_html(title="同じタイトル"),
        }.get):
            sync_handler.handler({}, None)

        publication = self.store.get_series("999")["publication"]
        self.assertEqual(publication["titleEn"], "Curated Canon Title")

    def test_publication_title_left_unset_when_it_differs_from_the_web_novel(self) -> None:
        book_url = "https://kakuyomu.jp/publication/entry/9784041177457"
        self.store.series["999"].update({"titleRaw": "ウェブ小説のタイトル", "titleEn": "Curated Canon Title"})
        landing = next_data_landing_html(
            "999", "ウェブ小説のタイトル", "Author Name", "A synopsis.", [],
            has_publication=True, book_information_url=book_url,
        )
        with patch("backend.sync_handler.fetch", side_effect={
            "https://kakuyomu.jp/works/999": landing,
            book_url: next_data_publication_html(title="別冊アンソロジー版タイトル"),
        }.get):
            sync_handler.handler({}, None)

        publication = self.store.get_series("999")["publication"]
        self.assertIsNone(publication["titleEn"])

    def test_unchanged_publication_never_refetches_the_publication_page(self) -> None:
        book_url = "https://kakuyomu.jp/publication/entry/9784041177457"
        self.store.series["999"].update({
            "titleRaw": "Series Title",
            "authorRaw": "Author Name",
            "synopsisRaw": "A synopsis.",
            "publication": {"url": book_url, "isbn": "9784041177457"},
        })
        landing = next_data_landing_html(
            "999", "Series Title", "Author Name", "A synopsis.", [],
            has_publication=True, book_information_url=book_url,
        )
        with patch("backend.sync_handler.fetch", return_value=landing) as fetch_mock:
            result = sync_handler.handler({}, None)

        self.assertEqual(result, {"ingested": 0, "errors": []})
        fetch_mock.assert_called_once_with("https://kakuyomu.jp/works/999")

    def test_publication_discovery_failure_does_not_sink_the_sync(self) -> None:
        book_url = "https://kakuyomu.jp/publication/entry/9784041177457"
        landing = next_data_landing_html(
            "999", "Series Title", "Author Name", "A synopsis.", [],
            has_publication=True, book_information_url=book_url,
        )
        result = self._run({
            "https://kakuyomu.jp/works/999": landing,
            book_url: "<html>publication cache moved</html>",
        })

        self.assertEqual(result, {"ingested": 0, "errors": []})
        self.assertIsNone(self.store.get_series("999").get("publication"))
        self.assertTrue(self.store.get_series("999")["lastSyncedAt"])

    def test_batch_size_caps_episodes_ingested_across_chapters(self) -> None:
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 2}})
        landing = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Ep 1", "2026-01-01T00:00:00Z"), ("2", "Ep 2", "2026-01-02T00:00:00Z"), ("3", "Ep 3", "2026-01-03T00:00:00Z")]),
        ])
        pages = {
            "https://kakuyomu.jp/works/999": landing,
            "https://kakuyomu.jp/works/999/episodes/1": EPISODE_HTML.format(title="Ep 1"),
            "https://kakuyomu.jp/works/999/episodes/2": EPISODE_HTML.format(title="Ep 2"),
        }

        result = self._run(pages)

        self.assertEqual(result["ingested"], 2)
        self.assertIsNotNone(self.store.get_episode("999", "1"))
        self.assertIsNotNone(self.store.get_episode("999", "2"))
        self.assertIsNone(self.store.get_episode("999", "3"))

    def test_one_bad_episode_does_not_sink_the_rest_of_the_batch(self) -> None:
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        landing = next_data_landing_html("999", "Series Title", "Author Name", "A synopsis.", [
            ("第一章", [("1", "Ep 1", "2026-01-01T00:00:00Z"), ("2", "Ep 2", "2026-01-02T00:00:00Z")]),
        ])

        def fake_fetch(url: str) -> str:
            if url == "https://kakuyomu.jp/works/999":
                return landing
            if url.endswith("/1"):
                raise RuntimeError("simulated transient fetch failure")
            return EPISODE_HTML.format(title="Ep 2")

        with patch("backend.sync_handler.fetch", side_effect=fake_fetch):
            result = sync_handler.handler({}, None)

        self.assertEqual(result["ingested"], 1)
        self.assertEqual(result["errors"], ["https://kakuyomu.jp/works/999/episodes/1"])
        self.assertIsNotNone(self.store.get_episode("999", "2"))

    def test_discovery_failure_skips_the_series_with_no_fallback(self) -> None:
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        pages = {"https://kakuyomu.jp/works/999": "<html>totally unrecognizable page, no __NEXT_DATA__ at all</html>"}

        result = self._run(pages)

        self.assertEqual(result, {"ingested": 0, "errors": []})
        self.assertNotIn("lastSyncedAt", self.store.get_series("999"))  # never recorded — discovery never succeeded

    def test_one_series_landing_page_failure_does_not_stop_the_rest_of_the_run(self) -> None:
        self.store.add_series({"id": "888", "platform": "kakuyomu", "status": "pending", "titleEn": "", "authorEn": "", "synopsisEn": "", "createdAt": "2026-01-01"})
        self.store.set_config({"ingest_sync": {"enabled": True, "batch_size": 5}})
        landing_888 = next_data_landing_html("888", "Other Series", "Other Author", "Other synopsis.", [
            ("第一章", [("5", "Ep 5", "2026-01-01T00:00:00Z")]),
        ])

        def fake_fetch(url: str) -> str:
            if url == "https://kakuyomu.jp/works/999":
                raise RuntimeError("network blip")
            if url == "https://kakuyomu.jp/works/888":
                return landing_888
            if url == "https://kakuyomu.jp/works/888/episodes/5":
                return EPISODE_HTML.format(title="Ep 5")
            raise AssertionError(f"unexpected fetch: {url}")

        with patch("backend.sync_handler.fetch", side_effect=fake_fetch):
            result = sync_handler.handler({}, None)

        self.assertEqual(result["ingested"], 1)
        self.assertIsNotNone(self.store.get_episode("888", "5"))


if __name__ == "__main__":
    unittest.main()
