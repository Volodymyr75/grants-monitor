import json
import unittest
from pathlib import Path
from collector.adapters import normalize_sedia, normalize_euraxess, euraxess_links, robots_allowed, plain, collect_euraxess, SourceError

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

    def test_euraxess_preserves_verified_records_after_list_access_refusal(self):
        root='https://euraxess.ec.europa.eu'
        responses={
            root+'/robots.txt': (FIXTURES/'euraxess-robots.txt').read_text(),
            root+'/jobs/search': (FIXTURES/'euraxess-list.html').read_text()+'<a rel="next" href="?page=1">Next</a>',
            root+'/jobs/480392': (FIXTURES/'euraxess-postdoc.html').read_text(),
        }
        requests=[]
        class FakeHTTP:
            def request(self,url):
                requests.append(url)
                if url==root+'/jobs/search?page=1':raise SourceError('http_403')
                return responses[url]
        records,cursor,errors,scanned,capped=collect_euraxess({'url':root+'/jobs/search','max_pages':6,'detail_limit':40},FakeHTTP(),[],None)
        self.assertEqual([r['external_id'] for r in records],['480392'])
        self.assertEqual(cursor,'1')
        self.assertEqual(errors,['http_403:list_page_1'])
        self.assertEqual(scanned,10)
        self.assertFalse(capped)
        self.assertEqual(requests,[root+'/robots.txt',root+'/jobs/search',root+'/jobs/480392',root+'/jobs/search?page=1'])

    def test_euraxess_reports_initial_access_refusal(self):
        class FakeHTTP:
            def request(self,url):
                raise SourceError('http_403')
        with self.assertRaisesRegex(SourceError,'http_403:robots'):
            collect_euraxess({'url':'https://euraxess.ec.europa.eu/jobs/search','max_pages':6,'detail_limit':40},FakeHTTP(),[],None)


if __name__=='__main__':unittest.main()
