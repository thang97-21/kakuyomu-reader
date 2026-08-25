"""backend/kakuyomu_scraper.py against real captured Kakuyomu markup — the
same dev/*.xml fixtures userscript/kakuyomu-sync.user.js's own comments cited
as "CONFIRMED against real fetched HTML" before it was retired, plus
dev/next_data_toc.xml (a trimmed but real capture of the embedded
__NEXT_DATA__ Apollo cache for discover_series). No network access; nothing
here fetches the live site."""
from __future__ import annotations

import unittest
from pathlib import Path

from backend.kakuyomu_scraper import (
    discover_publication,
    discover_series,
    episode_ids_from_url,
    extract_episode,
    extract_episode_body,
    extract_episode_title,
    extract_series_metadata,
    find_earliest_volume,
    series_id_from_url,
)

DEV = Path(__file__).resolve().parents[1] / "dev"


def _read(name: str) -> str:
    return (DEV / name).read_text(encoding="utf-8")


class UrlParsingTests(unittest.TestCase):
    def test_series_id_from_landing_page_url(self) -> None:
        self.assertEqual(series_id_from_url("https://kakuyomu.jp/works/16818093093152263860"), "16818093093152263860")
        self.assertEqual(series_id_from_url("https://kakuyomu.jp/works/16818093093152263860/"), "16818093093152263860")

    def test_series_id_rejects_an_episode_url(self) -> None:
        self.assertIsNone(series_id_from_url("https://kakuyomu.jp/works/1/episodes/2"))

    def test_episode_ids_from_episode_url(self) -> None:
        self.assertEqual(
            episode_ids_from_url("https://kakuyomu.jp/works/16818093093152263860/episodes/16818622172665869922"),
            ("16818093093152263860", "16818622172665869922"),
        )

    def test_episode_ids_rejects_non_kakuyomu_and_read_mode_urls(self) -> None:
        self.assertIsNone(episode_ids_from_url("https://kakuyomu.jp/works/1"))
        self.assertIsNone(episode_ids_from_url("https://example.com/works/1/episodes/2"))
        # robots.txt disallows /works/*/episodes/*/read$ specifically — a
        # registry entry pointing at that variant must not silently pass.
        self.assertIsNone(episode_ids_from_url("https://kakuyomu.jp/works/1/episodes/2/read"))


class EpisodeBodyExtractionTests(unittest.TestCase):
    """Against dev/live_16818093093152263860_16818622172665869922.xml — a
    real captured episode page with 17 real bulletin-board reply paragraphs
    and interleaved <p class="blank"> spacer paragraphs."""

    def setUp(self) -> None:
        self.html = _read("live_16818093093152263860_16818622172665869922.xml")

    def test_extracts_every_real_paragraph_and_drops_blank_spacers(self) -> None:
        body = extract_episode_body(self.html)
        paragraphs = body.split("\n\n")
        self.assertEqual(paragraphs[0], "【悲報】元天才美少女子役・朝比奈透花、育成失敗ｗｗｗ")
        self.assertEqual(paragraphs[-1], "ってか切り抜く瞬間が悪いだけじゃね？　顔つき自体はそんなに変わってないだろ")
        self.assertNotIn("", paragraphs)

    def test_missing_body_container_returns_empty_not_an_exception(self) -> None:
        self.assertEqual(extract_episode_body("<html><body>no episode here</body></html>"), "")


class RubyConversionTests(unittest.TestCase):
    """Against dev/body_second.xml, which contains real <ruby><rb>...<rp>
    ...<rt>...<rp>...</ruby> markup, including back-to-back adjacent ruby
    spans inside a single paragraph."""

    def setUp(self) -> None:
        self.html = _read("body_second.xml")

    def test_adjacent_ruby_spans_each_convert_and_concatenate(self) -> None:
        body = extract_episode_body(self.html)
        self.assertIn("久賀《くが》遼《りょう》", body)
        self.assertIn("朝比奈《あさひな》透花《とうか》", body)
        self.assertNotIn("（くが）", body)
        self.assertNotIn("｛", body)


class EpisodeTitleExtractionTests(unittest.TestCase):
    def test_extracts_the_widget_episode_title(self) -> None:
        # Despite the name, title.xml is the landing-page fixture (used below
        # for series title/author) — .widget-episodeTitle actually lives on
        # the episode-page fixture, alongside the episode body itself.
        self.assertEqual(extract_episode_title(_read("live_16818093093152263860_16818622172665869922.xml")), "とある日の掲示板")

    def test_missing_title_returns_empty_string(self) -> None:
        self.assertEqual(extract_episode_title("<html></html>"), "")


class SeriesMetadataExtractionTests(unittest.TestCase):
    """title.xml's h1 > span > a structure is the exact case the userscript's
    own comment flags: `h1 > a` (direct child) silently matches nothing here,
    only a descendant combinator (`h1 a`) does. This DOM-selector path stays
    in place as discover_series's fallback if Kakuyomu's internal Apollo
    cache shape ever changes."""

    def test_title_and_author_from_the_descendant_combinator_case(self) -> None:
        meta = extract_series_metadata(_read("title.xml"))
        self.assertEqual(meta["titleRaw"], "育成失敗と言われた元国民的美少女に手を貸したら、俺にだけ甘えてくるようになった")
        self.assertEqual(meta["authorRaw"], "丸焦ししゃも")

    def test_synopsis_selector_matches_the_real_landing_page(self) -> None:
        meta = extract_series_metadata(_read("synopsis.xml"))
        self.assertTrue(meta["synopsisRaw"], "expected a non-empty synopsis from the real fixture")

    def test_missing_everything_returns_empty_strings_not_none(self) -> None:
        meta = extract_series_metadata("<html></html>")
        self.assertEqual(meta, {"titleRaw": "", "authorRaw": "", "synopsisRaw": ""})


class ExtractEpisodeTests(unittest.TestCase):
    def test_assembles_the_full_episode_shape_from_a_url_and_page(self) -> None:
        url = "https://kakuyomu.jp/works/16818093093152263860/episodes/16818622172665869922"
        episode = extract_episode(url, _read("live_16818093093152263860_16818622172665869922.xml"), order=3)
        self.assertEqual(episode["seriesId"], "16818093093152263860")
        self.assertEqual(episode["episodeId"], "16818622172665869922")
        self.assertEqual(episode["order"], 3)
        self.assertEqual(episode["title"], "とある日の掲示板")
        self.assertIsNone(episode["chapterRaw"])
        self.assertIsNone(episode["publishedAt"])
        self.assertTrue(episode["rawText"])

    def test_rejects_a_non_episode_url(self) -> None:
        with self.assertRaises(ValueError):
            extract_episode("https://kakuyomu.jp/works/1", "<html></html>", order=1)


class DiscoverSeriesTests(unittest.TestCase):
    """Against dev/next_data_toc.xml — a real (trimmed) capture of the
    __NEXT_DATA__ Apollo cache embedded in the landing page's raw HTTP
    response. Confirmed live on 2026-08-24 against the full, untrimmed page:
    184 real episodes across 5 real chapters, all with correct order,
    chapter grouping, and publishedAt — this fixture keeps 2 chapters x 3
    episodes of that same real capture, not fabricated data."""

    def setUp(self) -> None:
        self.html = _read("next_data_toc.xml")

    def test_discovers_full_metadata_and_every_episode_in_reading_order(self) -> None:
        result = discover_series("16818093093152263860", self.html)
        self.assertIsNotNone(result)
        self.assertEqual(result["titleRaw"], "育成失敗と言われた元国民的美少女に手を貸したら、俺にだけ甘えてくるようになった")
        self.assertEqual(result["authorRaw"], "丸焦ししゃも")
        self.assertTrue(result["synopsisRaw"])
        self.assertTrue(result["hasPublication"])
        self.assertEqual(result["bookInformationUrl"], "https://kakuyomu.jp/publication/entry/9784041177457")
        self.assertEqual(len(result["episodes"]), 6)
        self.assertEqual([e["order"] for e in result["episodes"]], [1, 2, 3, 4, 5, 6])

    def test_chapter_grouping_matches_the_real_toc_boundaries(self) -> None:
        result = discover_series("16818093093152263860", self.html)
        chapters = [e["chapterRaw"] for e in result["episodes"]]
        self.assertEqual(chapters, ["第一章", "第一章", "第一章", "第二章", "第二章", "第二章"])

    def test_first_episode_matches_the_known_real_fixture(self) -> None:
        # Cross-check against the same episode already covered by
        # live_16818093093152263860_16818622172665869922.xml above — this is
        # genuinely the same real episode, discovered two different ways.
        result = discover_series("16818093093152263860", self.html)
        first = result["episodes"][0]
        self.assertEqual(first["episodeId"], "16818622172665869922")
        self.assertEqual(first["title"], "とある日の掲示板")
        self.assertEqual(first["publishedAt"], "2025-04-21T11:02:34.000Z")

    def test_returns_none_without_raising_on_missing_next_data(self) -> None:
        self.assertIsNone(discover_series("16818093093152263860", "<html>no next data here</html>"))

    def test_returns_none_without_raising_on_wrong_series_id(self) -> None:
        self.assertIsNone(discover_series("does-not-exist", self.html))

    def test_returns_none_without_raising_on_malformed_json(self) -> None:
        broken = '<script id="__NEXT_DATA__" type="application/json">{not valid json</script>'
        self.assertIsNone(discover_series("16818093093152263860", broken))

    def test_returns_none_without_raising_on_unexpected_shape(self) -> None:
        # A structurally different but validly-parsing JSON payload — the
        # exact failure mode a Kakuyomu frontend change would produce.
        reshaped = '<script id="__NEXT_DATA__" type="application/json">{"props": {"pageProps": {}}}</script>'
        self.assertIsNone(discover_series("16818093093152263860", reshaped))


class DiscoverPublicationTests(unittest.TestCase):
    def test_discovers_single_volume_fields_and_handles_null_collection(self) -> None:
        result = discover_publication(_read("next_data_publication.xml"))
        self.assertIsNotNone(result)
        self.assertEqual(result["isbn"], "9784041177457")
        self.assertEqual(result["titleRaw"], "育成失敗と言われた元国民的美少女に手を貸したら、俺にだけ甘えてくるようになった")
        self.assertEqual(result["releasedAt"], "2026-09-01T00:00:00Z")
        self.assertEqual(result["label"], "角川スニーカー文庫")
        self.assertEqual(result["labelEn"], "Kadokawa Sneaker Bunko")
        self.assertEqual(result["publisher"], "kadokawa")
        self.assertEqual(result["priceTag"], "本体820円＋税")
        self.assertEqual(result["bookFormat"], "文庫判")
        self.assertEqual(result["coverImageUrl"], "https://cdn.kdkw.jp/cover_1000/322605/322605000494.webp")
        self.assertEqual(result["coverBackgroundColor"], "#542417")
        self.assertEqual(result["authors"][0], {"name": "丸焦　ししゃも", "role": "著者", "url": "https://kakuyomu.jp/users/sisyamoA"})
        self.assertEqual(result["authors"][1]["url"], None)
        self.assertEqual(result["retailers"], [
            {"label": "Amazon", "url": "https://link.amazon/B037zeNTs"},
            {"label": "楽天ブックス", "url": "https://example.test/rakuten"},
        ])
        self.assertEqual(len(result["volumes"]), 1)
        self.assertEqual(result["volumes"][0]["isbn"], "9784041177457")
        self.assertIsNone(find_earliest_volume(result))

    def test_discovers_all_multi_volume_stubs_newest_first(self) -> None:
        result = discover_publication(_read("next_data_publication_multivolume.xml"))
        self.assertIsNotNone(result)
        self.assertEqual(len(result["volumes"]), 3)
        self.assertEqual([volume["isbn"] for volume in result["volumes"]], ["9784040764481", "9784040761688", "9784040759326"])
        self.assertEqual(result["volumes"][0]["releasedAt"], "2026-07-17T00:00:00Z")
        self.assertIsNone(result["volumes"][1]["releasedAt"])
        self.assertIsNone(result["volumes"][2]["releasedAt"])
        self.assertEqual(find_earliest_volume(result)["isbn"], "9784040759326")

    def test_returns_none_without_raising_on_missing_next_data(self) -> None:
        self.assertIsNone(discover_publication("<html>no next data</html>"))

    def test_returns_none_without_raising_on_malformed_json(self) -> None:
        broken = '<script id="__NEXT_DATA__" type="application/json">{not valid json</script>'
        self.assertIsNone(discover_publication(broken))

    def test_returns_none_without_raising_on_unexpected_shape(self) -> None:
        reshaped = '<script id="__NEXT_DATA__" type="application/json">{"props": {"pageProps": {"__APOLLO_STATE__": {"ROOT_QUERY": {}}}}}</script>'
        self.assertIsNone(discover_publication(reshaped))


if __name__ == "__main__":
    unittest.main()
