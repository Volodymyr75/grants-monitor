import unittest
from scripts.diagnose_euraxess import (
    LIST_URL, ROBOTS_URL, MATHEMATICS_URL, diagnose, diagnose_mathematics, next_page_url, safe_header,
    sanitized_error_fragment,
)


class DiagnosticTests(unittest.TestCase):
    def test_exact_advertised_next_link(self):
        self.assertEqual(next_page_url('<a aria-label="Go to next page" href="?page=1">Next</a>'), LIST_URL+'?page=1')
        self.assertIsNone(next_page_url('<a rel="next" href="https://example.org/jobs/search?page=1">Next</a>'))
        self.assertIsNone(next_page_url('<a rel="next" href="?page=1&amp;token=example">Next</a>'))

    def test_error_fragment_discards_arbitrary_sensitive_text(self):
        html='<h1>Access Denied</h1><p>Contact person@example.test; token=secret_token; IP: 192.0.2.1</p><script>Request blocked secret</script>'
        self.assertEqual(sanitized_error_fragment(html), ['access denied'])
        self.assertNotIn('192.0.2.1', safe_header('cache via 192.0.2.1'))
        self.assertNotIn('person@example.test', safe_header('person@example.test'))

    def test_refusal_stops_before_pagination(self):
        calls=[]
        class FakeSession:
            def get(self,url):
                calls.append(url)
                if url==ROBOTS_URL:return 200,'User-agent: *\nAllow: /\n'
                return 403,'Forbidden'
        self.assertEqual(diagnose(FakeSession()),'http_403:first_page')
        self.assertEqual(calls,[ROBOTS_URL,LIST_URL])

    def test_mathematics_probe_verifies_selected_filter(self):
        calls=[]
        class FakeSession:
            def get(self,url):
                calls.append(url)
                if url==ROBOTS_URL:return 200,'User-agent: *\nDisallow: /*?\nAllow: /jobs\n'
                return 200,'<select name="job_research_field[]"><option value="298" selected>Mathematics</option></select><h2 id="search_results_count">Search results (427)</h2><div id="job-teaser-content"></div>'
        result=diagnose_mathematics(FakeSession())
        self.assertEqual(result['result'],'success')
        self.assertEqual(result['reported_total'],427)
        self.assertFalse(result['collector_allows_filter'])
        self.assertEqual(calls,[ROBOTS_URL,MATHEMATICS_URL])

    def test_mathematics_probe_stops_on_specific_robots_denial_or_http_403(self):
        class FakeSession:
            def __init__(self, robots):self.robots=robots;self.calls=[]
            def get(self,url):
                self.calls.append(url)
                return (200,self.robots) if url==ROBOTS_URL else (403,'Forbidden')
        denied=FakeSession('User-agent: *\nAllow: /jobs\nDisallow: /jobs/search?f*\n')
        self.assertEqual(diagnose_mathematics(denied)['result'],'robots_disallowed:mathematics')
        self.assertEqual(denied.calls,[ROBOTS_URL])
        refused=FakeSession('User-agent: *\nAllow: /jobs\n')
        self.assertEqual(diagnose_mathematics(refused)['result'],'http_403:mathematics')
        self.assertEqual(refused.calls,[ROBOTS_URL,MATHEMATICS_URL])
