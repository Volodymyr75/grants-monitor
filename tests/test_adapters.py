import json
import unittest
from pathlib import Path
from collector.adapters import normalize_sedia, normalize_euraxess, euraxess_links, robots_allowed, plain

FIXTURES=Path(__file__).parent/'fixtures'


class AdapterTests(unittest.TestCase):
    def test_real_sedia_response(self):
        r=normalize_sedia(json.loads((FIXTURES/'sedia-detail.json').read_text()))
        self.assertEqual(r['external_id'],'HORIZON-MSCA-2024-PF-01-01')
        self.assertEqual(r['data']['source_status'],'closed')
        self.assertEqual(r['data']['deadlines'][0]['value'],'2024-09-11')
        self.assertEqual(r['data']['deadlines'][0]['precision'],'date')
        self.assertIsNone(r['data']['published_at'])
        self.assertIn('Postdoctoral',r['data']['description'])

    def test_real_euraxess_postdoc_and_nonpostdoc(self):
        r=normalize_euraxess((FIXTURES/'euraxess-postdoc.html').read_text(),'https://euraxess.ec.europa.eu/jobs/480392')
        self.assertEqual(r['data']['kind'],'postdoc')
        self.assertIn('Postdoctoral',r['data']['title'])
        self.assertEqual(r['data']['published_at'],'2026-11-13')
        self.assertIsNotNone(r['data']['deadlines'][0]['value'])
        self.assertIsNone(normalize_euraxess((FIXTURES/'euraxess-other.html').read_text(),'https://euraxess.ec.europa.eu/jobs/480394'))

    def test_real_list_and_robots(self):
        links=euraxess_links((FIXTURES/'euraxess-list.html').read_text())
        self.assertIn('480392',links)
        robots=(FIXTURES/'euraxess-robots.txt').read_text()
        self.assertTrue(robots_allowed(robots,'https://euraxess.ec.europa.eu/jobs/search?page=2'))
        self.assertFalse(robots_allowed(robots,'https://euraxess.ec.europa.eu/jobs/search?f[0]=offer_type:funding'))
        self.assertTrue(robots_allowed(robots,'https://euraxess.ec.europa.eu/jobs/480392'))

    def test_plain_removes_scripts_and_navigation(self):
        self.assertEqual(plain('<p>Research &amp; science</p><script>steal()</script>'),'Research & science')


if __name__=='__main__':unittest.main()
