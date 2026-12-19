import datetime as dt
import unittest
from collector.additional import nrfu_normalize, nrfu_links, normalize_humboldt, normalize_ems, normalize_sfu

NOW = dt.datetime(2026, 12, 19, tzinfo=dt.timezone.utc)
URL = 'https://example.test/offer'


class AdditionalAdapterTests(unittest.TestCase):
    def test_nrfu_ids_do_not_merge_shared_pdf(self):
        content = '''<div><div><h1>Оголошені конкурси</h1></div><div>
        <a href="/conditions.pdf">2026.03 Конкурс A</a>
        <a href="/conditions.pdf">2026.04 Конкурс B</a></div></div>'''
        self.assertEqual(list(nrfu_links(content, URL)), ['2026.03', '2026.04'])
        text = 'Умови. Дата та час початку подання Заявок: 10.04.2026, 00:01 за київським часом. Дата та час завершення подання Заявок: 11 травня 2026 року, 23:59 за київським часом.'
        data = nrfu_normalize('2026.03', '2026.03 Конкурс A', URL, text, NOW)['data']
        self.assertEqual(data['deadlines'][0]['value'], '2026-05-11T20:59:00Z')
        self.assertEqual(data['deadlines'][0]['timezone'], 'Europe/Kyiv')
        self.assertEqual(data['source_status'], 'closed')
        announced = nrfu_normalize('news-dfg', 'Конкурс', URL, 'Оголошення конкурсу заплановане на початок 2027 року.', NOW)['data']
        self.assertEqual(announced['source_status'], 'announced')
        self.assertIsNone(announced['opens_at'])

    def test_humboldt_quota_and_explicit_new_round(self):
        content = '''<div><h1>Humboldt Research Fellowship</h1>
        <h2>Humboldt Research Fellowship for postdocs and experienced researchers</h2>
        <p>We have received the maximum number of applications for the last call in November 2026. The next call will open on March 15, 2027.</p>
        <h2>What we offer</h2><p>Monthly fellowship</p>
        <h2>You must meet the following criteria</h2><p>Researchers with a doctorate</p>
        <h3>Deadlines</h3><p>Quota based</p></div>'''
        records = normalize_humboldt(content, URL, NOW, [{'external_id': 'research-fellowship-2026-11', 'opens_at': '2026-11-15'}])
        self.assertEqual(records[0]['external_id'], 'research-fellowship-2027-03')
        self.assertEqual(records[0]['data']['opens_at'], '2027-03-15')
        self.assertEqual(records[0]['data']['deadlines'], [])
        self.assertEqual(records[1]['data']['source_status'], 'closed')

    def test_ems_annual_rounds_cross_year(self):
        content = '''<div><h2>Individual travel grants</h2><p>Travel grants for mathematicians. The limit is normally 900 euros (for trips outside of Europe) or 500 euros (for trips within Europe).</p>
        <h2>Application Process</h2><p>Both grants have two application rounds throughout the year:</p>
        <ol><li>First Round: Call opens on October 15. Application deadline: January 31.</li><li>Second Round: Call opens on February 15. Application deadline: September 30.</li></ol></div>'''
        records = normalize_ems(content, URL, NOW)
        self.assertEqual(records[0]['data']['opens_at'], '2026-10-15')
        self.assertEqual(records[0]['data']['deadlines'][0]['value'], '2027-01-31')
        self.assertEqual(records[1]['data']['source_status'], 'forthcoming')
        self.assertEqual(records[0]['data']['funding']['amount_max'], 900)
        self.assertNotEqual(records[0]['external_id'], records[1]['external_id'])

    def test_sfu_uses_year_and_no_invented_deadline(self):
        content = '''<div><h1>#ScienceForUkraine Micro Travel Grant Programme</h1>
        <h2>MTG 2026 – Key Information</h2><p>The programme was reopened since February 2, 2026.</p>
        <h2>1. Goals and Scope</h2><p>Funding for conferences. MTG reimburses eligible costs up to EUR 500.</p>
        <h2>2. Eligibility of Applicants and Applications</h2><h3>2.1 Who can apply (mandatory criteria)</h3><p>Researchers affiliated with eligible Ukrainian organisations.</p></div>'''
        data = normalize_sfu(content, URL, NOW)[0]['data']
        self.assertEqual(data['source_status'], 'unknown')
        self.assertEqual(data['funding']['amount_max'], 500)
        self.assertEqual(data['deadlines'], [])
        self.assertEqual(data['kind'], 'conference')
