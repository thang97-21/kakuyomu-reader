import unittest

from backend.title_format import format_chapter_title, format_episode_title
from backend.normalization import normalize_series_index, sort_numbered
from backend.publisher_format import format_label


class NormalizationTests(unittest.TestCase):
    def test_sort_numbered_handles_numeric_strings_and_stable_ties(self) -> None:
        rows = [{"episodeId": "10", "order": "10"}, {"episodeId": "2", "order": 2}, {"episodeId": "2b", "order": "2"}]
        self.assertEqual([row["episodeId"] for row in sort_numbered(rows)], ["2", "2b", "10"])

    def test_normalize_series_index_rebuilds_sorted_chapters_and_titles(self) -> None:
        result = normalize_series_index({"id": "series"}, [
            {"episodeId": "10", "order": "10", "chapterRaw": "第二章"},
            {"episodeId": "2", "order": "2", "chapterRaw": "第一章"},
        ])
        self.assertEqual(result["knownEpisodeIds"], ["2", "10"])
        self.assertEqual([chapter["title"] for chapter in result["chapters"]], ["Chapter 1", "Chapter 2"])

    def test_normalize_series_index_merges_chapters_with_inconsistent_raw_numerals(self) -> None:
        # Kakuyomu's own TOC isn't always consistent about kanji-numeral vs
        # digit chapter markers across episodes of the same chapter — this
        # reproduces the "duplicate Chapter 4" card bug where grouping on
        # the raw string split one chapter into two.
        result = normalize_series_index({"id": "series"}, [
            {"episodeId": "1", "order": "1", "chapterRaw": "第4章"},
            {"episodeId": "2", "order": "2", "chapterRaw": "第四章"},
        ])
        self.assertEqual(len(result["chapters"]), 1)
        chapter = result["chapters"][0]
        self.assertEqual(chapter["title"], "Chapter 4")
        self.assertEqual(chapter["episodeIds"], ["1", "2"])

    def test_existing_episode_order_is_repaired_from_source_number(self) -> None:
        result = normalize_series_index({"id": "series"}, [
            {"episodeId": "a", "order": 1, "title": "第49話"},
            {"episodeId": "b", "order": 2, "title": "第45話"},
        ])
        self.assertEqual(result["knownEpisodeIds"], ["b", "a"])

    def test_chapters_order_off_raw_scrape_position_not_a_parsed_number(self) -> None:
        # A chapter with no 部/章 marker at all (a named arc, a prologue) has
        # nothing to regex-parse — it must still land in Kakuyomu's true TOC
        # position instead of drifting to wherever a title-parse fallback puts it.
        result = normalize_series_index({"id": "series"}, [
            {"episodeId": "p1", "order": 1, "title": "Prologue text", "chapterRaw": "プロローグ"},
            {"episodeId": "a1", "order": 2, "title": "第1話", "chapterRaw": "第一章"},
            {"episodeId": "a2", "order": 3, "title": "第2話", "chapterRaw": "第一章"},
            {"episodeId": "e1", "order": 4, "title": "Epilogue text", "chapterRaw": "エピローグ"},
        ])
        self.assertEqual([chapter["chapterId"] for chapter in result["chapters"]], ["プロローグ", "Chapter 1", "エピローグ"])
        self.assertEqual(result["chapters"][1]["episodeIds"], ["a1", "a2"])

    def test_chapter_afterword_sorts_after_its_chapter_not_before(self) -> None:
        # "第一部　あとがき" (Chapter 1 Afterword) mentions chapter 1 but is not
        # itself episode 1 — matching 部 against an episode's own title used to
        # tie it with the real 第1話 on semantic number and lose the id-string
        # tiebreak ("afterword-id" < "ep1-id"), sorting the afterword first.
        result = normalize_series_index({"id": "series"}, [
            {"episodeId": "ep1", "order": 1, "title": "第1話　始まり", "chapterRaw": "第一部"},
            {"episodeId": "ep2", "order": 2, "title": "第2話　続き", "chapterRaw": "第一部"},
            {"episodeId": "afterword", "order": 3, "title": "第一部　あとがき", "chapterRaw": "第一部"},
        ])
        self.assertEqual(result["knownEpisodeIds"], ["ep1", "ep2", "afterword"])
        self.assertEqual(result["chapters"][0]["episodeIds"], ["ep1", "ep2", "afterword"])

    def test_chapter_afterword_sorts_after_its_chapter_even_when_translated(self) -> None:
        # Post-translation an afterword's title reads "Chapter 1 Afterword" —
        # the English chapter/part keyword collides the same way the raw
        # kanji marker did above.
        result = normalize_series_index({"id": "series"}, [
            {"episodeId": "ep1", "order": 1, "title": "Episode 1 - Beginnings", "chapterRaw": "第一部"},
            {"episodeId": "afterword", "order": 2, "title": "Chapter 1 Afterword", "chapterRaw": "第一部"},
        ])
        self.assertEqual(result["knownEpisodeIds"], ["ep1", "afterword"])


class FormatChapterTitleTests(unittest.TestCase):
    def test_kanji_part_becomes_chapter_n(self) -> None:
        self.assertEqual(format_chapter_title("第一部"), "Chapter 1")

    def test_kanji_chapter_marker_becomes_chapter_n(self) -> None:
        self.assertEqual(format_chapter_title("第一章"), "Chapter 1")

    def test_arabic_numeral_is_read_directly(self) -> None:
        self.assertEqual(format_chapter_title("第3部"), "Chapter 3")

    def test_legacy_english_part_is_repaired(self) -> None:
        self.assertEqual(format_chapter_title("Part 4"), "Chapter 4")

    def test_bare_unit_kanji_numeral(self) -> None:
        # 十三 = 13, not the literal 一十三.
        self.assertEqual(format_chapter_title("第十三章"), "Chapter 13")

    def test_descriptive_suffix_is_dropped(self) -> None:
        self.assertEqual(format_chapter_title("第二部　目覚めのとき"), "Chapter 2")

    def test_no_recognizable_marker_is_returned_unchanged(self) -> None:
        self.assertEqual(format_chapter_title("Prologue"), "Prologue")

    def test_empty_or_none_passes_through(self) -> None:
        self.assertEqual(format_chapter_title(""), "")
        self.assertEqual(format_chapter_title(None), "")


class FormatEpisodeTitleTests(unittest.TestCase):
    def test_combines_parsed_number_with_translated_title(self) -> None:
        self.assertEqual(format_episode_title("第1話　始まり", "The Beginning"), "Episode 1 - The Beginning")

    def test_kanji_episode_numeral(self) -> None:
        self.assertEqual(format_episode_title("第二話", "A Quiet Morning"), "Episode 2 - A Quiet Morning")

    def test_strips_deepseeks_own_redundant_numbering(self) -> None:
        self.assertEqual(format_episode_title("第3話", "Episode 3: The Beginning"), "Episode 3 - The Beginning")
        self.assertEqual(format_episode_title("第3話", "Chapter 3 - The Beginning"), "Episode 3 - The Beginning")

    def test_untranslated_episode_returns_raw_title_unchanged(self) -> None:
        self.assertEqual(format_episode_title("第1話　始まり", None), "第1話　始まり")

    def test_no_recognizable_number_falls_back_to_translated_title_alone(self) -> None:
        self.assertEqual(format_episode_title("Original title", "Edited title"), "Edited title")

    def test_missing_raw_with_translated_title(self) -> None:
        self.assertEqual(format_episode_title(None, "Untitled"), "Untitled")


class FormatLabelTests(unittest.TestCase):
    def test_live_confirmed_label_translates(self) -> None:
        # The one entry independently checked against a real Kakuyomu scrape
        # this session, not just KADOKAWA's own label-list page.
        self.assertEqual(format_label("角川スニーカー文庫"), "Kadokawa Sneaker Bunko")

    def test_an_attested_but_not_live_confirmed_label_still_translates(self) -> None:
        # confidence is metadata for a future editor of the JSON, not a gate
        # this function checks at lookup time — "attested" still returns.
        self.assertEqual(format_label("電撃文庫"), "Dengeki Bunko")

    def test_unknown_label_returns_none_not_the_raw_string(self) -> None:
        self.assertIsNone(format_label("角川エクストラ文庫"))

    def test_stray_whitespace_is_tolerated(self) -> None:
        self.assertEqual(format_label(" 角川スニーカー文庫\n"), "Kadokawa Sneaker Bunko")

    def test_empty_or_none_returns_none_without_raising(self) -> None:
        self.assertIsNone(format_label(""))
        self.assertIsNone(format_label(None))


if __name__ == "__main__":
    unittest.main()
