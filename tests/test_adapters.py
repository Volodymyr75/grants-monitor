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

    def test_euraxess_current_title_markup_and_schema_failure(self):
        # Current EURAXESS page header uses a generic h1 and an actual title div.
        content='''<h1 class="ecl-page-header__title">Job offer</h1>
        <div class="euraxess-page-header"><div class="ecl-content-block__title">Postdoctoral position in partial differential equations</div></div>
        <section><h2 id="offer-description">Offer Description</h2><p>Research in mathematics.</p></section>
        <dl><dt>Organisation/Company</dt><dd>Lunds universitet</dd>
        <dt>Application Deadline</dt><dd><time datetime="2027-01-12T22:59:59+00:00">12 Jan 2027 - 22:59 (UTC)</time></dd></dl>'''
        result=normalize_euraxess(content,'https://euraxess.ec.europa.eu/jobs/488851')['data']
        self.assertEqual(result['title'],'Postdoctoral position in partial differential equations')
        self.assertEqual(result['kind'],'postdoc')
        self.assertEqual(result['deadlines'][0]['value'],'2027-01-12T22:59:59Z')
        with self.assertRaisesRegex(SourceError,'schema_changed'):
            normalize_euraxess('<h1>Job offer</h1>','https://euraxess.ec.europa.eu/jobs/488851')

    def test_euraxess_front_page_mode_ignores_blocked_cursor(self):
        root='https://euraxess.ec.europa.eu'
        responses={root+'/robots.txt': (FIXTURES/'euraxess-robots.txt').read_text(),
                   root+'/jobs/search': (FIXTURES/'euraxess-list.html').read_text()+'<a rel="next" href="?page=1">Next</a>',
                   root+'/jobs/480392': (FIXTURES/'euraxess-postdoc.html').read_text()}
        class FakeHTTP:
            def request(self,url):
                return responses[url]  # Any request for the blocked page fails the test.
        records,cursor,errors,scanned,capped=collect_euraxess({'url':root+'/jobs/search','max_pages':1,'front_page_only':True,'detail_limit':40},FakeHTTP(),[],'1')
        self.assertEqual(len(records),1)
        self.assertEqual(cursor,'0')
        self.assertEqual(errors,[])
        self.assertEqual(scanned,10)
        self.assertFalse(capped)

    def test_euraxess_preserves_multiple_original_research_fields(self):
        content='''<div class="euraxess-page-header"><div class="ecl-content-block__title">Posdoctoral Researcher</div></div>
        <section><h2 id="offer-description">Offer Description</h2>Research fellowship.</section>
        <dl><dt>Research Field</dt><dd><div><div>Mathematics</div><div>Applied mathematics</div></div></dd>
        <dd>New source label</dd><dt>Researcher Profile</dt><dd>First Stage Researcher (R1)</dd></dl>
        <dl><dt>Research Field</dt><dd>Mathematics</dd></dl>'''
        data=normalize_euraxess(content,'https://euraxess.ec.europa.eu/jobs/123')['data']
        self.assertEqual(data['research_fields'],[{'id':'301','label':'Applied mathematics'},{'id':'298','label':'Mathematics'},{'id':None,'label':'New source label'}])
        self.assertEqual(data['researcher_profiles'],[{'id':'447','label':'First Stage Researcher (R1)'}])
        self.assertFalse(robots_allowed((FIXTURES/'euraxess-robots.txt').read_text(),'https://euraxess.ec.europa.eu/jobs/search?f%5B0%5D=job_research_field%3A298'))


if __name__=='__main__':unittest.main()
