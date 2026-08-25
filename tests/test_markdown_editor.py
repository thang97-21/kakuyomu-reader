import unittest

from backend import app as reader_app
from backend.markdown_renderer import render_markdown
from backend.storage import MemoryStorage


class MarkdownEditorTests(unittest.TestCase):
    def test_renderer_supports_common_markdown_and_removes_unsafe_markup(self) -> None:
        html = render_markdown('# Title\n\nA **bold** and *quiet* line.\n\n<script>alert(1)</script>\n\n[good](https://example.com) [bad](javascript:alert(1))')
        self.assertIn('<h1>Title</h1>', html)
        self.assertIn('<strong>bold</strong>', html)
        self.assertIn('<em>quiet</em>', html)
        self.assertNotIn('<script', html)
        self.assertIn('href="https://example.com"', html)
        self.assertNotIn('javascript:', html)

    def test_manual_edit_saves_html_and_resets_conversation(self) -> None:
        store = MemoryStorage()
        store.add_series({'id': 'series', 'titleEn': 'Series'})
        store.save_episode({'seriesId': 'series', 'episodeId': 'episode', 'order': 1, 'title': 'Original title', 'rawText': 'JP'})
        store.conversations['series'] = (1, {'state': 'warmed'})

        result = reader_app.edit_translation(
            'series', 'episode', reader_app.TranslationEdit(translatedText='# Series\n\n## Edited title\n\n**Saved.**'),
            _='local-dev', store=store,
        )

        self.assertEqual(result['title'], 'Edited title')
        self.assertIn('<strong>Saved.</strong>', result['translatedHtml'])
        self.assertIsNone(store.get_conversation('series'))
        self.assertEqual(store.get_episode('series', 'episode')['translatedHtml'], result['translatedHtml'])


if __name__ == '__main__':
    unittest.main()
