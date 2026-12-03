import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import airank  # noqa: E402

CHATGPT = {
    'model': 'gpt-5',
    'markdown': 'For a small team pick **Fathom**, then Granola. Otter is fine.',
    'sources': [{'url': 'https://lists.test/best?utm_source=chatgpt.com', 'title': 'Best note takers 2026'}],
    'search_results': [{'url': 'https://read.test/top-10', 'title': 'Top 10 note takers'}],
    'fan_out_queries': ['best ai note taker 2026 fathom granola'],
    'items': [
        {'type': 'chat_gpt_text', 'sources': [{'url': 'https://fathom.video/', 'title': 'Fathom'}]},
        {'type': 'chat_gpt_images', 'items': [{'type': 'chat_gpt_images_element', 'url': 'https://img.test/a.png'}]},
    ],
}
AI_MODE = {
    'items': [{
        'type': 'ai_overview', 'markdown': 'Granola works without a bot.',
        'references': [{'url': 'https://g2.test/x#:~:text=granola', 'title': 'G2'}],
        'items': [{'links': [{'type': 'link_element', 'url': 'https://inline.test/'}]}],
    }],
    'refinement_chips': {'items': [{'url': 'https://www.google.com/search?q=x'}]},
}


class CitationTests(unittest.TestCase):
    def cited(self, res):
        out = []
        airank.collect_links(res, out)
        return [l['url'] for l in airank.dedupe(out)]

    def test_chatgpt_cites_sources_only(self):
        self.assertEqual(self.cited(CHATGPT), ['https://lists.test/best', 'https://fathom.video/'])

    def test_ai_mode_ignores_inline_links_and_chips(self):
        self.assertEqual(self.cited(AI_MODE), ['https://g2.test/x'])


class ReportTests(unittest.TestCase):
    def test_share_of_voice_order_and_searches(self):
        rows = [
            {'engine': 'chatgpt', 'prompt': 'p', 'run': 0, 'answer': CHATGPT['markdown'],
             'cited': [{'url': 'https://lists.test/best', 'title': 'Best note takers 2026'}],
             'read': [{'url': 'https://read.test/top-10', 'title': 'Top 10 note takers'}],
             'searches': CHATGPT['fan_out_queries']},
            {'engine': 'gemini', 'prompt': 'p', 'run': 0, 'error': 'timeout'},
        ]
        rep = airank.build_report(rows, 'Granola', 'granola.ai', ['Fathom', 'Otter'], check_lists=False)
        sov = {b['name']: b for b in rep['share_of_voice']}
        self.assertEqual(rep['answers'], 1)
        self.assertEqual(rep['errors'], 1)
        self.assertEqual(sov['Fathom']['named_first'], 1)
        self.assertEqual(sov['Granola']['avg_position'], 2)
        self.assertEqual(rep['hidden_searches'][0][0], 'best ai note taker 2026 fathom granola')
        self.assertEqual({l['url'] for l in rep['lists']}, {'https://lists.test/best', 'https://read.test/top-10'})
        self.assertIn('| Fathom |', airank.to_markdown(rep))

    def test_whole_word_brand_match(self):
        self.assertEqual(airank.first_pos('rev.com and revolut', airank.name_re('Rev')), 0)
        self.assertEqual(airank.first_pos('revolut only', airank.name_re('Rev')), -1)


if __name__ == '__main__':
    unittest.main()
