import unittest

from backend import app as reader_app
from backend.storage import MemoryStorage


class DeleteSeriesStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStorage()
        self.store.add_series({'id': 'series', 'titleEn': 'Series'})
        self.store.save_episode({'seriesId': 'series', 'episodeId': 'ep1', 'order': 1, 'title': 'Ep 1', 'rawText': 'JP'})
        self.store.save_translation('series', 'ep1', 'EN', '<p>EN</p>')
        self.store.set_progress('user', 'series', 'ep1')
        self.store.conversations['series'] = (1, {'state': 'warmed'})
        self.store.create_translation_job('series', 'ep1', force=False)

    def test_removes_the_series_itself(self) -> None:
        self.store.delete_series('series')
        self.assertIsNone(self.store.get_series('series'))

    def test_removes_its_episodes(self) -> None:
        self.store.delete_series('series')
        self.assertEqual(self.store.list_episodes('series'), [])
        self.assertIsNone(self.store.get_episode('series', 'ep1'))

    def test_removes_its_conversation_state(self) -> None:
        self.store.delete_series('series')
        self.assertIsNone(self.store.get_conversation('series'))

    def test_removes_its_translation_jobs(self) -> None:
        self.store.delete_series('series')
        self.assertIsNone(self.store.get_translation_job('series', 'ep1'))

    def test_removes_progress_for_that_series_but_not_others(self) -> None:
        self.store.add_series({'id': 'other', 'titleEn': 'Other'})
        self.store.set_progress('user', 'other', 'epX')
        self.store.delete_series('series')
        self.assertIsNone(self.store.get_progress('user', 'series'))
        self.assertIsNotNone(self.store.get_progress('user', 'other'))

    def test_does_not_touch_a_different_series(self) -> None:
        self.store.add_series({'id': 'other', 'titleEn': 'Other'})
        self.store.save_episode({'seriesId': 'other', 'episodeId': 'epX', 'order': 1, 'title': 'X', 'rawText': 'JP'})
        self.store.delete_series('series')
        self.assertIsNotNone(self.store.get_series('other'))
        self.assertEqual(len(self.store.list_episodes('other')), 1)


class DeleteSeriesRouteTests(unittest.TestCase):
    def test_removes_a_tracked_series(self) -> None:
        store = MemoryStorage()
        store.add_series({'id': 'series', 'titleEn': 'Series'})

        result = reader_app.delete_series('series', _='local-dev', store=store)

        self.assertEqual(result, {'ok': True})
        self.assertIsNone(store.get_series('series'))

    def test_404s_for_a_series_that_was_never_tracked(self) -> None:
        store = MemoryStorage()
        with self.assertRaises(reader_app.HTTPException) as excinfo:
            reader_app.delete_series('nope', _='local-dev', store=store)
        self.assertEqual(excinfo.exception.status_code, 404)


if __name__ == '__main__':
    unittest.main()
