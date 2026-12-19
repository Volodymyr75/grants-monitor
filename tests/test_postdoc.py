"""Small synthetic fixtures for the real-source shapes inspected in the audit."""
import json
import unittest
from collector.adapters import SourceError
from collector.postdoc import (PublicJobs, Vacancy, collect_jobbnorge, collect_university,
                               normalize_kth, normalize_tum, normalize_ethz, normalize_aalto, normalize_jobbnorge)


class FakeHTTP:
    def __init__(self, responses):
        self.responses = responses
        self.requests = []

    def request(self, url, **kwargs):
        self.requests.append(url)
        content = self.responses[url]
        if isinstance(content, Exception):
            raise content
        return content


class PostdocTests(unittest.TestCase):
    def test_source_dates_and_stable_ids(self):
        kth = Vacancy('42', 'https://www.kth.se/lediga-jobb/42', 'Postdoktor')
        result = normalize_kth('<h1>Postdoktor</h1><div class="job-details-content">Description. Publicerat 2026-11-13 Sista ansökningsdag 2026-12-31</div>', kth, True)
        self.assertEqual(result['external_id'], '42')
        self.assertEqual(result['data']['published_at'], '2026-11-13')
        self.assertEqual(result['data']['deadlines'][0]['precision'], 'date')
        english=normalize_kth('<h1>Postdoc</h1><div class="job-details-content">Description. Published 13.Nov.2026 Last application date 31.Dec.2026</div>',kth,True)
        self.assertEqual(english['data']['published_at'],'2026-11-13')
        self.assertEqual(english['data']['deadlines'][0]['value'],'2026-12-31')
        posting = {'@type': 'JobPosting', 'title': 'Postdoc', 'description': '<p>Research</p>', 'identifier': {'value': 'TUM-2026-00042'}, 'datePosted': '2026-12-15', 'validThrough': '2027-01-07T23:59:59+01:00'}
        result = normalize_tum('<script type="application/ld+json">'+json.dumps(posting)+'</script>', Vacancy('42','https://jobs.tum.de/stellen/42-postdoc','Postdoc', reference='TUM-2026-00042'), True)
        self.assertEqual(result['external_id'], 'TUM-2026-00042')
        self.assertEqual(result['data']['deadlines'][0]['value'], '2027-01-07T22:59:59Z')
        result = normalize_ethz('<h1>Postdoctoral researcher</h1><section class="description">Research. Application deadline is January 20, 2027.</section>', Vacancy('JOPG_ethz_42','https://jobs.ethz.ch/job/view/JOPG_ethz_42','Postdoctoral researcher','2026-12-16'), True)
        self.assertEqual(result['data']['deadlines'][0]['value'], '2027-01-20')
        self.assertEqual(result['data']['published_at'], '2026-12-16')
        aalto = '<h1>Postdoctoral researcher</h1><div><h2>Application closes on</h2><time datetime="2026-12-30T12:00:00Z">30.12.2026</time></div><div class="aalto-vacancy-content">Application deadline is December 30th, 2026 (23:59 EET).</div>Published: 21.10.2026 <a href="https://aalto.wd3.myworkdayjobs.com/aalto/job/postdoc_R48427-2/apply">Apply now</a>'
        result = normalize_aalto(aalto, Vacancy('postdoc','https://www.aalto.fi/en/open-positions/postdoc','Postdoctoral researcher'), True)
        self.assertEqual(result['external_id'], 'R48427-2')
        self.assertEqual(result['data']['deadlines'][0]['value'], '2026-12-30T21:59:00Z')
        self.assertEqual(result['data']['deadlines'][0]['original'], 'Application deadline is December 30th, 2026 (23:59 EET)')

    def test_university_403_preserves_already_verified_records_and_stops(self):
        base='https://www.kth.se'; feed=base+'/lediga-jobb/rss/'
        rss='<rss><channel>'+''.join(f'<item><title>Postdoktor {i}</title><link>https://kth.se/lediga-jobb/{i}</link></item>' for i in range(1,4))+'</channel></rss>'
        http=FakeHTTP({base+'/robots.txt':'User-agent: *\nDisallow: /internal',feed:rss,
                       base+'/lediga-jobb/1?l=en':'<h1>Postdoktor 1</h1><div class="job-details-content">Publicerat 2026-12-15 Sista ansökningsdag 2027-01-31</div>',
                       base+'/lediga-jobb/2?l=en':SourceError('http_403')})
        coverage={}
        records,cursor,errors,scanned,capped=collect_university({'id':'kth','url':feed,'detail_limit':5,'max_pages':1},http,[],None,coverage=coverage)
        self.assertEqual([r['external_id'] for r in records],['1'])
        self.assertEqual(errors,['http_403:detail'])
        self.assertEqual(scanned,3)
        self.assertEqual(coverage['details_verified'],1)
        self.assertEqual(coverage['matched_postdoc'],3)
        self.assertFalse(coverage['complete'])
        self.assertEqual(http.requests,[base+'/robots.txt',feed,base+'/lediga-jobb/1?l=en',base+'/lediga-jobb/2?l=en'])

    def test_documented_query_allowlist_and_robots(self):
        public=PublicJobs(FakeHTTP({'https://jobs.tum.de/robots.txt':'User-agent: *\nDisallow: /stellen?page=2'}),{'id':'tum','url':'https://jobs.tum.de/stellen'})
        self.assertTrue(public.allowed('https://jobs.tum.de/stellen/feed.xml?lang=de'))
        self.assertFalse(public.allowed('https://jobs.tum.de/stellen?page=2'))
        self.assertFalse(public.allowed('https://jobs.tum.de/stellen?f=postdoc'))
        self.assertFalse(public.allowed('https://jobs.tum.de/stellen/42-postdoc?lang=de'))
        self.assertFalse(public.allowed('https://jobs.tum.de/bewerbung/42'))

    def test_jobbnorge_metadata_and_repeated_pages(self):
        item={'id':312603,'title':'Postdoctoral Research Fellow in Mathematics','summary':'Research position','employer':'University','publicationDate':'17.12.2026','deadline':'08.02.2027','link':'https://www.jobbnorge.no/ledige-stillinger/stilling/312603','jobType':{'name':'1352 Postdoktor'}}
        result=normalize_jobbnorge(item)
        self.assertEqual(result['data']['description_scope'],'summary')
        self.assertEqual(result['data']['deadlines'][0]['value'],'2027-02-08')
        base='https://publicapi.jobbnorge.no';url=base+'/v3/Jobs';page=json.dumps({'jobs':[item]})
        http=FakeHTTP({base+'/robots.txt':SourceError('http_404'),url+'?results=1&page=1':page,url+'?results=1&page=2':page})
        coverage={}
        records,_,errors,scanned,capped=collect_jobbnorge({'id':'jobbnorge','url':url,'page_size':1,'max_pages':4},http,[],None,coverage=coverage)
        self.assertEqual(len(records),1)
        self.assertEqual(errors,['repeated_list_page'])
        self.assertEqual(scanned,1)
        self.assertEqual(coverage['details_verified'],0)
        self.assertFalse(coverage['complete'])
        self.assertEqual(len(http.requests),3)


if __name__=='__main__':
    unittest.main()
